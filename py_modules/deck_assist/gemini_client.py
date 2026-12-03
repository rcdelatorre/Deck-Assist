"""Zero-dependency Python stdlib Gemini REST & Live WebSocket client."""

import asyncio
import base64
import concurrent.futures
import http.client
import json
import os
import re
import secrets
import select
import socket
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
        "title": {
            "type": "STRING",
            "description": "Short 2 to 6 word title directly summarizing the user question.",
        },
        "tip": {
            "type": "STRING",
            "description": "Direct, helpful, accurate answer to the exact user question following the active Style and Spoiler Policy.",
        },
        "actionCue": {
            "type": "STRING",
            "description": "Brief key takeaway or next action (max 10 words).",
        },
        "category": {
            "type": "STRING",
            "description": "One of: Answer, Overview, Lore, Combat, Exploration, Build, Mechanics, Navigation, SteamOS, General.",
        },
        "contextScope": {
            "type": "STRING",
            "description": 'Set to "game" if the question is about the active game, or "general" if about SteamOS/hardware, a different game, or general topic.',
        },
        "needsScreen": {
            "type": "BOOLEAN",
            "description": "Set true ONLY when no screen image is attached yet AND seeing the current screen is required to answer accurately; otherwise false.",
        },
    },
    "required": ["title", "tip", "actionCue", "category", "contextScope"],
}

VOICE_RESPONSE_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "transcript": {
            "type": "STRING",
            "description": 'Exact verbatim words spoken by the player in the audio clip, or "[inaudible]" if silent or unclear.',
        },
        "title": {
            "type": "STRING",
            "description": "Short 2 to 6 word title directly summarizing the user question.",
        },
        "tip": {
            "type": "STRING",
            "description": "Direct, accurate answer to the exact spoken question following the active Style and Spoiler Policy.",
        },
        "actionCue": {
            "type": "STRING",
            "description": "Brief key takeaway or next action (max 10 words).",
        },
        "category": {
            "type": "STRING",
            "description": "One of: Answer, Overview, Lore, Combat, Exploration, Build, Mechanics, Navigation, SteamOS, General.",
        },
        "contextScope": {
            "type": "STRING",
            "description": 'Set to "game" if the question is about the active game, or "general" if about SteamOS/hardware, a different game, or general topic.',
        },
        "needsScreen": {
            "type": "BOOLEAN",
            "description": "Set true ONLY when no screen image is attached yet AND seeing the current screen is required to answer accurately; otherwise false.",
        },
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


def _has_http_code(err_msg: str, codes: tuple) -> bool:
    pat = r"(?:^|[\s\x22\x27:(\[])(?:http\s+)?(?:" + "|".join(str(c) for c in codes) + r")(?=\s|$|[,.:;)\]}])"
    return bool(re.search(pat, str(err_msg or ""), re.IGNORECASE))


def is_auth_error(err_msg: str) -> bool:
    lower = str(err_msg or "").lower()
    return (
        any(tok in lower for tok in ("api_key_invalid", "permission_denied", "unauthenticated"))
        or _has_http_code(err_msg, (401, 403))
    )


def is_quota_error(err_msg: str) -> bool:
    lower = str(err_msg or "").lower()
    return (
        any(tok in lower for tok in ("resource_exhausted", "quota exceeded", "rate limit", "rate-limit"))
        or _has_http_code(err_msg, (429,))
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
        or _has_http_code(err_msg, (429, 500, 502, 503, 504))
    )


def format_gemini_error(err_msg: str) -> str:
    lower = str(err_msg or "").lower()
    if is_auth_error(err_msg):
        return "Gemini API key was rejected. Check or replace your key in Gemini API Key settings."
    if "unavailable" in lower or "high demand" in lower or "overloaded" in lower or _has_http_code(err_msg, (503,)):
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
    if "timeout" in lower or "timed out" in lower or _has_http_code(err_msg, (504,)):
        return "Gemini took too long to respond. Tap Retry Last Question to try again."
    if any(tok in lower for tok in ("connection reset", "broken pipe", "remotedisconnected", "eof occurred")):
        return "Connection to Gemini was interrupted. Tap Retry Last Question to try again."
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


def strip_json_fences(raw: str) -> str:
    txt = str(raw or "").strip()
    if txt.startswith("```"):
        lines = txt.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip().startswith("```"):
            lines = lines[:-1]
        txt = "\n".join(lines).strip()
    return txt


