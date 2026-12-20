"""Entity extraction, sequel-aware Steam candidate scoring, and Wikipedia relevance verification."""

import re
from typing import Dict, List, Optional, Tuple

_ROMAN_TO_ARABIC: Dict[str, str] = {
    "ii": "2",
    "iii": "3",
    "iv": "4",
    "v": "5",
    "vi": "6",
    "vii": "7",
    "viii": "8",
    "ix": "9",
    "x": "10",
}

_CONNECTORS = frozenset({"on", "of", "the", "in", "to", "and", "or", "a", "an", "for", "with", "at", "by", "vs"})

_QUERY_STOPWORDS = frozenset({
    "what", "when", "where", "who", "why", "how", "is", "are", "was", "were", "did", "does", "do",
    "can", "could", "would", "should", "will", "check", "tell", "me", "give", "show", "find",
    "look", "up", "search", "please", "hey", "info", "information", "about", "regarding",
    "latest", "newest", "most", "recent", "recently", "current", "currently", "today", "now",
    "right", "this", "that", "there", "here", "real", "official", "fan", "made", "fanmade",
    "protondb", "rating", "verified", "playable",
    "compatible", "compatibility", "patch", "patches", "notes", "update", "updates", "updated",
    "hotfix", "changelog", "nerf", "nerfed", "buff", "buffed", "rework", "price", "cost", "much",
    "sale", "discount", "release", "released", "date", "launch", "launched", "drop", "dropped",
    "coming", "come", "out", "yet", "player", "players", "count", "online", "concurrent",
    "active", "charts", "status", "server", "servers", "down", "maintenance", "outage",
    "review", "reviews", "metacritic", "score", "developer", "developed", "publisher", "published",
    "meta", "tier", "list", "loadout", "loadouts",
    "game", "games", "video", "pc", "title", "edition", "series", "franchise",
})

_NON_SEQUEL_WORDS = frozenset({"season", "episode", "chapter", "part", "act", "patch", "update", "steamos", "ios", "windows"})

_TAIL_CUT_RE = re.compile(
    r"\s+(?:on\s+steam(?:\s+deck)?|on\s+(?:the\s+)?(?:steam\s*)?deck|(?:latest|newest)\s+(?:patch|update|hero|character|champion|agent|dlc)|patch(?:\s*notes?)?|update(?:\s*notes?)?|hotfix(?:es)?|changelog|have\s+a\s+release(?:\s*date)?|releas(?:ing|e(?:\s*date)?|ed)|come\s+out|coming\s+out|launch(?:ed|ing)?|drop(?:ped)?|get\s+patched|price|cost|on\s+sale|discount|protondb|deck(?:\s+verified)?|rating|reviews?|metacritic|servers?|server\s+status|player\s*count|concurrent\s+players|steam\s*charts|tier\s*list|meta|file\s*size|install\s*size|download\s*size|storage(?:\s*(?:size|needed|required))?|official|fan[\s-]?made|worth\s+it|verified|playable|compatible)\b.*$",
    re.IGNORECASE,
)

_MEDIA_SUFFIX_RE = re.compile(r"(?:\s+(?:video\s+game|pc\s+game|steam\s+game|game|title|series|franchise))+$", re.IGNORECASE)

_LEADING_NOISE_RE = re.compile(
    r"^(?:the\s+(?:latest|newest|current|recent)\s+|(?:latest|newest|current|recent)\s+|(?:tell\s+me\s+about|info(?:rmation)?\s+(?:on|about)|what\s+changed\s+in|what(?:'s|\s+is)\s+new\s+in|what(?:'s|\s+is|\s+are)|who\s+(?:made|developed|published)|when\s+(?:did|does|is|will)|how\s+much\s+(?:is|does)|(?:price|cost|player\s*count|status|release\s*date|file\s*size|install\s*size|download\s*size)\s+(?:of|for)|does|has|have|did|can|will|is|are|was|were|check|search\s+for|look\s+up)\s+)+",
    re.IGNORECASE,
)

