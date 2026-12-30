"""Cold-path Q&A turn execution runners extracted from VoiceSessionController."""

import asyncio
from typing import Any, Callable, Dict, Optional, Tuple

from .gemini_client import (
    GeminiClient,
    TIP_RESPONSE_SCHEMA,
    format_gemini_error,
    is_auth_error,
)
from .prompting import format_provider_error
from .qa_pipeline import (
    escalate_search_from_existing_tip,
    prepare_audio_for_stt,
    run_text_qa_turn,
)
from .search_grounding import should_use_web_search
from .settings_store import ConversationHistory, SettingsStore
from .steam_context import SteamContextResolver


def _format_runner_error(exc: Exception, provider_label: str) -> str:
    raw_err = str(exc)
    return raw_err if "Fallback to " in raw_err else format_provider_error(raw_err, provider_label)


async def _resolve_turn_context_and_shot(
    *,
    steam: SteamContextResolver,
    settings: SettingsStore,
    decky_user: str,
    game_title: str,
    game_context_json: str,
    force_refresh: bool,
    capture_if_missing: bool,
    capture_timeout: float,
    consume_screen_fn: Callable[[], Tuple[str, str]],
    capture_screen_fn: Callable[..., Tuple[str, str]],
    logger: Any = None,
) -> Tuple[Dict[str, Any], bool, str, str]:
    ctx = await asyncio.to_thread(
        steam.resolve_game_context_sync, game_title, 0, game_context_json, force_refresh
    )
    vision_enabled = bool(settings.data.get("screen_vision_enabled", True))
    shot_b64, shot_mime = consume_screen_fn()
    if not vision_enabled:
        return (ctx, False, "", "")
    if capture_if_missing and not shot_b64:
        shot_b64, shot_mime = await asyncio.to_thread(
            capture_screen_fn, decky_user, capture_timeout, logger
        )
    return (ctx, vision_enabled, shot_b64, shot_mime)


async def finalize_multimodal_fallback(
    *,
    gemini: GeminiClient,
    settings_data: Dict[str, Any],
    history: ConversationHistory,
    openai_compat: Optional[Any],
    ctx: Dict[str, Any],
    cleaned_mm: str,
    tip_data_mm: Dict[str, Any],
    scene_context: str,
    shot_b64: str,
    shot_mime: str,
    vision_enabled: bool,
    allow_screen_retry: bool,
    active_pid: str,
    on_status: Optional[Callable[[str], None]] = None,
    on_record_retry_transcript: Optional[Callable[[str], None]] = None,
    logger: Any = None,
) -> Tuple[Optional[Dict[str, Any]], bool]:
    """Unify provider re-routing and detectedSubject-aware search escalation for multimodal turns."""
    if active_pid != "gemini" and cleaned_mm:
        if on_record_retry_transcript is not None:
            on_record_retry_transcript(cleaned_mm)
        tip_data_routed, needs_retry_routed = await run_text_qa_turn(
            gemini=gemini, settings_data=settings_data, history=history, ctx=ctx,
            question_text=cleaned_mm, scene_context=scene_context, shot_b64=shot_b64,
            shot_mime=shot_mime, vision_enabled=vision_enabled, allow_screen_retry=allow_screen_retry,
            schema=TIP_RESPONSE_SCHEMA, total_budget_sec=16.0, on_status=on_status,
            openai_compat=openai_compat, answer_provider=active_pid, logger=logger,
        )
        return (None, True) if needs_retry_routed else (tip_data_routed, False)

    search_enabled = bool(settings_data.get("search_grounding_enabled", True))
    detected_subject_mm = str(tip_data_mm.get("detectedSubject") or "").strip()
    effective_is_game = bool(ctx["is_game"]) or bool(detected_subject_mm)
    should_escalate = (
        search_enabled
        and bool(cleaned_mm)
        and (
            bool(tip_data_mm.get("needsWebSearch"))
            or should_use_web_search(cleaned_mm, is_game=effective_is_game, search_enabled=True)
        )
    )
    if not should_escalate:
        return (tip_data_mm, False)

    if on_record_retry_transcript is not None:
        on_record_retry_transcript(cleaned_mm)
    escalated = await escalate_search_from_existing_tip(
        gemini=gemini, settings_data=settings_data, history=history, ctx=ctx,
        question_text=cleaned_mm, existing_tip=tip_data_mm, scene_context=scene_context,
        shot_b64=shot_b64, shot_mime=shot_mime, vision_enabled=vision_enabled,
        schema=TIP_RESPONSE_SCHEMA, total_budget_sec=16.0, prefer_game_news=effective_is_game,
        on_status=on_status, openai_compat=openai_compat, answer_provider=active_pid, logger=logger,
    )
    return (escalated, False)


