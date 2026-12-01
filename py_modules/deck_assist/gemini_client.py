"""Zero-dependency Python stdlib Gemini REST & Live WebSocket client."""

import asyncio
import base64
import concurrent.futures
import http.client
import json
import os
import secrets
import ssl
import struct
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from .steam_context import format_telemetry_lines, is_non_game_title

TIP_RESPONSE_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "title": {"type": "STRING"},
        "tip": {"type": "STRING"},
        "actionCue": {"type": "STRING"},
        "category": {"type": "STRING"},
        "contextScope": {"type": "STRING"},
        "needsScreen": {"type": "BOOLEAN"},
    },
    "required": ["title", "tip", "actionCue", "category", "contextScope"],
}

VOICE_RESPONSE_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "transcript": {"type": "STRING"},
        "title": {"type": "STRING"},
        "tip": {"type": "STRING"},
        "actionCue": {"type": "STRING"},
        "category": {"type": "STRING"},
        "contextScope": {"type": "STRING"},
        "needsScreen": {"type": "BOOLEAN"},
    },
    "required": ["transcript", "title", "tip", "actionCue", "category", "contextScope"],
}


def build_ssl_context() -> ssl.SSLContext:
    ca_candidates = [
        os.environ.get("SSL_CERT_FILE", "").strip(),
        "/etc/ssl/certs/ca-certificates.crt",
        "/etc/ca-certificates/extracted/tls-ca-bundle.pem",
        "/etc/pki/tls/certs/ca-bundle.crt",
        "/etc/ssl/ca-bundle.pem",
        "/etc/ssl/cert.pem",
    ]
    valid_files = [c for c in ca_candidates if c and os.path.isfile(c)]
    deduped = []
    for cand in valid_files:
        if cand not in deduped:
            deduped.append(cand)

    ctx = ssl.create_default_context(cafile=deduped[0] if deduped else None)
    for extra in deduped[1:]:
        try:
            ctx.load_verify_locations(cafile=extra)
        except Exception:
            pass
    if os.path.isdir("/etc/ssl/certs"):
        try:
            ctx.load_verify_locations(capath="/etc/ssl/certs")
        except Exception:
            pass
    cur_env_ca = os.environ.get("SSL_CERT_FILE", "").strip()
    if deduped and (not cur_env_ca or not os.path.isfile(cur_env_ca)):
        os.environ["SSL_CERT_FILE"] = deduped[0]
    return ctx


def normalize_profile_fields(profile: dict) -> None:
    if not isinstance(profile, dict):
        return
    spoiler = str(profile.get("spoiler_policy") or "balanced").strip().lower()
    profile["spoiler_policy"] = spoiler if spoiler in ("strict", "balanced", "full") else "balanced"
    style = str(profile.get("assistant_style") or "concise").strip().lower()
    profile["assistant_style"] = style if style in ("concise", "tactical", "lore") else "concise"


def is_auth_error(err_msg: str) -> bool:
    lower = err_msg.lower()
    return any(
        tok in lower
        for tok in ("api_key_invalid", "permission_denied", "http 401", "http 403", " 401", " 403")
    )


def is_transient_error(err_msg: str) -> bool:
    lower = err_msg.lower()
    return any(
        tok in lower
        for tok in (
            "503",
            "unavailable",
            "high demand",
            "overloaded",
            "429",
            "resource_exhausted",
            "timeout",
            "timed out",
            "500",
            "502",
            "504",
            "connection reset",
            "temporarily",
        )
    )


def format_gemini_error(err_msg: str) -> str:
    lower = err_msg.lower()
    if any(tok in lower for tok in ("api_key_invalid", "permission_denied", "http 401", "http 403")):
        return "Gemini API key was rejected. Check or replace your key in Gemini API Key settings."
    if "503" in lower or "unavailable" in lower or "high demand" in lower or "overloaded" in lower:
        return "Gemini servers are temporarily busy (HTTP 503). Please try asking again in a few seconds."
    if "429" in lower or "resource_exhausted" in lower:
        return "Gemini rate limit reached (HTTP 429). Wait a few seconds and try again."
    if "timeout" in lower or "timed out" in lower:
        return "Gemini request timed out. Check Wi-Fi and try again."
    return err_msg