_ANCHOR_PATTERNS = (
    re.compile(
        r"\b(?:tell\s+me\s+about|info(?:rmation)?\s+(?:on|about)|regarding)\s+([a-z0-9][a-z0-9:'’&+\- ]{1,56})",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:for|about)\s+([a-z0-9][a-z0-9:'’&+\- ]{1,56})",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:what\s+changed|what(?:'s|\s+is)\s+new)\s+(?:in|with)\s+([a-z0-9][a-z0-9:'’&+\- ]{1,56})",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:price|cost|player\s*count|steam\s*charts|release\s*date|status|patch(?:\s*notes?)?|file\s*size|install\s*size|download\s*size)\s+(?:of|for)\s+([a-z0-9][a-z0-9:'’&+\- ]{1,56})",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:does|has|have|did|can|will)\s+([a-z0-9][a-z0-9:'’&+\- ]{1,56}?)\s+(?:have|get|release|released|come\s+out|work|run|cost|support|require|on\s+(?:steam|deck))",
        re.IGNORECASE,
    ),
    re.compile(
        r"^([a-z0-9][a-z0-9:'’&+\- ]{1,50}?)\s+(?:player\s*count|release\s*date|patch(?:\s*notes?)?|protondb|price|server\s*status|steam\s*charts|deck\s+verified|file\s*size|install\s*size)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:what\s+is|what's|who\s+(?:made|developed|published)|when\s+(?:did|does|is|will)|how\s+much\s+(?:is|does)|is|are)\s+([a-z0-9][a-z0-9:'’&+\- ]{1,56})",
        re.IGNORECASE,
    ),
)

_SELF_REF_TITLES = frozenset({
    "steam deck", "the deck", "my deck", "deck", "this game", "the game",
    "it", "this", "that", "my screen", "the screen", "screen", "steam", "steamos",
})

_LOW_PRIORITY_APP_RE = re.compile(
    r"\b(?:demo|soundtrack|ost|artbook|upgrade\s+pack|season\s+pass|character\s+customization|dlc|episode\s+\d+|wallpaper)\b",
    re.IGNORECASE,
)

_SPINOFF_SUBTITLE_RE = re.compile(
    r"\b(?:a\s+.+\s+story|companion|dedicated\s+server|mod\s+tools|sdk|benchmark)\b",
    re.IGNORECASE,
)

_GAME_ENTITY_SIGNAL_RE = re.compile(
    r"\b(?:game|games|video\s+game|pc\s+game|steam|dlc|expansion|sequel|proton|protondb|deck\s+verified|metacritic|patch|hotfix|changelog|nerf|buff|server\s*status|player\s*count|steam\s*charts|release\s*date|released\s+on\s+steam)\b",
    re.IGNORECASE,
)


def normalize_for_match(text: str) -> str:
    """Lowercase and normalize punctuation/whitespace for title matching."""
    txt = str(text or "").lower().replace("’", "'").replace("—", "-").replace("–", "-")
    txt = re.sub(r"[^a-z0-9\s]", " ", txt)
    return " ".join(txt.split())


def extract_sequel_markers(text: str) -> List[str]:
    """Extract normalized sequel numbers (digits 1-99 or Roman numerals ii-x)."""
    norm = normalize_for_match(text)
    tokens = norm.split()
    markers: List[str] = []
    for idx, tok in enumerate(tokens):
        prev = tokens[idx - 1] if idx > 0 else ""
        if prev in _NON_SEQUEL_WORDS:
            continue
        if tok in _ROMAN_TO_ARABIC:
            val = _ROMAN_TO_ARABIC[tok]
            if val not in markers:
                markers.append(val)
        elif tok.isdigit() and 1 <= int(tok) <= 99:
            if tok not in markers:
                markers.append(tok)
    return markers


def _clean_candidate_span(raw: str) -> str:
    txt = " ".join(str(raw or "").split()).strip(" ?.,!\"'")
    if not txt:
        return ""
    txt = _TAIL_CUT_RE.sub("", txt).strip(" ?.,!\"'")
    txt = _LEADING_NOISE_RE.sub("", txt).strip(" ?.,!\"'")
    txt = _MEDIA_SUFFIX_RE.sub("", txt).strip(" ?.,!\"'")
    # Handle cases like "the latest patch for dota 2" caught by an earlier anchor
    if " for " in txt.lower():
        after_for = re.split(r"\bfor\b", txt, maxsplit=1, flags=re.IGNORECASE)[-1].strip()
        if after_for:
            txt = _MEDIA_SUFFIX_RE.sub("", _TAIL_CUT_RE.sub("", after_for)).strip(" ?.,!\"'")
    return txt[:80]


