"""Audio preprocessing, Gemini STT transcription retries, and voice-JSON transcript extraction."""

import asyncio
import base64
import secrets
from typing import Any, Optional, Tuple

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
    format_gemini_error,
    is_auth_error,
    is_quota_error,
    is_transient_error,
)
from .search_grounding import extract_json_object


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
