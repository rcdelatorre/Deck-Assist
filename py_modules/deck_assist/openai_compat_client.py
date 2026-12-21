"""Zero-dependency OpenAI-compatible client & key verifier for free vision Answer AI providers."""

import json
import threading
import time
import urllib.error
import urllib.request
from typing import Any, Callable, Dict, List, Optional, Tuple

from .config_loader import (
    ALLOWED_PROVIDER_HOSTS,
    PROVIDER_SPECS,
    get_provider_spec,
    normalize_provider_id,
)
from .http_pool import PooledHttpsTransport, get_shared_ssl_context
from .prompting import (
    build_json_contract_appendix,
    format_provider_error,
    has_http_code,
    is_auth_error,
    is_transient_error,
)


def validate_provider_key_format(provider_id: str, raw_key: str) -> Tuple[bool, str, str]:
    pid = normalize_provider_id(provider_id)
    spec = get_provider_spec(pid)
    clean = str(raw_key or "").strip()
    label = str(spec.get("label") or pid)
    prefix = str(spec.get("keyPrefix") or "")
    min_len = int(spec.get("minKeyLength") or 16)
    if not clean:
        return (False, "", f"Enter a valid {label} API key.")
    if pid == "gemini" and clean.startswith("ya29."):
        return (False, "", "Enter a Gemini API key (starts with AIza...), not an OAuth token.")
    if prefix and not clean.startswith(prefix):
        return (False, "", f"Enter a valid {label} API key starting with {prefix}...")
    if len(clean) < min_len:
        return (False, "", f"Enter a valid {label} API key ({min_len}+ characters).")
    return (True, clean, "")


def adjust_compat_payload_for_retry(payload: Dict[str, Any], err_msg: str) -> Tuple[bool, bool]:
    """Adjust request payload parameters after attempt 0 failure.

    Returns (should_retry, needs_backoff).
    """
    low = str(err_msg or "").lower()
    is_bad_param = has_http_code(err_msg, (400, 422))
    is_empty_or_refused = any(tok in low for tok in ("empty", "refused", "filtered"))
    is_transient = is_transient_error(err_msg)
    should_retry = (
        is_transient
        or is_bad_param
        or is_empty_or_refused
        or "response_format" in low
        or "reasoning" in low
    )
    if not should_retry:
        return (False, False)
    if is_bad_param or is_empty_or_refused or "response_format" in low:
        payload.pop("response_format", None)
    if is_bad_param or "reasoning" in low:
        payload.pop("reasoning", None)
    return (True, is_transient)


