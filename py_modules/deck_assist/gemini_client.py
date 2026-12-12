"""Zero-dependency Gemini REST client with cooldown tracking and adaptive SSE model hedging."""

import concurrent.futures
import secrets
import threading
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

from .config_loader import GEMINI_CONFIG
from .http_pool import PooledHttpsTransport, build_ssl_context
from .live_ws import ws_pack_frame, ws_read_message
from .prompting import (
    TIP_RESPONSE_SCHEMA,
    TIP_RESPONSE_WITH_SEARCH_SCHEMA,
    VOICE_RESPONSE_SCHEMA,
    VOICE_RESPONSE_WITH_SEARCH_SCHEMA,
    build_system_instruction,
    format_gemini_error,
    is_auth_error,
    is_quota_error,
    is_transient_error,
    normalize_profile_fields,
    normalize_tip,
    pick_preferred_error,
    strip_json_fences,
)
from .search_grounding import is_search_tool_rejection

_MODELS_CFG = GEMINI_CONFIG["models"]
_TIMEOUTS_CFG = GEMINI_CONFIG["timeouts"]


class GeminiClient:
    """Thread-safe Gemini API client with keep-alive pooling, SSE streaming & 429/503 hedging."""

    DEFAULT_MODELS: Tuple[str, ...] = tuple(_MODELS_CFG["assistant"])
    TRANSCRIBE_REST_MODELS: Tuple[str, ...] = tuple(_MODELS_CFG["transcribeRest"])

    def __init__(self, get_api_key_fn: Callable[[], str], logger: Any = None):
        self._get_api_key = get_api_key_fn
        self._logger = logger
        self._transport = PooledHttpsTransport()
        self.ssl_context = self._transport.ssl_context
        self._api_host = self._transport.api_host
        self._api_port = self._transport.api_port
        self._model_cooldown_until: Dict[str, float] = {}
        self._model_quota_until: Dict[str, float] = {}
        self._executor = concurrent.futures.ThreadPoolExecutor(
            max_workers=12, thread_name_prefix="gemini-http"
        )

    def close(self) -> None:
        self._transport.clear_idle()
        try:
            self._executor.shutdown(wait=False, cancel_futures=True)
        except Exception:
            pass

    def warm_https_connection(self) -> bool:
        return self._transport.warm()

    def clear_idle_connections(self) -> None:
        self._transport.clear_idle()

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

    def ordered_models(self, candidates: Tuple[str, ...]) -> List[str]:
        now = time.monotonic()
        self._prune_model_cooldowns(now)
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
            self._model_quota_until[model] = now + float(_TIMEOUTS_CFG["quotaCooldownSec"])
        elif is_transient_error(err_msg):
            self._model_cooldown_until[model] = now + float(_TIMEOUTS_CFG["transientCooldownSec"])

    def verify_api_key_sync(self, candidate: str) -> Dict[str, Any]:
        return self._transport.verify_api_key_sync(candidate)

    # Compatibility helpers delegated to transport
    @staticmethod
    def _extract_candidate_text(payload_obj: Dict[str, Any]) -> str:
        return PooledHttpsTransport.extract_candidate_text(payload_obj)

    @staticmethod
    def _flush_sse_event(event_lines: List[str], text_parts: List[str], state: Dict[str, Any]) -> None:
        PooledHttpsTransport.flush_sse_event(event_lines, text_parts, state)

    def _https_post_request(self, *args: Any, **kwargs: Any) -> str:
        return self._transport.post_request(*args, **kwargs)

    def _https_post_json(self, *args: Any, **kwargs: Any) -> Dict[str, Any]:
        return self._transport.post_json(*args, **kwargs)

    def call_single_model_once_with_meta(
        self,
        model: str,
        parts: List[Dict[str, Any]],
        system_instruction: str = "",
        json_mode: bool = False,
        response_schema: Optional[Dict[str, Any]] = None,
        timeout_sec: float = 9.5,
        stream_cap_sec: Optional[float] = None,
        use_sse: Optional[bool] = None,
        abort_event: Optional[threading.Event] = None,
        use_search: bool = False,
    ) -> Tuple[str, Dict[str, Any]]:
        api_key = self._get_api_key()
        if not api_key:
            raise RuntimeError("Gemini API key missing. Open Decky Menu (•••) -> Deck Assist to add your API key.")
        should_stream = (model != "gemini-3.5-transcribe") if use_sse is None else bool(use_sse)
        path = (
            f"/v1beta/models/{model}:streamGenerateContent?alt=sse"
            if should_stream
            else f"/v1beta/models/{model}:generateContent"
        )
        payload: Dict[str, Any] = {"contents": [{"role": "user", "parts": parts}]}
        if system_instruction:
            payload["systemInstruction"] = {"parts": [{"text": system_instruction}]}
        if use_search:
            payload["tools"] = [{"google_search": {}}]
        gen_cfg: Dict[str, Any] = {}
        # Gemini rejects responseMimeType/responseSchema when search tools are enabled.
        if json_mode and not use_search:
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
            return self._transport.post_request_with_meta(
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

    def call_single_model_once(
        self,
        model: str,
        parts: List[Dict[str, Any]],
        system_instruction: str = "",
        json_mode: bool = False,
        response_schema: Optional[Dict[str, Any]] = None,
        timeout_sec: float = 9.5,
        stream_cap_sec: Optional[float] = None,
        use_sse: Optional[bool] = None,
        abort_event: Optional[threading.Event] = None,
        use_search: bool = False,
    ) -> str:
        text_out, _meta = self.call_single_model_once_with_meta(
            model,
            parts,
            system_instruction=system_instruction,
            json_mode=json_mode,
            response_schema=response_schema,
            timeout_sec=timeout_sec,
            stream_cap_sec=stream_cap_sec,
            use_sse=use_sse,
            abort_event=abort_event,
            use_search=use_search,
        )
        return text_out

    def _race_models_staggered(
        self,
        ordered: List[str],
        parts: List[Dict[str, Any]],
        system_instruction: str,
        json_mode: bool,
        active_schema: Dict[str, Any],
        timeout_sec: float,
        stagger_sec: float,
        stream_cap_sec: Optional[float] = None,
        use_search: bool = False,
    ) -> Tuple[str, Dict[str, Any]]:
        abort_event = threading.Event()
        if len(ordered) <= 1:
            model = ordered[0]
            try:
                out = self.call_single_model_once_with_meta(
                    model,
                    parts,
                    system_instruction,
                    json_mode,
                    active_schema,
                    timeout_sec=timeout_sec,
                    stream_cap_sec=stream_cap_sec,
                    abort_event=abort_event,
                    use_search=use_search,
                )
                self.clear_model_cooldown(model)
                return out
            except Exception as exc:
                self.mark_model_cooldown(model, str(exc))
                raise

        errors: List[Exception] = []
        futures: Dict[concurrent.futures.Future, str] = {}
        first_model = ordered[0]
        futures[
            self._executor.submit(
                self.call_single_model_once_with_meta,
                first_model,
                parts,
                system_instruction,
                json_mode,
                active_schema,
                timeout_sec,
                stream_cap_sec,
                None,
                abort_event,
                use_search,
            )
        ] = first_model

        if stagger_sec <= 0.0:
            for m in ordered[1:]:
                futures[
                    self._executor.submit(
                        self.call_single_model_once_with_meta,
                        m,
                        parts,
                        system_instruction,
                        json_mode,
                        active_schema,
                        timeout_sec,
                        stream_cap_sec,
                        None,
                        abort_event,
                        use_search,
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
                    if not (use_search and (is_quota_error(msg) or is_search_tool_rejection(msg))):
                        self.mark_model_cooldown(first_model, msg)
                    errors.append(exc)
                    if self._logger is not None:
                        self._logger.warning(f"Model {first_model} failed ({msg}), switching immediately to fallback")
                    futures.pop(first_fut, None)
            for m in ordered[1:]:
                futures[
                    self._executor.submit(
                        self.call_single_model_once_with_meta,
                        m,
                        parts,
                        system_instruction,
                        json_mode,
                        active_schema,
                        timeout_sec,
                        stream_cap_sec,
                        None,
                        abort_event,
                        use_search,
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
                if not (use_search and (is_quota_error(msg) or is_search_tool_rejection(msg))):
                    self.mark_model_cooldown(model, msg)
                errors.append(exc)
                if self._logger is not None:
                    self._logger.warning(f"Model {model} failed ({msg})")
        abort_event.set()
        raise pick_preferred_error(errors)

    def call_model_with_meta_sync(
        self,
        parts: List[Dict[str, Any]],
        system_instruction: str = "",
        json_mode: bool = False,
        models: Tuple[str, ...] = DEFAULT_MODELS,
        response_schema: Optional[Dict[str, Any]] = None,
        timeout_sec: float = 9.5,
        use_search: bool = False,
    ) -> Tuple[str, Dict[str, Any]]:
        last_err: Optional[Exception] = None
        active_schema = response_schema or TIP_RESPONSE_SCHEMA
        started_at = time.monotonic()
        total_budget = float(_TIMEOUTS_CFG["totalBudgetSec"])
        saw_transient = False
        saw_all_quota = False
        base_first_byte = max(float(timeout_sec or _TIMEOUTS_CFG["firstByteTimeoutSec"]), 9.0)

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
                    use_search=use_search,
                )
            except Exception as exc:
                last_err = exc
                msg = str(exc)
                if is_auth_error(msg):
                    raise RuntimeError(format_gemini_error(msg))
                if use_search and (is_quota_error(msg) or is_search_tool_rejection(msg)):
                    break
                saw_transient = is_transient_error(msg)
                now_mono = time.monotonic()
                saw_all_quota = all(
                    self._model_quota_until.get(m, 0.0) > now_mono for m in models
                )

        if use_search and last_err is not None and (is_quota_error(str(last_err)) or is_search_tool_rejection(str(last_err))):
            raise last_err
        raise RuntimeError(format_gemini_error(str(last_err or "All Gemini models failed")))

    def call_model_sync(
        self,
        parts: List[Dict[str, Any]],
        system_instruction: str = "",
        json_mode: bool = False,
        models: Tuple[str, ...] = DEFAULT_MODELS,
        response_schema: Optional[Dict[str, Any]] = None,
        timeout_sec: float = 9.5,
        use_search: bool = False,
    ) -> str:
        text_out, _meta = self.call_model_with_meta_sync(
            parts,
            system_instruction=system_instruction,
            json_mode=json_mode,
            models=models,
            response_schema=response_schema,
            timeout_sec=timeout_sec,
            use_search=use_search,
        )
        return text_out


__all__ = [
    "GeminiClient",
    "TIP_RESPONSE_SCHEMA",
    "TIP_RESPONSE_WITH_SEARCH_SCHEMA",
    "VOICE_RESPONSE_SCHEMA",
    "VOICE_RESPONSE_WITH_SEARCH_SCHEMA",
    "build_ssl_context",
    "build_system_instruction",
    "format_gemini_error",
    "is_auth_error",
    "is_quota_error",
    "is_transient_error",
    "normalize_profile_fields",
    "normalize_tip",
    "pick_preferred_error",
    "strip_json_fences",
    "ws_pack_frame",
    "ws_read_message",
]