def _meaningful_tokens(text: str, keep_digits: bool = True) -> List[str]:
    norm = normalize_for_match(text)
    out: List[str] = []
    for tok in norm.split():
        if tok in _QUERY_STOPWORDS or tok in _CONNECTORS:
            continue
        if tok.isdigit():
            if keep_digits:
                out.append(tok)
            continue
        if len(tok) >= 2 or tok in _ROMAN_TO_ARABIC:
            out.append(_ROMAN_TO_ARABIC.get(tok, tok))
    return out


def extract_candidate_titles(
    question: str,
    active_title: str = "",
    is_game: bool = True,
) -> Tuple[List[str], bool]:
    """Return (ordered_title_candidates, matches_active_game) preserving digits and title connectors."""
    q_clean = " ".join(str(question or "").split())
    q_norm = normalize_for_match(q_clean)
    active_clean = str(active_title or "").strip()
    active_norm = normalize_for_match(active_clean)

    if is_game and active_clean and active_norm and active_norm in q_norm:
        return ([active_clean], True)

    candidates: List[str] = []

    def _add_candidate(raw_cand: str) -> None:
        cleaned = _clean_candidate_span(raw_cand)
        cleaned_norm = normalize_for_match(cleaned)
        if not cleaned or not cleaned_norm or cleaned_norm in _SELF_REF_TITLES or not _meaningful_tokens(cleaned):
            return
        if active_norm and cleaned_norm == active_norm:
            return
        if cleaned.lower() not in [c.lower() for c in candidates]:
            candidates.append(cleaned)
        no_the = re.sub(r"^the\s+", "", cleaned, flags=re.IGNORECASE).strip()
        if no_the and no_the.lower() not in [c.lower() for c in candidates] and _meaningful_tokens(no_the):
            candidates.append(no_the)

    for pat in _ANCHOR_PATTERNS:
        m = pat.search(q_clean)
        if m:
            _add_candidate(m.group(1))
            if candidates:
                break

    if candidates:
        return (candidates[:2], False)

    if is_game and active_clean:
        return ([active_clean], True)

    # Token fallback preserving digits (e.g. "2", "3") and meaningful title words
    stripped_q = _clean_fallback_str(q_clean)
    if stripped_q and _meaningful_tokens(stripped_q):
        return ([stripped_q[:80]], False)

    words = _meaningful_tokens(q_clean)
    if words:
        return ([" ".join(words[:6])], False)
    return ([], False)


def _clean_fallback_str(q_clean: str) -> str:
    txt = _LEADING_NOISE_RE.sub("", q_clean).strip(" ?.,!\"'")
    txt = _TAIL_CUT_RE.sub("", txt).strip(" ?.,!\"'")
    txt = _MEDIA_SUFFIX_RE.sub("", txt).strip(" ?.,!\"'")
    return txt


_DEICTIC_ONLY_TOKENS = frozenset({
    "it", "this", "that", "these", "those", "them", "they", "here", "there",
    "game", "games", "app", "title", "one", "item", "thing", "screen", "page",
    "store", "library", "home", "steam", "steamos", "deck", "released", "release",
    "patch", "patches", "update", "updates", "price", "cost", "sale", "discount",
    "new", "latest", "newest", "current", "recent", "out", "yet", "verified",
    "playable", "compatible", "proton", "protondb", "worth", "buying", "playing",
    "mean", "means", "icon", "symbol", "button", "error", "warning", "boss",
    "enemy", "weapon", "skill", "ability", "quest", "puzzle", "door", "gate",
    "menu", "dialog", "dialogue", "prompt", "highlighted", "selected",
})

_NON_GAME_UI_SUBJECTS = frozenset({
    "steamos home", "steamos session", "steam deck session", "steam deck",
    "library", "home", "store", "settings", "downloads", "media", "friends",
    "unknown", "none", "n a", "na",
})

_URL_FRAGMENT_RE = re.compile(r"(?:https?://\S+|www\.\S+)", re.IGNORECASE)
_CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]+")
_DEICTIC_GAME_REF_RE = re.compile(
    r"\b(?:this|the|that)\s+(?:video\s+|pc\s+|steam\s+)?(?:game|title|app)\b",
    re.IGNORECASE,
)


