"""Voice capture state machine, Live WS/REST transcription parity, screen peek caching, and Retry Voice."""

import asyncio
import base64
import binascii
from dataclasses import dataclass
from enum import Enum
import time
from typing import Any, Dict, Optional, Set, Tuple

from .audio_dsp import (
    apply_mic_sensitivity_gain,
    clean_transcript_text,
    extract_pcm_from_audio_bytes,
    has_speech_in_pcm,
    pcm16_to_wav,
    trim_pcm_silence,
)
from .config_loader import get_provider_spec, normalize_provider_id
from .gemini_client import GeminiClient
from .live_gaming_apis import prewarm_active_game_cache
from .live_ws import LiveWsPool
from .native_capture import NativeCaptureRunner, cancel_task_safely
from .qa_pipeline import (
    prepare_audio_for_stt,
    run_multimodal_voice_qa_turn,
    transcribe_audio_clip,
)
from .screen_vision import capture_screen_snapshot_sync, should_capture_vision
from .search_grounding import should_use_web_search
from .settings_store import ConversationHistory, SettingsStore
from .steam_context import SteamContextResolver
from .voice_assist_runner import (
    execute_complete_voice_assist,
    execute_text_assist,
    execute_transcribe_and_assist,
    finalize_multimodal_fallback,
)


class VoiceState(str, Enum):
    IDLE = "idle"
    RECORDING = "recording"
    THINKING = "thinking"


@dataclass(slots=True)
class RetryVoicePayload:
    audio_b64: str = ""
    audio_mime: str = "audio/wav"
    transcript: str = ""
    is_game: bool = True

    def clear(self) -> None:
        self.audio_b64 = ""
        self.audio_mime = "audio/wav"
        self.transcript = ""
        self.is_game = True

    def has_retryable(self) -> bool:
        return bool(self.transcript or self.audio_b64)


