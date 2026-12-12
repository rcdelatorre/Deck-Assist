"""Intent gating for Smart Google Search Grounding, balanced JSON extraction, and source formatting."""

import json
import re
from typing import Any, Dict, List, Optional, Sequence
from urllib.parse import urlparse

from .config_loader import GEMINI_CONFIG
from .screen_vision import should_capture_vision

_EXPLICIT_WEB_RE = re.compile(
    r"\b(?:google\s+(?:this|that|it|for)|look\s+(?:this|that|it)?\s*up\s*(?:online)?|search\s+(?:the\s+web|online|google)|web\s+search|check\s+online)\b",
    re.IGNORECASE,
)

_TEMPORAL_PHRASES_RE = re.compile(
    r"\b(?:latest|newest|most\s+recent|right\s+now|today|tonight|yesterday|this\s+week|this\s+month|this\s+year|nowadays|as\s+of\s+now|up\s+to\s+date|202[5-9])\b",
    re.IGNORECASE,
)

_CURRENT_MUTABLE_RE = re.compile(
    r"\b(?:current\s+(?:meta|patch|version|update|build|banner|item\s*shop|shop|rotation|season|event|price|cost|state|status|tier\s*list|leaderboard|world\s+record|steamos|proton|challenge|challenges)|currently\s+(?:meta|available|out|live|down|on\s+sale|active|featured|best|worth|working)|(?:is|are)\s+.{1,40}\s+currently\s+(?:down|up|live|playable|verified|on\s+sale|worth))\b",
    re.IGNORECASE,
)

_PATCH_META_RE = re.compile(
    r"\b(?:patch\s*notes?|hotfix(?:es)?|changelog|update\s+notes?|balance\s+(?:patch|changes?|update)|nerf(?:ed|s|ing)?|buff(?:ed|s|ing)?|rework(?:ed|s)?|after\s+the\s+(?:new|latest|recent)\s+(?:patch|update|nerf|buff)|(?:new|latest|recent|next|last|day\s*one|1\.\d+)\s+patch|patch\s+(?:\d+(?:\.\d+)*|notes?|out|dropped|released|live|fix|changes?)|did\s+they\s+patch|was\s+.{1,30}\s+patched)\b",
    re.IGNORECASE,
)

_LIVE_SERVICE_RE = re.compile(
    r"\b(?:server\s*status|servers?\s+(?:are\s+|still\s+)?(?:down|up|offline|online|working)|(?:is|are)\s+.{1,30}\s+servers?\s+(?:down|up|offline|online)|maintenance|outage|redeem\s*codes?|shift\s*codes?|promo\s*codes?|creator\s*codes?|coupon\s*codes?|twitch\s*drops?|item\s*shop|weekly\s*reset|daily\s*reset|where\s+is\s+xur|xur\s+(?:selling|location|inventory|today)|current\s+banner|next\s+banner|season\s+end(?:s|ing)?|when\s+does\s+(?:the\s+)?season\s+end)\b",
    re.IGNORECASE,
)

_COMPAT_RELEASE_PRICE_RE = re.compile(
    r"\b(?:release\s*date|when\s+(?:does|is|will)\s+.{1,50}\s+(?:come\s+out|release|launch|drop)|coming\s+out|out\s+yet|protondb|proton\s*db|steam\s*deck\s+verified|steamos\s+3\.[7-9]|how\s+much\s+(?:does|is)\s+.{1,40}\s+(?:cost|on\s+steam)|on\s+sale(?:\s+on\s+steam)?|steam\s+sale|game\s*pass|ps\s*plus|playstation\s*plus|player\s*count|steam\s*charts|cross[\s-]?play|cross[\s-]?progression)\b",
    re.IGNORECASE,
)

_TELEMETRY_WORDS_RE = re.compile(
    r"\b(?:battery|apu|temp|temperature|thermals|tdp|watt|watts|fps\s*(?:cap|limit)|refresh\s*rate|fan\s*(?:rpm|speed)|free\s*storage|disk\s*space|scaling\s*filter|fsr)\b",
    re.IGNORECASE,
)

_TELEMETRY_WEB_OVERRIDE_RE = re.compile(
    r"\b(?:steamos\s+3\.[7-9]|patch\s*notes?|protondb|proton\s*db|latest\s+(?:steamos|update|bios))\b",
    re.IGNORECASE,
)


def should_use_web_search(
    transcript: str,
    is_game: bool = True,
    search_enabled: bool = True,
) -> bool:
    """Fast Stage-A heuristic gate deciding whether a query strictly needs live Google Search."""
    if not search_enabled:
        return False
    q = " ".join(str(transcript or "").strip().lower().split())
    if len(q) < 4:
        return False

    has_explicit_web = bool(_EXPLICIT_WEB_RE.search(q))

    # Local Steam Deck telemetry queries should stay instant and offline from Search.
    if _TELEMETRY_WORDS_RE.search(q) and not has_explicit_web and not _TELEMETRY_WEB_OVERRIDE_RE.search(q):
        return False

    has_strong_live_signal = bool(
        has_explicit_web
        or _LIVE_SERVICE_RE.search(q)
        or _PATCH_META_RE.search(q)
        or _COMPAT_RELEASE_PRICE_RE.search(q)
    )

    # Visual on-screen questions belong to Screen Vision unless paired with explicit live/patch intent.
    if should_capture_vision(q, is_game=is_game) and not has_strong_live_signal:
        return False

    return bool(
        has_strong_live_signal
        or _TEMPORAL_PHRASES_RE.search(q)
        or _CURRENT_MUTABLE_RE.search(q)
    )


