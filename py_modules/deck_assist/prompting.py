"""Prompt construction, JSON schema definitions, response normalization, and provider error formatting."""

from datetime import datetime, timezone
import json
import re
from typing import Any, Dict, List, Optional, Sequence

from .config_loader import GEMINI_CONFIG, get_provider_spec, normalize_provider_id
from .entity_extraction import sanitize_detected_subject
from .search_grounding import (
    clean_prose_fallback,
    extract_json_object,
    strip_markdown_fences,
)


def _build_schema(
    schema_key: str,
    include_transcript: bool = False,
    include_search: bool = False,
) -> Dict[str, Any]:
    spec = GEMINI_CONFIG["schemas"][schema_key]
    desc = spec["descriptions"]
    props: Dict[str, Any] = {}
    if include_transcript:
        props["transcript"] = {"type": "STRING", "description": desc["transcript"]}
    for field in ("title", "tip", "actionCue", "category", "contextScope"):
        props[field] = {"type": "STRING", "description": desc[field]}
    props["needsScreen"] = {"type": "BOOLEAN", "description": desc["needsScreen"]}
    if include_search and "needsWebSearch" in desc:
        props["needsWebSearch"] = {"type": "BOOLEAN", "description": desc["needsWebSearch"]}
    if include_search and "detectedSubject" in desc:
        props["detectedSubject"] = {"type": "STRING", "description": desc["detectedSubject"]}
    return {
        "type": "OBJECT",
        "properties": props,
        "required": list(spec["required"]),
    }


TIP_RESPONSE_SCHEMA: Dict[str, Any] = _build_schema("tip", include_transcript=False, include_search=False)
TIP_RESPONSE_WITH_SEARCH_SCHEMA: Dict[str, Any] = _build_schema("tip", include_transcript=False, include_search=True)
VOICE_RESPONSE_SCHEMA: Dict[str, Any] = _build_schema("voiceTip", include_transcript=True, include_search=False)
VOICE_RESPONSE_WITH_SEARCH_SCHEMA: Dict[str, Any] = _build_schema("voiceTip", include_transcript=True, include_search=True)


STYLE_RULES: Dict[str, str] = {
    "concise": (
        "CONCISE HUD STYLE: Answer in 1-2 ultra-brief, direct sentences (under 45 words total) "
        "scannable in 3 seconds on a Steam Deck screen. Zero filler or preamble."
    ),
    "tactical": (
        "TACTICAL STYLE: Focus on concrete mechanics, dodge/parry timing windows, "
        "stamina/resource economy, weaknesses, and actionable steps in 2-4 crisp sentences. "
        'Prefer category "Combat", "Mechanics", or "Build" for gameplay questions.'
    ),
    "step_by_step": (
        "STEP-BY-STEP STYLE: Format the solution as a concise numbered list (1., 2., 3.) "
        "with each numbered step on its own line (separated by \\n), ordered cleanly from "
        "first action to goal—ideal for multi-stage quests, puzzles, crafting chains, or menus. "
        "Keep to 3-5 short steps with zero fluff."
    ),
    "theorycraft": (
        "BUILD & NUMBERS STYLE: Prioritize exact stat breakpoints, scaling/multiplier interactions, "
        "gear or talent synergies, and concrete DPS vs. survivability trade-offs in 2-4 focused sentences. "
        'Prefer category "Build" or "Mechanics" for gameplay questions.'
    ),
    "beginner": (
        "BEGINNER COACH STYLE: Explain mechanics in plain, encouraging language with zero genre shorthand "
        "or unexplained acronyms, and recommend the safest, lowest-execution approach first in 2-4 clear sentences."
    ),
    "deck_tuner": (
        "DECK & CONTROLS STYLE: Tailor advice first for Steam Deck handheld play—map controls exclusively "
        "to Deck buttons/triggers/gyro/back-paddles (never PC keyboard/mouse binds) and highlight relevant "
        "FPS/TDP/Proton or UI-readability trade-offs in 2-4 crisp sentences."
    ),
    "lore": (
        "LORE & SECRETS STYLE: Blend practical guidance with rich in-world lore context, "
        "item/character history, environmental clues, and hidden secrets in 2-4 engaging sentences. "
        'Prefer category "Lore" or "Exploration" for gameplay questions.'
    ),
}