async def execute_text_assist(
    *,
    settings: SettingsStore,
    gemini: GeminiClient,
    steam: SteamContextResolver,
    history: ConversationHistory,
    openai_compat: Optional[Any],
    decky_user: str,
    active_pid: str,
    provider_label: str,
    prompt: str,
    game_title: str,
    scene_context: str,
    game_context_json: str,
    consume_screen_fn: Callable[[], Tuple[str, str]],
    capture_screen_fn: Callable[..., Tuple[str, str]],
    on_success_fn: Callable[[Dict[str, Any]], None],
    on_error_fn: Callable[[str], None],
    logger: Any = None,
) -> Dict[str, Any]:
    """Run direct text-prompt Q&A against the active Answer AI provider."""
    if active_pid == "gemini" and not settings.get_api_key("gemini"):
        return {"error": "Gemini Voice key not set. Open AI Setup below to add your key."}

    try:
        ctx = await asyncio.to_thread(
            steam.resolve_game_context_sync, game_title, 0, game_context_json, True
        )
        vision_enabled = bool(settings.data.get("screen_vision_enabled", True))
        shot_b64, shot_mime = consume_screen_fn()
        if not vision_enabled:
            shot_b64, shot_mime = ("", "")
        elif not shot_b64:
            shot_b64, shot_mime = await asyncio.to_thread(
                capture_screen_fn, decky_user, 2.4, logger
            )

        tip_data, _ = await run_text_qa_turn(
            gemini=gemini,
            settings_data=settings.data,
            history=history,
            ctx=ctx,
            question_text=prompt,
            scene_context=scene_context,
            shot_b64=shot_b64,
            shot_mime=shot_mime,
            vision_enabled=vision_enabled,
            allow_screen_retry=False,
            schema=None,
            total_budget_sec=None,
            question_prefix="Player question",
            openai_compat=openai_compat,
            answer_provider=active_pid,
            logger=logger,
        )
        on_success_fn(tip_data)
        return {"ok": True, "tipData": tip_data}
    except Exception as exc:
        raw_err = str(exc)
        err_msg = (
            raw_err if "Fallback to " in raw_err else format_provider_error(raw_err, provider_label)
        )
        if logger is not None:
            logger.error(f"Assistant error ({provider_label}): {exc}")
        on_error_fn(err_msg)
        return {"error": err_msg}