def normalize_tip(
    raw: str,
    game_title: str = "",
    is_game: bool = False,
    used_vision: bool = False,
) -> dict:
    default_scope = "game" if is_game else "general"
    try:
        parsed = json.loads(strip_json_fences(raw))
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
    if length == 0:
        return bytes(header)
    full_mask = (mask_key * ((length + 3) // 4))[:length]
    masked_int = int.from_bytes(payload, "big") ^ int.from_bytes(full_mask, "big")
    return bytes(header) + masked_int.to_bytes(length, "big")


async def ws_read_message(reader, on_ping=None) -> tuple:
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
        if opcode == 0x8:
            return (0x8, payload)
        if opcode in (0x9, 0xA):
            if msg_opcode is None:
                return (opcode, payload)
            if opcode == 0x9 and on_ping is not None:
                await on_ping(payload)
            continue
        if msg_opcode is None:
            msg_opcode = opcode
        buf.extend(payload)
        if fin:
            return (msg_opcode, bytes(buf))


def pick_preferred_error(errors: list) -> Exception:
    if not errors:
        return RuntimeError("All Gemini models failed")
    for exc in errors:
        if is_auth_error(str(exc)):
            return exc
    # When primary hit 429 quota and fallback ran afterward, prefer the fallback's non-429 error (e.g. 503 or timeout)
    # so transient retries continue on the healthy fallback and users see the true fallback status.
    non_quota = [exc for exc in errors if not is_quota_error(str(exc))]
    for exc in non_quota:
        low = str(exc).lower()
        if "503" in low or "unavailable" in low or "high demand" in low or "timeout" in low or "timed out" in low:
            return exc
    if non_quota:
        return non_quota[-1]
    return errors[-1]


class _FastHTTPSConnection(http.client.HTTPSConnection):
    """HTTPSConnection with IPv4-first dual-stack TCP/TLS connect and explicit connect timeout."""

    def __init__(
        self,
        host: str,
        port: int = 443,
        connect_timeout: float = 3.5,
        io_timeout: float = 10.0,
        context: ssl.SSLContext = None,
    ):
        super().__init__(host, port=port, timeout=io_timeout, context=context)
        self._connect_timeout = max(0.5, float(connect_timeout))
        self._io_timeout = max(0.5, float(io_timeout))
        self._tls_ctx = context

    def connect(self) -> None:
        infos = socket.getaddrinfo(self.host, self.port, 0, socket.SOCK_STREAM)
        # Prefer IPv4 first on dual-stack Linux/SteamOS routers so broken IPv6 SYN paths cannot stall 10s
        infos.sort(key=lambda item: 0 if item[0] == socket.AF_INET else 1)
        last_exc = None
        for idx, (af, socktype, proto, _, sa) in enumerate(infos[:4]):
            raw_sock = None
            try:
                raw_sock = socket.socket(af, socktype, proto)
                per_addr_timeout = self._connect_timeout if idx == 0 else min(self._connect_timeout, 2.5)
                raw_sock.settimeout(per_addr_timeout)
                try:
                    raw_sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                    raw_sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
                except Exception:
                    pass
                raw_sock.connect(sa)
                ctx = self._tls_ctx or getattr(self, "_context", None) or ssl.create_default_context()
                tls_sock = ctx.wrap_socket(raw_sock, server_hostname=self.host)
                tls_sock.settimeout(self._io_timeout)
                self.sock = tls_sock
                return
            except Exception as exc:
                last_exc = exc
                if raw_sock is not None:
                    try:
                        raw_sock.close()
                    except Exception:
                        pass
        if last_exc is not None:
            raise last_exc
        raise OSError(f"Unable to resolve {self.host}:{self.port}")


class GeminiClient:
    """Thread-safe pooled keep-alive HTTPS client with SSE streaming & adaptive 429/503 failover."""

    def __init__(self, get_api_key_fn, logger=None):
        self._get_api_key = get_api_key_fn
        self._logger = logger
        self.ssl_context = build_ssl_context()
        self._api_host = "generativelanguage.googleapis.com"
        self._api_port = 443
        self._https_lock = threading.Lock()
        self._idle_conns: list = []
        self._model_cooldown_until: dict = {}
        self._model_quota_until: dict = {}
        self._executor = concurrent.futures.ThreadPoolExecutor(
            max_workers=12, thread_name_prefix="gemini-http"
        )

    def close(self) -> None:
        with self._https_lock:
            conns = [c for c, _ in self._idle_conns]
            self._idle_conns.clear()
        for conn in conns:
            self._close_conn_quiet(conn)
        try:
            self._executor.shutdown(wait=False, cancel_futures=True)
        except Exception:
            pass

    @staticmethod
    def _close_conn_quiet(conn) -> None:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass

    @staticmethod
    def _is_conn_alive(conn) -> bool:
        sock = getattr(conn, "sock", None)
        if sock is None:
            return False
        try:
            state = getattr(conn, "_HTTPConnection__state", None)
            if state is not None and state != getattr(http.client, "_CS_IDLE", state):
                return False
            if sock.fileno() < 0:
                return False
            if sock.getsockopt(socket.SOL_SOCKET, socket.SO_ERROR) != 0:
                return False
            # On an idle HTTP/1.1 keep-alive connection with zero active request, readability means
            # the remote closed (TLS close_notify / FIN / RST) or left unexpected data on the wire.
            rlist, _, xlist = select.select([sock], [], [sock], 0.0)
            if rlist or xlist:
                return False
            if getattr(sock, "pending", None) and sock.pending() > 0:
                return False
            return True
        except Exception:
            return False

    def _acquire_conn(
        self,
        timeout_sec: float,
        connect_timeout_sec: float = 3.5,
        force_fresh: bool = False,
    ) -> tuple:
        now = time.monotonic()
        reused = None
        stale = []
        if not force_fresh:
            with self._https_lock:
                while self._idle_conns:
                    cand, ts = self._idle_conns.pop()
                    if (now - ts) <= 18.0 and self._is_conn_alive(cand):
                        reused = cand
                        break
                    stale.append(cand)
        for s in stale:
            self._close_conn_quiet(s)
        if reused is not None:
            try:
                if reused.sock is not None:
                    reused.sock.settimeout(timeout_sec)
                return (reused, True)
            except Exception:
                self._close_conn_quiet(reused)
        conn = _FastHTTPSConnection(
            self._api_host,
            port=self._api_port,
            connect_timeout=connect_timeout_sec,
            io_timeout=timeout_sec,
            context=self.ssl_context,
        )
        conn.connect()
        return (conn, False)

    def _release_conn(self, conn) -> None:
        if conn is None or not self._is_conn_alive(conn):
            self._close_conn_quiet(conn)
            return
        dropped = None
        with self._https_lock:
            if len(self._idle_conns) >= 6:
                dropped, _ = self._idle_conns.pop(0)
            self._idle_conns.append((conn, time.monotonic()))
        if dropped is not None:
            self._close_conn_quiet(dropped)

    def warm_https_connection(self) -> bool:
        try:
            with self._https_lock:
                has_warm = any(
                    (time.monotonic() - ts) <= 12.0 and self._is_conn_alive(c)
                    for c, ts in self._idle_conns
                )
            if has_warm:
                return True
            conn, _ = self._acquire_conn(3.5, connect_timeout_sec=3.5)
            self._release_conn(conn)
            return True
        except Exception:
            return False

    def clear_cooldowns(self) -> None:
        self._model_cooldown_until.clear()
        self._model_quota_until.clear()

    def is_model_on_cooldown(self, model: str) -> bool:
        now = time.monotonic()
        return (
            self._model_cooldown_until.get(model, 0.0) > now
            or self._model_quota_until.get(model, 0.0) > now
        )

    def clear_model_cooldown(self, model: str) -> None:
        self._model_cooldown_until.pop(model, None)
        self._model_quota_until.pop(model, None)

    def _prune_model_cooldowns(self, now: float) -> None:
        for store in (self._model_cooldown_until, self._model_quota_until):
            expired = [m for m, exp in store.items() if exp <= now]
            for m in expired:
                store.pop(m, None)

    def ordered_models(self, candidates: tuple) -> list:
        now = time.monotonic()
        self._prune_model_cooldowns(now)
        # Skip quota-exhausted models completely when at least one non-quota model remains;
        # otherwise fall back cleanly to all candidates so quota resets are detected automatically.
        non_quota = [m for m in candidates if self._model_quota_until.get(m, 0.0) <= now]
        pool = non_quota if non_quota else list(candidates)
        return sorted(
            pool,
            key=lambda m: 1 if self._model_cooldown_until.get(m, 0.0) > now else 0,
        )

    def mark_model_cooldown(self, model: str, err_msg: str) -> None:
        now = time.monotonic()
        self._prune_model_cooldowns(now)
        if is_quota_error(err_msg):
            self._model_quota_until[model] = now + 180.0
        elif is_transient_error(err_msg):
            self._model_cooldown_until[model] = now + 15.0

    def verify_api_key_sync(self, candidate: str) -> dict:
        clean = candidate.strip()
        if clean.startswith("ya29."):
            return {"ok": False, "error": "Enter a Gemini API key (starts with AIza...), not an OAuth token."}
        url = f"https://{self._api_host}:{self._api_port}/v1beta/models?pageSize=1"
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

    @staticmethod
    def _extract_candidate_text(payload_obj: dict) -> str:
        candidates = payload_obj.get("candidates") or []
        if not candidates:
            return ""
        resp_parts = candidates[0].get("content", {}).get("parts", [])
        chunks = []
        for part in resp_parts:
            if not isinstance(part, dict):
                continue
            # Exclude internal thinking tokens so structured JSON output remains pristine
            if part.get("thought"):
                continue
            txt = part.get("text")
            if txt:
                chunks.append(txt)
        return "".join(chunks)

    @staticmethod
    def _flush_sse_event(
        event_lines: list,
        text_parts: list,
        state: dict,
    ) -> None:
        if not event_lines:
            return
        data_str = "\n".join(event_lines).strip()
        event_lines.clear()
        if not data_str or data_str == "[DONE]":
            return
        state["saw_event"] = True
        try:
            obj = json.loads(data_str)
        except Exception:
            return
        if not isinstance(obj, dict):
            return
        if "error" in obj and isinstance(obj["error"], dict):
            err_info = obj["error"]
            code = err_info.get("code", 500)
            status = err_info.get("status", "")
            message = err_info.get("message", data_str[:200])
            raise RuntimeError(f"Gemini HTTP {code}: {status} {message}".strip())
        pf = obj.get("promptFeedback")
        if isinstance(pf, dict) and pf.get("blockReason"):
            state["block_reason"] = str(pf.get("blockReason"))
        if obj.get("candidates"):
            state["saw_candidate"] = True
            delta = GeminiClient._extract_candidate_text(obj)
            if delta:
                text_parts.append(delta)

    def _https_post_request(
        self,
        path: str,
        api_key: str,
        payload: dict,
        first_byte_timeout_sec: float = 9.5,
        stream_cap_sec: float = 16.5,
        expect_sse: bool = True,
        abort_event: threading.Event = None,
    ) -> str:
        body_bytes = json.dumps(payload).encode("utf-8")
        headers = {
            "Content-Type": "application/json",
            "Accept": "text/event-stream, application/json" if expect_sse else "application/json",
            "Connection": "keep-alive",
            "x-goog-api-key": api_key,
        }
        started_at = time.monotonic()
        total_deadline = started_at + max(float(stream_cap_sec), float(first_byte_timeout_sec), 2.5)

        for attempt in range(2):
            if abort_event is not None and abort_event.is_set():
                raise RuntimeError("Aborted: request superseded")
            remaining_total = total_deadline - time.monotonic()
            if remaining_total <= 0.4:
                raise TimeoutError("Gemini request timed out")
            per_io_timeout = min(max(1.0, float(first_byte_timeout_sec)), remaining_total)
            conn = None
            used_pooled = False
            saw_any_response_bytes = False
            try:
                conn, used_pooled = self._acquire_conn(
                    per_io_timeout,
                    connect_timeout_sec=min(3.5, max(1.0, remaining_total * 0.5)),
                    force_fresh=(attempt > 0),
                )
                if conn.sock is not None:
                    conn.sock.settimeout(per_io_timeout)
                conn.request("POST", path, body=body_bytes, headers=headers)
                resp = conn.getresponse()
                ctype = (resp.getheader("Content-Type") or "").lower()

                if resp.status >= 400:
                    raw_err = resp.read()
                    self._close_conn_quiet(conn)
                    err_text = raw_err.decode("utf-8", errors="ignore")
                    raise RuntimeError(f"Gemini HTTP {resp.status}: {err_text[:220]}")

                if expect_sse and "text/event-stream" in ctype or (
                    expect_sse and "application/json" not in ctype and ":streamgeneratecontent" in path.lower()
                ):
                    raw_buf = bytearray()
                    event_lines: list = []
                    text_parts: list = []
                    sse_state = {"saw_event": False, "saw_candidate": False, "block_reason": ""}
                    while True:
                        if abort_event is not None and abort_event.is_set():
                            self._close_conn_quiet(conn)
                            raise RuntimeError("Aborted: request superseded")
                        rem = total_deadline - time.monotonic()
                        if rem <= 0.0:
                            raise TimeoutError("Gemini response stream timed out")
                        chunk_timeout = min(
                            max(1.0, float(first_byte_timeout_sec)) if not sse_state["saw_event"] else min(8.5, max(2.0, float(first_byte_timeout_sec))),
                            max(0.5, rem),
                        )
                        if conn.sock is not None:
                            conn.sock.settimeout(chunk_timeout)
                        chunk = resp.read1(8192)
                        if not chunk:
                            break
                        saw_any_response_bytes = True
                        raw_buf.extend(chunk)
                        while True:
                            nl = raw_buf.find(b"\n")
                            if nl < 0:
                                break
                            line = bytes(raw_buf[:nl]).rstrip(b"\r").decode("utf-8", errors="replace")
                            del raw_buf[: nl + 1]
                            if line == "":
                                self._flush_sse_event(event_lines, text_parts, sse_state)
                            elif line.startswith("data:"):
                                event_lines.append(line[5:].lstrip())
                    if raw_buf:
                        tail_line = bytes(raw_buf).rstrip(b"\r").decode("utf-8", errors="replace")
                        if tail_line.startswith("data:"):
                            event_lines.append(tail_line[5:].lstrip())
                    self._flush_sse_event(event_lines, text_parts, sse_state)
                    if resp.isclosed():
                        self._release_conn(conn)
                    else:
                        self._close_conn_quiet(conn)
                    if not sse_state["saw_candidate"] and not text_parts:
                        if sse_state["block_reason"]:
                            raise RuntimeError(f"Gemini blocked response ({sse_state['block_reason']})")
                        raise RuntimeError("Gemini returned no candidates")
                    text_out = "".join(text_parts).strip()
                    if not text_out:
                        raise RuntimeError("Gemini returned empty response")
                    return text_out

                raw = resp.read()
                saw_any_response_bytes = bool(raw)
                self._release_conn(conn)
                body = json.loads(raw.decode("utf-8"))
                candidates = body.get("candidates") or []
                if not candidates:
                    raise RuntimeError("Gemini returned no candidates")
                text_out = self._extract_candidate_text(body).strip()
                if not text_out:
                    raise RuntimeError("Gemini returned empty response")
                return text_out
            except (http.client.HTTPException, OSError, BrokenPipeError, ConnectionResetError, TimeoutError, ssl.SSLError) as exc:
                self._close_conn_quiet(conn)
                # Retry cleanly on a fresh socket ONLY if a stale pooled socket failed or connection dropped before receiving response data.
                is_immediate_drop = isinstance(
                    exc, (http.client.HTTPException, BrokenPipeError, ConnectionResetError, ssl.SSLEOFError)
                )
                if attempt == 0 and not saw_any_response_bytes and (used_pooled or is_immediate_drop):
                    if (total_deadline - time.monotonic()) > 1.5:
                        continue
                raise
        raise RuntimeError("HTTPS keep-alive request failed")

    def _https_post_json(self, path: str, api_key: str, payload: dict, timeout_sec: float = 10.0) -> dict:
        body_bytes = json.dumps(payload).encode("utf-8")
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "Connection": "keep-alive",
            "x-goog-api-key": api_key,
        }
        deadline = time.monotonic() + max(float(timeout_sec), 2.0)
        for attempt in range(2):
            rem = deadline - time.monotonic()
            if rem <= 0.4:
                raise TimeoutError("Gemini request timed out")
            conn = None
            used_pooled = False
            try:
                conn, used_pooled = self._acquire_conn(min(float(timeout_sec), rem), force_fresh=(attempt > 0))
                conn.request("POST", path, body=body_bytes, headers=headers)
                resp = conn.getresponse()
                raw = resp.read()
                if resp.status >= 400:
                    self._close_conn_quiet(conn)
                    err_text = raw.decode("utf-8", errors="ignore")
                    raise RuntimeError(f"Gemini HTTP {resp.status}: {err_text[:220]}")
                self._release_conn(conn)
                return json.loads(raw.decode("utf-8"))
            except (http.client.HTTPException, OSError, BrokenPipeError, ConnectionResetError, TimeoutError, ssl.SSLError) as exc:
                self._close_conn_quiet(conn)
                is_immediate_drop = isinstance(
                    exc, (http.client.HTTPException, BrokenPipeError, ConnectionResetError, ssl.SSLEOFError)
                )
                if attempt == 0 and (used_pooled or is_immediate_drop) and (deadline - time.monotonic()) > 1.2:
                    continue
                raise
        raise RuntimeError("HTTPS keep-alive request failed")

    def call_single_model_once(
        self,
        model: str,
        parts: list,
        system_instruction: str = "",
        json_mode: bool = False,
        response_schema: dict = None,
        timeout_sec: float = 9.5,
        stream_cap_sec: float = None,
        use_sse: bool = None,
        abort_event: threading.Event = None,
    ) -> str:
        api_key = self._get_api_key()
        if not api_key:
            raise RuntimeError("Gemini API key missing. Open Decky Menu (•••) -> Deck Assist to add your API key.")
        should_stream = (model != "gemini-3.5-transcribe") if use_sse is None else bool(use_sse)
        path = (
            f"/v1beta/models/{model}:streamGenerateContent?alt=sse"
            if should_stream
            else f"/v1beta/models/{model}:generateContent"
        )
        payload: dict = {"contents": [{"role": "user", "parts": parts}]}
        if system_instruction:
            payload["systemInstruction"] = {"parts": [{"text": system_instruction}]}
        gen_cfg: dict = {}
        if json_mode:
            gen_cfg["responseMimeType"] = "application/json"
            gen_cfg["responseSchema"] = response_schema or TIP_RESPONSE_SCHEMA
        if model == "gemini-4-hydrogen":
            gen_cfg["thinkingConfig"] = {"thinkingLevel": "LOW"}
        elif model == "gemini-3.1-flash-lite":
            gen_cfg["thinkingConfig"] = {"thinkingLevel": "MINIMAL"}
        if gen_cfg:
            payload["generationConfig"] = gen_cfg
        effective_stream_cap = (
            float(stream_cap_sec)
            if stream_cap_sec is not None
            else (max(float(timeout_sec) * 1.7, 16.0) if should_stream else max(float(timeout_sec), 2.5))
        )
        try:
            return self._https_post_request(
                path,
                api_key,
                payload,
                first_byte_timeout_sec=float(timeout_sec),
                stream_cap_sec=effective_stream_cap,
                expect_sse=should_stream,
                abort_event=abort_event,
            )
        except Exception as exc:
            raise RuntimeError(f"[{model}] {exc}") from exc

    def _race_models_staggered(
        self,
        ordered: list,
        parts: list,
        system_instruction: str,
        json_mode: bool,
        active_schema: dict,
        timeout_sec: float,
        stagger_sec: float,
        stream_cap_sec: float = None,
    ) -> str:
        abort_event = threading.Event()
        if len(ordered) <= 1:
            model = ordered[0]
            try:
                out = self.call_single_model_once(
                    model,
                    parts,
                    system_instruction,
                    json_mode,
                    active_schema,
                    timeout_sec=timeout_sec,
                    stream_cap_sec=stream_cap_sec,
                    abort_event=abort_event,
                )
                self.clear_model_cooldown(model)
                return out
            except Exception as exc:
                self.mark_model_cooldown(model, str(exc))
                raise

        errors = []
        futures = {}
        first_model = ordered[0]
        futures[
            self._executor.submit(
                self.call_single_model_once,
                first_model,
                parts,
                system_instruction,
                json_mode,
                active_schema,
                timeout_sec,
                stream_cap_sec,
                None,
                abort_event,
            )
        ] = first_model

        if stagger_sec <= 0.0:
            for m in ordered[1:]:
                futures[
                    self._executor.submit(
                        self.call_single_model_once,
                        m,
                        parts,
                        system_instruction,
                        json_mode,
                        active_schema,
                        timeout_sec,
                        stream_cap_sec,
                        None,
                        abort_event,
                    )
                ] = m
        else:
            done, _ = concurrent.futures.wait(futures.keys(), timeout=stagger_sec)
            if done:
                first_fut = next(iter(done))
                try:
                    out = first_fut.result()
                    abort_event.set()
                    self.clear_model_cooldown(first_model)
                    return out
                except Exception as exc:
                    msg = str(exc)
                    if is_auth_error(msg):
                        abort_event.set()
                        raise RuntimeError(format_gemini_error(msg))
                    self.mark_model_cooldown(first_model, msg)
                    errors.append(exc)
                    if self._logger is not None:
                        self._logger.warning(f"Model {first_model} failed ({msg}), switching immediately to fallback")
                    futures.pop(first_fut, None)
            for m in ordered[1:]:
                futures[
                    self._executor.submit(
                        self.call_single_model_once,
                        m,
                        parts,
                        system_instruction,
                        json_mode,
                        active_schema,
                        timeout_sec,
                        stream_cap_sec,
                        None,
                        abort_event,
                    )
                ] = m

        for fut in concurrent.futures.as_completed(futures):
            model = futures[fut]
            try:
                out = fut.result()
                abort_event.set()
                self.clear_model_cooldown(model)
                for other_fut in futures:
                    if other_fut is not fut and not other_fut.done():
                        other_fut.cancel()
                return out
            except Exception as exc:
                msg = str(exc)
                if is_auth_error(msg):
                    abort_event.set()
                    raise RuntimeError(format_gemini_error(msg))
                self.mark_model_cooldown(model, msg)
                errors.append(exc)
                if self._logger is not None:
                    self._logger.warning(f"Model {model} failed ({msg})")
        abort_event.set()
        raise pick_preferred_error(errors)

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
        started_at = time.monotonic()
        total_budget = 30.0
        saw_transient = False
        saw_all_quota = False
        base_first_byte = max(float(timeout_sec or 9.5), 9.0)

        # SSE streaming lets healthy responses stream cleanly up to stream_cap while failing fast (~9.5s) if completely stalled;
        # Wave 0 gives healthiest primary a 2.2s lead before hedging gemini-3.1-flash-lite cleanly across waves.
        wave_cfgs = (
            (2.2, base_first_byte, 16.5, 0.0),
            (0.0, 9.5, 16.5, 0.25),
            (0.0, 10.0, 17.5, 0.50),
            (0.0, 10.0, 17.5, 0.85),
            (0.0, 10.5, 17.5, 1.30),
            (0.0, 10.5, 17.5, 1.80),
            (0.0, 10.5, 17.5, 2.40),
        )

        for idx, (stagger_sec, first_byte_cap, stream_cap, delay_sec) in enumerate(wave_cfgs):
            if idx > 0:
                if not saw_transient:
                    break
                if saw_all_quota and idx >= 2:
                    break
                elapsed = time.monotonic() - started_at
                if elapsed + delay_sec + 2.5 > total_budget:
                    break
                time.sleep(delay_sec + (secrets.randbelow(160) / 1000.0))

            remaining = total_budget - (time.monotonic() - started_at)
            if remaining < 2.5:
                break
            ordered = self.ordered_models(models)
            if idx >= 2 and len(ordered) < len(models) and not saw_all_quota:
                ordered = ordered + [m for m in models if m not in ordered]
            if not ordered:
                break
            eff_first_byte = min(first_byte_cap, max(2.5, remaining))
            eff_stream_cap = min(stream_cap, max(eff_first_byte, remaining))
            eff_stagger = stagger_sec if len(ordered) > 1 else 0.0
            try:
                return self._race_models_staggered(
                    ordered,
                    parts,
                    system_instruction,
                    json_mode,
                    active_schema,
                    eff_first_byte,
                    eff_stagger,
                    stream_cap_sec=eff_stream_cap,
                )
            except Exception as exc:
                last_err = exc
                msg = str(exc)
                if is_auth_error(msg):
                    raise RuntimeError(format_gemini_error(msg))
                saw_transient = is_transient_error(msg)
                now_mono = time.monotonic()
                saw_all_quota = all(
                    self._model_quota_until.get(m, 0.0) > now_mono for m in models
                )

        raise RuntimeError(format_gemini_error(str(last_err or "All Gemini models failed")))