def normalize_profile_fields(profile: Dict[str, Any]) -> None:
    if not isinstance(profile, dict):
        return
    spoiler = str(profile.get("spoiler_policy") or "balanced").strip().lower()
    profile["spoiler_policy"] = spoiler if spoiler in ("strict", "balanced", "full") else "balanced"
    style = str(profile.get("assistant_style") or "concise").strip().lower()
    profile["assistant_style"] = style if style in STYLE_RULES else "concise"


def has_http_code(err_msg: str, codes: Sequence[int]) -> bool:
    pat = r"(?:^|[\s\x22\x27:(\[])(?:http\s+)?(?:" + "|".join(str(c) for c in codes) + r")(?=\s|$|[,.:;)\]}])"
    return bool(re.search(pat, str(err_msg or ""), re.IGNORECASE))


def is_auth_error(err_msg: str) -> bool:
    lower = str(err_msg or "").lower()
    return (
        any(tok in lower for tok in ("api_key_invalid", "permission_denied", "unauthenticated"))
        or has_http_code(err_msg, (401, 403))
    )


def is_quota_error(err_msg: str) -> bool:
    lower = str(err_msg or "").lower()
    return (
        any(tok in lower for tok in ("resource_exhausted", "quota exceeded", "rate limit", "rate-limit"))
        or has_http_code(err_msg, (429,))
    )


def is_transient_error(err_msg: str) -> bool:
    lower = str(err_msg or "").lower()
    return (
        any(
            tok in lower
            for tok in (
                "unavailable",
                "high demand",
                "overloaded",
                "internal",
                "resource_exhausted",
                "quota exceeded",
                "rate limit",
                "empty response",
                "no candidates",
                "timeout",
                "timed out",
                "connection reset",
                "remotedisconnected",
                "broken pipe",
                "temporarily",
                "try again later",
            )
        )
        or has_http_code(err_msg, (429, 500, 502, 503, 504))
    )


def format_provider_error(err_msg: str, provider_label: str = "Gemini") -> str:
    label = str(provider_label or "Gemini").strip() or "Gemini"
    lower = str(err_msg or "").lower()
    if is_auth_error(err_msg):
        settings_target = f"AI Setup ({label})"
        return f"{label} API key was rejected. Check or replace your key in {settings_target}."
    if (
        has_http_code(err_msg, (402,))
        or "need a subscription" in lower
        or "payment required" in lower
        or "insufficient balance" in lower
    ):
        return (
            f"{label} returned a billing/credit error. "
            "Switch Answer AI back to a free tier like Gemini or OpenRouter."
        )
    if "unavailable" in lower or "high demand" in lower or "overloaded" in lower or has_http_code(err_msg, (503,)):
        return f"{label} servers are temporarily busy (HTTP 503). Please try asking again in a few seconds."
    if is_quota_error(err_msg):
        return f"{label} rate limit reached (HTTP 429). Wait a few seconds and try again."
    if any(
        tok in lower
        for tok in (
            "temporary failure in name resolution",
            "name or service not known",
            "nodename nor servname",
            "gaierror",
            "network is unreachable",
            "no route to host",
            "unable to resolve",
        )
    ):
        return f"Unable to reach {label} servers. Check your Steam Deck Wi-Fi connection and try again."
    if "timeout" in lower or "timed out" in lower or has_http_code(err_msg, (504,)):
        return f"{label} took too long to respond. Tap Retry Last Question to try again."
    if any(tok in lower for tok in ("connection reset", "broken pipe", "remotedisconnected", "eof occurred")):
        return f"Connection to {label} was interrupted. Tap Retry Last Question to try again."
    return err_msg