async def _complete_from_audio(
    *,
    gemini: GeminiClient,
    settings: SettingsStore,
    history: ConversationHistory,
    openai_compat: Optional[Any],
    ctx: Dict[str, Any],
    retry_payload: Any,
    pending_audio_b64: str,
    pending_audio_mime: str,
    active_pid: str,
    scene_context: str,
    shot_b64: str,
    shot_mime: str,
    vision_enabled: bool,
    allow_screen_retry: bool,
    multimodal_turn_fn: Callable[..., Any],
    on_status_fn: Callable[[str], None],
    on_clear_status_fn: Callable[[], None],
    on_tip_success_fn: Callable[[Dict[str, Any], str], None],
    on_record_error_fn: Callable[..., Dict[str, Any]],
    logger: Any = None,
) -> Dict[str, Any]:
    if not pending_audio_b64:
        return on_record_error_fn("No spoken question available. Please try asking again.")
    retry_payload.audio_b64 = pending_audio_b64
    retry_payload.audio_mime = pending_audio_mime or "audio/wav"
    retry_payload.is_game = bool(ctx["is_game"])

    tip_data_mm, cleaned_mm, needs_retry = await multimodal_turn_fn(
        gemini=gemini, settings_data=settings.data, history=history, ctx=ctx,
        audio_b64=pending_audio_b64, audio_mime=retry_payload.audio_mime,
        scene_context=scene_context, shot_b64=shot_b64, shot_mime=shot_mime,
        vision_enabled=vision_enabled, allow_screen_retry=allow_screen_retry,
    )
    if tip_data_mm is None:
        return on_record_error_fn("No clear speech detected. Speak closer to the mic or raise sensitivity.", clear_retry=True)
    if needs_retry:
        retry_payload.transcript = cleaned_mm
        on_clear_status_fn()
        return {"ok": True, "needs_screen_retry": True, "transcript": cleaned_mm}

    final_tip, needs_retry_mm = await finalize_multimodal_fallback(
        gemini=gemini, settings_data=settings.data, history=history, openai_compat=openai_compat,
        ctx=ctx, cleaned_mm=cleaned_mm, tip_data_mm=tip_data_mm, scene_context=scene_context,
        shot_b64=shot_b64, shot_mime=shot_mime, vision_enabled=vision_enabled,
        allow_screen_retry=allow_screen_retry, active_pid=active_pid, on_status=on_status_fn,
        on_record_retry_transcript=lambda tx: setattr(retry_payload, "transcript", tx), logger=logger,
    )
    if needs_retry_mm or final_tip is None:
        on_clear_status_fn()
        return {"ok": True, "needs_screen_retry": True, "transcript": cleaned_mm}
    retry_payload.clear()
    on_tip_success_fn(final_tip, cleaned_mm)
    return {"ok": True, "transcript": cleaned_mm, "tipData": final_tip}


