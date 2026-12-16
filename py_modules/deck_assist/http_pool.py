"""Thread-safe keep-alive HTTPS socket pool, IPv4-first TLS connect, and incremental SSE stream parser."""

import http.client
import json
import os
import select
import socket
import ssl
import threading
import time
import urllib.error
import urllib.request
from typing import Any, Dict, List, Optional, Tuple

from .config_loader import GEMINI_CONFIG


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
    deduped: List[str] = []
    for cand in valid_files:
        if cand not in deduped:
            deduped.append(cand)

    ctx = ssl.create_default_context(cafile=deduped[0] if deduped else None)
    for extra in deduped[1:]:
        try:
            ctx.load_verify_locations(cafile=extra)
        except (OSError, ssl.SSLError):
            pass
    if os.path.isdir("/etc/ssl/certs"):
        try:
            ctx.load_verify_locations(capath="/etc/ssl/certs")
        except (OSError, ssl.SSLError):
            pass
    cur_env_ca = os.environ.get("SSL_CERT_FILE", "").strip()
    if deduped and (not cur_env_ca or not os.path.isfile(cur_env_ca)):
        os.environ["SSL_CERT_FILE"] = deduped[0]
    return ctx


_SSL_CTX_LOCK = threading.Lock()
_SHARED_SSL_CTX: Optional[ssl.SSLContext] = None


def get_shared_ssl_context() -> ssl.SSLContext:
    """Return a lazily initialized, thread-safe SSL context using SteamOS CA bundles."""
    global _SHARED_SSL_CTX
    with _SSL_CTX_LOCK:
        if _SHARED_SSL_CTX is None:
            _SHARED_SSL_CTX = build_ssl_context()
        return _SHARED_SSL_CTX


def connect_ipv4_first_socket(
    host: str,
    port: int = 443,
    connect_timeout: float = 3.5,
    io_timeout: float = 10.0,
    ssl_context: Optional[ssl.SSLContext] = None,
) -> ssl.SSLSocket:
    """Open an IPv4-first TCP/TLS socket with explicit per-address connect timeouts."""
    infos = socket.getaddrinfo(host, port, 0, socket.SOCK_STREAM)
    infos.sort(key=lambda item: 0 if item[0] == socket.AF_INET else 1)
    ctx = ssl_context or get_shared_ssl_context()
    last_exc: Optional[BaseException] = None
    for idx, (af, socktype, proto, _, sa) in enumerate(infos[:4]):
        raw_sock: Optional[socket.socket] = None
        try:
            raw_sock = socket.socket(af, socktype, proto)
            per_addr_timeout = connect_timeout if idx == 0 else min(connect_timeout, 2.5)
            raw_sock.settimeout(per_addr_timeout)
            try:
                raw_sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                raw_sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
            except OSError:
                pass
            raw_sock.connect(sa)
            tls_sock = ctx.wrap_socket(raw_sock, server_hostname=host)
            tls_sock.settimeout(io_timeout)
            return tls_sock
        except Exception as exc:
            last_exc = exc
            if raw_sock is not None:
                try:
                    raw_sock.close()
                except OSError:
                    pass
    if last_exc is not None:
        raise last_exc
    raise OSError(f"Unable to resolve {host}:{port}")


class _FastHTTPSConnection(http.client.HTTPSConnection):
    """HTTPSConnection with IPv4-first dual-stack TCP/TLS connect and explicit connect timeout."""

    def __init__(
        self,
        host: str,
        port: int = 443,
        connect_timeout: float = 3.5,
        io_timeout: float = 10.0,
        context: Optional[ssl.SSLContext] = None,
    ):
        super().__init__(host, port=port, timeout=io_timeout, context=context)
        self._connect_timeout = max(0.5, float(connect_timeout))
        self._io_timeout = max(0.5, float(io_timeout))
        self._tls_ctx = context

    def connect(self) -> None:
        ctx = self._tls_ctx or getattr(self, "_context", None) or get_shared_ssl_context()
        self.sock = connect_ipv4_first_socket(
            self.host,
            self.port,
            connect_timeout=self._connect_timeout,
            io_timeout=self._io_timeout,
            ssl_context=ctx,
        )


