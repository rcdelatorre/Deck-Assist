"""Voice transcription, multi-provider Q&A routing with bidirectional fallback, and Stage 1/2 grounding."""

import asyncio
import base64
import secrets
from dataclasses import dataclass
from typing import Any, Callable, Dict, Optional, Tuple

from .audio_dsp import (
    apply_mic_sensitivity_gain,
    clean_transcript_text,
    extract_pcm_from_audio_bytes,
    has_speech_in_pcm,
    pcm16_to_wav,
)
from .config_loader import GEMINI_CONFIG, get_provider_spec, normalize_provider_id
from .entity_extraction import (
    build_subject_grounded_question,
    has_explicit_query_subject,
    normalize_for_match,
    sanitize_detected_subject,
    should_defer_search_for_vision,
)
from .gemini_client import (
    GeminiClient,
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
)
from .prompting import build_fallback_note, format_provider_error
from .screen_vision import should_capture_vision
from .search_grounding import (
    extract_json_object,
    gather_free_live_context,
    is_search_stub_tip,
    should_use_web_search,
)
from .settings_store import ConversationHistory

UNVERIFIED_SEARCH_NOTE = (
    "Live web lookup couldn't verify current data — answer may reflect older training knowledge."
)


def prepare_audio_for_stt(
    audio_b64: str,
    mime_type: str,
    live_hint: str,
    mic_sensitivity: int,
    gate_threshold: int = 2,
    enforce_gate: bool = False,
) -> Tuple[str, str]:
    """Validate audio speech gate and apply mic sensitivity gain boost."""
    audio_bytes = base64.b64decode(audio_b64)
    if mime_type == "audio/wav" and len(audio_bytes) > 46:
        pcm_part = extract_pcm_from_audio_bytes(audio_bytes)
        effective_gate = gate_threshold if enforce_gate else 2
        has_speech, max_lvl, gate = has_speech_in_pcm(pcm_part, effective_gate)
        if not has_speech and (enforce_gate or not clean_transcript_text(live_hint)):
            if enforce_gate:
                return (
                    "",
                    f"Audio stayed below your {gate}% sensitivity gate ({max_lvl}% peak). Raise Mic Sensitivity or speak closer.",
                )
            return (
                "",
                f"No microphone audio detected ({max_lvl}% peak). Check SteamOS mic input or raise Mic Sensitivity.",
            )
        boosted_pcm = apply_mic_sensitivity_gain(pcm_part, mic_sensitivity)
        if boosted_pcm is not pcm_part:
            audio_b64 = base64.b64encode(pcm16_to_wav(boosted_pcm, 16000)).decode("ascii")
    return (audio_b64, "")