def format_gemini_error(err_msg: str) -> str:
    return format_provider_error(err_msg, "Gemini")


def _classify_failure_reason(err_msg: str) -> str:
    lower = str(err_msg or "").lower()
    if "empty" in lower or "no candidates" in lower:
        return "returned an empty response"
    if is_auth_error(err_msg):
        return "key was rejected"
    if (
        has_http_code(err_msg, (402,))
        or "need a subscription" in lower
        or "payment required" in lower
        or "insufficient balance" in lower
    ):
        return "billing/credit error"
    if is_quota_error(err_msg):
        return "rate-limited"
    if "timeout" in lower or "timed out" in lower or has_http_code(err_msg, (504,)):
        return "timed out"
    if "unavailable" in lower or "high demand" in lower or "overloaded" in lower or has_http_code(err_msg, (503,)):
        return "busy"
    return "unavailable"


def build_fallback_note(primary_id: str, fallback_id: str, err_msg: str = "") -> str:
    """Build a concise user-facing attribution notice when an answer falls back across providers."""
    p_id = normalize_provider_id(primary_id)
    f_id = normalize_provider_id(fallback_id)
    p_label = str(get_provider_spec(p_id).get("shortLabel") or p_id)
    f_label = str(get_provider_spec(f_id).get("shortLabel") or f_id)
    reason = _classify_failure_reason(err_msg)
    return f"{p_label} {reason} — answered with {f_label}."


def build_json_contract_appendix(include_search: bool = False) -> str:
    schema_desc = GEMINI_CONFIG["schemas"]["tip"]["descriptions"]
    fields = [
        f'- "title": string — {schema_desc["title"]}',
        f'- "tip": string — {schema_desc["tip"]}',
        f'- "actionCue": string — {schema_desc["actionCue"]}',
        f'- "category": string — {schema_desc["category"]}',
        f'- "contextScope": string — {schema_desc["contextScope"]}',
        f'- "needsScreen": boolean — {schema_desc["needsScreen"]}',
    ]
    if include_search and "needsWebSearch" in schema_desc:
        fields.append(f'- "needsWebSearch": boolean — {schema_desc["needsWebSearch"]}')
    if include_search and "detectedSubject" in schema_desc:
        fields.append(f'- "detectedSubject": string — {schema_desc["detectedSubject"]}')
    return (
        "OUTPUT FORMAT: Reply with a single valid JSON object ONLY (no markdown fences, no prose outside JSON) "
        "containing these exact keys:\n" + "\n".join(fields)
    )


def pick_preferred_error(errors: List[Exception]) -> Exception:
    if not errors:
        return RuntimeError("All Gemini models failed")
    for exc in errors:
        if is_auth_error(str(exc)):
            return exc
    non_quota = [exc for exc in errors if not is_quota_error(str(exc))]
    for exc in non_quota:
        low = str(exc).lower()
        if "503" in low or "unavailable" in low or "high demand" in low or "timeout" in low or "timed out" in low:
            return exc
    if non_quota:
        return non_quota[-1]
    return errors[-1]


def _build_spoiler_rule(spoiler: str) -> str:
    if spoiler == "strict":
        return (
            "STRICT ZERO-SPOILER GUARD: Never reveal late-game boss names, story culprits, "
            "plot twists, secret endings, or unencountered zone names beyond the player progression/achievements shown. "
            "Give gentle, spoiler-free directional hints and general mechanics only."
        )
    if spoiler == "full":
        return (
            "FULL WALKTHROUGH (SPOILERS ALLOWED): Provide complete, unredacted answers including "
            "exact boss/NPC/item names, precise locations, secret unlocks, optimal strategies, "
            "and full story/ending details."
        )
    return (
        "BALANCED SPOILER GUARD: Provide clear solutions, mechanics, and immediate area guidance "
        "calibrated to the player progression while omitting major plot twists, character fates, and ending spoilers."
    )


