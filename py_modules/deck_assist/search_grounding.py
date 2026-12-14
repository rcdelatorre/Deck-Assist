"""Intent gating, JSON parsing, and free zero-key public API search coordination."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
import re
from typing import Any, Dict, List, Optional

from .live_gaming_apis import detect_live_gaming_intent, fetch_live_gaming_context
from .open_web_apis import fetch_open_web_context
from .public_http import collect_futures_with_deadline
from .screen_vision import should_capture_vision

_CROSS_SOURCE_EXECUTOR = ThreadPoolExecutor(max_workers=2, thread_name_prefix="search-grounding")

_EXPLICIT_WEB_RE = re.compile(
    r"""\b(?:
        google\s+(?:this|that|it|for) |
        look\s+(?:this|that|it)?\s*up\s*(?:online)? |
        search\s+(?:the\s+web|online|google|wikipedia) |
        web\s+search | check\s+online
    )\b""",
    re.IGNORECASE | re.VERBOSE,
)

_TEMPORAL_PHRASES_RE = re.compile(
    r"""\b(?:
        latest | newest | most\s+recent | right\s+now | today | tonight |
        yesterday | this\s+week | this\s+month | this\s+year |
        nowadays | as\s+of\s+now | up\s+to\s+date | these\s+days |
        since\s+202\d | 202[5-9] | 203\d
    )\b""",
    re.IGNORECASE | re.VERBOSE,
)

_CURRENT_MUTABLE_RE = re.compile(
    r"""\b(?:
        current\s+(?:
            meta | patch | version | update | build | banner | item\s*shop | shop |
            rotation | season | event | price | cost | state | status | tier\s*list |
            leaderboard | world\s+record | steamos | proton | challenge | challenges
        ) |
        currently\s+(?:meta|available|out|live|down|on\s+sale|active|featured|best|worth|working) |
        (?:is|are)\s+.{1,40}\s+currently\s+(?:down|up|live|playable|verified|on\s+sale|worth)
    )\b""",
    re.IGNORECASE | re.VERBOSE,
)

_PATCH_META_RE = re.compile(
    r"""\b(?:
        patch\s*notes? | hotfix(?:es)? | changelog | update\s+notes? |
        balance\s+(?:patch|changes?|update) |
        nerf(?:ed|s|ing)? | buff(?:ed|s|ing)? | rework(?:ed|s)? |
        after\s+the\s+(?:new|latest|recent)\s+(?:patch|update|nerf|buff) |
        (?:new|latest|recent|next|last|day\s*one|1\.\d+)\s+patch |
        (?:newest|latest)\s+(?:hero|character|champion|agent|weapon|map|boss|dlc|expansion) |
        what\s+(?:did|has)\s+.{2,48}\s+(?:add|change|nerf|buff) |
        patch\s+(?:\d+(?:\.\d+)*|notes?|out|dropped|released|live|fix|changes?) |
        did\s+they\s+patch | was\s+.{1,30}\s+patched |
        tier\s*list | best\s+build\s+(?:right\s+now|currently|this\s+(?:patch|season))
    )\b""",
    re.IGNORECASE | re.VERBOSE,
)

_LIVE_SERVICE_RE = re.compile(
    r"""\b(?:
        server\s*status |
        servers?\s+(?:are\s+|still\s+)?(?:down|up|offline|online|working) |
        (?:is|are)\s+.{1,30}\s+servers?\s+(?:down|up|offline|online) |
        maintenance | outage |
        redeem\s*codes? | shift\s*codes? | promo\s*codes? | creator\s*codes? | coupon\s*codes? |
        twitch\s*drops? | item\s*shop | weekly\s*reset | daily\s*reset |
        where\s+is\s+xur | xur\s+(?:selling|location|inventory|today) |
        current\s+banner | next\s+banner | season\s+end(?:s|ing)? |
        when\s+does\s+(?:the\s+)?season\s+end
    )\b""",
    re.IGNORECASE | re.VERBOSE,
)

_COMPAT_RELEASE_PRICE_RE = re.compile(
    r"""\b(?:
        release\s*date | released\s+on\s+steam | just\s+released | recently\s+released |
        (?:is|was)\s+.{1,48}\s+released |
        (?:does|has|have)\s+.{1,48}\s+(?:have\s+a\s+release\s*date|come\s+out|released|launched) |
        when\s+(?:did|does|is|will)\s+.{1,50}\s+(?:come\s+out|release|launch|drop) |
        coming\s+out | out\s+yet |
        protondb | proton\s*db | (?:deck|steam\s*deck)\s+verified |
        verified\s+on\s+(?:steam\s*)?deck | (?:playable|verified)\s+on\s+(?:the\s+)?deck |
        steamos\s+3\.[7-9] |
        how\s+much\s+(?:does|is)\s+.{1,40}\s+(?:cost|on\s+steam) |
        price\s+of\s+.{2,48} |
        (?:file\s*size|install\s*size|download\s*size|storage\s+(?:size|needed|required)) |
        how\s+many\s+gb\s+(?:is|does) |
        how\s+big\s+is\s+(?:the\s+(?:download|install|update|patch|game)|[a-z0-9][a-z0-9:'’&+\- ]{2,40}\s+(?:download|install|on\s+(?:steam|deck))) |
        on\s+sale(?:\s+on\s+steam)? | steam\s+sale |
        game\s*pass | ps\s*plus | playstation\s+plus |
        player\s*count | steam\s*charts | cross[\s-]?play | cross[\s-]?progression
    )\b""",
    re.IGNORECASE | re.VERBOSE,
)

_GAME_OVERVIEW_IDENTITY_RE = re.compile(
    r"""\b(?:
        tell\s+me\s+about\s+.{2,50} |
        info(?:rmation)?\s+(?:on|about)\s+.{2,50} |
        what\s+is\s+.{2,50}\s+(?:game|video\s+game|pc\s+game|dlc|patch|update) |
        who\s+(?:made|developed|published)\s+.{2,50} |
        is\s+.{2,48}\s+(?:official|real|fan[\s-]?made|out\s+yet|released|worth\s+(?:it|buying|playing))
    )\b""",
    re.IGNORECASE | re.VERBOSE,
)

_PROMPT_GAME_MARKER_RE = re.compile(
    r"""\b(?:
        game | games | video\s+game | pc\s+game | steam | dlc | expansion | sequel |
        proton | protondb | metacritic | patch | hotfix | official | fan[\s-]?made |
        who\s+(?:made|developed|published) | worth\s+(?:it|buying|playing) | out\s+yet
    )\b""",
    re.IGNORECASE | re.VERBOSE,
)

_TELEMETRY_WORDS_RE = re.compile(
    r"""\b(?:
        battery | apu | temp | temperature | thermals | tdp | watt | watts |
        fps\s*(?:cap|limit) | refresh\s*rate | fan\s*(?:rpm|speed) |
        free\s*storage | disk\s*space | scaling\s*filter | fsr
    )\b""",
    re.IGNORECASE | re.VERBOSE,
)

_TELEMETRY_WEB_OVERRIDE_RE = re.compile(
    r"\b(?:steamos\s+3\.[7-9]|patch\s*notes?|protondb|proton\s*db|latest\s+(?:steamos|update|bios))\b",
    re.IGNORECASE,
)

_SEARCH_STUB_TIP_RE = re.compile(
    r"\b(?:let\s+me\s+(?:check|verify|search|look)|checking\s+(?:online|live|the\s+web)|hold\s+on|one\s+moment)\b",
    re.IGNORECASE,
)


def should_use_web_search(
    transcript: str,
    is_game: bool = True,
    search_enabled: bool = True,
) -> bool:
    """Fast Stage-A heuristic gate deciding whether a query needs free live API enrichment."""
    if not search_enabled:
        return False
    q = " ".join(str(transcript or "").strip().lower().split())
    if len(q) < 4:
        return False

    has_explicit_web = bool(_EXPLICIT_WEB_RE.search(q))
    if _TELEMETRY_WORDS_RE.search(q) and not has_explicit_web and not _TELEMETRY_WEB_OVERRIDE_RE.search(q):
        return False

    has_overview_signal = bool(_GAME_OVERVIEW_IDENTITY_RE.search(q) and _PROMPT_GAME_MARKER_RE.search(q))
    has_strong_live_signal = bool(
        has_explicit_web
        or _LIVE_SERVICE_RE.search(q)
        or _PATCH_META_RE.search(q)
        or _COMPAT_RELEASE_PRICE_RE.search(q)
        or has_overview_signal
    )

    if should_capture_vision(q, is_game=is_game) and not has_strong_live_signal:
        return False

    return bool(
        has_strong_live_signal
        or _TEMPORAL_PHRASES_RE.search(q)
        or _CURRENT_MUTABLE_RE.search(q)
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
    """3-tier balanced JSON object extractor safe for fenced/wrapped model responses."""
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
    """Strip common markdown noise if a response falls back to plain prose."""
    txt = strip_markdown_fences(raw)
    txt = re.sub(r"^\s{0,3}#{1,6}\s+", "", txt, flags=re.MULTILINE)
    txt = re.sub(r"\*\*([^*]+)\*\*", r"\1", txt)
    txt = re.sub(r"`([^`]+)`", r"\1", txt)
    txt = re.sub(r"\n{2,}", " ", txt)
    return " ".join(txt.split()).strip()


def is_search_stub_tip(tip_text: str) -> bool:
    """True when a Stage-B first pass emitted a short placeholder expecting live data retry."""
    clean = " ".join(str(tip_text or "").split()).strip()
    if len(clean) < 28:
        return True
    return bool(_SEARCH_STUB_TIP_RE.search(clean))


def _with_utc_date_anchor(result: Dict[str, Any]) -> Dict[str, Any]:
    block = str(result.get("contextBlock") or "").strip()
    if not block:
        return result
    if not block.startswith("Current UTC Date:"):
        utc_date = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        block = f"Current UTC Date: {utc_date}\n{block}"
    return {
        "contextBlock": block,
        "sources": list(result.get("sources") or [])[:3],
    }


def _merge_live_contexts(primary: Dict[str, Any], secondary: Dict[str, Any]) -> Dict[str, Any]:
    blocks: List[str] = []
    sources: List[str] = []
    for item in (primary, secondary):
        if not isinstance(item, dict):
            continue
        blk = str(item.get("contextBlock") or "").strip()
        if blk and blk not in blocks:
            blocks.append(blk)
        for src in (item.get("sources") or []):
            s = str(src).strip()
            if s and s not in sources:
                sources.append(s)
    if not blocks:
        return {"contextBlock": "", "sources": []}
    return _with_utc_date_anchor({"contextBlock": "\n\n".join(blocks), "sources": sources[:3]})


_NON_GAME_TRIVIA_RE = re.compile(
    r"\b(?:who\s+won|game\s+awards?|grammy|oscar|nobel|president|prime\s+minister|capital\s+of|population\s+of|weather|forecast|stock\s+price|exchange\s+rate|python|javascript|typescript)\b",
    re.IGNORECASE,
)


def _fetch_gaming_and_web_parallel(
    question: str,
    game_title: str,
    active_app_id: int,
    is_game: bool,
    force_news: bool = False,
) -> Dict[str, Any]:
    tasks = [
        (
            "gaming",
            _CROSS_SOURCE_EXECUTOR.submit(
                fetch_live_gaming_context,
                question,
                game_title=game_title,
                active_app_id=active_app_id,
                is_game=is_game,
                force_news=force_news,
            ),
        ),
        (
            "web",
            _CROSS_SOURCE_EXECUTOR.submit(
                fetch_open_web_context,
                question,
                game_title=game_title,
                is_game=is_game,
            ),
        ),
    ]
    resolved = dict(collect_futures_with_deadline(tasks, 3.2))
    empty: Dict[str, Any] = {"contextBlock": "", "sources": []}
    return _merge_live_contexts(resolved.get("gaming", empty), resolved.get("web", empty))


def gather_free_live_context(
    question: str,
    game_title: str = "",
    active_app_id: int = 0,
    is_game: bool = True,
    prefer_game_news: bool = False,
) -> Dict[str, Any]:
    """Fetch free zero-key public context across Steam/ProtonDB and Wikipedia/HN with UTC date anchor."""
    intents = detect_live_gaming_intent(question, is_game=is_game)
    wants_gaming = any(intents.values())
    is_overview_query = bool(_GAME_OVERVIEW_IDENTITY_RE.search(question)) and intents["store"] and not (
        intents["news"] or intents["proton"] or intents["players"]
    )
    wants_escalated_game_news = bool(
        prefer_game_news
        and is_game
        and not wants_gaming
        and not _NON_GAME_TRIVIA_RE.search(question)
    )

    if wants_gaming:
        if is_overview_query:
            return _fetch_gaming_and_web_parallel(
                question,
                game_title=game_title,
                active_app_id=active_app_id,
                is_game=is_game,
            )

        gaming_res = fetch_live_gaming_context(
            question,
            game_title=game_title,
            active_app_id=active_app_id,
            is_game=is_game,
        )
        if gaming_res.get("contextBlock"):
            return _with_utc_date_anchor(gaming_res)

    if wants_escalated_game_news:
        merged = _fetch_gaming_and_web_parallel(
            question,
            game_title=game_title,
            active_app_id=active_app_id,
            is_game=is_game,
            force_news=True,
        )
        if merged.get("contextBlock"):
            return merged

    web_res = fetch_open_web_context(question, game_title=game_title, is_game=is_game)
    if web_res.get("contextBlock"):
        return _with_utc_date_anchor(web_res)

    if not wants_gaming and _GAME_OVERVIEW_IDENTITY_RE.search(question):
        fallback_store = fetch_live_gaming_context(
            question,
            game_title=game_title,
            active_app_id=active_app_id,
            is_game=is_game,
            force_store=True,
        )
        if fallback_store.get("contextBlock"):
            return _with_utc_date_anchor(fallback_store)

    return {"contextBlock": "", "sources": []}