def sanitize_detected_subject(raw: object) -> str:
    """Sanitize a visually detected game/app title from model JSON output."""
    if not isinstance(raw, str):
        return ""
    txt = _URL_FRAGMENT_RE.sub(" ", raw)
    txt = _CONTROL_CHARS_RE.sub(" ", txt)
    txt = " ".join(txt.split()).strip(" `\"'.,:;!?()[]{}")
    if not txt:
        return ""
    txt = txt[:80].strip()
    norm = normalize_for_match(txt)
    if not norm or len(norm) < 2:
        return ""
    if norm in _SELF_REF_TITLES or norm in _NON_GAME_UI_SUBJECTS:
        return ""
    return txt


def has_explicit_query_subject(
    question: str,
    active_title: str = "",
    is_game: bool = True,
) -> bool:
    """Return True when the prompt explicitly names a game/entity rather than pointing visually."""
    q_clean = " ".join(str(question or "").split())
    if not q_clean:
        return False
    q_norm = normalize_for_match(q_clean)
    active_clean = str(active_title or "").strip()
    active_norm = normalize_for_match(active_clean)

    if is_game and active_clean and active_norm and active_norm in q_norm:
        return True

    for pat in _ANCHOR_PATTERNS:
        m = pat.search(q_clean)
        if not m:
            continue
        cleaned = _clean_candidate_span(m.group(1))
        cleaned_norm = normalize_for_match(cleaned)
        if not cleaned or not cleaned_norm or cleaned_norm in _SELF_REF_TITLES:
            continue
        if cleaned_norm in _NON_GAME_UI_SUBJECTS:
            continue
        tokens = [t for t in _meaningful_tokens(cleaned) if t not in _DEICTIC_ONLY_TOKENS]
        if tokens:
            return True

    stripped_q = _clean_fallback_str(q_clean)
    fallback_tokens = [t for t in _meaningful_tokens(stripped_q) if t not in _DEICTIC_ONLY_TOKENS]
    # Guard against questions like "is this game released?" or "latest patch"
    # where stopwords/deictic terms leave no concrete named entity.
    if fallback_tokens and not _DEICTIC_GAME_REF_RE.search(q_clean):
        return True
    return False


def should_defer_search_for_vision(
    question: str,
    has_vision: bool,
    is_game: bool = True,
    active_title: str = "",
) -> bool:
    """Defer Stage-A live search until vision reads the visible title when the prompt lacks a named subject."""
    if not has_vision:
        return False
    return not has_explicit_query_subject(question, active_title=active_title, is_game=is_game)


def build_subject_grounded_question(question: str, detected_subject: str) -> str:
    """Inject a visually detected title into a deictic question so live APIs target the right entity."""
    q_clean = " ".join(str(question or "").split()).strip()
    subject = sanitize_detected_subject(detected_subject)
    if not subject:
        return q_clean
    if not q_clean:
        return subject
    if normalize_for_match(subject) in normalize_for_match(q_clean):
        return q_clean
    replaced, count = _DEICTIC_GAME_REF_RE.subn(subject, q_clean, count=1)
    if count > 0:
        return replaced
    return f"{subject}: {q_clean}"


def has_game_entity_signal(question: str, is_game: bool = True) -> bool:
    """Return True when the prompt clearly concerns a video game or active game session."""
    if is_game:
        return True
    return bool(_GAME_ENTITY_SIGNAL_RE.search(str(question or "")))