def _build_style_rule(style: str) -> str:
    return STYLE_RULES.get(style, STYLE_RULES["concise"])


def _build_vision_line(
    has_active_game: bool,
    vision_enabled: bool,
    has_vision: bool,
    allow_screen_retry: bool,
) -> str:
    if has_vision:
        subject_hint = (
            " If the screenshot shows a game, store page, or app title and the player asks about it without naming it "
            '(e.g. "this game", "this", "what\'s on screen"), set detectedSubject to the exact visible title.'
        )
        if has_active_game:
            return (
                "LIVE SCREEN SNAPSHOT ATTACHED: Inspect the attached full-screen unobstructed game snapshot "
                "(HUD, menus, enemies, inventory, icons, and text) accurately. Set needsScreen=false."
                + subject_hint
                + "\n"
            )
        return (
            "LIVE SCREEN SNAPSHOT ATTACHED: The player is on SteamOS Home/Library/Store. Inspect the attached "
            "full-screen unblurred SteamOS snapshot accurately to answer what is visible on screen. Set needsScreen=false."
            + subject_hint
            + "\n"
        )
    if vision_enabled and allow_screen_retry:
        return (
            "ON-DEMAND SCREEN VISION AVAILABLE (NO IMAGE ATTACHED YET): The menu stayed open to avoid unnecessary screen peeking. "
            "ONLY if answering this specific question accurately REQUIRES seeing what is currently displayed on screen "
            "(e.g., an unnamed item, boss, HUD icon, dialogue, puzzle state, UI error, or screen layout), set needsScreen=true in JSON. "
            "For general gameplay, lore, build, SteamOS telemetry, or non-visual questions, set needsScreen=false and answer directly.\n"
        )
    if vision_enabled:
        return (
            "NO LIVE SCREEN IMAGE ATTACHED: No non-black live screen frame could be captured from the SteamOS compositor right now. "
            "Set needsScreen=false. If the player specifically asks what you currently see on screen, clearly state that no live "
            "screen frame could be captured on this display layer right now (never claim you see a black screen), and use the Steam context above if relevant.\n"
        )
    return (
        "SCREEN VISION OFF: Screen Vision Context is disabled. Set needsScreen=false. If the player asks what is on screen, "
        "remind them to enable Screen Vision Context in the Quick Access Menu.\n"
    )


def _build_context_routing(
    has_active_game: bool,
    game_title: str,
    scene_context: str,
    telemetry_lines: Sequence[str],
    vision_line: str,
) -> str:
    telemetry_block = ("\n".join(telemetry_lines) + "\n") if telemetry_lines else ""
    if not has_active_game:
        return (
            "NO GAME CURRENTLY RUNNING: The player is on SteamOS Home/Library.\n"
            + telemetry_block
            + vision_line
            + 'Answer Steam Deck, gaming, or general questions directly and set contextScope="general" (or "game" if they name a specific game).'
        )
    return (
        f'PRIMARY GAME CONTEXT: The player currently has "{game_title}" open on their Steam Deck.\n'
        + (f"Current Scene Info: {scene_context}\n" if scene_context else "")
        + telemetry_block
        + vision_line
        + "SMART INTENT DISAMBIGUATION (CRITICAL):\n"
        + f'1. IN-GAME / ON-SCREEN QUESTION: If the question relates to "{game_title}", gameplay, bosses, items, builds, quests, controls, lore, OR references what is on screen ("what is this?", "how do I beat this?", "where do I go?"), ground your answer in "{game_title}" + the Steam telemetry/snapshot, set contextScope="game", and apply Spoiler Policy + Response Style strictly.\n'
        + '2. STEAM DECK / STEAMOS QUESTION: If the user asks about FPS, battery, thermals, Proton, controller bindings, FSR, or storage, use the live SteamOS Telemetry & Controller Layout above to give exact hardware-aware advice and set contextScope="general" (category="SteamOS").\n'
        + f'3. OUTSIDE-GAME QUESTION: If the user explicitly names a DIFFERENT game or asks a general real-world/coding/trivia question unrelated to "{game_title}", ignore the game snapshot/metadata, answer THAT question directly and accurately without forcing "{game_title}" into the answer, and set contextScope="general" (category="General").'
    )