async def execute_complete_voice_assist(
    *,
    settings: SettingsStore,
    gemini: GeminiClient,
    steam: SteamContextResolver,
    history: ConversationHistory,
    openai_compat: Optional[Any],
    decky_user: str,
    retry_payload: Any,
    pending_audio_b64: str,
    pending_audio_mime: str,
    active_pid: str,
    provider_label: str,
    transcript: str,
    game_title: str,
    scene_context: str,
    game_context_json: str,
    force_vision: bool,
    allow_screen_retry: bool,
    consume_screen_fn: Callable[[], Tuple[str, str]],
    capture_screen_fn: Callable[..., Tuple[str, str]],
    multimodal_turn_fn: Callable[..., Any],
    on_status_fn: Callable[[str], None],
    on_clear_status_fn: Callable[[], None],
    on_clear_pending_audio_fn: Callable[[], None],
    on_tip_success_fn: Callable[[Dict[str, Any], str], None],
    on_record_error_fn: Callable[..., Dict[str, Any]],
    logger: Any = None,
) -> Dict[str, Any]:
    """Run Stage 2 voice Q&A from a resolved transcript or pending multimodal audio clip."""
    try:
        ctx, vision_enabled, shot_b64, shot_mime = await _resolve_turn_context_and_shot(
            steam=steam, settings=settings, decky_user=decky_user, game_title=game_title,
            game_context_json=game_context_json, force_refresh=not bool(game_context_json),
            capture_if_missing=force_vision, capture_timeout=1.5,
            consume_screen_fn=consume_screen_fn, capture_screen_fn=capture_screen_fn, logger=logger,
        )
        on_status_fn(f"Fetching {provider_label} response...")
        cleaned = str(transcript or "").strip().strip('"').strip("'")
        on_clear_pending_audio_fn()

        if cleaned:
            retry_payload.transcript = cleaned
            retry_payload.is_game = bool(ctx["is_game"])
            tip_data, needs_retry = await run_text_qa_turn(
                gemini=gemini, settings_data=settings.data, history=history, ctx=ctx,
                question_text=cleaned, scene_context=scene_context, shot_b64=shot_b64,
                shot_mime=shot_mime, vision_enabled=vision_enabled, allow_screen_retry=allow_screen_retry,
                schema=TIP_RESPONSE_SCHEMA, total_budget_sec=16.0, on_status=on_status_fn,
                openai_compat=openai_compat, answer_provider=active_pid, logger=logger,
            )
            if needs_retry:
                on_clear_status_fn()
                return {"ok": True, "needs_screen_retry": True, "transcript": cleaned}
            retry_payload.clear()
            on_tip_success_fn(tip_data, cleaned)
            return {"ok": True, "transcript": cleaned, "tipData": tip_data}

        return await _complete_from_audio(
            gemini=gemini, settings=settings, history=history, openai_compat=openai_compat,
            ctx=ctx, retry_payload=retry_payload, pending_audio_b64=pending_audio_b64,
            pending_audio_mime=pending_audio_mime, active_pid=active_pid, scene_context=scene_context,
            shot_b64=shot_b64, shot_mime=shot_mime, vision_enabled=vision_enabled,
            allow_screen_retry=allow_screen_retry, multimodal_turn_fn=multimodal_turn_fn,
            on_status_fn=on_status_fn, on_clear_status_fn=on_clear_status_fn,
            on_tip_success_fn=on_tip_success_fn, on_record_error_fn=on_record_error_fn, logger=logger,
        )
    except Exception as exc:
        if logger is not None:
            logger.error(f"Complete voice assist error ({provider_label}): {exc}")
        return on_record_error_fn(_format_runner_error(exc, provider_label))
    finally:
        on_clear_pending_audio_fn()
        on_clear_status_fn()


async def _transcribe_assist_multimodal(
    *,
    gemini: GeminiClient,
    settings: SettingsStore,
    history: ConversationHistory,
    openai_compat: Optional[Any],
    ctx: Dict[str, Any],
    audio_b64: str,
    mime_type: str,
    scene_context: str,
    shot_b64: str,
    shot_mime: str,
    vision_enabled: bool,
    active_pid: str,
    transcribe_err: Optional[Exception],
    multimodal_turn_fn: Callable[..., Any],
    on_tip_success_fn: Callable[[Dict[str, Any], str], None],
    on_record_error_fn: Callable[..., Dict[str, Any]],
    logger: Any = None,
) -> Dict[str, Any]:
    try:
        tip_data_mm, cleaned_mm, _ = await multimodal_turn_fn(
            gemini=gemini, settings_data=settings.data, history=history, ctx=ctx,
            audio_b64=audio_b64, audio_mime=mime_type, scene_context=scene_context,
            shot_b64=shot_b64, shot_mime=shot_mime, vision_enabled=vision_enabled, allow_screen_retry=False,
        )
    except Exception as exc:
        if transcribe_err and is_auth_error(str(transcribe_err)):
            return {"error": on_record_error_fn(format_gemini_error(str(transcribe_err)))["error"]}
        raise exc
    if tip_data_mm is None:
        return {"error": on_record_error_fn("No clear speech detected. Speak closer to the mic or raise sensitivity.")["error"]}
    final_tip, _ = await finalize_multimodal_fallback(
        gemini=gemini, settings_data=settings.data, history=history, openai_compat=openai_compat,
        ctx=ctx, cleaned_mm=cleaned_mm, tip_data_mm=tip_data_mm, scene_context=scene_context,
        shot_b64=shot_b64, shot_mime=shot_mime, vision_enabled=vision_enabled,
        allow_screen_retry=False, active_pid=active_pid, logger=logger,
    )
    assert final_tip is not None
    on_tip_success_fn(final_tip, cleaned_mm)
    return {"ok": True, "transcript": cleaned_mm, "tipData": final_tip}