def build_grounded_json_instruction(include_transcript: bool = False) -> str:
    """Prompt-enforced JSON contract used when responseSchema is omitted for google_search."""
    if include_transcript:
        return (
            'GROUNDED JSON FORMAT: Return ONLY one compact raw JSON object (no markdown fences or commentary) '
            'with keys "transcript", "title", "tip", "actionCue", "category", and "contextScope".'
        )
    return (
        'GROUNDED JSON FORMAT: Return ONLY one compact raw JSON object (no markdown fences or commentary) '
        'with keys "title" (2-6 words), "tip" (direct accurate answer), "actionCue" (max 10 words), '
        '"category" (Answer|Overview|Lore|Combat|Exploration|Build|Mechanics|Navigation|SteamOS|General), '
        'and "contextScope" ("game" or "general").'
    )


def strip_markdown_fences(raw: str) -> str:
    txt = str(raw or "").strip()
    if txt.startswith("```"):
        lines = txt.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip().startswith("```"):
            lines = lines[:-1]
        txt = "\n".join(lines).strip()
    return txt


def extract_json_object(raw: str) -> Optional[Dict[str, Any]]:
    """3-tier balanced JSON object extractor safe for grounded prose/fence wrapping."""
    cleaned = strip_markdown_fences(raw)
    if not cleaned:
        return None
    try:
        direct = json.loads(cleaned)
        if isinstance(direct, dict):
            return direct
    except (json.JSONDecodeError, TypeError, ValueError):
        pass

    n = len(cleaned)
    idx = 0
    while idx < n:
        start = cleaned.find("{", idx)
        if start < 0:
            break
        depth = 0
        in_str = False
        escape = False
        found_end = -1
        for pos in range(start, n):
            ch = cleaned[pos]
            if escape:
                escape = False
                continue
            if in_str:
                if ch == "\\":
                    escape = True
                elif ch == '"':
                    in_str = False
                continue
            if ch == '"':
                in_str = True
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    found_end = pos
                    break
        if found_end > start:
            candidate = cleaned[start : found_end + 1]
            try:
                parsed = json.loads(candidate)
                if isinstance(parsed, dict):
                    return parsed
            except (json.JSONDecodeError, TypeError, ValueError):
                pass
        idx = start + 1
    return None


def clean_prose_fallback(raw: str) -> str:
    """Strip common markdown noise if a grounded turn falls back to plain prose."""
    txt = strip_markdown_fences(raw)
    txt = re.sub(r"^\s{0,3}#{1,6}\s+", "", txt, flags=re.MULTILINE)
    txt = re.sub(r"\*\*([^*]+)\*\*", r"\1", txt)
    txt = re.sub(r"`([^`]+)`", r"\1", txt)
    txt = re.sub(r"\n{2,}", " ", txt)
    return " ".join(txt.split()).strip()


def extract_grounding_sources(
    grounding_chunks: Optional[Sequence[Dict[str, Any]]],
    max_sources: Optional[int] = None,
) -> List[str]:
    """Deduplicate clean domain/title attribution labels from Gemini groundingChunks."""
    if not grounding_chunks:
        return []
    limit = max_sources
    if limit is None:
        limit = int(GEMINI_CONFIG.get("searchGrounding", {}).get("maxSources", 3))
    limit = max(1, min(5, int(limit)))

    sources: List[str] = []
    seen = set()
    for chunk in grounding_chunks:
        if not isinstance(chunk, dict):
            continue
        web = chunk.get("web")
        if not isinstance(web, dict):
            continue
        title = " ".join(str(web.get("title") or "").split()).strip()
        uri = str(web.get("uri") or "").strip()

        label = ""
        if title:
            label = title[:42]
        elif uri:
            host = (urlparse(uri).netloc or "").lower()
            if host.startswith("www."):
                host = host[4:]
            if host and "vertexaisearch.cloud.google.com" not in host:
                label = host[:42]

        key = label.lower()
        if label and key not in seen:
            seen.add(key)
            sources.append(label)
            if len(sources) >= limit:
                break
    return sources


SEARCH_QUOTA_FALLBACK_NOTE = (
    "Live web search quota reached — answered without live web results."
)
SEARCH_UNAVAILABLE_FALLBACK_NOTE = (
    "Live web search unavailable on this model — answered without web results."
)

_SEARCH_STUB_TIP_RE = re.compile(
    r"\b(?:let\s+me\s+(?:check|verify|search|look)|checking\s+(?:online|live|the\s+web)|hold\s+on|one\s+moment)\b",
    re.IGNORECASE,
)


def is_search_tool_rejection(err_msg: str) -> bool:
    """True when an upstream model returns 400/INVALID_ARGUMENT rejecting google_search tool."""
    lower = str(err_msg or "").lower()
    has_bad_arg = "invalid_argument" in lower or "400" in lower or "unsupported" in lower or "not supported" in lower
    has_tool_ref = any(tok in lower for tok in ("google_search", "googlesearch", "search grounding", "tool"))
    return bool(has_bad_arg and has_tool_ref)


def get_search_fallback_note(err_msg: str) -> str:
    """Return a concise user-facing note when Search grounding fails via quota or tool rejection."""
    from .prompting import is_quota_error

    if is_quota_error(err_msg):
        return SEARCH_QUOTA_FALLBACK_NOTE
    if is_search_tool_rejection(err_msg):
        return SEARCH_UNAVAILABLE_FALLBACK_NOTE
    return ""


def is_search_stub_tip(tip_text: str) -> bool:
    """True when a Stage-B first pass emitted a short placeholder expecting a search retry."""
    clean = " ".join(str(tip_text or "").split()).strip()
    if len(clean) < 28:
        return True
    return bool(_SEARCH_STUB_TIP_RE.search(clean))
