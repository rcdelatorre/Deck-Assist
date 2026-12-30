"""Native SteamOS microphone subprocess capture and Gemini Live WS / REST snapshot streaming."""

import asyncio
import base64
import json
import os
import shutil
import struct
import tempfile
import time
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

from .audio_dsp import (
    LivePcmGainSmoother,
    apply_mic_sensitivity_gain,
    clean_transcript_text,
    compute_pcm_level_and_speech,
    extract_pcm_from_audio_bytes,
    has_speech_in_pcm,
    pcm16_to_wav,
    read_file_bytes_sync,
    read_pcm_slice_sync,
    resolve_audio_env,
)
from .config_loader import GEMINI_CONFIG
from .gemini_client import GeminiClient, is_auth_error, is_transient_error
from .live_ws import LiveWsPool, join_transcript_piece, ws_pack_frame, ws_read_message
from .settings_store import SettingsStore


async def cancel_task_safely(task: Optional[asyncio.Task], logger: Any = None) -> None:
    if task is None:
        return
    if not task.done():
        task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        pass
    except Exception as exc:
        if logger is not None and hasattr(logger, "debug"):
            logger.debug(f"Cancelled task raised during teardown: {exc}")


class NativeCaptureRunner:
    """Manages native PCM pipes/WAV processes, Web Audio PCM ingress, and live STT streaming."""

    def __init__(
        self,
        settings: SettingsStore,
        gemini: GeminiClient,
        live_ws: LiveWsPool,
        decky_user: str,
        is_recording_fn: Callable[[], bool],
        get_epoch_fn: Callable[[], int],
        on_transcript_fn: Callable[[str, int], None],
        on_level_fn: Callable[[int, bool], None],
        track_task_fn: Callable[[Any], asyncio.Task],
        logger: Any = None,
    ):
        self._settings = settings
        self._gemini = gemini
        self._live_ws = live_ws
        self._decky_user = decky_user
        self._is_recording = is_recording_fn
        self._get_epoch = get_epoch_fn
        self._on_transcript = on_transcript_fn
        self._on_level = on_level_fn
        self._track_task = track_task_fn
        self._logger = logger

        self.proc: Any = None
        self.pcm_path: str = ""
        self.is_pipe: bool = False
        self.pcm_buf = bytearray()
        self.backend: str = ""
        self.pcm_reader_task: Optional[asyncio.Task] = None
        self.live_stt_task: Optional[asyncio.Task] = None
        self.ws_audio_queue: Optional[asyncio.Queue] = None
        self.new_audio_event: Optional[asyncio.Event] = None
        self.live_stt_inflight: bool = False
        self.ws_live_connected: bool = False
        self.last_stt_bytes: int = 0

    def transcribe_audio_snapshot_sync(self, audio_b64: str, mime_type: str = "audio/wav") -> str:
        audio_part = {"inlineData": {"mimeType": mime_type, "data": audio_b64}}
        prompt_part = {
            "text": 'Transcribe spoken words verbatim. Output only spoken words, or "[inaudible]".'
        }
        ordered = self._gemini.ordered_models(GeminiClient.TRANSCRIBE_REST_MODELS)
        for model in ordered:
            try:
                raw = self._gemini.call_single_model_once(
                    model, [audio_part, prompt_part], "", False, None, timeout_sec=4.0
                )
                self._gemini.clear_model_cooldown(model)
                return clean_transcript_text(raw)
            except Exception as exc:
                msg = str(exc)
                if is_auth_error(msg):
                    return ""
                if is_transient_error(msg) and "timeout" not in msg.lower():
                    self._gemini.mark_model_cooldown(model, msg)
                if self._logger is not None:
                    self._logger.warning(f"Live snapshot STT {model} failed: {msg}")
        return ""

    async def pcm_pipe_reader_loop(self, proc: Any) -> None:
        if proc is None or proc.stdout is None:
            return

        total_read = 0
        try:
            while self._is_recording():
                chunk = await proc.stdout.read(640)
                if not chunk:
                    if total_read == 0 and self._is_recording():
                        err_txt = ""
                        try:
                            if proc.stderr is not None:
                                err_bytes = await asyncio.wait_for(proc.stderr.read(), timeout=0.2)
                                err_txt = err_bytes.decode("utf-8", errors="ignore").strip()
                        except (asyncio.TimeoutError, OSError):
                            pass
                        if self._logger is not None:
                            self._logger.warning(f"Audio pipe {self.backend} closed with 0 bytes: {err_txt[:160]}")
                    break

                if not self._is_recording():
                    break

                total_read += len(chunk)
                self.pcm_buf.extend(chunk)
                if len(self.pcm_buf) > 640000:
                    del self.pcm_buf[:-640000]

                tail = bytes(self.pcm_buf[-1600:])
                level, has_speech = compute_pcm_level_and_speech(tail, self._settings.get_gate_threshold())
                self._on_level(level, has_speech)

                if self.ws_audio_queue is not None:
                    if self.ws_audio_queue.full():
                        try:
                            self.ws_audio_queue.get_nowait()
                        except asyncio.QueueEmpty:
                            pass
                    try:
                        self.ws_audio_queue.put_nowait(chunk)
                    except asyncio.QueueFull:
                        pass

                if self.new_audio_event is not None:
                    self.new_audio_event.set()
        except asyncio.CancelledError:
            pass
        except Exception as exc:
            if self._logger is not None:
                self._logger.warning(f"PCM pipe reader stopped: {exc}")

    def _handle_ws_message(
        self, data: bytes, committed: str, interim: str, capture_epoch: int
    ) -> Tuple[bool, str, str]:
        msg = json.loads(data.decode("utf-8", errors="ignore"))
        if "error" in msg:
            if self._logger is not None:
                self._logger.warning(f"Live WS server error: {msg.get('error')}")
            return (False, committed, interim)

        sc = msg.get("serverContent") or {}
        f_txt = str((sc.get("inputTranscription") or {}).get("text") or "")
        i_txt = str((sc.get("interimInputTranscription") or {}).get("text") or "")

        if not f_txt and not i_txt:
            mt_parts = (sc.get("modelTurn") or {}).get("parts") or []
            mt_txt = " ".join(
                str(p.get("text") or "").strip() for p in mt_parts if isinstance(p, dict)
            ).strip()
            if mt_txt:
                f_txt = mt_txt
            elif sc.get("turnComplete") and interim.strip():
                committed = join_transcript_piece(committed, interim.strip())
                interim = ""
            else:
                return (True, committed, interim)

        if f_txt:
            committed = join_transcript_piece(committed, f_txt)
            interim = ""
        if i_txt:
            interim = join_transcript_piece("", i_txt)

        combined = " ".join(join_transcript_piece(committed, interim).split()).strip()
        if combined and self._is_recording() and capture_epoch == self._get_epoch():
            self._on_transcript(combined, capture_epoch)
        return (True, committed, interim)

    async def _send_pcm_slices(
        self,
        pcm_buf: bytearray,
        min_remaining: int,
        gain_smoother: LivePcmGainSmoother,
        sens_now: int,
        capture_epoch: int,
        is_alive_fn: Callable[[], bool],
        send_fn: Callable[[int, bytes], Awaitable[None]],
    ) -> None:
        while (
            len(pcm_buf) >= min_remaining
            and is_alive_fn()
            and self._is_recording()
            and capture_epoch == self._get_epoch()
        ):
            take = 3200 if len(pcm_buf) > 3200 else len(pcm_buf)
            raw_slice = bytes(pcm_buf[:take])
            del pcm_buf[:take]
            frame_pcm = gain_smoother.process(raw_slice, sens_now)
            audio_msg = json.dumps({
                "realtimeInput": {
                    "audio": {
                        "data": base64.b64encode(frame_pcm).decode("ascii"),
                        "mimeType": "audio/pcm;rate=16000",
                    }
                }
            }).encode("utf-8")
            await send_fn(0x1, audio_msg)

    async def _pump_pipe_to_ws(
        self,
        pcm_buf: bytearray,
        gain_smoother: LivePcmGainSmoother,
        capture_epoch: int,
        is_alive_fn: Callable[[], bool],
        send_fn: Callable[[int, bytes], Awaitable[None]],
    ) -> None:
        if self.ws_audio_queue is None:
            return
        while is_alive_fn() and self._is_recording() and capture_epoch == self._get_epoch():
            while not self.ws_audio_queue.empty():
                try:
                    pcm_buf.extend(self.ws_audio_queue.get_nowait())
                except asyncio.QueueEmpty:
                    break

            if len(pcm_buf) < 640:
                try:
                    wait_sec = 0.015 if len(pcm_buf) > 0 else 0.06
                    chunk = await asyncio.wait_for(self.ws_audio_queue.get(), timeout=wait_sec)
                    if chunk:
                        pcm_buf.extend(chunk)
                except asyncio.TimeoutError:
                    pass

            if not self._is_recording() or not is_alive_fn() or capture_epoch != self._get_epoch():
                break
            if not pcm_buf:
                continue

            if len(pcm_buf) > 65536:
                del pcm_buf[:-65536]

            sens_now = self._settings.get_mic_sensitivity()
            await self._send_pcm_slices(
                pcm_buf, 1, gain_smoother, sens_now, capture_epoch, is_alive_fn, send_fn
            )

    async def _pump_file_to_ws(
        self,
        pcm_buf: bytearray,
        gain_smoother: LivePcmGainSmoother,
        capture_epoch: int,
        is_alive_fn: Callable[[], bool],
        send_fn: Callable[[int, bytes], Awaitable[None]],
    ) -> None:
        read_offset = 0
        while is_alive_fn() and self._is_recording() and capture_epoch == self._get_epoch() and self.pcm_path:
            await asyncio.sleep(0.02)
            if not self._is_recording() or capture_epoch != self._get_epoch() or not self.pcm_path:
                break

            chunk, read_offset = await asyncio.to_thread(read_pcm_slice_sync, self.pcm_path, read_offset)
            if not chunk:
                continue
            pcm_buf.extend(chunk)
            if len(pcm_buf) > 65536:
                del pcm_buf[:-65536]

            level, has_speech = compute_pcm_level_and_speech(
                bytes(pcm_buf[-1600:]), self._settings.get_gate_threshold()
            )
            self._on_level(level, has_speech)
            sens_now = self._settings.get_mic_sensitivity()
            await self._send_pcm_slices(
                pcm_buf, 640, gain_smoother, sens_now, capture_epoch, is_alive_fn, send_fn
            )

    async def _ws_recv_loop(
        self,
        reader: asyncio.StreamReader,
        capture_epoch: int,
        is_alive_fn: Callable[[], bool],
        set_dead_fn: Callable[[], None],
        send_fn: Callable[[int, bytes], Awaitable[None]],
    ) -> None:
        committed = ""
        interim = ""

        async def _on_ping(ping_payload: bytes) -> None:
            await send_fn(0xA, ping_payload)

        try:
            while is_alive_fn() and self._is_recording() and capture_epoch == self._get_epoch():
                op, data = await ws_read_message(reader, on_ping=_on_ping)
                if op == 0x8:
                    code = struct.unpack("!H", data[:2])[0] if len(data) >= 2 else 0
                    reason = data[2:].decode("utf-8", errors="ignore") if len(data) > 2 else ""
                    if self._logger is not None:
                        self._logger.warning(f"Live WS closed by server ({code} {reason})")
                    set_dead_fn()
                    break
                if op == 0x9:
                    await send_fn(0xA, data)
                    continue
                if op in (0x1, 0x2):
                    alive, committed, interim = self._handle_ws_message(data, committed, interim, capture_epoch)
                    if not alive:
                        set_dead_fn()
        except asyncio.CancelledError:
            set_dead_fn()
        except Exception as exc:
            if self._logger is not None:
                self._logger.warning(f"Live WS recv stopped: {exc}")
            set_dead_fn()

    async def _live_ws_stream(self) -> bool:
        if not self._settings.get_api_key():
            return False
        capture_epoch = self._get_epoch()
        writer: Optional[asyncio.StreamWriter] = None
        try:
            pair = await self._live_ws.claim()
            if pair is None:
                pair = await self._live_ws.open_connection(timeout_sec=float(GEMINI_CONFIG["timeouts"]["connectTimeoutSec"]))
            if pair is None or capture_epoch != self._get_epoch():
                if pair is not None:
                    try:
                        pair[1].close()
                    except (OSError, RuntimeError):
                        pass
                return False
            reader, writer = pair
            self.ws_live_connected = True
            ws_write_lock = asyncio.Lock()

            async def _ws_send(opcode: int, payload: bytes) -> None:
                async with ws_write_lock:
                    if writer is not None and not writer.is_closing():
                        writer.write(ws_pack_frame(opcode, payload))
                        await writer.drain()

            if self._logger is not None:
                self._logger.info(f"Live WS transcribe session streaming ({LiveWsPool.LIVE_MODEL})")
            ws_alive = True

            def _set_dead() -> None:
                nonlocal ws_alive
                ws_alive = False

            is_alive_fn = lambda: ws_alive
            gain_smoother = LivePcmGainSmoother(self._settings.get_mic_sensitivity())
            recv_task = asyncio.create_task(
                self._ws_recv_loop(reader, capture_epoch, is_alive_fn, _set_dead, _ws_send)
            )
            pcm_buf = bytearray()

            try:
                if self.is_pipe and self.ws_audio_queue is not None:
                    await self._pump_pipe_to_ws(pcm_buf, gain_smoother, capture_epoch, is_alive_fn, _ws_send)
                else:
                    await self._pump_file_to_ws(pcm_buf, gain_smoother, capture_epoch, is_alive_fn, _ws_send)

                if ws_alive and not self._is_recording():
                    try:
                        await _ws_send(0x1, json.dumps({"realtimeInput": {"audioStreamEnd": True}}).encode("utf-8"))
                    except (OSError, RuntimeError) as exc:
                        if self._logger is not None and hasattr(self._logger, "debug"):
                            self._logger.debug(f"Live WS audioStreamEnd skipped: {exc}")
                return not self._is_recording()
            finally:
                ws_alive = False
                if capture_epoch == self._get_epoch():
                    self.ws_live_connected = False
                pcm_buf.clear()
                await cancel_task_safely(recv_task, logger=self._logger)
        except Exception as exc:
            if self._logger is not None:
                self._logger.warning(f"Live WS fallback triggered: {exc}")
            return False
        finally:
            if capture_epoch == self._get_epoch():
                self.ws_live_connected = False
            if writer is not None:
                try:
                    writer.close()
                except (OSError, RuntimeError):
                    pass

    async def _run_rest_preview_snapshot(self, pcm_bytes: bytes, capture_epoch: int) -> None:
        if self.live_stt_inflight or not self._is_recording() or capture_epoch != self._get_epoch():
            return
        self.live_stt_inflight = True
        self.last_stt_bytes = len(pcm_bytes)
        try:
            snap = pcm_bytes[-160000:] if len(pcm_bytes) > 160000 else pcm_bytes
            snap = apply_mic_sensitivity_gain(snap, self._settings.get_mic_sensitivity())
            wav_bytes = pcm16_to_wav(snap, 16000)
            b64 = base64.b64encode(wav_bytes).decode("ascii")
            cleaned = await asyncio.to_thread(self.transcribe_audio_snapshot_sync, b64, "audio/wav")
            if cleaned and self._is_recording() and capture_epoch == self._get_epoch():
                self._on_transcript(cleaned, capture_epoch)
        except Exception as exc:
            if self._logger is not None:
                self._logger.warning(f"Live STT preview error: {exc}")
        finally:
            self.live_stt_inflight = False

    async def _run_rest_fallback_loop(
        self,
        capture_epoch: int,
        get_speech_state_fn: Callable[[], Tuple[bool, int]],
    ) -> None:
        if self._logger is not None:
            self._logger.info("Using REST snapshot live transcription fallback")
        while (
            self._is_recording()
            and capture_epoch == self._get_epoch()
            and (self.is_pipe or self.pcm_path)
        ):
            if self.new_audio_event is not None:
                self.new_audio_event.clear()
                try:
                    await asyncio.wait_for(self.new_audio_event.wait(), timeout=0.06)
                except asyncio.TimeoutError:
                    pass
            else:
                await asyncio.sleep(0.06)
            if not self._is_recording() or capture_epoch != self._get_epoch():
                break
            if self.is_pipe:
                pcm_bytes = bytes(self.pcm_buf)
            elif self.pcm_path:
                raw_bytes = await asyncio.to_thread(read_file_bytes_sync, self.pcm_path)
                pcm_bytes = extract_pcm_from_audio_bytes(raw_bytes)
                del raw_bytes
                level, has_speech = compute_pcm_level_and_speech(pcm_bytes, self._settings.get_gate_threshold())
                self._on_level(level, has_speech)
            else:
                break

            soft_gate = max(2, self._settings.get_gate_threshold() // 2)
            speech_det, live_lvl = get_speech_state_fn()
            tail_has_audio = speech_det or (live_lvl >= soft_gate)
            if not tail_has_audio and len(pcm_bytes) >= 9600:
                detected, peak_lvl, _ = has_speech_in_pcm(pcm_bytes[-32000:], soft_gate)
                if detected or peak_lvl >= soft_gate:
                    tail_has_audio = True

            if (
                tail_has_audio
                and len(pcm_bytes) >= 9600
                and (len(pcm_bytes) - self.last_stt_bytes) >= 6400
                and not self.live_stt_inflight
                and capture_epoch == self._get_epoch()
            ):
                await self._run_rest_preview_snapshot(pcm_bytes, capture_epoch)

    async def live_transcribe_loop(
        self,
        get_speech_state_fn: Callable[[], Tuple[bool, int]],
    ) -> None:
        ws_task: Optional[asyncio.Task] = None
        capture_epoch = self._get_epoch()
        try:
            ws_task = asyncio.create_task(self._live_ws_stream())
            started_at = time.monotonic()

            while not ws_task.done() and self._is_recording() and capture_epoch == self._get_epoch():
                if not self.ws_live_connected and (time.monotonic() - started_at) >= 1.8:
                    pcm_bytes = bytes(self.pcm_buf) if self.is_pipe else b""
                    if len(pcm_bytes) >= 9600 and (len(pcm_bytes) - self.last_stt_bytes) >= 6400:
                        soft_gate = max(2, self._settings.get_gate_threshold() // 2)
                        speech_det, live_lvl = get_speech_state_fn()
                        if speech_det or live_lvl >= soft_gate:
                            await self._run_rest_preview_snapshot(pcm_bytes, capture_epoch)
                await asyncio.sleep(0.08)

            ws_completed = False
            try:
                ws_completed = await ws_task
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                if self._logger is not None and hasattr(self._logger, "debug"):
                    self._logger.debug(f"Live WS task exited with error, falling back to REST: {exc}")
                ws_completed = False

            if ws_completed or not self._is_recording() or capture_epoch != self._get_epoch():
                return

            await self._run_rest_fallback_loop(capture_epoch, get_speech_state_fn)
        except asyncio.CancelledError:
            pass
        finally:
            await cancel_task_safely(ws_task, logger=self._logger)

    async def terminate_voice_process(self, collect_bytes: bool = False) -> bytes:
        proc = self.proc
        tmp_path = self.pcm_path
        is_pipe = self.is_pipe
        self.proc = None
        self.pcm_path = ""
        self.is_pipe = False
        if proc is not None and proc.returncode is None:
            try:
                proc.terminate()
                await asyncio.wait_for(proc.wait(), timeout=0.8)
            except (asyncio.TimeoutError, ProcessLookupError, OSError):
                try:
                    proc.kill()
                    await asyncio.wait_for(proc.wait(), timeout=0.4)
                except (asyncio.TimeoutError, ProcessLookupError, OSError):
                    pass
        await cancel_task_safely(self.pcm_reader_task)
        self.pcm_reader_task = None
        raw_bytes = b""
        if is_pipe:
            if collect_bytes and len(self.pcm_buf) > 0:
                raw_bytes = bytes(self.pcm_buf)
            self.pcm_buf.clear()
        elif tmp_path and os.path.exists(tmp_path):
            try:
                if collect_bytes:
                    raw_bytes = await asyncio.to_thread(read_file_bytes_sync, tmp_path)
            finally:
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass
        return raw_bytes

    def push_web_chunk(self, pcm_b64: str) -> bool:
        chunk = base64.b64decode(pcm_b64)
        if not chunk:
            return False
        self.pcm_buf.extend(chunk)
        if len(self.pcm_buf) > 640000:
            del self.pcm_buf[:-640000]
        if self.ws_audio_queue is not None:
            if self.ws_audio_queue.full():
                try:
                    self.ws_audio_queue.get_nowait()
                except asyncio.QueueEmpty:
                    pass
            try:
                self.ws_audio_queue.put_nowait(chunk)
            except asyncio.QueueFull:
                pass
        if self.new_audio_event is not None:
            self.new_audio_event.set()
        return True

    def _build_recorder_candidates(self) -> List[Tuple[str, bool, List[str]]]:
        stdbuf_bin = shutil.which("stdbuf")
        candidates: List[Tuple[str, bool, List[str]]] = []
        parecord_bin = shutil.which("parecord")
        if parecord_bin:
            candidates.append(("parecord", True, [parecord_bin, "--channels=1", "--rate=16000", "--format=s16le", "--latency-msec=10", "--raw"]))
        pw_cat_bin = shutil.which("pw-cat")
        if pw_cat_bin:
            pw_cat_cmd = [pw_cat_bin, "--record", "--raw", "--rate=16000", "--channels=1", "--format=s16", "-"]
            if stdbuf_bin:
                pw_cat_cmd = [stdbuf_bin, "-o0"] + pw_cat_cmd
            candidates.append(("pw-cat", True, pw_cat_cmd))
        arecord_bin = shutil.which("arecord")
        if arecord_bin:
            candidates.append(("arecord", True, [arecord_bin, "-f", "S16_LE", "-r", "16000", "-c", "1", "-t", "raw", "-"]))
        pw_record_bin = shutil.which("pw-record")
        if pw_record_bin:
            candidates.append(("pw-record", False, [pw_record_bin, "--format", "s16", "--rate", "16000", "--channels", "1"]))
        return candidates

    async def _probe_recorder_backend(
        self, backend_name: str, is_pipe: bool, base_cmd: List[str], env: Dict[str, str]
    ) -> Tuple[bool, str]:
        tmp_path = ""
        cmd = list(base_cmd)
        if not is_pipe:
            fd, tmp_path = tempfile.mkstemp(prefix="deck_assist_", suffix=".wav")
            os.close(fd)
            cmd.append(tmp_path)

        try:
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                env=env,
                stdout=asyncio.subprocess.PIPE if is_pipe else asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.PIPE,
                limit=262144,
            )
            await asyncio.sleep(0.02)

            if proc.returncode is not None:
                err_out = ""
                try:
                    err_bytes = await asyncio.wait_for(proc.stderr.read(), timeout=0.3)
                    err_out = err_bytes.decode("utf-8", errors="ignore").strip()
                except (asyncio.TimeoutError, OSError):
                    pass

                err_msg = f"{backend_name} exited ({proc.returncode}): {err_out[:120]}"
                if self._logger is not None:
                    self._logger.warning(err_msg)
                if tmp_path:
                    try:
                        os.unlink(tmp_path)
                    except OSError:
                        pass
                return (False, err_msg)

            self.proc = proc
            self.pcm_path = tmp_path
            self.is_pipe = is_pipe
            self.pcm_buf.clear()
            self.backend = backend_name
            self.last_stt_bytes = 0
            self.live_stt_inflight = False
            self.ws_live_connected = False
            self.ws_audio_queue = asyncio.Queue(maxsize=256) if is_pipe else None
            self.new_audio_event = asyncio.Event()

            if is_pipe:
                self.pcm_reader_task = self._track_task(self.pcm_pipe_reader_loop(proc))
            return (True, "")
        except Exception as exc:
            err_msg = f"{backend_name} error: {exc}"
            if self._logger is not None:
                self._logger.warning(err_msg)
            if tmp_path:
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass
            return (False, err_msg)

    async def spawn_native_recorder(self) -> Tuple[bool, str, str, bool]:
        env = resolve_audio_env(self._decky_user)
        candidates = self._build_recorder_candidates()
        if not candidates:
            return (False, "", "No SteamOS native audio recorder found.", True)

        last_err = "Audio recorder failed to start."
        for backend_name, is_pipe, base_cmd in candidates:
            ok, err_msg = await self._probe_recorder_backend(backend_name, is_pipe, base_cmd, env)
            if ok:
                return (True, backend_name, "", False)
            last_err = err_msg

        return (False, "", last_err, True)