class OpenAICompatClient:
    """Pooled HTTPS client supporting OpenRouter vision-capable chat completions."""

    def __init__(
        self,
        get_key_fn: Callable[[str], str],
        ssl_context: Any = None,
        logger: Any = None,
    ):
        self._get_key = get_key_fn
        self._ssl_context = ssl_context or get_shared_ssl_context()
        self._logger = logger
        self._lock = threading.Lock()
        self._transports: Dict[str, PooledHttpsTransport] = {}

    def has_key(self, provider_id: str) -> bool:
        pid = normalize_provider_id(provider_id)
        try:
            return bool(str(self._get_key(pid) or "").strip())
        except Exception:
            return False

    def _get_transport(self, host: str) -> PooledHttpsTransport:
        if host not in ALLOWED_PROVIDER_HOSTS:
            raise RuntimeError(f"Blocked unallowlisted provider host: {host}")
        with self._lock:
            transport = self._transports.get(host)
            if transport is None:
                transport = PooledHttpsTransport(host=host, port=443, ssl_context=self._ssl_context)
                self._transports[host] = transport
            return transport

    def close(self) -> None:
        with self._lock:
            transports = list(self._transports.values())
            self._transports.clear()
        for transport in transports:
            transport.clear_idle()

    def verify_api_key_sync(self, provider_id: str, raw_key: str) -> Dict[str, Any]:
        pid = normalize_provider_id(provider_id)
        ok, clean, fmt_err = validate_provider_key_format(pid, raw_key)
        if not ok:
            return {"ok": False, "error": fmt_err}

        spec = get_provider_spec(pid)
        host = str(spec.get("host") or "")
        verify_path = str(spec.get("verifyPath") or "")
        label = str(spec.get("label") or pid)
        if host not in ALLOWED_PROVIDER_HOSTS or not verify_path.startswith("/"):
            return {"ok": False, "error": f"Unsupported provider host configuration for {label}."}

        headers: Dict[str, str] = {"User-Agent": "DeckAssist/1.1.0"}
        extra_headers = spec.get("extraHeaders")
        if isinstance(extra_headers, dict):
            for k, v in extra_headers.items():
                if k and v:
                    headers[str(k)] = str(v)

        if str(spec.get("apiType") or "") == "gemini":
            headers["x-goog-api-key"] = clean
        else:
            headers["Authorization"] = f"Bearer {clean}"

        url = f"https://{host}:443{verify_path}"
        req = urllib.request.Request(url, method="GET", headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=12, context=self._ssl_context) as resp:
                if 200 <= resp.status < 300:
                    return {"ok": True}
        except urllib.error.HTTPError as http_err:
            err_raw = http_err.read().decode("utf-8", errors="ignore")
            detail = err_raw[:160]
            try:
                parsed = json.loads(err_raw)
                if isinstance(parsed.get("error"), dict):
                    detail = str(parsed["error"].get("message") or detail)
                elif isinstance(parsed.get("message"), str):
                    detail = parsed["message"]
            except (json.JSONDecodeError, TypeError, ValueError):
                pass
            return {"ok": False, "error": f"Rejected by {label} API (HTTP {http_err.code}): {detail}"}
        except Exception as exc:
            return {"ok": False, "error": f"Unable to reach {label} API: {exc}"}
        return {"ok": False, "error": f"Unexpected response verifying {label} API key."}

    @staticmethod
    def build_messages(
        parts: List[Dict[str, Any]],
        system_instruction: str,
        include_search_field: bool = False,
    ) -> List[Dict[str, Any]]:
        json_appendix = build_json_contract_appendix(include_search=include_search_field)
        full_system = f"{system_instruction}\n\n{json_appendix}".strip() if system_instruction else json_appendix

        user_content: List[Dict[str, Any]] = []
        text_chunks: List[str] = []
        for part in parts:
            if not isinstance(part, dict):
                continue
            inline = part.get("inlineData")
            if isinstance(inline, dict):
                mime = str(inline.get("mimeType") or "image/jpeg")
                data = str(inline.get("data") or "").strip()
                if data and mime.startswith("image/"):
                    user_content.append({
                        "type": "image_url",
                        "image_url": {"url": f"data:{mime};base64,{data}"},
                    })
            elif "text" in part and part.get("text"):
                text_chunks.append(str(part["text"]))

        joined_text = "\n\n".join(text_chunks).strip()
        if user_content:
            if joined_text:
                user_content.append({"type": "text", "text": joined_text})
            user_payload: Any = user_content
        else:
            user_payload = joined_text

        return [
            {"role": "system", "content": full_system},
            {"role": "user", "content": user_payload},
        ]

    def call_answer_sync(
        self,
        provider_id: str,
        parts: List[Dict[str, Any]],
        system_instruction: str = "",
        include_search_field: bool = False,
        timeout_sec: float = 14.0,
    ) -> str:
        pid = normalize_provider_id(provider_id)
        spec = PROVIDER_SPECS.get(pid)
        if not spec or str(spec.get("apiType") or "") != "openai_compat":
            raise RuntimeError(f"Provider '{pid}' is not an OpenAI-compatible answer provider.")

        label = str(spec.get("label") or pid)
        api_key = self._get_key(pid).strip()
        if not api_key:
            raise RuntimeError(
                f"{label} API key missing. Open Decky Menu (•••) -> AI Setup to add your key."
            )

        host = str(spec.get("host") or "")
        chat_path = str(spec.get("chatPath") or "")
        model = str(spec.get("model") or "")
        extra_headers = spec.get("extraHeaders") if isinstance(spec.get("extraHeaders"), dict) else {}

        transport = self._get_transport(host)
        messages = self.build_messages(parts, system_instruction, include_search_field=include_search_field)
        payload: Dict[str, Any] = {
            "model": model,
            "messages": messages,
            "response_format": {"type": "json_object"},
            "temperature": 0.35,
            "max_tokens": 1400,
            "stream": True,
        }
        if pid == "openrouter":
            payload["reasoning"] = {"effort": "none", "exclude": True}

        last_err: Optional[Exception] = None
        for attempt in range(2):
            use_stream = attempt == 0
            attempt_payload = dict(payload)
            attempt_payload["stream"] = use_stream
            try:
                return transport.post_openai_request(
                    path=chat_path,
                    api_key=api_key,
                    payload=attempt_payload,
                    extra_headers=extra_headers,
                    provider_label=label,
                    first_byte_timeout_sec=float(timeout_sec or 14.0),
                    stream_cap_sec=max(float(timeout_sec or 14.0) * 1.5, 20.0),
                    expect_sse=use_stream,
                )
            except Exception as exc:
                last_err = exc
                msg = str(exc)
                if is_auth_error(msg):
                    raise RuntimeError(format_provider_error(msg, label)) from exc
                if attempt == 0:
                    should_retry, needs_backoff = adjust_compat_payload_for_retry(payload, msg)
                    if should_retry:
                        if needs_backoff:
                            time.sleep(0.25)
                        continue
                raise RuntimeError(format_provider_error(msg, label)) from exc

        raise RuntimeError(format_provider_error(str(last_err or f"{label} request failed"), label))
