"""Gemini transcription, multimodal fallback, and Stage 1/2 tip generation helpers."""

import asyncio
import base64
import json
import secrets
from typing import Any, Callable, Dict, Optional, Tuple

from .audio_dsp import (
    apply_mic_sensitivity_gain,
    clean_transcript_text,
    extract_pcm_from_audio_bytes,
    has_speech_in_pcm,
    pcm16_to_wav,
)
from .config_loader import GEMINI_CONFIG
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
from .search_grounding import (
    extract_json_object,
    gather_free_live_context,
    is_search_stub_tip,
    should_use_web_search,
)
from .settings_store import ConversationHistory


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
    """Run Gemini STT transcription with optional live-hint polish timeout and retries."""
    audio_part = {"inlineData": {"mimeType": mime_type, "data": audio_b64}}
    clean_hint = clean_transcript_text(live_hint)
    primary_stt = GeminiClient.TRANSCRIBE_REST_MODELS[0]
    cleaned = ""
    transcribe_err: Optional[Exception] = None

    if allow_retries:
        stt_delays: Tuple[float, ...] = (0.0,) if len(clean_hint) >= 2 else (0.0, 0.25, 0.65)
        stt_timeout = float(GEMINI_CONFIG["timeouts"]["sttPolishCapSec"]) if len(clean_hint) >= 2 else 6.5
    else:
        if gemini.is_model_on_cooldown(primary_stt):
            return (False, "", None, None)
        stt_delays = (0.0,)
        stt_timeout = 9.0

    for attempt, delay_sec in enumerate(stt_delays):
        if attempt > 0:
            await asyncio.sleep(delay_sec + (secrets.randbelow(120) / 1000.0))
        try:
            t_raw = await asyncio.to_thread(
                gemini.call_single_model_once,
                primary_stt,
                [
                    audio_part,
                    {
                        "text": 'Transcribe this spoken audio verbatim. Output only the spoken words, or "[inaudible]" if silent or non-speech.'
                    },
                ],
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
                    logger.warning(f"{primary_stt} failed ({msg}), trying multimodal fallback")
            if not allow_retries or is_quota_error(msg) or not is_transient_error(msg):
                break

    return (False, cleaned, transcribe_err, None)


def extract_transcript_from_voice_json(raw: str) -> str:
    parsed = extract_json_object(raw)
    if isinstance(parsed, dict):
        return str(parsed.get("transcript") or "").strip().strip('"').strip("'")
    return ""


async def _call_model_turn(
    gemini: Any,
    parts: list,
    sys_instr: str,
    json_mode: bool,
    schema: Optional[Dict[str, Any]],
    total_budget_sec: Optional[float],
) -> Tuple[str, Dict[str, Any]]:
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
    return (raw, {})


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
) -> Tuple[Dict[str, Any], bool]:
    """Execute text-based Q&A against Gemini with vision gating and two-stage Search grounding."""
    resolved_title = ctx["title"]
    is_game = bool(ctx["is_game"])
    profile = settings_data.get("account_profile", {})
    normalize_profile_fields(profile)
    spoiler = profile.get("spoiler_policy", "balanced")
    style = profile.get("assistant_style", "concise")

    has_vision = bool(shot_b64 and vision_enabled)
    can_retry_screen = bool(vision_enabled and allow_screen_retry and not has_vision)
    search_enabled = bool(settings_data.get("search_grounding_enabled", True))
    stage_a_search = bool(
        search_enabled
        and (force_search or should_use_web_search(question_text, is_game=is_game, search_enabled=True))
    )
    can_retry_search = bool(search_enabled and allow_search_retry and not stage_a_search)

    image_part = (
        {"inlineData": {"mimeType": shot_mime or "image/jpeg", "data": shot_b64}}
        if has_vision
        else None
    )

    history_block = history.format_block()
    text_prompt = "\n\n".join(
        part
        for part in (
            history_block,
            f'{question_prefix}: "{question_text}"',
            f"Answer directly (Spoiler Policy: {spoiler}, Style: {style}).",
        )
        if part
    )
    def _build_parts(extra_context: str = "") -> list:
        prompt_text = f"{text_prompt}\n\n{extra_context}" if extra_context else text_prompt
        return [image_part, {"text": prompt_text}] if image_part else [{"text": prompt_text}]

    async def _run_pass(
        allow_retry_flag: bool,
        live_ctx: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        context_block = str((live_ctx or {}).get("contextBlock") or "").strip()
        sources = list((live_ctx or {}).get("sources") or [])[:3]
        has_live = bool(context_block)
        sys_instr = build_system_instruction(
            settings_data,
            resolved_title,
            scene_context,
            is_game=is_game,
            game_ctx=ctx,
            has_vision=has_vision,
            allow_screen_retry=can_retry_screen and not has_live,
            allow_search_retry=allow_retry_flag,
            has_live_context=has_live,
        )
        if allow_retry_flag and (schema is None or schema is TIP_RESPONSE_SCHEMA):
            active_schema = TIP_RESPONSE_WITH_SEARCH_SCHEMA
        else:
            active_schema = schema or TIP_RESPONSE_SCHEMA
        raw_out, _meta = await _call_model_turn(
            gemini,
            _build_parts(context_block),
            sys_instr,
            True,
            active_schema,
            total_budget_sec,
        )
        return normalize_tip(
            raw_out,
            resolved_title,
            is_game=is_game,
            used_vision=has_vision,
            used_search=has_live,
            search_sources=sources,
        )

    async def _fetch_live_context(escalate_game_news: bool = False) -> Dict[str, Any]:
        if on_status is not None:
            on_status("Checking Steam, ProtonDB & public web APIs...")
        active_app_id = int(ctx.get("appid") or ctx.get("appId") or 0)
        kwargs = {"prefer_game_news": True} if escalate_game_news else {}
        return await asyncio.to_thread(
            gather_free_live_context,
            question_text,
            resolved_title,
            active_app_id,
            is_game,
            **kwargs,
        )

    if stage_a_search:
        live_ctx = await _fetch_live_context(escalate_game_news=bool(prefer_game_news and is_game))
        tip_data = await _run_pass(allow_retry_flag=False, live_ctx=live_ctx)
    else:
        tip_data = await _run_pass(allow_retry_flag=can_retry_search)
        if can_retry_screen and tip_data.get("needsScreen"):
            return (tip_data, True)
        if can_retry_search and tip_data.get("needsWebSearch"):
            live_ctx = await _fetch_live_context(escalate_game_news=is_game)
            if str(live_ctx.get("contextBlock") or "").strip():
                tip_data = await _run_pass(allow_retry_flag=False, live_ctx=live_ctx)
            elif is_search_stub_tip(str(tip_data.get("tip") or "")):
                tip_data = await _run_pass(allow_retry_flag=False)
            else:
                tip_data["needsWebSearch"] = False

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
        9.5,
    )
    cleaned_mm = extract_transcript_from_voice_json(raw)
    if not cleaned_mm or "[inaudible]" in cleaned_mm.lower() or len(cleaned_mm) < 2:
        return (None, "", False)

    tip_data = normalize_tip(raw, resolved_title, is_game=is_game, used_vision=has_vision)
    if can_retry_screen and tip_data.get("needsScreen"):
        return (tip_data, cleaned_mm, True)
    if not (can_retry_search and tip_data.get("needsWebSearch")):
        history.record(resolved_title, cleaned_mm, tip_data["tip"], tip_data["contextScope"])
    return (tip_data, cleaned_mm, False)