def build_system_instruction(
    settings: dict,
    game_title: str,
    scene_context: str,
    is_game: bool = True,
    game_ctx: dict = None,
    has_vision: bool = False,
    allow_screen_retry: bool = False,
) -> str:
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

    lines = [
        "You are Deck Assist, a fast, highly accurate Steam Deck assistant inside the Decky Loader Quick Access Menu.",
        "CRITICAL RULE: Directly and faithfully answer whatever the player actually asked. Be concrete and accurate.",
        context_routing,
        f"Player Tag: {profile.get('gamer_tag', 'DeckPlayer')}",
        f"Custom Notes: {profile.get('custom_context', '')}" if profile.get("custom_context") else "",
        f"Spoiler Policy ({spoiler}): {spoiler_rule}",
        f"Response Style ({style}): {style_rule}",
        "Return compact JSON strictly matching the schema.",
    ]
    return "\n".join(line for line in lines if line)


def normalize_tip(
    raw: str,
    game_title: str = "",
    is_game: bool = False,
    used_vision: bool = False,
) -> dict:
    default_scope = "game" if is_game else "general"
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, dict):
            raw_scope = str(parsed.get("contextScope") or "").strip().lower()
            scope = raw_scope if raw_scope in ("game", "general") else default_scope
            return {
                "title": str(parsed.get("title") or "Deck Assist")[:72],
                "tip": str(parsed.get("tip") or raw)[:900],
                "actionCue": str(parsed.get("actionCue") or "Tap Ask Gemini by Voice to follow up.")[:96],
                "category": str(parsed.get("category") or "Answer"),
                "contextScope": scope,
                "usedVision": bool(used_vision),
                "needsScreen": bool(parsed.get("needsScreen", False)),
                "gameTitle": game_title if is_game else "SteamOS Home",
            }
    except Exception:
        pass
    return {
        "title": "Assistant Response",
        "tip": raw[:900],
        "actionCue": "Tap Ask Gemini by Voice to follow up.",
        "category": "Answer",
        "contextScope": default_scope,
        "usedVision": bool(used_vision),
        "needsScreen": False,
        "gameTitle": game_title if is_game else "SteamOS Home",
    }


def ws_pack_frame(opcode: int, payload: bytes) -> bytes:
    mask_key = secrets.token_bytes(4)
    length = len(payload)
    header = bytearray([0x80 | (opcode & 0x0F)])
    if length < 126:
        header.append(0x80 | length)
    elif length < 65536:
        header.append(0x80 | 126)
        header.extend(struct.pack("!H", length))
    else:
        header.append(0x80 | 127)
        header.extend(struct.pack("!Q", length))
    header.extend(mask_key)
    masked = bytes(payload[i] ^ mask_key[i & 3] for i in range(length))
    return bytes(header) + masked


async def ws_read_message(reader) -> tuple:
    buf = bytearray()
    msg_opcode = None
    while True:
        hdr = await reader.readexactly(2)
        b1, b2 = hdr[0], hdr[1]
        fin = bool(b1 & 0x80)
        opcode = b1 & 0x0F
        masked = bool(b2 & 0x80)
        length = b2 & 0x7F
        if length == 126:
            length = struct.unpack("!H", await reader.readexactly(2))[0]
        elif length == 127:
            length = struct.unpack("!Q", await reader.readexactly(8))[0]
        mask_key = await reader.readexactly(4) if masked else b""
        payload = await reader.readexactly(length) if length > 0 else b""
        if masked:
            payload = bytes(payload[i] ^ mask_key[i & 3] for i in range(length))
        if opcode in (0x8, 0x9, 0xA):
            return (opcode, payload)
        if msg_opcode is None:
            msg_opcode = opcode
        buf.extend(payload)
        if fin:
            return (msg_opcode, bytes(buf))


