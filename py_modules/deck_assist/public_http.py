"""Thread-safe TTL caching with stale-while-revalidate, negative caching, pooled HTTPS JSON fetching, and markup sanitization."""

from collections import OrderedDict
from concurrent.futures import Future, wait as futures_wait
import html
import http.client
import json
import re
import ssl
import threading
import time
import urllib.parse
from typing import Any, Dict, FrozenSet, List, Optional, Sequence, Tuple

from .http_pool import PooledHttpsTransport, get_shared_ssl_context

_CACHE_TTL_SEC = 300.0
_CACHE_STALE_TTL_SEC = 1800.0
_CACHE_NEGATIVE_TTL_SEC = 45.0
_TRANSIENT_NEGATIVE_TTL_SEC = 6.0
_CACHE_MAX_ENTRIES = 64
_DEFAULT_TIMEOUT_SEC = 2.4
_MAX_RESPONSE_BYTES = 256 * 1024

_USER_AGENT = "DeckAssist/1.1.2 (+https://github.com/rcdelatorre/Deck-Assist)"

_HTML_TAG_RE = re.compile(r"<[^>]{1,200}>")
_URL_RE = re.compile(r"https?://\S+", re.IGNORECASE)
_BBCODE_RE = re.compile(r"\[/?[a-zA-Z*][^\]]{0,120}\]")
_CLAN_IMG_RE = re.compile(r"\{STEAM_CLAN_[A-Z_]+\}\S*", re.IGNORECASE)

_HOST_POOL_LOCK = threading.Lock()
_HOST_POOLS: Dict[str, PooledHttpsTransport] = {}


def _get_host_transport(host: str) -> PooledHttpsTransport:
    key = host.lower()
    with _HOST_POOL_LOCK:
        pool = _HOST_POOLS.get(key)
        if pool is None:
            pool = PooledHttpsTransport(host=key, port=443, ssl_context=get_shared_ssl_context())
            _HOST_POOLS[key] = pool
        return pool


def clear_public_http_pools() -> None:
    """Close idle pooled public API connections (for shutdown/tests)."""
    with _HOST_POOL_LOCK:
        pools = list(_HOST_POOLS.values())
        _HOST_POOLS.clear()
    for pool in pools:
        pool.clear_idle()


class TtlCache:
    """Thread-safe bounded LRU TTL cache supporting negative entries and stale-on-error grace."""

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
        self._store: "OrderedDict[str, Tuple[float, float, bool, Any]]" = OrderedDict()

    def _evict_if_full_locked(self, key: str, now: float) -> None:
        if key in self._store or len(self._store) < self._max:
            return
        expired = [k for k, (_, stale_until, _, _) in list(self._store.items()) if stale_until <= now]
        for k in expired:
            self._store.pop(k, None)
        while len(self._store) >= self._max:
            self._store.popitem(last=False)

    def lookup(self, key: str) -> Tuple[str, Optional[Any]]:
        """Return ('fresh', val), ('neg', None), ('stale', val), or ('miss', None)."""
        now = time.monotonic()
        with self._lock:
            entry = self._store.get(key)
            if entry is None:
                return ("miss", None)
            fresh_until, stale_until, is_neg, value = entry
            if fresh_until > now:
                self._store.move_to_end(key)
                return ("neg", None) if is_neg else ("fresh", value)
            if not is_neg and stale_until > now:
                self._store.move_to_end(key)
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
            self._store.move_to_end(key)

    def set_negative(self, key: str, ttl_sec: Optional[float] = None) -> None:
        neg_ttl = self._neg_ttl if ttl_sec is None else max(0.0, float(ttl_sec))
        if neg_ttl <= 0:
            return
        now = time.monotonic()
        with self._lock:
            existing = self._store.get(key)
            if existing is not None and not existing[2] and existing[1] > now:
                # Preserve existing positive payload in stale window while cooling down retries
                self._store[key] = (now + neg_ttl, existing[1], False, existing[3])
                self._store.move_to_end(key)
                return
            self._evict_if_full_locked(key, now)
            neg_until = now + neg_ttl
            self._store[key] = (neg_until, neg_until, True, None)
            self._store.move_to_end(key)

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
    """Perform a pooled, bounded IPv4-first HTTPS GET with host allowlist, size cap, and stale-on-error cache."""
    parsed = urllib.parse.urlparse(url)
    host = (parsed.hostname or "").lower()
    netloc = parsed.netloc.lower()
    if (
        parsed.scheme != "https"
        or not host
        or parsed.username is not None
        or parsed.password is not None
        or netloc not in allowed_hosts
        or (parsed.port not in (None, 443))
    ):
        return None
    status, cached = cache.lookup(url)
    if status == "fresh":
        return cached
    if status == "neg":
        return None
    stale_fallback = cached if status == "stale" else None

    path_and_query = parsed.path or "/"
    if parsed.query:
        path_and_query = f"{path_and_query}?{parsed.query}"

    transport = _get_host_transport(host)
    headers = {
        "User-Agent": _USER_AGENT,
        "Accept": "application/json",
    }
    try:
        http_status, raw = transport.get_bytes(
            path_and_query,
            headers=headers,
            timeout_sec=timeout_sec,
            max_bytes=_MAX_RESPONSE_BYTES,
        )
        if http_status != 200 or len(raw) > _MAX_RESPONSE_BYTES:
            cache.set_negative(url)
            return stale_fallback
        data = json.loads(raw.decode("utf-8", errors="replace"))
        cache.set(url, data)
        return data
    except (json.JSONDecodeError, ValueError):
        cache.set_negative(url)
        return stale_fallback
    except (http.client.HTTPException, TimeoutError, ssl.SSLError, OSError):
        cache.set_negative(url, ttl_sec=_TRANSIENT_NEGATIVE_TTL_SEC)
        return stale_fallback


_TIMED_OUT_FUTURES_LOCK = threading.Lock()
_TIMED_OUT_FUTURES_TOTAL = 0


def get_timed_out_futures_count() -> int:
    """Return cumulative count of public HTTP worker futures that exceeded their deadline."""
    with _TIMED_OUT_FUTURES_LOCK:
        return _TIMED_OUT_FUTURES_TOTAL


def collect_futures_with_deadline(
    tasks: Sequence[Tuple[str, Future]],
    timeout_sec: float,
    logger: Any = None,
) -> List[Tuple[str, Any]]:
    """Wait once across all futures up to timeout_sec and return non-None results in input order."""
    global _TIMED_OUT_FUTURES_TOTAL
    if not tasks:
        return []
    done, not_done = futures_wait([fut for _, fut in tasks], timeout=max(0.05, timeout_sec))
    if not_done:
        timed_out_labels = [label for label, fut in tasks if fut in not_done]
        for fut in not_done:
            fut.cancel()
        with _TIMED_OUT_FUTURES_LOCK:
            _TIMED_OUT_FUTURES_TOTAL += len(not_done)
        if logger is not None and hasattr(logger, "debug"):
            try:
                logger.debug(
                    f"Public HTTP futures exceeded {timeout_sec:.2f}s deadline: {', '.join(timed_out_labels)}"
                )
            except (AttributeError, OSError, TypeError, ValueError):
                pass
    results: List[Tuple[str, Any]] = []
    for label, fut in tasks:
        if fut not in done:
            continue
        try:
            res = fut.result()
        except Exception as exc:
            if logger is not None and hasattr(logger, "debug"):
                try:
                    logger.debug(f"Public HTTP future '{label}' failed: {exc}")
                except (AttributeError, OSError, TypeError, ValueError):
                    pass
            res = None
        if res:
            results.append((label, res))
    return results
