"""Answer AI provider resolution, bidirectional OpenRouter <-> Gemini fallback, and warning logging."""

import asyncio
from typing import Any, Callable, Dict, Optional, Tuple

from .config_loader import get_provider_spec, normalize_provider_id
from .gemini_client import GeminiClient, is_auth_error
from .prompting import build_fallback_note, format_provider_error


def _log_debug(logger: Any, message: str) -> None:
    if logger is not None and hasattr(logger, "debug"):
        try:
            logger.debug(message)
        except (AttributeError, OSError, TypeError, ValueError):
            pass


def _log_warning(logger: Any, message: str) -> None:
    if logger is not None and hasattr(logger, "warning"):
        try:
            logger.warning(message)
        except (AttributeError, OSError, TypeError, ValueError):
            pass


def resolve_answer_provider(
    settings_data: Dict[str, Any],
    openai_compat: Optional[Any],
    explicit_provider: Optional[str] = None,
) -> str:
    pid = normalize_provider_id(
        explicit_provider or settings_data.get("active_answer_provider", "gemini")
    )
    if pid != "gemini" and openai_compat is not None:
        has_key_fn = getattr(openai_compat, "has_key", None)
        if callable(has_key_fn) and has_key_fn(pid):
            return pid
    return "gemini"


def has_gemini_key(gemini: Any, logger: Any = None) -> bool:
    get_key_fn = getattr(gemini, "_get_api_key", None)
    if callable(get_key_fn):
        try:
            return bool(str(get_key_fn() or "").strip())
        except Exception as exc:
            _log_debug(logger, f"Gemini key lookup failed during fallback check: {exc}")
            return False
    return gemini is not None


def resolve_fallback_provider(
    primary_provider: str,
    gemini: Any,
    openai_compat: Optional[Any],
    err_msg: str,
    logger: Any = None,
) -> Optional[str]:
    if primary_provider == "openrouter":
        return "gemini" if has_gemini_key(gemini, logger=logger) else None
    if primary_provider == "gemini":
        if is_auth_error(err_msg):
            return None
        if openai_compat is not None:
            has_key_fn = getattr(openai_compat, "has_key", None)
            if callable(has_key_fn) and has_key_fn("openrouter"):
                return "openrouter"
    return None


async def call_model_turn(
    gemini: Any,
    parts: list,
    sys_instr: str,
    json_mode: bool,
    schema: Optional[Dict[str, Any]],
    total_budget_sec: Optional[float],
    openai_compat: Optional[Any] = None,
    answer_provider: str = "gemini",
    include_search_field: bool = False,
) -> Tuple[str, Dict[str, Any]]:
    if answer_provider != "gemini" and openai_compat is not None:
        raw = await asyncio.to_thread(
            openai_compat.call_answer_sync,
            answer_provider,
            parts,
            sys_instr,
            include_search_field,
            float(total_budget_sec or 14.0),
        )
        return (raw, {"provider": answer_provider})

    with_meta = getattr(gemini, "call_model_with_meta_sync", None)
    if callable(with_meta):
        return await asyncio.to_thread(
            with_meta,
            parts,
            sys_instr,
            json_mode,
            GeminiClient.DEFAULT_MODELS,
            schema,
            total_budget_sec,
        )

    raw = await asyncio.to_thread(
        gemini.call_model_sync,
        parts,
        sys_instr,
        json_mode,
        GeminiClient.DEFAULT_MODELS,
        schema,
        total_budget_sec,
    )
    return (raw, {"provider": "gemini"})


async def call_model_turn_with_fallback(
    gemini: Any,
    parts: list,
    sys_instr: str,
    json_mode: bool,
    schema: Optional[Dict[str, Any]],
    total_budget_sec: Optional[float],
    openai_compat: Optional[Any] = None,
    answer_provider: str = "gemini",
    include_search_field: bool = False,
    on_status: Optional[Callable[[str], None]] = None,
    logger: Any = None,
) -> Tuple[str, Dict[str, Any]]:
    primary_label = str(get_provider_spec(answer_provider).get("shortLabel") or answer_provider)

    try:
        raw, meta = await call_model_turn(
            gemini,
            parts,
            sys_instr,
            json_mode,
            schema,
            total_budget_sec,
            openai_compat=openai_compat,
            answer_provider=answer_provider,
            include_search_field=include_search_field,
        )
        resolved_meta = dict(meta or {})
        resolved_meta["provider"] = answer_provider
        resolved_meta["provider_label"] = primary_label
        resolved_meta["fallback_note"] = ""
        return (raw, resolved_meta)
    except Exception as primary_exc:
        primary_msg = str(primary_exc)
        fallback_pid = resolve_fallback_provider(
            answer_provider,
            gemini,
            openai_compat,
            primary_msg,
            logger=logger,
        )
        if not fallback_pid:
            raise

        fallback_label = str(get_provider_spec(fallback_pid).get("shortLabel") or fallback_pid)
        _log_warning(
            logger,
            f"[provider] {primary_label} failed ({primary_msg}); falling back to {fallback_label}",
        )
        if on_status is not None:
            on_status(f"{primary_label} unavailable — falling back to {fallback_label}...")

        try:
            raw_fb, meta_fb = await call_model_turn(
                gemini,
                parts,
                sys_instr,
                json_mode,
                schema,
                total_budget_sec,
                openai_compat=openai_compat,
                answer_provider=fallback_pid,
                include_search_field=include_search_field,
            )
            resolved_meta = dict(meta_fb or {})
            resolved_meta["provider"] = fallback_pid
            resolved_meta["provider_label"] = fallback_label
            resolved_meta["fallback_note"] = build_fallback_note(
                answer_provider,
                fallback_pid,
                primary_msg,
            )
            return (raw_fb, resolved_meta)
        except Exception as fallback_exc:
            p_err = format_provider_error(primary_msg, primary_label)
            f_err = format_provider_error(str(fallback_exc), fallback_label)
            raise RuntimeError(f"{p_err} Fallback to {fallback_label} also failed: {f_err}") from fallback_exc