def _build_search_rule(
    has_live_context: bool,
    search_enabled: bool,
    allow_search_retry: bool,
    search_unavailable: bool = False,
) -> str:
    if has_live_context:
        return (
            "LIVE PUBLIC API DATA ATTACHED: Ground your answer strictly in the verified Steam, ProtonDB, "
            "Wikipedia, or Hacker News data included in the prompt. Never contradict or extrapolate beyond those "
            "attached facts, and do not include raw URLs in the tip. If Steam News confirms a newer patch exists "
            "after your training data without detailing the specific recipe, stat, or change asked about, cite the "
            "current patch version and clearly note that the exact detail was not verified in the patch summary."
        )
    if search_unavailable:
        return (
            "LIVE WEB LOOKUP UNAVAILABLE OR UNVERIFIED: Live public APIs returned no verified current data for "
            "this question. Do NOT guess or invent post-cutoff patch versions, release dates, current prices, or "
            "recent changes from outdated memory. If an answer depends on recent/mutable facts beyond your knowledge "
            "cutoff, clearly note that live verification was unavailable instead of stating unverified numbers as fact."
        )
    if search_enabled and allow_search_retry:
        return (
            "SMART WEB SEARCH: Compare the question against Current Date (UTC). Set needsWebSearch=true proactively "
            "whenever answering accurately could depend on post-cutoff or mutable facts—including live-service "
            "meta/tier lists/builds, items, crafting recipes, stats, or mechanics in actively updated games that may "
            "have been added, removed, or rebalanced, as well as recent patches, releases, sequels, prices, ProtonDB "
            "compatibility, or uncertain real-world facts. If the player points at a game/app on screen without naming it, "
            "populate detectedSubject with the exact visible title AND set needsWebSearch=true so live public APIs can "
            "fetch verified data for that title. NEVER guess outdated values. Keep needsWebSearch=false only "
            "for timeless core controls, static story/lore, or stable mechanics you are 100% certain of."
        )
    return ""


def build_system_instruction(
    settings: Dict[str, Any],
    game_title: str,
    scene_context: str,
    is_game: bool = True,
    game_ctx: Optional[Dict[str, Any]] = None,
    has_vision: bool = False,
    allow_screen_retry: bool = False,
    allow_search_retry: bool = False,
    has_live_context: bool = False,
    search_unavailable: bool = False,
) -> str:
    from .steam_context import format_telemetry_lines, is_non_game_title

    profile = settings.get("account_profile", {})
    normalize_profile_fields(profile)
    spoiler = profile.get("spoiler_policy", "balanced")
    style = profile.get("assistant_style", "concise")
    has_active_game = bool(is_game) and not is_non_game_title(game_title)
    telemetry_lines = format_telemetry_lines(game_ctx or {})
    vision_enabled = bool(settings.get("screen_vision_enabled", True))
    search_enabled = bool(settings.get("search_grounding_enabled", True))

    vision_line = _build_vision_line(has_active_game, vision_enabled, has_vision, allow_screen_retry)
    context_routing = _build_context_routing(
        has_active_game, game_title, scene_context, telemetry_lines, vision_line
    )
    search_rule = _build_search_rule(
        has_live_context,
        search_enabled,
        allow_search_retry,
        search_unavailable=search_unavailable,
    )
    today_utc = datetime.now(timezone.utc).strftime("%Y-%m-%d")

    lines = [
        "You are Deck Assist, a fast, highly accurate Steam Deck assistant inside the Decky Loader Quick Access Menu.",
        f"Current Date (UTC): {today_utc}",
        "CRITICAL RULE: Directly and faithfully answer whatever the player actually asked. Be concrete and accurate.",
        context_routing,
        f"Player Tag: {profile.get('gamer_tag', 'DeckPlayer')}",
        f"Custom Notes: {profile.get('custom_context', '')}" if profile.get("custom_context") else "",
        f"Spoiler Policy ({spoiler}): {_build_spoiler_rule(spoiler)}",
        f"Response Style ({style}): {_build_style_rule(style)}",
        search_rule,
        "Return compact JSON strictly matching the schema.",
    ]
    return "\n".join(line for line in lines if line)


