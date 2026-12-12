"""Gemini prompt construction, JSON schema definitions, response normalization, and error formatting."""

import json
import re
from typing import Any, Dict, List, Optional, Sequence

from .config_loader import GEMINI_CONFIG
from .search_grounding import (
    build_grounded_json_instruction,
    clean_prose_fallback,
    extract_grounding_sources,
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
    return {
        "type": "OBJECT",
        "properties": props,
        "required": list(spec["required"]),
    }


TIP_RESPONSE_SCHEMA: Dict[str, Any] = _build_schema("tip", include_transcript=False, include_search=False)
TIP_RESPONSE_WITH_SEARCH_SCHEMA: Dict[str, Any] = _build_schema("tip", include_transcript=False, include_search=True)
VOICE_RESPONSE_SCHEMA: Dict[str, Any] = _build_schema("voiceTip", include_transcript=True, include_search=False)
VOICE_RESPONSE_WITH_SEARCH_SCHEMA: Dict[str, Any] = _build_schema("voiceTip", include_transcript=True, include_search=True)


def normalize_profile_fields(profile: Dict[str, Any]) -> None:
    if not isinstance(profile, dict):
        return
    spoiler = str(profile.get("spoiler_policy") or "balanced").strip().lower()
    profile["spoiler_policy"] = spoiler if spoiler in ("strict", "balanced", "full") else "balanced"
    style = str(profile.get("assistant_style") or "concise").strip().lower()
    profile["assistant_style"] = style if style in ("concise", "tactical", "lore") else "concise"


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


def format_gemini_error(err_msg: str) -> str:
    lower = str(err_msg or "").lower()
    if is_auth_error(err_msg):
        return "Gemini API key was rejected. Check or replace your key in Gemini API Key settings."
    if "unavailable" in lower or "high demand" in lower or "overloaded" in lower or has_http_code(err_msg, (503,)):
        return "Gemini servers are temporarily busy (HTTP 503). Please try asking again in a few seconds."
    if is_quota_error(err_msg):
        return "Gemini rate limit reached (HTTP 429). Wait a few seconds and try again."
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
        return "Unable to reach Gemini servers. Check your Steam Deck Wi-Fi connection and try again."
    if "timeout" in lower or "timed out" in lower or has_http_code(err_msg, (504,)):
        return "Gemini took too long to respond. Tap Retry Last Question to try again."
    if any(tok in lower for tok in ("connection reset", "broken pipe", "remotedisconnected", "eof occurred")):
        return "Connection to Gemini was interrupted. Tap Retry Last Question to try again."
    return err_msg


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


def build_system_instruction(
    settings: Dict[str, Any],
    game_title: str,
    scene_context: str,
    is_game: bool = True,
    game_ctx: Optional[Dict[str, Any]] = None,
    has_vision: bool = False,
    allow_screen_retry: bool = False,
    allow_search_retry: bool = False,
    use_search: bool = False,
) -> str:
    from .steam_context import format_telemetry_lines, is_non_game_title

    profile = settings.get("account_profile", {})
    normalize_profile_fields(profile)
    spoiler = profile.get("spoiler_policy", "balanced")
    style = profile.get("assistant_style", "concise")
    has_active_game = bool(is_game) and not is_non_game_title(game_title)
    telemetry_lines = format_telemetry_lines(game_ctx or {})

    if spoiler == "strict":
        spoiler_rule = (
            "STRICT ZERO-SPOILER GUARD: Never reveal late-game boss names, story culprits, "
            "plot twists, secret endings, or unencountered zone names beyond the player progression/achievements shown. "
            "Give gentle, spoiler-free directional hints and general mechanics only."
        )
    elif spoiler == "full":
        spoiler_rule = (
            "FULL WALKTHROUGH (SPOILERS ALLOWED): Provide complete, unredacted answers including "
            "exact boss/NPC/item names, precise locations, secret unlocks, optimal strategies, "
            "and full story/ending details."
        )
    else:
        spoiler_rule = (
            "BALANCED SPOILER GUARD: Provide clear solutions, mechanics, and immediate area guidance "
            "calibrated to the player progression while omitting major plot twists, character fates, and ending spoilers."
        )

    if style == "tactical":
        style_rule = (
            "TACTICAL STYLE: Focus on concrete mechanics, dodge/parry timing windows, "
            "stamina/resource economy, weaknesses, and actionable steps in 2-4 crisp sentences. "
            'Prefer category "Combat", "Mechanics", or "Build" for gameplay questions.'
        )
    elif style == "lore":
        style_rule = (
            "LORE & SECRETS STYLE: Blend practical guidance with rich in-world lore context, "
            "item/character history, environmental clues, and hidden secrets in 2-4 engaging sentences. "
            'Prefer category "Lore" or "Exploration" for gameplay questions.'
        )
    else:
        style_rule = (
            "CONCISE HUD STYLE: Answer in 1-2 ultra-brief, direct sentences (under 45 words total) "
            "scannable in 3 seconds on a Steam Deck screen. Zero filler or preamble."
        )

    vision_enabled = bool(settings.get("screen_vision_enabled", True))
    if has_vision:
        if has_active_game:
            vision_line = (
                "LIVE SCREEN SNAPSHOT ATTACHED: Inspect the attached full-screen unobstructed game snapshot "
                "(HUD, menus, enemies, inventory, icons, and text) accurately. Set needsScreen=false.\n"
            )
        else:
            vision_line = (
                "LIVE SCREEN SNAPSHOT ATTACHED: The player is on SteamOS Home/Library/Store. Inspect the attached "
                "full-screen unblurred SteamOS snapshot accurately to answer what is visible on screen. Set needsScreen=false.\n"
            )
    elif vision_enabled and allow_screen_retry:
        vision_line = (
            "ON-DEMAND SCREEN VISION AVAILABLE (NO IMAGE ATTACHED YET): The menu stayed open to avoid unnecessary screen peeking. "
            "ONLY if answering this specific question accurately REQUIRES seeing what is currently displayed on screen "
            "(e.g., an unnamed item, boss, HUD icon, dialogue, puzzle state, UI error, or screen layout), set needsScreen=true in JSON. "
            "For general gameplay, lore, build, SteamOS telemetry, or non-visual questions, set needsScreen=false and answer directly.\n"
        )
    elif vision_enabled:
        vision_line = (
            "NO LIVE SCREEN IMAGE ATTACHED: No non-black live screen frame could be captured from the SteamOS compositor right now. "
            "Set needsScreen=false. If the player specifically asks what you currently see on screen, clearly state that no live "
            "screen frame could be captured on this display layer right now (never claim you see a black screen), and use the Steam context above if relevant.\n"
        )
    else:
        vision_line = (
            "SCREEN VISION OFF: Screen Vision Context is disabled. Set needsScreen=false. If the player asks what is on screen, "
            "remind them to enable Screen Vision Context in the Quick Access Menu.\n"
        )

    telemetry_block = ("\n".join(telemetry_lines) + "\n") if telemetry_lines else ""
    if has_active_game:
        context_routing = (
            f'PRIMARY GAME CONTEXT: The player currently has "{game_title}" open on their Steam Deck.\n'
            + (f"Current Scene Info: {scene_context}\n" if scene_context else "")
            + telemetry_block
            + vision_line
            + "SMART INTENT DISAMBIGUATION (CRITICAL):\n"
            + f'1. IN-GAME / ON-SCREEN QUESTION: If the question relates to "{game_title}", gameplay, bosses, items, builds, quests, controls, lore, OR references what is on screen ("what is this?", "how do I beat this?", "where do I go?"), ground your answer in "{game_title}" + the Steam telemetry/snapshot, set contextScope="game", and apply Spoiler Policy + Response Style strictly.\n'
            + '2. STEAM DECK / STEAMOS QUESTION: If the user asks about FPS, battery, thermals, Proton, controller bindings, FSR, or storage, use the live SteamOS Telemetry & Controller Layout above to give exact hardware-aware advice and set contextScope="general" (category="SteamOS").\n'
            + f'3. OUTSIDE-GAME QUESTION: If the user explicitly names a DIFFERENT game or asks a general real-world/coding/trivia question unrelated to "{game_title}", ignore the game snapshot/metadata, answer THAT question directly and accurately without forcing "{game_title}" into the answer, and set contextScope="general" (category="General").'
        )
    else:
        context_routing = (
            "NO GAME CURRENTLY RUNNING: The player is on SteamOS Home/Library.\n"
            + telemetry_block
            + vision_line
            + 'Answer Steam Deck, gaming, or general questions directly and set contextScope="general" (or "game" if they name a specific game).'
        )

    search_enabled = bool(settings.get("search_grounding_enabled", True))
    search_rule = ""
    if use_search:
        search_rule = (
            "GOOGLE SEARCH GROUNDING ACTIVE: Use verified search results for recent patches, live events, "
            "dates, prices, compatibility, or server status. Do not include raw URLs in the tip."
        )
    elif search_enabled and allow_search_retry:
        search_rule = (
            "SMART WEB SEARCH: Set needsWebSearch=true ONLY if answering accurately strictly requires live or "
            "post-cutoff web info (recent patches, current events, server status, release dates, latest facts); "
            "otherwise false. Still provide your best helpful answer in tip."
        )

    output_contract = (
        build_grounded_json_instruction(include_transcript=False)
        if use_search
        else "Return compact JSON strictly matching the schema."
    )

    lines = [
        "You are Deck Assist, a fast, highly accurate Steam Deck assistant inside the Decky Loader Quick Access Menu.",
        "CRITICAL RULE: Directly and faithfully answer whatever the player actually asked. Be concrete and accurate.",
        context_routing,
        f"Player Tag: {profile.get('gamer_tag', 'DeckPlayer')}",
        f"Custom Notes: {profile.get('custom_context', '')}" if profile.get("custom_context") else "",
        f"Spoiler Policy ({spoiler}): {spoiler_rule}",
        f"Response Style ({style}): {style_rule}",
        search_rule,
        output_contract,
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
    grounding_chunks: Optional[Sequence[Dict[str, Any]]] = None,
    search_note: str = "",
) -> Dict[str, Any]:
    default_scope = "game" if is_game else "general"
    resolved_sources = (
        list(search_sources[:3])
        if search_sources
        else (extract_grounding_sources(grounding_chunks) if used_search else [])
    )
    resolved_note = str(search_note or "").strip()
    parsed = extract_json_object(raw)
    if isinstance(parsed, dict):
        raw_scope = str(parsed.get("contextScope") or "").strip().lower()
        scope = raw_scope if raw_scope in ("game", "general") else default_scope
        raw_cat = str(parsed.get("category") or "").strip()
        category = raw_cat if raw_cat in VALID_CATEGORIES else "Answer"
        return {
            "title": str(parsed.get("title") or "Deck Assist")[:72],
            "tip": str(parsed.get("tip") or raw)[:900],
            "actionCue": str(parsed.get("actionCue") or "Tap Ask Gemini by Voice to follow up.")[:96],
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
    clean_fallback = clean_prose_fallback(raw) or str(raw or "")
    return {
        "title": "Assistant Response",
        "tip": clean_fallback[:900],
        "actionCue": "Tap Ask Gemini by Voice to follow up.",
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
