"""Thread-safe TTL caching with stale-while-revalidate, negative caching, allowlisted HTTPS JSON fetching, and markup sanitization."""

from concurrent.futures import Future, wait as futures_wait
import html
import json
import re
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Dict, FrozenSet, List, Optional, Sequence, Tuple

_CACHE_TTL_SEC = 300.0
_CACHE_STALE_TTL_SEC = 1800.0
_CACHE_NEGATIVE_TTL_SEC = 45.0
_CACHE_MAX_ENTRIES = 64
_DEFAULT_TIMEOUT_SEC = 2.4
_MAX_RESPONSE_BYTES = 256 * 1024

_USER_AGENT = "DeckAssist/1.0 (+https://github.com/rcdelatorre/Deck-Assist)"
_SSL_CTX = ssl.create_default_context()

_HTML_TAG_RE = re.compile(r"<[^>]{1,200}>")
_URL_RE = re.compile(r"https?://\S+", re.IGNORECASE)
_BBCODE_RE = re.compile(r"\[/?[a-zA-Z*][^\]]{0,120}\]")
_CLAN_IMG_RE = re.compile(r"\{STEAM_CLAN_[A-Z_]+\}\S*", re.IGNORECASE)


class TtlCache:
    """Thread-safe bounded TTL cache supporting negative entries and stale-on-error grace."""

    def __init__(
        self,
        ttl_sec: float = _CACHE_TTL_SEC,
        max_entries: int = _CACHE_MAX_ENTRIES,
        stale_ttl_sec: float = _CACHE_STALE_TTL_SEC,
        negative_ttl_sec: float = _CACHE_NEGATIVE_TTL_SEC,
    ):
        self._ttl = ttl_sec
        self._max = max_entries
        self._stale_ttl = max(0.0, stale_ttl_sec)
        self._neg_ttl = max(0.0, negative_ttl_sec)
        self._lock = threading.Lock()
        # key -> (fresh_until, stale_until, is_negative, value)
        self._store: Dict[str, Tuple[float, float, bool, Any]] = {}

    def _evict_if_full_locked(self, key: str, now: float) -> None:
        if key in self._store or len(self._store) < self._max:
            return
        expired = [k for k, (_, stale_until, _, _) in list(self._store.items()) if stale_until <= now]
        for k in expired:
            self._store.pop(k, None)
        if len(self._store) >= self._max:
            oldest = next(iter(self._store), None)
            if oldest is not None:
                self._store.pop(oldest, None)

    def lookup(self, key: str) -> Tuple[str, Optional[Any]]:
        """Return ('fresh', val), ('neg', None), ('stale', val), or ('miss', None)."""
        now = time.monotonic()
        with self._lock:
            entry = self._store.get(key)
            if entry is None:
                return ("miss", None)
            fresh_until, stale_until, is_neg, value = entry
            if fresh_until > now:
                return ("neg", None) if is_neg else ("fresh", value)
            if not is_neg and stale_until > now:
                return ("stale", value)
            self._store.pop(key, None)
            return ("miss", None)

    def get(self, key: str) -> Optional[Any]:
        status, value = self.lookup(key)
        return value if status == "fresh" else None

    def set(self, key: str, value: Any) -> None:
        now = time.monotonic()
        fresh_until = now + self._ttl
        stale_until = max(fresh_until, now + self._ttl + self._stale_ttl)
        with self._lock:
            self._evict_if_full_locked(key, now)
            self._store[key] = (fresh_until, stale_until, False, value)

    def set_negative(self, key: str) -> None:
        if self._neg_ttl <= 0:
            return
        now = time.monotonic()
        with self._lock:
            existing = self._store.get(key)
            if existing is not None and not existing[2] and existing[1] > now:
                # Preserve existing positive payload in stale window while cooling down retries
                self._store[key] = (now + self._neg_ttl, existing[1], False, existing[3])
                return
            self._evict_if_full_locked(key, now)
            neg_until = now + self._neg_ttl
            self._store[key] = (neg_until, neg_until, True, None)

    def clear(self) -> None:
        with self._lock:
            self._store.clear()

    def __len__(self) -> int:
        with self._lock:
            return len(self._store)


def clean_markup_snippet(
    raw: str,
    max_len: int = 240,
    strip_bbcode: bool = False,
) -> str:
    """Strip HTML, optional Steam BBCode/clan image macros, and external URLs into compact text."""
    txt = html.unescape(str(raw or ""))
    if strip_bbcode:
        txt = _CLAN_IMG_RE.sub(" ", txt)
        txt = _BBCODE_RE.sub(" ", txt)
    txt = _HTML_TAG_RE.sub(" ", txt)
    txt = _URL_RE.sub("", txt)
    txt = " ".join(txt.split()).strip()
    if len(txt) > max_len:
        return txt[: max_len - 1].rstrip() + "…"
    return txt


def fetch_allowlisted_json(
    url: str,
    allowed_hosts: FrozenSet[str],
    cache: TtlCache,
    timeout_sec: float = _DEFAULT_TIMEOUT_SEC,
) -> Optional[Any]:
    """Perform a bounded HTTPS GET with strict host allowlist, size cap, and stale-on-error TTL cache."""
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme != "https" or parsed.netloc.lower() not in allowed_hosts:
        return None
    status, cached = cache.lookup(url)
    if status == "fresh":
        return cached
    if status == "neg":
        return None
    stale_fallback = cached if status == "stale" else None

    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": _USER_AGENT,
            "Accept": "application/json",
        },
        method="GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout_sec, context=_SSL_CTX) as resp:
            if getattr(resp, "status", 200) != 200:
                cache.set_negative(url)
                return stale_fallback
            raw = resp.read(_MAX_RESPONSE_BYTES + 1)
            if len(raw) > _MAX_RESPONSE_BYTES:
                cache.set_negative(url)
                return stale_fallback
            data = json.loads(raw.decode("utf-8", errors="replace"))
            cache.set(url, data)
            return data
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError, ValueError):
        cache.set_negative(url)
        return stale_fallback


def collect_futures_with_deadline(
    tasks: Sequence[Tuple[str, Future]],
    timeout_sec: float,
) -> List[Tuple[str, Any]]:
    """Wait once across all futures up to timeout_sec and return non-None results in input order."""
    if not tasks:
        return []
    done, _ = futures_wait([fut for _, fut in tasks], timeout=max(0.05, timeout_sec))
    results: List[Tuple[str, Any]] = []
    for label, fut in tasks:
        if fut not in done:
            continue
        try:
            res = fut.result()
        except Exception:
            res = None
        if res:
            results.append((label, res))
    return results