def strip_json_fences(raw: str) -> str:
    return strip_markdown_fences(raw)


VALID_CATEGORIES = frozenset(GEMINI_CONFIG["categories"])


def normalize_tip(
    raw: str,
    game_title: str = "",
    is_game: bool = False,
    used_vision: bool = False,
    used_search: bool = False,
    search_sources: Optional[List[str]] = None,
    search_note: str = "",
    provider_id: str = "",
    provider_label: str = "",
    fallback_note: str = "",
) -> Dict[str, Any]:
    default_scope = "game" if is_game else "general"
    max_sources = int(GEMINI_CONFIG.get("searchGrounding", {}).get("maxSources", 3))
    resolved_sources = [str(s).strip()[:42] for s in (search_sources or []) if str(s).strip()][:max_sources]
    resolved_note = str(search_note or "").strip()
    clean_pid = str(provider_id or "").strip()
    clean_plabel = str(provider_label or "").strip()
    clean_fallback_note = str(fallback_note or "").strip()

    parsed = extract_json_object(raw)
    if isinstance(parsed, dict):
        raw_scope = str(parsed.get("contextScope") or "").strip().lower()
        scope = raw_scope if raw_scope in ("game", "general") else default_scope
        raw_cat = str(parsed.get("category") or "").strip()
        category = raw_cat if raw_cat in VALID_CATEGORIES else "Answer"

        tip_obj: Dict[str, Any] = {
            "title": str(parsed.get("title") or "Deck Assist")[:72],
            "tip": str(parsed.get("tip") or raw)[:900],
            "actionCue": str(parsed.get("actionCue") or "Tap Ask Deck Assist by Voice to follow up.")[:96],
            "category": category,
            "contextScope": scope,
            "usedVision": bool(used_vision),
            "usedSearch": bool(used_search),
            "searchSources": resolved_sources,
            "searchNote": resolved_note,
            "needsScreen": bool(parsed.get("needsScreen", False)),
            "needsWebSearch": bool(parsed.get("needsWebSearch", False)),
            "gameTitle": game_title if is_game else "SteamOS Home",
        }

        detected_subject = sanitize_detected_subject(parsed.get("detectedSubject", ""))
        if detected_subject:
            tip_obj["detectedSubject"] = detected_subject
    else:
        clean_fallback = clean_prose_fallback(raw) or str(raw or "")
        tip_obj = {
            "title": "Assistant Response",
            "tip": clean_fallback[:900],
            "actionCue": "Tap Ask Deck Assist by Voice to follow up.",
            "category": "Answer",
            "contextScope": default_scope,
            "usedVision": bool(used_vision),
            "usedSearch": bool(used_search),
            "searchSources": resolved_sources,
            "searchNote": resolved_note,
            "needsScreen": False,
            "needsWebSearch": False,
            "gameTitle": game_title if is_game else "SteamOS Home",
        }

    if clean_pid:
        tip_obj["providerId"] = clean_pid
    if clean_plabel:
        tip_obj["providerLabel"] = clean_plabel
    if clean_fallback_note:
        tip_obj["fallbackNote"] = clean_fallback_note

    return tip_obj