async def transcribe_audio_clip(
    gemini: GeminiClient,
    audio_b64: str,
    mime_type: str,
    live_hint: str = "",
    allow_retries: bool = True,
    logger: Any = None,
) -> Tuple[bool, str, Optional[Exception], Optional[str]]:
    """Run Gemini STT transcription with live-hint polish timeout, retries, and secondary model fallback."""
    audio_part = {"inlineData": {"mimeType": mime_type, "data": audio_b64}}
    clean_hint = clean_transcript_text(live_hint)
    models = tuple(GeminiClient.TRANSCRIBE_REST_MODELS)
    primary_stt = models[0]
    cleaned = ""
    transcribe_err: Optional[Exception] = None
    stt_prompt = {
        "text": 'Transcribe this spoken audio verbatim. Output only the spoken words, or "[inaudible]" if silent or non-speech.'
    }

    if allow_retries:
        stt_delays: Tuple[float, ...] = (0.0,) if len(clean_hint) >= 2 else (0.0, 0.25, 0.65)
        stt_timeout = float(GEMINI_CONFIG["timeouts"]["sttPolishCapSec"]) if len(clean_hint) >= 2 else 6.5
    else:
        stt_delays = (0.0,)
        stt_timeout = 9.0

    if not gemini.is_model_on_cooldown(primary_stt):
        for attempt, delay_sec in enumerate(stt_delays):
            if attempt > 0:
                await asyncio.sleep(delay_sec + (secrets.randbelow(120) / 1000.0))
            try:
                t_raw = await asyncio.to_thread(
                    gemini.call_single_model_once,
                    primary_stt,
                    [audio_part, stt_prompt],
                    "",
                    False,
                    None,
                    stt_timeout,
                )
                gemini.clear_model_cooldown(primary_stt)
                cleaned = str(t_raw or "").strip().strip('"').strip("'")
                return (True, cleaned, None, None)
            except Exception as exc:
                transcribe_err = exc
                msg = str(exc)
                if is_auth_error(msg):
                    return (False, "", exc, format_gemini_error(msg))
                gemini.mark_model_cooldown(primary_stt, msg)
                if logger is not None:
                    if allow_retries:
                        logger.warning(f"{primary_stt} attempt {attempt + 1} failed ({msg})")
                    else:
                        logger.warning(f"{primary_stt} failed ({msg}), trying fallback STT")
                if not allow_retries or is_quota_error(msg) or not is_transient_error(msg):
                    break

    # Mirror Web Preview fallback across remaining REST transcribe models when no live hint exists
    if not clean_hint or not allow_retries:
        for fallback_model in models[1:]:
            if gemini.is_model_on_cooldown(fallback_model):
                continue
            try:
                t_raw = await asyncio.to_thread(
                    gemini.call_single_model_once,
                    fallback_model,
                    [audio_part, stt_prompt],
                    "",
                    False,
                    None,
                    5.5,
                )
                gemini.clear_model_cooldown(fallback_model)
                cleaned = str(t_raw or "").strip().strip('"').strip("'")
                return (True, cleaned, None, None)
            except Exception as exc:
                transcribe_err = exc
                msg = str(exc)
                if is_auth_error(msg):
                    return (False, "", exc, format_gemini_error(msg))
                gemini.mark_model_cooldown(fallback_model, msg)
                if logger is not None:
                    logger.warning(f"Fallback STT {fallback_model} failed ({msg})")

    return (False, cleaned, transcribe_err, None)


def extract_transcript_from_voice_json(raw: str) -> str:
    parsed = extract_json_object(raw)
    if isinstance(parsed, dict):
        return str(parsed.get("transcript") or "").strip().strip('"').strip("'")
    return ""