class GeminiClient:
    """Thread-safe keep-alive HTTPS client with model cooldowns and hedged failover."""

    def __init__(self, get_api_key_fn, logger=None):
        self._get_api_key = get_api_key_fn
        self._logger = logger
        self.ssl_context = build_ssl_context()
        self._https_lock = threading.Lock()
        self._https_conn = None
        self._model_cooldown_until: dict = {}

    def close(self) -> None:
        with self._https_lock:
            conn = self._https_conn
            self._https_conn = None
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass

    def clear_cooldowns(self) -> None:
        self._model_cooldown_until.clear()

    def is_model_on_cooldown(self, model: str) -> bool:
        return self._model_cooldown_until.get(model, 0.0) > time.monotonic()

    def clear_model_cooldown(self, model: str) -> None:
        self._model_cooldown_until.pop(model, None)

    def _prune_model_cooldowns(self, now: float) -> None:
        expired = [m for m, exp in self._model_cooldown_until.items() if exp <= now]
        for m in expired:
            self._model_cooldown_until.pop(m, None)

    def ordered_models(self, candidates: tuple) -> list:
        now = time.monotonic()
        self._prune_model_cooldowns(now)
        return sorted(
            candidates,
            key=lambda m: 1 if self._model_cooldown_until.get(m, 0.0) > now else 0,
        )

    def mark_model_cooldown(self, model: str, err_msg: str) -> None:
        now = time.monotonic()
        self._prune_model_cooldowns(now)
        if is_transient_error(err_msg):
            self._model_cooldown_until[model] = now + 90.0

    def verify_api_key_sync(self, candidate: str) -> dict:
        clean = candidate.strip()
        if clean.startswith("ya29."):
            return {"ok": False, "error": "Enter a Gemini API key (starts with AIza...), not an OAuth token."}
        url = "https://generativelanguage.googleapis.com/v1beta/models?pageSize=1"
        req = urllib.request.Request(url, method="GET", headers={"x-goog-api-key": clean})
        try:
            with urllib.request.urlopen(req, timeout=12, context=self.ssl_context) as resp:
                if resp.status == 200:
                    return {"ok": True}
        except urllib.error.HTTPError as http_err:
            err_raw = http_err.read().decode("utf-8", errors="ignore")
            detail = err_raw[:160]
            try:
                parsed = json.loads(err_raw)
                detail = parsed.get("error", {}).get("message", detail)
            except Exception:
                pass
            return {"ok": False, "error": f"Rejected by Gemini API (HTTP {http_err.code}): {detail}"}
        except Exception as exc:
            return {"ok": False, "error": f"Unable to reach Google Gemini API: {exc}"}
        return {"ok": False, "error": "Unexpected response verifying Gemini API key."}

    def _https_post_json(self, path: str, api_key: str, payload: dict, timeout_sec: float = 12.0) -> dict:
        body_bytes = json.dumps(payload).encode("utf-8")
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "Connection": "keep-alive",
            "x-goog-api-key": api_key,
        }
        with self._https_lock:
            for attempt in range(2):
                conn = self._https_conn
                try:
                    if conn is None:
                        conn = http.client.HTTPSConnection(
                            "generativelanguage.googleapis.com",
                            timeout=timeout_sec,
                            context=self.ssl_context,
                        )
                        self._https_conn = conn
                    elif conn.sock is not None:
                        conn.sock.settimeout(timeout_sec)
                    conn.request("POST", path, body=body_bytes, headers=headers)
                    resp = conn.getresponse()
                    raw = resp.read()
                    if resp.status >= 400:
                        err_text = raw.decode("utf-8", errors="ignore")
                        raise RuntimeError(f"Gemini HTTP {resp.status}: {err_text[:180]}")
                    return json.loads(raw.decode("utf-8"))
                except (http.client.HTTPException, OSError, BrokenPipeError, ConnectionResetError):
                    try:
                        if self._https_conn is not None:
                            self._https_conn.close()
                    except Exception:
                        pass
                    self._https_conn = None
                    if attempt == 1:
                        raise
        raise RuntimeError("HTTPS keep-alive request failed")

    def call_single_model_once(
        self,
        model: str,
        parts: list,
        system_instruction: str = "",
        json_mode: bool = False,
        response_schema: dict = None,
        timeout_sec: float = 12.0,
    ) -> str:
        api_key = self._get_api_key()
        if not api_key:
            raise RuntimeError("Gemini API key missing. Open Decky Menu (•••) -> Deck Assist to add your API key.")
        path = f"/v1beta/models/{model}:generateContent"
        payload: dict = {"contents": [{"role": "user", "parts": parts}]}
        if system_instruction:
            payload["systemInstruction"] = {"parts": [{"text": system_instruction}]}
        gen_cfg: dict = {}
        if json_mode:
            gen_cfg["responseMimeType"] = "application/json"
            gen_cfg["responseSchema"] = response_schema or TIP_RESPONSE_SCHEMA
        if model == "gemini-4-hydrogen":
            gen_cfg["thinkingConfig"] = {"thinkingLevel": "LOW"}
        if gen_cfg:
            payload["generationConfig"] = gen_cfg
        body = self._https_post_json(path, api_key, payload, timeout_sec=timeout_sec)
        candidates = body.get("candidates") or []
        if not candidates:
            raise RuntimeError("Gemini returned no candidates")
        resp_parts = candidates[0].get("content", {}).get("parts", [])
        text_out = "".join(p.get("text", "") for p in resp_parts).strip()
        if not text_out:
            raise RuntimeError("Gemini returned empty response")
        return text_out

    def call_model_sync(
        self,
        parts: list,
        system_instruction: str = "",
        json_mode: bool = False,
        models: tuple = ("gemini-4-hydrogen", "gemini-3.1-flash-lite"),
        response_schema: dict = None,
        timeout_sec: float = 9.5,
    ) -> str:
        last_err = None
        active_schema = response_schema or TIP_RESPONSE_SCHEMA
        ordered = self.ordered_models(models)
        saw_transient = False

        # Round 1: Try ordered healthy models sequentially
        for model in ordered:
            try:
                out = self.call_single_model_once(
                    model,
                    parts,
                    system_instruction,
                    json_mode,
                    active_schema,
                    timeout_sec=timeout_sec,
                )
                self.clear_model_cooldown(model)
                return out
            except Exception as exc:
                last_err = exc
                msg = str(exc)
                if is_auth_error(msg):
                    raise RuntimeError(format_gemini_error(msg))
                if is_transient_error(msg):
                    saw_transient = True
                    self.mark_model_cooldown(model, msg)
                if self._logger is not None:
                    self._logger.warning(f"Model {model} failed ({msg}), trying next")

        # Round 2: Hedged parallel race on transient errors
        if saw_transient and len(ordered) > 0:
            time.sleep(0.30)
            executor = concurrent.futures.ThreadPoolExecutor(max_workers=len(ordered))
            try:
                futures = {
                    executor.submit(
                        self.call_single_model_once,
                        model,
                        parts,
                        system_instruction,
                        json_mode,
                        active_schema,
                        timeout_sec + 3.0,
                    ): model
                    for model in ordered
                }
                for fut in concurrent.futures.as_completed(futures):
                    model = futures[fut]
                    try:
                        out = fut.result()
                        self.clear_model_cooldown(model)
                        return out
                    except Exception as exc:
                        last_err = exc
                        msg = str(exc)
                        if is_auth_error(msg):
                            raise RuntimeError(format_gemini_error(msg))
                        self.mark_model_cooldown(model, msg)
            finally:
                executor.shutdown(wait=False, cancel_futures=True)

        raise RuntimeError(format_gemini_error(str(last_err or "All Gemini models failed")))