def score_steam_store_candidate(
    query_candidates: List[str],
    item_name: str,
    item_type: str = "app",
) -> float:
    """Score a Steam Store search result against normalized query title candidates."""
    if item_type != "app" or not item_name or not query_candidates:
        return -100.0

    item_norm = normalize_for_match(item_name)
    item_variants = [normalize_for_match(seg) for seg in re.split(r"[/|:]", item_name) if seg.strip()]
    if item_norm not in item_variants:
        item_variants.insert(0, item_norm)

    item_tokens = set(_meaningful_tokens(item_name))
    item_markers = set(extract_sequel_markers(item_name))
    best_score = -100.0

    split_match = re.search(r"[:]|(?:\s-\s)", item_name)
    head_tokens = (
        set(_meaningful_tokens(item_name[: split_match.start()].strip()))
        if split_match and split_match.start() > 0
        else None
    )
    tail_norm = (
        normalize_for_match(item_name[split_match.end() :].strip(" -"))
        if split_match and split_match.start() > 0
        else ""
    )

    for cand in query_candidates:
        cand_norm = normalize_for_match(cand)
        cand_tokens = set(_meaningful_tokens(cand))
        cand_markers = set(extract_sequel_markers(cand))
        if not cand_tokens:
            continue

        score = 0.0
        if cand_norm in item_variants:
            score += 100.0
        elif any(v.startswith(cand_norm) for v in item_variants if len(cand_norm) >= 3):
            score += 78.0

        overlap = len(cand_tokens & item_tokens)
        if overlap == 0:
            continue
        recall = overlap / len(cand_tokens)
        precision = overlap / max(1, len(item_tokens))
        score += (recall * 45.0) + (precision * 25.0)

        if cand_markers:
            if cand_markers & item_markers:
                score += 25.0
            else:
                score -= 80.0
        elif item_markers and not _LOW_PRIORITY_APP_RE.search(item_name):
            # Slight preference for original entry if query has no sequel number
            score -= 6.0

        if _LOW_PRIORITY_APP_RE.search(item_name) and not _LOW_PRIORITY_APP_RE.search(cand):
            score -= 55.0
        if _SPINOFF_SUBTITLE_RE.search(item_name) and not _SPINOFF_SUBTITLE_RE.search(cand):
            score -= 50.0
        elif head_tokens and not (cand_tokens & head_tokens) and cand_norm != tail_norm:
            score -= 50.0

        if score > best_score:
            best_score = score

    return best_score


def is_wikipedia_title_relevant(
    question: str,
    page_title: str,
    page_desc: str = "",
    page_extract: str = "",
    extra_candidates: Optional[List[str]] = None,
) -> bool:
    """Reject obvious false-positive Wikipedia articles (wrong sequel, TV season vs game, unrelated title)."""
    q_norm = normalize_for_match(question)
    title_norm = normalize_for_match(page_title)
    desc_norm = normalize_for_match(page_desc)

    # If the user asked specifically about a game and Wikipedia returned a TV/anime season, reject
    if re.search(r"\b(?:video\s+|pc\s+)?game\b", q_norm) and re.search(r"\bseason\s+\d+\b", f"{title_norm} {desc_norm}"):
        if "game" not in title_norm and "video game" not in desc_norm:
            return False

    ref_text = " ".join([question] + list(extra_candidates or []))
    q_markers = set(extract_sequel_markers(ref_text))
    page_markers = set(extract_sequel_markers(page_title))
    if q_markers and page_markers and not (q_markers & page_markers):
        return False
    # When user asks about a sequel (e.g. "Attack on Titan 3") and Wikipedia only matched the original ("Attack on Titan")
    if q_markers and not page_markers and extra_candidates:
        if any(m in extract_sequel_markers(c) for c in extra_candidates for m in q_markers):
            # Only allow if the extract explicitly mentions the sequel number alongside game/release terms
            extract_head = normalize_for_match(page_extract[:400])
            if not any(m in extract_head.split() for m in q_markers):
                return False

    q_tokens = set(_meaningful_tokens(question, keep_digits=False))
    for cand in (extra_candidates or []):
        q_tokens.update(_meaningful_tokens(cand, keep_digits=False))
    if not q_tokens:
        return True

    surface = f"{page_title} {page_desc} {page_extract[:260]}"
    surface_tokens = set(_meaningful_tokens(surface, keep_digits=False))
    overlap = len(q_tokens & surface_tokens)
    if overlap == 0:
        return False

    # If extra entity candidates are known (e.g. "dota 2" -> {"dota"}), require at least one core candidate token in page title/desc
    if extra_candidates:
        cand_tokens = set()
        for cand in extra_candidates:
            cand_tokens.update(_meaningful_tokens(cand, keep_digits=False))
        title_desc_tokens = set(_meaningful_tokens(f"{page_title} {page_desc}", keep_digits=False))
        if cand_tokens and not (cand_tokens & title_desc_tokens):
            return False

    return True