class VoiceSessionController:
    """Orchestrates VoiceState lifecycle, screen peek caching, Retry Voice, and multi-provider Q&A."""

    def __init__(
        self,
        settings: SettingsStore,
        gemini: GeminiClient,
        live_ws: LiveWsPool,
        steam: SteamContextResolver,
        history: ConversationHistory,
        decky_user: str = "",
        logger: Any = None,
        openai_compat: Optional[Any] = None,
    ):
        self._settings = settings
        self._gemini = gemini
        self._live_ws = live_ws
        self._steam = steam
        self._history = history
        self._decky_user = decky_user
        self._logger = logger
        self._openai_compat = openai_compat

        self._voice_lock = asyncio.Lock()
        self._voice_timeout_task: Optional[asyncio.Task] = None
        self._screen_capture_task: Optional[asyncio.Task] = None
        self._prewarm_task: Optional[asyncio.Task] = None
        self._background_tasks: Set[asyncio.Task] = set()

        self._voice_screen_b64: str = ""
        self._voice_screen_mime: str = ""
        self._voice_screen_ts: float = 0.0
        self._pending_voice_audio_b64: str = ""
        self._pending_voice_audio_mime: str = "audio/wav"
        self._retry = RetryVoicePayload()

        self._voice_capture_epoch: int = 0
        self._voice_state: str = VoiceState.IDLE.value
        self._voice_seq: int = 0
        self._voice_live_transcript: str = ""
        self._voice_live_level: int = 0
        self._voice_speech_detected: bool = False
        self._voice_last_transcript: str = ""
        self._voice_last_tip: Optional[Dict[str, Any]] = None
        self._voice_last_error: str = ""
        self._voice_thinking_status: str = ""

        self._capture = NativeCaptureRunner(
            settings=settings,
            gemini=gemini,
            live_ws=live_ws,
            decky_user=decky_user,
            is_recording_fn=lambda: self._voice_state == VoiceState.RECORDING.value,
            get_epoch_fn=lambda: self._voice_capture_epoch,
            on_transcript_fn=self._handle_live_transcript,
            on_level_fn=self._handle_live_level,
            track_task_fn=self._track_task,
            logger=logger,
        )

    @property
    def _voice_pcm_path(self) -> str:
        return self._capture.pcm_path

    def get_active_pcm_path(self) -> str:
        return self._capture.pcm_path

    def is_recording(self) -> bool:
        return self._voice_state == VoiceState.RECORDING.value

    def _handle_live_transcript(self, txt: str, epoch: int) -> None:
        if self._voice_state == VoiceState.RECORDING.value and epoch == self._voice_capture_epoch:
            self._voice_live_transcript = txt

    def _handle_live_level(self, level: int, has_speech: bool) -> None:
        self._voice_live_level = level
        if has_speech:
            self._voice_speech_detected = True

    def _track_task(self, coro: Any) -> asyncio.Task:
        task = asyncio.create_task(coro)
        self._background_tasks.add(task)
        task.add_done_callback(self._background_tasks.discard)
        return task

    def clear_screen_snapshot(self) -> None:
        self._voice_screen_b64 = ""
        self._voice_screen_mime = ""
        self._voice_screen_ts = 0.0

    def _consume_voice_screen_snapshot(self) -> Tuple[str, str]:
        b64 = self._voice_screen_b64
        mime = self._voice_screen_mime or "image/jpeg"
        ts = self._voice_screen_ts
        self.clear_screen_snapshot()
        if b64 and (time.monotonic() - ts) <= 30.0:
            return (b64, mime)
        return ("", "")

    def _active_answer_provider_info(self) -> Tuple[str, str]:
        raw = self._settings.data.get("active_answer_provider", "gemini")
        pid = normalize_provider_id(raw)
        if pid != "gemini" and self._openai_compat is not None:
            has_key_fn = getattr(self._openai_compat, "has_key", None)
            if callable(has_key_fn) and has_key_fn(pid):
                spec = get_provider_spec(pid)
                return (pid, str(spec.get("shortLabel") or spec.get("label") or pid))
        return ("gemini", "Gemini")

    def _record_tip_success(self, tip_data: Dict[str, Any], transcript: str = "") -> None:
        if transcript:
            self._voice_last_transcript = transcript
        self._voice_last_tip = tip_data
        self._voice_last_error = ""
        self._voice_thinking_status = ""
        self._voice_seq += 1
        self._voice_state = VoiceState.IDLE.value

    def _record_error(self, message: str, clear_retry: bool = False) -> Dict[str, Any]:
        if clear_retry:
            self._retry.clear()
        self._voice_state = VoiceState.IDLE.value
        self._voice_thinking_status = ""
        self._voice_last_error = message
        self._voice_seq += 1
        return {"error": message, "can_retry_last": self._retry.has_retryable()}

    def _log_debug(self, message: str) -> None:
        if self._logger is not None and hasattr(self._logger, "debug"):
            try:
                self._logger.debug(message)
            except (AttributeError, OSError, TypeError, ValueError):
                pass

    def _clear_pending_audio(self) -> None:
        self._pending_voice_audio_b64 = ""

    def _clear_thinking_status(self) -> None:
        self._voice_thinking_status = ""

    def _record_prep_error(self, message: str) -> None:
        self._voice_state = VoiceState.IDLE.value
        self._voice_last_error = message
        self._voice_seq += 1

    async def _prefetch_voice_screen_snapshot(self) -> None:
        try:
            b64, mime = await asyncio.to_thread(
                capture_screen_snapshot_sync, self._decky_user, 2.0, self._logger
            )
            if b64 and self._voice_state == VoiceState.RECORDING.value:
                self._voice_screen_b64 = b64
                self._voice_screen_mime = mime or "image/jpeg"
                self._voice_screen_ts = time.monotonic()
        except asyncio.CancelledError:
            pass
        except Exception as exc:
            self._log_debug(f"Screen snapshot prefetch failed: {exc}")

    async def _prewarm_active_game_context(self) -> None:
        try:
            if not bool(self._settings.data.get("search_grounding_enabled", True)):
                return
            ctx = await asyncio.to_thread(self._steam.resolve_game_context_sync, "", 0, "", True)
            app_id = int(ctx.get("appid") or ctx.get("appId") or 0)
            if ctx.get("is_game") and app_id > 0:
                await asyncio.to_thread(prewarm_active_game_cache, app_id)
        except asyncio.CancelledError:
            pass
        except Exception as exc:
            self._log_debug(f"Active game cache prewarm skipped: {exc}")

    def _schedule_active_game_prewarm(self) -> None:
        if not bool(self._settings.data.get("search_grounding_enabled", True)):
            return
        if self._prewarm_task is None or self._prewarm_task.done():
            self._prewarm_task = self._track_task(self._prewarm_active_game_context())

    async def capture_clean_screen_snapshot(self) -> Dict[str, Any]:
        if not bool(self._settings.data.get("screen_vision_enabled", True)):
            return {"ok": True, "captured": False}
        try:
            b64, mime = await asyncio.to_thread(
                capture_screen_snapshot_sync, self._decky_user, 1.35, self._logger
            )
            if b64:
                self._voice_screen_b64 = b64
                self._voice_screen_mime = mime or "image/jpeg"
                self._voice_screen_ts = time.monotonic()
                return {"ok": True, "captured": True}
        except Exception as exc:
            if self._logger is not None:
                self._logger.warning(f"Clean screen snapshot failed: {exc}")
        return {"ok": True, "captured": False}

    async def unload(self) -> None:
        await self._live_ws.close()
        await self.cancel_native_voice_capture()
        for task in list(self._background_tasks):
            await cancel_task_safely(task)
        self._background_tasks.clear()
        self.clear_screen_snapshot()
        self._pending_voice_audio_b64 = ""
        self._pending_voice_audio_mime = "audio/wav"
        self._retry.clear()
        self._voice_last_tip = None
        self._voice_last_transcript = ""
        self._voice_last_error = ""

    def _update_thinking_status(self, msg: str) -> None:
        self._voice_thinking_status = msg

    def _record_ask_success(self, tip_data: Dict[str, Any]) -> None:
        self._voice_last_tip = tip_data
        self._voice_last_error = ""
        self._voice_seq += 1

    def _record_ask_error(self, message: str) -> None:
        self._voice_last_error = message
        self._voice_seq += 1

    async def ask_gemini(
        self,
        prompt: str,
        game_title: str = "",
        scene_context: str = "",
        game_context_json: str = "",
    ) -> Dict[str, Any]:
        active_pid, provider_label = self._active_answer_provider_info()
        return await execute_text_assist(
            settings=self._settings,
            gemini=self._gemini,
            steam=self._steam,
            history=self._history,
            openai_compat=self._openai_compat,
            decky_user=self._decky_user,
            active_pid=active_pid,
            provider_label=provider_label,
            prompt=prompt,
            game_title=game_title,
            scene_context=scene_context,
            game_context_json=game_context_json,
            consume_screen_fn=self._consume_voice_screen_snapshot,
            capture_screen_fn=capture_screen_snapshot_sync,
            on_success_fn=self._record_ask_success,
            on_error_fn=self._record_ask_error,
            logger=self._logger,
        )

    async def _cleanup_voice_proc(self, preserve_screen: bool = False) -> None:
        self._voice_capture_epoch += 1
        self._capture.ws_live_connected = False
        await cancel_task_safely(self._capture.live_stt_task)
        self._capture.live_stt_task = None
        if not preserve_screen:
            await cancel_task_safely(self._screen_capture_task)
            self._screen_capture_task = None
            self.clear_screen_snapshot()
        self._capture.live_stt_inflight = False
        self._capture.ws_audio_queue = None
        self._capture.new_audio_event = None
        await cancel_task_safely(self._voice_timeout_task)
        self._voice_timeout_task = None
        await self._capture.terminate_voice_process(collect_bytes=False)

    async def _voice_safety_timeout(self) -> None:
        try:
            await asyncio.sleep(20.0)
            if self._voice_state == VoiceState.RECORDING.value:
                if self._logger is not None:
                    self._logger.info("Voice capture auto-stopped at 20s safety limit")
                await self.cancel_native_voice_capture()
                self._voice_last_error = "Voice recording auto-stopped at 20s limit to protect memory."
                self._voice_seq += 1
        except asyncio.CancelledError:
            pass

    async def get_voice_state(self) -> Dict[str, Any]:
        return {
            "state": self._voice_state,
            "seq": self._voice_seq,
            "backend": self._capture.backend,
            "live_transcript": self._voice_live_transcript,
            "thinking_status": self._voice_thinking_status,
            "mic_level": self._voice_live_level,
            "gate_threshold": self._settings.get_gate_threshold(),
            "speech_detected": self._voice_speech_detected,
            "transcript": self._voice_last_transcript,
            "tipData": self._voice_last_tip,
            "error": self._voice_last_error,
            "can_retry_last": self._retry.has_retryable(),
        }

    async def transcribe_live_preview(self, audio_b64: str, mime_type: str = "audio/wav") -> Dict[str, Any]:
        if not self._settings.get_api_key() or not audio_b64:
            return {"ok": False, "transcript": ""}
        try:
            audio_bytes = base64.b64decode(audio_b64)
            if mime_type == "audio/wav" and len(audio_bytes) > 46:
                pcm_part = extract_pcm_from_audio_bytes(audio_bytes)
                soft_gate = max(2, self._settings.get_gate_threshold() // 2)
                has_speech, level, _ = has_speech_in_pcm(pcm_part, soft_gate)
                self._handle_live_level(level, has_speech)
                if not has_speech:
                    return {"ok": True, "transcript": ""}
            cleaned = await asyncio.to_thread(self._capture.transcribe_audio_snapshot_sync, audio_b64, mime_type)
            if cleaned and self._voice_state == VoiceState.RECORDING.value:
                self._voice_live_transcript = cleaned
            return {"ok": True, "transcript": cleaned}
        except (binascii.Error, ValueError, OSError) as exc:
            self._log_debug(f"Live preview audio decode failed: {exc}")
            return {"ok": False, "transcript": ""}
        except Exception as exc:
            self._log_debug(f"Live preview transcription skipped: {exc}")
            return {"ok": False, "transcript": ""}

    async def start_web_live_stream(self) -> Dict[str, Any]:
        if not self._settings.get_api_key():
            return {"ok": False}
        async with self._voice_lock:
            await self._cleanup_voice_proc(preserve_screen=True)
            self._retry.clear()
            self._voice_capture_epoch += 1
            self._voice_last_error = ""
            self._capture.backend = "webaudio"
            self._capture.is_pipe = True
            self._capture.pcm_buf.clear()
            self._voice_live_transcript = ""
            self._voice_live_level = 0
            self._voice_speech_detected = False
            self._capture.last_stt_bytes = 0
            self._capture.live_stt_inflight = False
            self._capture.ws_live_connected = False
            self._capture.ws_audio_queue = asyncio.Queue(maxsize=256)
            self._capture.new_audio_event = asyncio.Event()
            self._voice_state = VoiceState.RECORDING.value
            self._voice_timeout_task = self._track_task(self._voice_safety_timeout())
            self._capture.live_stt_task = self._track_task(
                self._capture.live_transcribe_loop(lambda: (self._voice_speech_detected, self._voice_live_level))
            )
            self._schedule_active_game_prewarm()
            return {"ok": True}

    async def push_web_live_pcm(self, pcm_b64: str) -> Dict[str, Any]:
        if self._voice_state != VoiceState.RECORDING.value or not pcm_b64:
            return {
                "ok": False,
                "live_transcript": self._voice_live_transcript,
                "ws_connected": self._capture.ws_live_connected,
            }
        try:
            self._capture.push_web_chunk(pcm_b64)
            return {
                "ok": True,
                "live_transcript": self._voice_live_transcript,
                "ws_connected": self._capture.ws_live_connected,
            }
        except (binascii.Error, ValueError) as exc:
            self._log_debug(f"Invalid Web Audio PCM chunk skipped: {exc}")
            return {
                "ok": False,
                "live_transcript": self._voice_live_transcript,
                "ws_connected": self._capture.ws_live_connected,
            }

    async def cancel_native_voice_capture(self) -> Dict[str, Any]:
        async with self._voice_lock:
            await self._cleanup_voice_proc()
            self._voice_state = VoiceState.IDLE.value
            self._voice_thinking_status = ""
            self._voice_live_transcript = ""
            self._voice_live_level = 0
            self._voice_speech_detected = False
            self._pending_voice_audio_b64 = ""
            self._pending_voice_audio_mime = "audio/wav"
            self._retry.clear()
            return {"ok": True}

    async def reset_native_voice_capture(self) -> Dict[str, Any]:
        if not self._settings.get_api_key():
            return {"ok": False, "error": "Gemini Voice key not set. Open AI Setup below to add your key."}
        keep_screen = bool(self._voice_screen_b64 and (time.monotonic() - self._voice_screen_ts) <= 25.0)
        async with self._voice_lock:
            res = await self._start_native_voice_capture_locked(
                defer_vision=True,
                preserve_screen=keep_screen,
                keep_recording_state=True,
            )
            if not res.get("ok"):
                self._voice_state = VoiceState.IDLE.value
            self._voice_seq += 1
            return res

    async def start_native_voice_capture(self, defer_vision: bool = True, preserve_screen: bool = False) -> Dict[str, Any]:
        if not self._settings.get_api_key():
            return {"ok": False, "error": "Gemini Voice key not set. Open AI Setup below to add your key."}
        async with self._voice_lock:
            return await self._start_native_voice_capture_locked(
                defer_vision=defer_vision,
                preserve_screen=preserve_screen,
                keep_recording_state=False,
            )

    async def _start_native_voice_capture_locked(
        self,
        defer_vision: bool = True,
        preserve_screen: bool = False,
        keep_recording_state: bool = False,
    ) -> Dict[str, Any]:
        keep_screen = bool(
            preserve_screen and self._voice_screen_b64 and (time.monotonic() - self._voice_screen_ts) <= 25.0
        )
        await self._cleanup_voice_proc(preserve_screen=keep_screen)
        self._voice_capture_epoch += 1
        self._voice_last_error = ""
        self._voice_live_transcript = ""
        self._voice_live_level = 0
        self._voice_speech_detected = False
        self._pending_voice_audio_b64 = ""
        self._pending_voice_audio_mime = "audio/wav"
        self._retry.clear()
        if keep_recording_state:
            self._voice_state = VoiceState.RECORDING.value

        ok, backend_name, err_msg, fallback_web = await self._capture.spawn_native_recorder()
        if not ok:
            return {"ok": False, "fallback_web": fallback_web, "error": err_msg}

        self._voice_state = VoiceState.RECORDING.value
        if not keep_screen:
            self.clear_screen_snapshot()
        self._voice_timeout_task = self._track_task(self._voice_safety_timeout())
        self._capture.live_stt_task = self._track_task(
            self._capture.live_transcribe_loop(lambda: (self._voice_speech_detected, self._voice_live_level))
        )
        if not defer_vision and not keep_screen and bool(self._settings.data.get("screen_vision_enabled", True)):
            self._screen_capture_task = self._track_task(self._prefetch_voice_screen_snapshot())
        self._schedule_active_game_prewarm()
        if self._logger is not None:
            self._logger.info(f"Native voice capture started ({backend_name}, pipe={self._capture.is_pipe})")
        return {"ok": True, "backend": backend_name}

    async def _collect_native_wav_b64(self, await_screen_task: bool = False) -> Tuple[str, str]:
        async with self._voice_lock:
            self._voice_state = VoiceState.THINKING.value
            if self._capture.new_audio_event is not None:
                self._capture.new_audio_event.set()
            if self._capture.live_stt_task is not None and not self._capture.live_stt_task.done():
                try:
                    await asyncio.wait_for(self._capture.live_stt_task, timeout=0.12)
                except asyncio.TimeoutError:
                    pass
            await cancel_task_safely(self._capture.live_stt_task)
            self._capture.live_stt_task = None
            if await_screen_task and self._screen_capture_task is not None and not self._screen_capture_task.done():
                try:
                    await asyncio.wait_for(self._screen_capture_task, timeout=0.65)
                except asyncio.TimeoutError:
                    await cancel_task_safely(self._screen_capture_task)
            else:
                await cancel_task_safely(self._screen_capture_task)
            self._screen_capture_task = None
            self._capture.live_stt_inflight = False
            await cancel_task_safely(self._voice_timeout_task)
            self._voice_timeout_task = None
            raw_bytes = await self._capture.terminate_voice_process(collect_bytes=True)

        pcm_bytes = extract_pcm_from_audio_bytes(raw_bytes)
        del raw_bytes
        if len(pcm_bytes) > 640000:
            pcm_bytes = pcm_bytes[-640000:]
        if len(pcm_bytes) < 3200:
            self._voice_live_transcript = ""
            self.clear_screen_snapshot()
            self._pending_voice_audio_b64 = ""
            self._record_error("No microphone audio captured. Speak for at least 1 second.")
            return ("", self._voice_last_error)

        pcm_bytes = trim_pcm_silence(pcm_bytes, 16000)
        pcm_bytes = apply_mic_sensitivity_gain(pcm_bytes, self._settings.get_mic_sensitivity())
        wav_bytes = pcm16_to_wav(pcm_bytes, 16000)
        audio_b64 = base64.b64encode(wav_bytes).decode("ascii")
        del pcm_bytes, wav_bytes
        return (audio_b64, "")

    async def _prepare_audio_transcript_stage(
        self,
        audio_b64: str,
        mime_type: str = "audio/wav",
        live_hint: str = "",
        is_game: bool = True,
    ) -> Dict[str, Any]:
        if not self._settings.get_api_key():
            self._voice_state = VoiceState.IDLE.value
            return {"error": "Gemini Voice key not set. Open AI Setup below to add your key."}
        self._voice_state = VoiceState.THINKING.value
        self._pending_voice_audio_b64 = ""
        self._pending_voice_audio_mime = mime_type or "audio/wav"

        audio_b64, prep_err = prepare_audio_for_stt(
            audio_b64, mime_type, live_hint, self._settings.get_mic_sensitivity(), enforce_gate=False
        )
        if prep_err:
            self._voice_state = VoiceState.IDLE.value
            self.clear_screen_snapshot()
            self._voice_last_error = prep_err
            self._voice_seq += 1
            return {"error": prep_err}

        self._retry.audio_b64 = audio_b64
        self._retry.audio_mime = mime_type or "audio/wav"
        self._retry.transcript = ""
        self._retry.is_game = bool(is_game)

        clean_hint = clean_transcript_text(live_hint)
        succeeded, cleaned, _exc, auth_err = await transcribe_audio_clip(
            self._gemini, audio_b64, mime_type, live_hint, allow_retries=True, logger=self._logger
        )
        if auth_err:
            return self._record_error(auth_err)

        if succeeded:
            if not cleaned or "[inaudible]" in cleaned.lower() or len(cleaned) < 2:
                if clean_hint:
                    cleaned = clean_hint
                else:
                    return self._record_error(
                        "No clear speech detected. Speak closer to the mic or raise sensitivity.",
                        clear_retry=True,
                    )
        elif clean_hint:
            cleaned = clean_hint
        else:
            self._pending_voice_audio_b64 = audio_b64
            self._pending_voice_audio_mime = mime_type or "audio/wav"
            return {
                "ok": True,
                "transcript": "",
                "needs_vision": False,
                "needs_audio_fallback": True,
            }

        self._retry.transcript = cleaned
        vision_enabled = bool(self._settings.data.get("screen_vision_enabled", True))
        needs_vision = bool(vision_enabled and should_capture_vision(cleaned, is_game=is_game))
        search_enabled = bool(self._settings.data.get("search_grounding_enabled", True))
        needs_web_search = bool(not needs_vision and should_use_web_search(cleaned, is_game=is_game, search_enabled=search_enabled))
        return {
            "ok": True,
            "transcript": cleaned,
            "needs_vision": needs_vision,
            "needs_web_search": needs_web_search,
            "needs_audio_fallback": False,
        }

    async def stop_and_transcribe_native(self, is_game_hint: bool = True) -> Dict[str, Any]:
        live_hint = self._voice_live_transcript
        audio_b64, err = await self._collect_native_wav_b64(await_screen_task=False)
        if err:
            return {"error": err}
        return await self._prepare_audio_transcript_stage(audio_b64, "audio/wav", live_hint, is_game=bool(is_game_hint))

    async def prepare_web_voice_assist(
        self,
        audio_b64: str,
        mime_type: str = "audio/wav",
        live_hint: str = "",
        is_game_hint: bool = True,
    ) -> Dict[str, Any]:
        merged_hint = clean_transcript_text(live_hint) or clean_transcript_text(self._voice_live_transcript)
        async with self._voice_lock:
            if self._voice_state == VoiceState.RECORDING.value:
                self._voice_state = VoiceState.THINKING.value
            await self._cleanup_voice_proc(preserve_screen=True)
        return await self._prepare_audio_transcript_stage(audio_b64, mime_type, merged_hint, is_game=bool(is_game_hint))

    async def _finalize_multimodal_fallback(
        self,
        *,
        ctx: Dict[str, Any],
        cleaned_mm: str,
        tip_data_mm: Dict[str, Any],
        scene_context: str,
        shot_b64: str,
        shot_mime: str,
        vision_enabled: bool,
        allow_screen_retry: bool,
        active_pid: str,
        on_status: Any = None,
        record_retry_transcript: bool = False,
    ) -> Tuple[Optional[Dict[str, Any]], bool]:
        """Cold-path helper unifying provider re-routing and detectedSubject-aware search escalation."""

        def _record_retry_tx(tx: str) -> None:
            self._retry.transcript = tx

        return await finalize_multimodal_fallback(
            gemini=self._gemini,
            settings_data=self._settings.data,
            history=self._history,
            openai_compat=self._openai_compat,
            ctx=ctx,
            cleaned_mm=cleaned_mm,
            tip_data_mm=tip_data_mm,
            scene_context=scene_context,
            shot_b64=shot_b64,
            shot_mime=shot_mime,
            vision_enabled=vision_enabled,
            allow_screen_retry=allow_screen_retry,
            active_pid=active_pid,
            on_status=on_status,
            on_record_retry_transcript=_record_retry_tx if record_retry_transcript else None,
            logger=self._logger,
        )

    async def complete_voice_assist(
        self,
        transcript: str = "",
        game_title: str = "",
        scene_context: str = "",
        game_context_json: str = "",
        force_vision: bool = False,
        allow_screen_retry: bool = True,
    ) -> Dict[str, Any]:
        if not self._settings.get_api_key():
            self._voice_state = VoiceState.IDLE.value
            self._pending_voice_audio_b64 = ""
            return {"error": "Gemini Voice key not set. Open AI Setup below to add your key."}
        self._voice_state = VoiceState.THINKING.value
        active_pid, provider_label = self._active_answer_provider_info()
        return await execute_complete_voice_assist(
            settings=self._settings,
            gemini=self._gemini,
            steam=self._steam,
            history=self._history,
            openai_compat=self._openai_compat,
            decky_user=self._decky_user,
            retry_payload=self._retry,
            pending_audio_b64=self._pending_voice_audio_b64,
            pending_audio_mime=self._pending_voice_audio_mime,
            active_pid=active_pid,
            provider_label=provider_label,
            transcript=transcript,
            game_title=game_title,
            scene_context=scene_context,
            game_context_json=game_context_json,
            force_vision=force_vision,
            allow_screen_retry=allow_screen_retry,
            consume_screen_fn=self._consume_voice_screen_snapshot,
            capture_screen_fn=capture_screen_snapshot_sync,
            multimodal_turn_fn=run_multimodal_voice_qa_turn,
            on_status_fn=self._update_thinking_status,
            on_clear_status_fn=self._clear_thinking_status,
            on_clear_pending_audio_fn=self._clear_pending_audio,
            on_tip_success_fn=self._record_tip_success,
            on_record_error_fn=self._record_error,
            logger=self._logger,
        )

    async def retry_last_voice_assist(
        self,
        game_title: str = "",
        game_context_json: str = "",
        force_vision: bool = False,
        allow_screen_retry: bool = True,
    ) -> Dict[str, Any]:
        if not self._settings.get_api_key():
            self._voice_state = VoiceState.IDLE.value
            return {"error": "Gemini Voice key not set. Open AI Setup below to add your key."}

        if self._retry.transcript:
            if not force_vision and allow_screen_retry and bool(self._settings.data.get("screen_vision_enabled", True)):
                if should_capture_vision(self._retry.transcript, is_game=self._retry.is_game):
                    has_fresh_shot = bool(self._voice_screen_b64 and (time.monotonic() - self._voice_screen_ts) <= 15.0)
                    if not has_fresh_shot:
                        return {
                            "ok": True,
                            "needs_screen_retry": True,
                            "transcript": self._retry.transcript,
                        }

            return await self.complete_voice_assist(
                self._retry.transcript,
                game_title,
                "",
                game_context_json,
                force_vision,
                allow_screen_retry,
            )

        if self._retry.audio_b64:
            stage1 = await self._prepare_audio_transcript_stage(
                self._retry.audio_b64,
                self._retry.audio_mime,
                "",
                is_game=self._retry.is_game,
            )
            if not stage1.get("ok") or stage1.get("error"):
                return stage1

            resolved_tx = str(stage1.get("transcript") or "").strip()
            if stage1.get("needs_vision") and not force_vision and allow_screen_retry:
                return {
                    "ok": True,
                    "needs_screen_retry": True,
                    "transcript": resolved_tx,
                }

            return await self.complete_voice_assist(
                resolved_tx,
                game_title,
                "",
                game_context_json,
                force_vision,
                allow_screen_retry,
            )

        return {"error": "No previous voice question to retry. Tap Ask Deck Assist by Voice to speak again.", "can_retry_last": False}

    async def stop_native_voice_capture(
        self,
        game_title: str = "",
        scene_context: str = "",
        game_context_json: str = "",
    ) -> Dict[str, Any]:
        live_hint = self._voice_live_transcript
        audio_b64, err = await self._collect_native_wav_b64(await_screen_task=True)
        if err:
            return {"error": err}
        res = await self.transcribe_and_assist(audio_b64, "audio/wav", game_title, scene_context, game_context_json)
        if (
            res.get("error")
            and live_hint
            and "temporarily busy" not in res["error"].lower()
            and "no speech" not in res["error"].lower()
            and "sensitivity gate" not in res["error"].lower()
        ):
            return await self.ask_gemini(live_hint, game_title, scene_context, game_context_json)
        return res

    async def transcribe_and_assist(
        self,
        audio_b64: str,
        mime_type: str = "audio/wav",
        game_title: str = "",
        scene_context: str = "",
        game_context_json: str = "",
    ) -> Dict[str, Any]:
        if not self._settings.get_api_key():
            self._voice_state = VoiceState.IDLE.value
            return {"error": "Gemini Voice key not set. Open AI Setup below to add your key."}
        self._voice_state = VoiceState.THINKING.value
        active_pid, provider_label = self._active_answer_provider_info()
        return await execute_transcribe_and_assist(
            settings=self._settings,
            gemini=self._gemini,
            steam=self._steam,
            history=self._history,
            openai_compat=self._openai_compat,
            decky_user=self._decky_user,
            active_pid=active_pid,
            provider_label=provider_label,
            audio_b64=audio_b64,
            mime_type=mime_type,
            game_title=game_title,
            scene_context=scene_context,
            game_context_json=game_context_json,
            consume_screen_fn=self._consume_voice_screen_snapshot,
            clear_screen_fn=self.clear_screen_snapshot,
            capture_screen_fn=capture_screen_snapshot_sync,
            transcribe_fn=transcribe_audio_clip,
            multimodal_turn_fn=run_multimodal_voice_qa_turn,
            on_prep_error_fn=self._record_prep_error,
            on_tip_success_fn=self._record_tip_success,
            on_record_error_fn=self._record_error,
            logger=self._logger,
        )