def _resolve_answer_provider(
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


def _has_gemini_key(gemini: Any) -> bool:
    get_key_fn = getattr(gemini, "_get_api_key", None)
    if callable(get_key_fn):
        try:
            return bool(str(get_key_fn() or "").strip())
        except Exception:
            return False
    return gemini is not None


def _resolve_fallback_provider(
    primary_provider: str,
    gemini: Any,
    openai_compat: Optional[Any],
    err_msg: str,
) -> Optional[str]:
    if primary_provider == "openrouter":
        return "gemini" if _has_gemini_key(gemini) else None
    if primary_provider == "gemini":
        if is_auth_error(err_msg):
            return None
        if openai_compat is not None:
            has_key_fn = getattr(openai_compat, "has_key", None)
            if callable(has_key_fn) and has_key_fn("openrouter"):
                return "openrouter"
    return None


async def _call_model_turn(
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


async def _call_model_turn_with_fallback(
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
) -> Tuple[str, Dict[str, Any]]:
    primary_label = str(get_provider_spec(answer_provider).get("shortLabel") or answer_provider)

    try:
        raw, meta = await _call_model_turn(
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
        fallback_pid = _resolve_fallback_provider(answer_provider, gemini, openai_compat, primary_msg)
        if not fallback_pid:
            raise

        fallback_label = str(get_provider_spec(fallback_pid).get("shortLabel") or fallback_pid)
        if on_status is not None:
            on_status(f"{primary_label} unavailable — falling back to {fallback_label}...")

        try:
            raw_fb, meta_fb = await _call_model_turn(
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
            resolved_meta["fallback_note"] = build_fallback_note(answer_provider, fallback_pid, primary_msg)
            return (raw_fb, resolved_meta)
        except Exception as fallback_exc:
            p_err = format_provider_error(primary_msg, primary_label)
            f_err = format_provider_error(str(fallback_exc), fallback_label)
            raise RuntimeError(f"{p_err} Fallback to {fallback_label} also failed: {f_err}") from fallback_exc


async def _fetch_live_context_for_turn(
    ctx: Dict[str, Any],
    question_text: str,
    escalate_game_news: bool = False,
    on_status: Optional[Callable[[str], None]] = None,
    detected_subject: str = "",
) -> Dict[str, Any]:
    clean_subject = sanitize_detected_subject(detected_subject)
    effective_title = clean_subject or str(ctx["title"])
    effective_is_game = True if clean_subject else bool(ctx["is_game"])
    effective_question = (
        build_subject_grounded_question(question_text, clean_subject)
        if clean_subject
        else question_text
    )
    active_app_id = int(ctx.get("appid") or ctx.get("appId") or 0)
    if clean_subject and normalize_for_match(clean_subject) != normalize_for_match(str(ctx.get("title") or "")):
        active_app_id = 0
    if on_status is not None:
        if clean_subject:
            on_status(f'Checking live info for "{clean_subject}"...')
        else:
            on_status("Checking Steam, ProtonDB & public web APIs...")
    kwargs = {"prefer_game_news": True} if escalate_game_news else {}
    return await asyncio.to_thread(
        gather_free_live_context,
        effective_question,
        effective_title,
        active_app_id,
        effective_is_game,
        **kwargs,
    )


@dataclass(frozen=True)
class _TextPassContext:
    """Shared per-turn parameters forwarded across text Q&A passes and search escalations."""

    gemini: GeminiClient
    settings_data: Dict[str, Any]
    history: ConversationHistory
    ctx: Dict[str, Any]
    question_text: str
    scene_context: str = ""
    shot_b64: str = ""
    shot_mime: str = ""
    vision_enabled: bool = True
    schema: Optional[Dict[str, Any]] = None
    total_budget_sec: Optional[float] = None
    question_prefix: str = "Spoken player question"
    openai_compat: Optional[Any] = None
    answer_provider: Optional[str] = None
    on_status: Optional[Callable[[str], None]] = None


async def _run_text_pass(
    pass_ctx: _TextPassContext,
    *,
    can_retry_screen: bool = False,
    allow_retry_flag: bool = False,
    live_ctx: Optional[Dict[str, Any]] = None,
    search_unavailable: bool = False,
    search_note: str = "",
    visual_subject: str = "",
) -> Dict[str, Any]:
    resolved_title = pass_ctx.ctx["title"]
    is_game = bool(pass_ctx.ctx["is_game"])
    clean_subject = sanitize_detected_subject(visual_subject)
    profile = pass_ctx.settings_data.get("account_profile", {})
    normalize_profile_fields(profile)
    spoiler = profile.get("spoiler_policy", "balanced")
    style = profile.get("assistant_style", "concise")

    has_vision = bool(pass_ctx.shot_b64 and pass_ctx.vision_enabled)
    image_part = (
        {"inlineData": {"mimeType": pass_ctx.shot_mime or "image/jpeg", "data": pass_ctx.shot_b64}}
        if has_vision
        else None
    )

    history_block = pass_ctx.history.format_block()
    subject_line = f'Visually identified subject on screen: "{clean_subject}"' if clean_subject else ""
    text_prompt = "\n\n".join(
        part
        for part in (
            history_block,
            f'{pass_ctx.question_prefix}: "{pass_ctx.question_text}"',
            subject_line,
            f"Answer directly (Spoiler Policy: {spoiler}, Style: {style}).",
        )
        if part
    )
    context_block = str((live_ctx or {}).get("contextBlock") or "").strip()
    sources = list((live_ctx or {}).get("sources") or [])[:3]
    has_live = bool(context_block)

    prompt_text = f"{text_prompt}\n\n{context_block}" if context_block else text_prompt
    parts = [image_part, {"text": prompt_text}] if image_part else [{"text": prompt_text}]

    lacks_explicit_subject = not has_explicit_query_subject(
        pass_ctx.question_text,
        resolved_title,
        is_game=is_game,
    )
    sys_instr = build_system_instruction(
        pass_ctx.settings_data,
        resolved_title,
        pass_ctx.scene_context,
        is_game=is_game,
        game_ctx=pass_ctx.ctx,
        has_vision=has_vision,
        allow_screen_retry=can_retry_screen and (not has_live or lacks_explicit_subject),
        allow_search_retry=allow_retry_flag,
        has_live_context=has_live,
        search_unavailable=search_unavailable and not has_live,
    )
    if allow_retry_flag and (pass_ctx.schema is None or pass_ctx.schema is TIP_RESPONSE_SCHEMA):
        active_schema = TIP_RESPONSE_WITH_SEARCH_SCHEMA
    else:
        active_schema = pass_ctx.schema or TIP_RESPONSE_SCHEMA

    resolved_provider = _resolve_answer_provider(
        pass_ctx.settings_data,
        pass_ctx.openai_compat,
        pass_ctx.answer_provider,
    )
    if pass_ctx.on_status is not None:
        provider_label = str(get_provider_spec(resolved_provider).get("shortLabel") or resolved_provider)
        pass_ctx.on_status(f"Fetching {provider_label} response...")

    raw_out, turn_meta = await _call_model_turn_with_fallback(
        pass_ctx.gemini,
        parts,
        sys_instr,
        True,
        active_schema,
        pass_ctx.total_budget_sec,
        openai_compat=pass_ctx.openai_compat,
        answer_provider=resolved_provider,
        include_search_field=bool(allow_retry_flag),
        on_status=pass_ctx.on_status,
    )
    return normalize_tip(
        raw_out,
        resolved_title,
        is_game=is_game,
        used_vision=has_vision,
        used_search=has_live,
        search_sources=sources,
        search_note="" if has_live else search_note,
        provider_id=str(turn_meta.get("provider") or resolved_provider),
        provider_label=str(
            turn_meta.get("provider_label") or get_provider_spec(resolved_provider).get("shortLabel") or "Gemini"
        ),
        fallback_note=str(turn_meta.get("fallback_note") or ""),
    )


async def escalate_search_from_existing_tip(
    gemini: GeminiClient,
    settings_data: Dict[str, Any],
    history: ConversationHistory,
    ctx: Dict[str, Any],
    question_text: str,
    existing_tip: Dict[str, Any],
    scene_context: str = "",
    shot_b64: str = "",
    shot_mime: str = "",
    vision_enabled: bool = True,
    schema: Optional[Dict[str, Any]] = None,
    total_budget_sec: Optional[float] = None,
    question_prefix: str = "Spoken player question",
    prefer_game_news: bool = False,
    on_status: Optional[Callable[[str], None]] = None,
    record_history: bool = True,
    openai_compat: Optional[Any] = None,
    answer_provider: Optional[str] = None,
) -> Dict[str, Any]:
    """Escalate an already-generated tip through free live APIs, disclosing cleanly if lookup fails."""
    pass_ctx = _TextPassContext(
        gemini=gemini,
        settings_data=settings_data,
        history=history,
        ctx=ctx,
        question_text=question_text,
        scene_context=scene_context,
        shot_b64=shot_b64,
        shot_mime=shot_mime,
        vision_enabled=vision_enabled,
        schema=schema,
        total_budget_sec=total_budget_sec,
        question_prefix=question_prefix,
        openai_compat=openai_compat,
        answer_provider=answer_provider,
        on_status=on_status,
    )
    return await _escalate_search_with_ctx(
        pass_ctx,
        existing_tip,
        prefer_game_news=prefer_game_news,
        record_history=record_history,
    )


async def _escalate_search_with_ctx(
    pass_ctx: _TextPassContext,
    existing_tip: Dict[str, Any],
    *,
    prefer_game_news: bool = False,
    record_history: bool = True,
) -> Dict[str, Any]:
    detected_subject = sanitize_detected_subject(existing_tip.get("detectedSubject", ""))
    effective_prefer_news = bool(prefer_game_news or detected_subject)
    live_ctx = await _fetch_live_context_for_turn(
        pass_ctx.ctx,
        pass_ctx.question_text,
        escalate_game_news=effective_prefer_news,
        on_status=pass_ctx.on_status,
        detected_subject=detected_subject,
    )
    has_live = bool(str(live_ctx.get("contextBlock") or "").strip())
    if has_live:
        tip_out = await _run_text_pass(
            pass_ctx,
            live_ctx=live_ctx,
            visual_subject=detected_subject,
        )
    elif is_search_stub_tip(str(existing_tip.get("tip") or "")):
        tip_out = await _run_text_pass(
            pass_ctx,
            search_unavailable=True,
            search_note=UNVERIFIED_SEARCH_NOTE,
            visual_subject=detected_subject,
        )
    else:
        tip_out = dict(existing_tip)
        tip_out["needsWebSearch"] = False
        if not tip_out.get("searchNote"):
            tip_out["searchNote"] = UNVERIFIED_SEARCH_NOTE

    if detected_subject and not tip_out.get("detectedSubject"):
        tip_out["detectedSubject"] = detected_subject

    if record_history:
        pass_ctx.history.record(
            pass_ctx.ctx["title"],
            pass_ctx.question_text,
            tip_out["tip"],
            tip_out["contextScope"],
        )
    return tip_out


async def run_text_qa_turn(
    gemini: GeminiClient,
    settings_data: Dict[str, Any],
    history: ConversationHistory,
    ctx: Dict[str, Any],
    question_text: str,
    scene_context: str = "",
    shot_b64: str = "",
    shot_mime: str = "",
    vision_enabled: bool = True,
    allow_screen_retry: bool = False,
    schema: Optional[Dict[str, Any]] = None,
    total_budget_sec: Optional[float] = None,
    question_prefix: str = "Spoken player question",
    allow_search_retry: bool = True,
    force_search: bool = False,
    prefer_game_news: bool = False,
    on_status: Optional[Callable[[str], None]] = None,
    openai_compat: Optional[Any] = None,
    answer_provider: Optional[str] = None,
) -> Tuple[Dict[str, Any], bool]:
    """Execute text-based Q&A against selected Answer AI provider with vision gating and Search grounding."""
    resolved_title = ctx["title"]
    is_game = bool(ctx["is_game"])
    has_vision = bool(shot_b64 and vision_enabled)
    can_retry_screen = bool(vision_enabled and allow_screen_retry and not has_vision)

    search_enabled = bool(settings_data.get("search_grounding_enabled", True))
    stage_a_would_search = bool(
        search_enabled
        and (force_search or should_use_web_search(question_text, is_game=is_game, search_enabled=True))
    )

    # Defer Stage-A live search when the question lacks an explicit named subject and
    # either a screenshot is attached OR a screen peek is about to be requested.
    defer_for_vision = bool(
        stage_a_would_search
        and (
            should_defer_search_for_vision(question_text, has_vision, is_game=is_game, active_title=resolved_title)
            or (
                can_retry_screen
                and should_capture_vision(question_text, is_game=is_game)
                and not has_explicit_query_subject(question_text, resolved_title, is_game=is_game)
            )
        )
    )
    stage_a_search = bool(stage_a_would_search and not defer_for_vision)
    can_retry_search = bool(search_enabled and allow_search_retry and not stage_a_search)

    pass_ctx = _TextPassContext(
        gemini=gemini,
        settings_data=settings_data,
        history=history,
        ctx=ctx,
        question_text=question_text,
        scene_context=scene_context,
        shot_b64=shot_b64,
        shot_mime=shot_mime,
        vision_enabled=vision_enabled,
        schema=schema,
        total_budget_sec=total_budget_sec,
        question_prefix=question_prefix,
        openai_compat=openai_compat,
        answer_provider=answer_provider,
        on_status=on_status,
    )

    if stage_a_search:
        live_ctx = await _fetch_live_context_for_turn(
            ctx,
            question_text,
            escalate_game_news=bool(prefer_game_news and is_game),
            on_status=on_status,
        )
        has_live = bool(str(live_ctx.get("contextBlock") or "").strip())
        tip_data = await _run_text_pass(
            pass_ctx,
            can_retry_screen=can_retry_screen,
            live_ctx=live_ctx,
            search_unavailable=not has_live,
            search_note="" if has_live else UNVERIFIED_SEARCH_NOTE,
        )
    else:
        tip_data = await _run_text_pass(
            pass_ctx,
            can_retry_screen=can_retry_screen,
            allow_retry_flag=can_retry_search,
        )
        if can_retry_screen and tip_data.get("needsScreen"):
            return (tip_data, True)
        detected_subject = sanitize_detected_subject(tip_data.get("detectedSubject", ""))
        should_escalate = can_retry_search and (
            bool(tip_data.get("needsWebSearch"))
            or (
                defer_for_vision
                and has_vision
                and (bool(detected_subject) or is_game)
            )
        )
        if should_escalate:
            tip_data = await _escalate_search_with_ctx(
                pass_ctx,
                tip_data,
                prefer_game_news=is_game or bool(detected_subject),
                record_history=False,
            )
        elif defer_for_vision and has_vision and not detected_subject and not is_game:
            if not tip_data.get("searchNote"):
                tip_data = dict(tip_data)
                tip_data["searchNote"] = UNVERIFIED_SEARCH_NOTE

    if can_retry_screen and tip_data.get("needsScreen"):
        return (tip_data, True)
    history.record(resolved_title, question_text, tip_data["tip"], tip_data["contextScope"])
    return (tip_data, False)


async def run_multimodal_voice_qa_turn(
    gemini: GeminiClient,
    settings_data: Dict[str, Any],
    history: ConversationHistory,
    ctx: Dict[str, Any],
    audio_b64: str,
    audio_mime: str,
    scene_context: str = "",
    shot_b64: str = "",
    shot_mime: str = "",
    vision_enabled: bool = True,
    allow_screen_retry: bool = False,
    allow_search_retry: bool = True,
    total_budget_sec: float = 14.0,
) -> Tuple[Optional[Dict[str, Any]], str, bool]:
    """Transcribe and answer directly from audio in one multimodal Gemini call."""
    resolved_title = ctx["title"]
    is_game = bool(ctx["is_game"])
    profile = settings_data.get("account_profile", {})
    normalize_profile_fields(profile)
    spoiler = profile.get("spoiler_policy", "balanced")
    style = profile.get("assistant_style", "concise")

    has_vision = bool(shot_b64 and vision_enabled)
    can_retry_screen = bool(vision_enabled and allow_screen_retry and not has_vision)
    search_enabled = bool(settings_data.get("search_grounding_enabled", True))
    can_retry_search = bool(search_enabled and allow_search_retry)
    image_part = (
        {"inlineData": {"mimeType": shot_mime or "image/jpeg", "data": shot_b64}}
        if has_vision
        else None
    )
    audio_part = {"inlineData": {"mimeType": audio_mime, "data": audio_b64}}

    sys_instr = build_system_instruction(
        settings_data,
        resolved_title,
        scene_context,
        is_game=is_game,
        game_ctx=ctx,
        has_vision=has_vision,
        allow_screen_retry=can_retry_screen,
        allow_search_retry=can_retry_search,
        has_live_context=False,
    )
    history_block = history.format_block()
    voice_prompt = "\n".join(
        part
        for part in (
            history_block,
            "Listen carefully to the spoken human voice in this audio clip.",
            'Set "transcript" to the exact verbatim words spoken (or "[inaudible]" if silent or unclear).',
            f'Directly answer that exact question in "title", "tip", "actionCue", "category", and "contextScope" (Spoiler Policy: {spoiler}, Style: {style}).',
        )
        if part
    )
    voice_parts = (
        [audio_part, image_part, {"text": voice_prompt}]
        if image_part
        else [audio_part, {"text": voice_prompt}]
    )
    voice_schema = VOICE_RESPONSE_WITH_SEARCH_SCHEMA if can_retry_search else VOICE_RESPONSE_SCHEMA
    raw, _meta = await _call_model_turn(
        gemini,
        voice_parts,
        sys_instr,
        True,
        voice_schema,
        total_budget_sec,
    )
    cleaned_mm = extract_transcript_from_voice_json(raw)
    if not cleaned_mm or "[inaudible]" in cleaned_mm.lower() or len(cleaned_mm) < 2:
        return (None, "", False)

    tip_data = normalize_tip(
        raw,
        resolved_title,
        is_game=is_game,
        used_vision=has_vision,
        provider_id="gemini",
        provider_label="Gemini",
    )
    if can_retry_screen and tip_data.get("needsScreen"):
        return (tip_data, cleaned_mm, True)
    will_escalate_search = can_retry_search and (
        bool(tip_data.get("needsWebSearch"))
        or should_use_web_search(cleaned_mm, is_game=is_game, search_enabled=True)
    )
    if not will_escalate_search:
        history.record(resolved_title, cleaned_mm, tip_data["tip"], tip_data["contextScope"])
    return (tip_data, cleaned_mm, False)