async def execute_transcribe_and_assist(
    *,
    settings: SettingsStore,
    gemini: GeminiClient,
    steam: SteamContextResolver,
    history: ConversationHistory,
    openai_compat: Optional[Any],
    decky_user: str,
    active_pid: str,
    provider_label: str,
    audio_b64: str,
    mime_type: str,
    game_title: str,
    scene_context: str,
    game_context_json: str,
    consume_screen_fn: Callable[[], Tuple[str, str]],
    clear_screen_fn: Callable[[], None],
    capture_screen_fn: Callable[..., Tuple[str, str]],
    transcribe_fn: Callable[..., Any],
    multimodal_turn_fn: Callable[..., Any],
    on_prep_error_fn: Callable[[str], None],
    on_tip_success_fn: Callable[[Dict[str, Any], str], None],
    on_record_error_fn: Callable[..., Dict[str, Any]],
    logger: Any = None,
) -> Dict[str, Any]:
    """Run single-shot audio transcription followed by Q&A or multimodal fallback."""
    try:
        audio_b64, prep_err = prepare_audio_for_stt(
            audio_b64, mime_type, "", settings.get_mic_sensitivity(),
            gate_threshold=settings.get_gate_threshold(), enforce_gate=True,
        )
        if prep_err:
            clear_screen_fn()
            on_prep_error_fn(prep_err)
            return {"error": prep_err}

        ctx, vision_enabled, shot_b64, shot_mime = await _resolve_turn_context_and_shot(
            steam=steam, settings=settings, decky_user=decky_user, game_title=game_title,
            game_context_json=game_context_json, force_refresh=True,
            capture_if_missing=True, capture_timeout=2.4,
            consume_screen_fn=consume_screen_fn, capture_screen_fn=capture_screen_fn, logger=logger,
        )
        transcribe_ok, cleaned, transcribe_err, auth_err = await transcribe_fn(
            gemini, audio_b64, mime_type, "", allow_retries=False, logger=logger
        )
        if auth_err:
            return {"error": on_record_error_fn(auth_err)["error"]}

        if transcribe_ok:
            if not cleaned or "[inaudible]" in cleaned.lower() or len(cleaned) < 2:
                return {"error": on_record_error_fn("No clear speech detected. Speak closer to the mic or raise sensitivity.")["error"]}
            tip_data, _ = await run_text_qa_turn(
                gemini=gemini, settings_data=settings.data, history=history, ctx=ctx,
                question_text=cleaned, scene_context=scene_context, shot_b64=shot_b64,
                shot_mime=shot_mime, vision_enabled=vision_enabled, allow_screen_retry=False,
                schema=TIP_RESPONSE_SCHEMA, total_budget_sec=16.0, openai_compat=openai_compat,
                answer_provider=active_pid, logger=logger,
            )
            on_tip_success_fn(tip_data, cleaned)
            return {"ok": True, "transcript": cleaned, "tipData": tip_data}

        return await _transcribe_assist_multimodal(
            gemini=gemini, settings=settings, history=history, openai_compat=openai_compat,
            ctx=ctx, audio_b64=audio_b64, mime_type=mime_type, scene_context=scene_context,
            shot_b64=shot_b64, shot_mime=shot_mime, vision_enabled=vision_enabled,
            active_pid=active_pid, transcribe_err=transcribe_err, multimodal_turn_fn=multimodal_turn_fn,
            on_tip_success_fn=on_tip_success_fn, on_record_error_fn=on_record_error_fn, logger=logger,
        )
    except Exception as exc:
        if logger is not None:
            logger.error(f"Voice assist error ({provider_label}): {exc}")
        return {"error": on_record_error_fn(_format_runner_error(exc, provider_label))["error"]}