class PooledHttpsTransport:
    """LIFO keep-alive HTTPS transport pool with idle socket checks and SSE decoding."""

    POOL_IDLE_TTL_SEC = float(GEMINI_CONFIG["timeouts"]["poolIdleTtlSec"])
    POOL_MAX_SIZE = 6

    def __init__(
        self,
        host: str = "generativelanguage.googleapis.com",
        port: int = 443,
        ssl_context: Optional[ssl.SSLContext] = None,
    ):
        self.api_host = host
        self.api_port = int(port)
        self.ssl_context = ssl_context or get_shared_ssl_context()
        self._lock = threading.Lock()
        self._idle_conns: List[Tuple[_FastHTTPSConnection, float]] = []

    @staticmethod
    def _close_conn_quiet(conn: Optional[http.client.HTTPSConnection]) -> None:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass

    @staticmethod
    def _is_conn_alive(conn: Optional[http.client.HTTPSConnection]) -> bool:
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
            rlist, _, xlist = select.select([sock], [], [sock], 0.0)
            if rlist or xlist:
                return False
            if getattr(sock, "pending", None) and sock.pending() > 0:
                return False
            return True
        except Exception:
            return False

    def clear_idle(self) -> None:
        with self._lock:
            conns = [c for c, _ in self._idle_conns]
            self._idle_conns.clear()
        for conn in conns:
            self._close_conn_quiet(conn)

    def acquire(
        self,
        timeout_sec: float,
        connect_timeout_sec: float = 3.5,
        force_fresh: bool = False,
    ) -> Tuple[_FastHTTPSConnection, bool]:
        now = time.monotonic()
        reused: Optional[_FastHTTPSConnection] = None
        stale: List[_FastHTTPSConnection] = []
        if not force_fresh:
            with self._lock:
                while self._idle_conns:
                    cand, ts = self._idle_conns.pop()
                    if (now - ts) <= self.POOL_IDLE_TTL_SEC and self._is_conn_alive(cand):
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
            self.api_host,
            port=self.api_port,
            connect_timeout=connect_timeout_sec,
            io_timeout=timeout_sec,
            context=self.ssl_context,
        )
        conn.connect()
        return (conn, False)

    def release(self, conn: Optional[_FastHTTPSConnection]) -> None:
        if conn is None or not self._is_conn_alive(conn):
            self._close_conn_quiet(conn)
            return
        dropped: Optional[_FastHTTPSConnection] = None
        with self._lock:
            if len(self._idle_conns) >= self.POOL_MAX_SIZE:
                dropped, _ = self._idle_conns.pop(0)
            self._idle_conns.append((conn, time.monotonic()))
        if dropped is not None:
            self._close_conn_quiet(dropped)

    def warm(self) -> bool:
        try:
            with self._lock:
                has_warm = any(
                    (time.monotonic() - ts) <= 12.0 and self._is_conn_alive(c)
                    for c, ts in self._idle_conns
                )
            if has_warm:
                return True
            conn, _ = self.acquire(3.5, connect_timeout_sec=3.5)
            self.release(conn)
            return True
        except Exception:
            return False

    def verify_api_key_sync(self, candidate: str) -> Dict[str, Any]:
        clean = candidate.strip()
        if clean.startswith("ya29."):
            return {"ok": False, "error": "Enter a Gemini API key (starts with AIza...), not an OAuth token."}
        url = f"https://{self.api_host}:{self.api_port}/v1beta/models?pageSize=1"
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
            except (json.JSONDecodeError, TypeError, ValueError):
                pass
            return {"ok": False, "error": f"Rejected by Gemini API (HTTP {http_err.code}): {detail}"}
        except Exception as exc:
            return {"ok": False, "error": f"Unable to reach Google Gemini API: {exc}"}
        return {"ok": False, "error": "Unexpected response verifying Gemini API key."}

    @staticmethod
    def extract_candidate_text(payload_obj: Dict[str, Any]) -> str:
        candidates = payload_obj.get("candidates") or []
        if not candidates:
            return ""
        resp_parts = candidates[0].get("content", {}).get("parts", [])
        chunks: List[str] = []
        for part in resp_parts:
            if not isinstance(part, dict):
                continue
            if part.get("thought"):
                continue
            txt = part.get("text")
            if txt:
                chunks.append(txt)
        return "".join(chunks)

    @classmethod
    def flush_sse_event(
        cls,
        event_lines: List[str],
        text_parts: List[str],
        state: Dict[str, Any],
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
        except (json.JSONDecodeError, TypeError, ValueError):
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
            delta = cls.extract_candidate_text(obj)
            if delta:
                text_parts.append(delta)

    def post_request_with_meta(
        self,
        path: str,
        api_key: str,
        payload: Dict[str, Any],
        first_byte_timeout_sec: float = 9.5,
        stream_cap_sec: float = 16.5,
        expect_sse: bool = True,
        abort_event: Optional[threading.Event] = None,
    ) -> Tuple[str, Dict[str, Any]]:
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
            conn: Optional[_FastHTTPSConnection] = None
            used_pooled = False
            saw_any_response_bytes = False
            try:
                conn, used_pooled = self.acquire(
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
                    event_lines: List[str] = []
                    text_parts: List[str] = []
                    sse_state: Dict[str, Any] = {
                        "saw_event": False,
                        "saw_candidate": False,
                        "block_reason": "",
                    }
                    while True:
                        if abort_event is not None and abort_event.is_set():
                            self._close_conn_quiet(conn)
                            raise RuntimeError("Aborted: request superseded")
                        rem = total_deadline - time.monotonic()
                        if rem <= 0.0:
                            raise TimeoutError("Gemini response stream timed out")
                        chunk_timeout = min(
                            max(1.0, float(first_byte_timeout_sec))
                            if not sse_state["saw_event"]
                            else min(8.5, max(2.0, float(first_byte_timeout_sec))),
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
                                self.flush_sse_event(event_lines, text_parts, sse_state)
                            elif line.startswith("data:"):
                                event_lines.append(line[5:].lstrip())
                    if raw_buf:
                        tail_line = bytes(raw_buf).rstrip(b"\r").decode("utf-8", errors="replace")
                        if tail_line.startswith("data:"):
                            event_lines.append(tail_line[5:].lstrip())
                    self.flush_sse_event(event_lines, text_parts, sse_state)
                    if resp.isclosed():
                        self.release(conn)
                    else:
                        self._close_conn_quiet(conn)
                    if not sse_state["saw_candidate"] and not text_parts:
                        if sse_state["block_reason"]:
                            raise RuntimeError(f"Gemini blocked response ({sse_state['block_reason']})")
                        raise RuntimeError("Gemini returned no candidates")
                    text_out = "".join(text_parts).strip()
                    if not text_out:
                        raise RuntimeError("Gemini returned empty response")
                    return (text_out, {})

                raw = resp.read()
                saw_any_response_bytes = bool(raw)
                self.release(conn)
                body = json.loads(raw.decode("utf-8"))
                candidates = body.get("candidates") or []
                if not candidates:
                    raise RuntimeError("Gemini returned no candidates")
                text_out = self.extract_candidate_text(body).strip()
                if not text_out:
                    raise RuntimeError("Gemini returned empty response")
                return (text_out, {})
            except (http.client.HTTPException, OSError, BrokenPipeError, ConnectionResetError, TimeoutError, ssl.SSLError) as exc:
                self._close_conn_quiet(conn)
                is_immediate_drop = isinstance(
                    exc, (http.client.HTTPException, BrokenPipeError, ConnectionResetError, ssl.SSLEOFError)
                )
                if attempt == 0 and not saw_any_response_bytes and (used_pooled or is_immediate_drop):
                    if (total_deadline - time.monotonic()) > 1.5:
                        continue
                raise
        raise RuntimeError("HTTPS keep-alive request failed")

    @staticmethod
    def extract_openai_text(payload_obj: Dict[str, Any]) -> str:
        choices = payload_obj.get("choices") or []
        if not choices or not isinstance(choices[0], dict):
            return ""
        choice = choices[0]
        delta = choice.get("delta")
        if isinstance(delta, dict):
            content = delta.get("content")
            if isinstance(content, str):
                return content
            if isinstance(content, list):
                return "".join(
                    str(part.get("text") or "")
                    for part in content
                    if isinstance(part, dict)
                )
        msg = choice.get("message")
        if isinstance(msg, dict):
            content = msg.get("content")
            if isinstance(content, str):
                return content
            if isinstance(content, list):
                return "".join(
                    str(part.get("text") or "")
                    for part in content
                    if isinstance(part, dict)
                )
        legacy_text = choice.get("text")
        if isinstance(legacy_text, str):
            return legacy_text
        return ""

    @staticmethod
    def extract_openai_choice_issue(
        payload_obj: Dict[str, Any],
        provider_label: str = "AI provider",
    ) -> str:
        choices = payload_obj.get("choices") or []
        if not choices or not isinstance(choices[0], dict):
            return ""
        choice = choices[0]
        choice_err = choice.get("error")
        if isinstance(choice_err, dict):
            code = choice_err.get("code", 502)
            message = str(choice_err.get("message") or choice_err).strip()[:200]
            return f"{provider_label} HTTP {code}: {message}".strip()
        msg = choice.get("message")
        if isinstance(msg, dict) and isinstance(msg.get("refusal"), str) and msg["refusal"].strip():
            return f"{provider_label} refused response: {msg['refusal'].strip()[:160]}"
        finish = str(choice.get("finish_reason") or "").strip().lower()
        if finish == "content_filter":
            return f"{provider_label} filtered response"
        return ""

    @classmethod
    def flush_openai_sse_event(
        cls,
        event_lines: List[str],
        text_parts: List[str],
        state: Dict[str, Any],
        provider_label: str = "AI provider",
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
        except (json.JSONDecodeError, TypeError, ValueError):
            return
        if not isinstance(obj, dict):
            return
        if "error" in obj:
            err_info = obj["error"]
            if isinstance(err_info, dict):
                code = err_info.get("code", 500)
                message = err_info.get("message", data_str[:200])
                raise RuntimeError(f"{provider_label} HTTP {code}: {message}".strip())
            raise RuntimeError(f"{provider_label}: {str(err_info)[:200]}")
        if obj.get("choices"):
            state["saw_candidate"] = True
            choice_issue = cls.extract_openai_choice_issue(obj, provider_label=provider_label)
            if choice_issue:
                if " HTTP " in choice_issue:
                    raise RuntimeError(choice_issue)
                state["choice_issue"] = choice_issue
            delta = cls.extract_openai_text(obj)
            if delta:
                text_parts.append(delta)

    def post_openai_request(
        self,
        path: str,
        api_key: str,
        payload: Dict[str, Any],
        extra_headers: Optional[Dict[str, str]] = None,
        provider_label: str = "AI provider",
        first_byte_timeout_sec: float = 11.0,
        stream_cap_sec: float = 18.0,
        expect_sse: bool = True,
        abort_event: Optional[threading.Event] = None,
    ) -> str:
        body_bytes = json.dumps(payload).encode("utf-8")
        headers = {
            "Content-Type": "application/json",
            "Accept": "text/event-stream, application/json" if expect_sse else "application/json",
            "Connection": "keep-alive",
            "Authorization": f"Bearer {api_key}",
            "User-Agent": "DeckAssist/1.0.8",
        }
        if extra_headers:
            for k, v in extra_headers.items():
                if k and v:
                    headers[str(k)] = str(v)
        started_at = time.monotonic()
        total_deadline = started_at + max(float(stream_cap_sec), float(first_byte_timeout_sec), 3.0)

        for attempt in range(2):
            if abort_event is not None and abort_event.is_set():
                raise RuntimeError("Aborted: request superseded")
            remaining_total = total_deadline - time.monotonic()
            if remaining_total <= 0.4:
                raise TimeoutError(f"{provider_label} request timed out")
            per_io_timeout = min(max(1.0, float(first_byte_timeout_sec)), remaining_total)
            conn: Optional[_FastHTTPSConnection] = None
            used_pooled = False
            saw_any_response_bytes = False
            try:
                conn, used_pooled = self.acquire(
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
                    raise RuntimeError(f"{provider_label} HTTP {resp.status}: {err_text[:240]}")

                if expect_sse and "text/event-stream" in ctype:
                    raw_buf = bytearray()
                    event_lines: List[str] = []
                    text_parts: List[str] = []
                    sse_state: Dict[str, Any] = {
                        "saw_event": False,
                        "saw_candidate": False,
                        "choice_issue": "",
                    }
                    while True:
                        if abort_event is not None and abort_event.is_set():
                            self._close_conn_quiet(conn)
                            raise RuntimeError("Aborted: request superseded")
                        rem = total_deadline - time.monotonic()
                        if rem <= 0.0:
                            raise TimeoutError(f"{provider_label} response stream timed out")
                        chunk_timeout = min(
                            max(1.0, float(first_byte_timeout_sec))
                            if not sse_state["saw_event"]
                            else min(8.5, max(2.0, float(first_byte_timeout_sec))),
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
                                self.flush_openai_sse_event(
                                    event_lines, text_parts, sse_state, provider_label=provider_label
                                )
                            elif line.startswith("data:"):
                                event_lines.append(line[5:].lstrip())
                    if raw_buf:
                        tail_line = bytes(raw_buf).rstrip(b"\r").decode("utf-8", errors="replace")
                        if tail_line.startswith("data:"):
                            event_lines.append(tail_line[5:].lstrip())
                    self.flush_openai_sse_event(
                        event_lines, text_parts, sse_state, provider_label=provider_label
                    )
                    if resp.isclosed():
                        self.release(conn)
                    else:
                        self._close_conn_quiet(conn)
                    text_out = "".join(text_parts).strip()
                    if not text_out:
                        issue = str(sse_state.get("choice_issue") or "").strip()
                        raise RuntimeError(issue or f"{provider_label} returned empty response")
                    return text_out

                raw = resp.read()
                saw_any_response_bytes = bool(raw)
                self.release(conn)
                body = json.loads(raw.decode("utf-8"))
                if isinstance(body, dict) and "error" in body:
                    err_info = body["error"]
                    if isinstance(err_info, dict):
                        code = err_info.get("code", 502)
                        message = str(err_info.get("message") or err_info)[:200]
                        raise RuntimeError(f"{provider_label} HTTP {code}: {message}".strip())
                    raise RuntimeError(f"{provider_label}: {str(err_info)[:200]}")
                text_out = self.extract_openai_text(body).strip() if isinstance(body, dict) else ""
                if not text_out:
                    issue = (
                        self.extract_openai_choice_issue(body, provider_label=provider_label)
                        if isinstance(body, dict)
                        else ""
                    )
                    raise RuntimeError(issue or f"{provider_label} returned empty response")
                return text_out
            except (http.client.HTTPException, OSError, BrokenPipeError, ConnectionResetError, TimeoutError, ssl.SSLError) as exc:
                self._close_conn_quiet(conn)
                is_immediate_drop = isinstance(
                    exc, (http.client.HTTPException, BrokenPipeError, ConnectionResetError, ssl.SSLEOFError)
                )
                if attempt == 0 and not saw_any_response_bytes and (used_pooled or is_immediate_drop):
                    if (total_deadline - time.monotonic()) > 1.5:
                        continue
                raise
        raise RuntimeError(f"{provider_label} HTTPS keep-alive request failed")

    def post_request(
        self,
        path: str,
        api_key: str,
        payload: Dict[str, Any],
        first_byte_timeout_sec: float = 9.5,
        stream_cap_sec: float = 16.5,
        expect_sse: bool = True,
        abort_event: Optional[threading.Event] = None,
    ) -> str:
        text_out, _meta = self.post_request_with_meta(
            path,
            api_key,
            payload,
            first_byte_timeout_sec=first_byte_timeout_sec,
            stream_cap_sec=stream_cap_sec,
            expect_sse=expect_sse,
            abort_event=abort_event,
        )
        return text_out

    def post_json(self, path: str, api_key: str, payload: Dict[str, Any], timeout_sec: float = 10.0) -> Dict[str, Any]:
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
            conn: Optional[_FastHTTPSConnection] = None
            used_pooled = False
            try:
                conn, used_pooled = self.acquire(min(float(timeout_sec), rem), force_fresh=(attempt > 0))
                conn.request("POST", path, body=body_bytes, headers=headers)
                resp = conn.getresponse()
                raw = resp.read()
                if resp.status >= 400:
                    self._close_conn_quiet(conn)
                    err_text = raw.decode("utf-8", errors="ignore")
                    raise RuntimeError(f"Gemini HTTP {resp.status}: {err_text[:220]}")
                self.release(conn)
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

    def get_bytes(
        self,
        path_and_query: str,
        headers: Optional[Dict[str, str]] = None,
        timeout_sec: float = 2.4,
        max_bytes: int = 256 * 1024,
    ) -> Tuple[int, bytes]:
        """Perform a pooled, size-bounded HTTPS GET with single stale-socket retry."""
        req_headers = {"Connection": "keep-alive"}
        if headers:
            req_headers.update(headers)
        deadline = time.monotonic() + max(0.5, float(timeout_sec))
        for attempt in range(2):
            rem = deadline - time.monotonic()
            if rem <= 0.15:
                raise TimeoutError("HTTPS GET timed out")
            conn: Optional[_FastHTTPSConnection] = None
            used_pooled = False
            try:
                conn, used_pooled = self.acquire(
                    rem,
                    connect_timeout_sec=min(2.0, max(0.6, rem * 0.75)),
                    force_fresh=(attempt > 0),
                )
                if conn.sock is not None:
                    conn.sock.settimeout(max(0.25, deadline - time.monotonic()))
                conn.request("GET", path_and_query, headers=req_headers)
                resp = conn.getresponse()
                raw = resp.read(max_bytes + 1)
                if resp.status == 200 and len(raw) <= max_bytes and resp.isclosed():
                    self.release(conn)
                else:
                    self._close_conn_quiet(conn)
                return (resp.status, raw)
            except (http.client.HTTPException, OSError, BrokenPipeError, ConnectionResetError, TimeoutError, ssl.SSLError) as exc:
                self._close_conn_quiet(conn)
                is_immediate_drop = isinstance(
                    exc, (http.client.HTTPException, BrokenPipeError, ConnectionResetError, ssl.SSLEOFError)
                )
                if attempt == 0 and (used_pooled or is_immediate_drop) and (deadline - time.monotonic()) > 0.6:
                    continue
                raise
        raise RuntimeError("HTTPS GET failed")

