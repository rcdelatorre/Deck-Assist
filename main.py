import asyncio
import base64
import concurrent.futures
import json
import os
import secrets
import shutil
import socket
import struct
import sys
import tempfile
import time
import urllib.parse

import decky

PY_MODULES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "py_modules")
if os.path.isdir(PY_MODULES) and PY_MODULES not in sys.path:
    sys.path.insert(0, PY_MODULES)

from deck_assist.audio_dsp import (
    LivePcmGainSmoother,
    apply_mic_sensitivity_gain,
    clean_transcript_text,
    compute_pcm_level_and_speech,
    extract_pcm_from_audio_bytes,
    gate_threshold_from_sensitivity,
    has_speech_in_pcm,
    normalize_mic_sensitivity,
    pcm16_to_wav,
    read_file_bytes_sync,
    read_pcm_slice_sync,
    resolve_audio_env,
    scale_live_pcm_chunk,
    trim_pcm_silence,
)
from deck_assist.gemini_client import (
    GeminiClient,
    TIP_RESPONSE_SCHEMA,
    VOICE_RESPONSE_SCHEMA,
    build_system_instruction,
    format_gemini_error,
    is_auth_error,
    is_quota_error,
    is_transient_error,
    normalize_profile_fields,
    normalize_tip,
    pick_preferred_error,
    strip_json_fences,
    ws_pack_frame,
    ws_read_message,
)
from deck_assist.screen_vision import capture_screen_snapshot_sync, should_capture_vision
from deck_assist.steam_context import SteamContextResolver
from deck_assist.wifi_key_server import WifiKeyReceiver

SETTINGS_FILE = os.path.join(decky.DECKY_PLUGIN_SETTINGS_DIR, "settings.json")

DEFAULT_SETTINGS = {
    "mic_sensitivity": 68,
    "voice_activation_mode": "push_to_talk",
    "screen_vision_enabled": True,
    "last_focused_id": "",
    "account_profile": {
        "gamer_tag": "DeckPlayer",
        "spoiler_policy": "full",
        "assistant_style": "concise",
        "custom_context": "Playing on Steam Deck OLED (60fps target, gyro aim enabled).",
    },
}


class Plugin:
    """Decky Loader backend entrypoint composing modular SteamOS, audio, vision, and Gemini services."""

    def __init__(self):
        self.settings = json.loads(json.dumps(DEFAULT_SETTINGS))
        self._decky_user = getattr(decky, "DECKY_USER", "")
        self._settings_lock = __import__("threading").Lock()
        self._gemini = GeminiClient(self._get_api_key, logger=decky.logger)
        self._live_ws_host = "generativelanguage.googleapis.com"
        self._live_ws_port = 443
        self._live_ws_ssl = self._gemini.ssl_context
        self._steam = SteamContextResolver(self._decky_user)
        self._wifi = WifiKeyReceiver(
            save_and_verify_fn=self.save_and_verify_api_key,
            get_status_key_info_fn=lambda: (bool(self._get_api_key()), self._mask_secret(self._get_api_key())),
            logger=decky.logger,
        )
        self._conversation_history: list = []

        self._voice_proc = None
        self._voice_pcm_path = ""
        self._voice_is_pipe = False
        self._voice_pcm_buf = bytearray()
        self._voice_backend = ""
        self._voice_lock = asyncio.Lock()
        self._voice_timeout_task = None
        self._pcm_reader_task = None
        self._live_stt_task = None
        self._ws_audio_queue = None
        self._voice_new_audio_event = None
        self._screen_capture_task = None
        self._voice_screen_b64 = ""
        self._voice_screen_mime = ""
        self._voice_screen_ts = 0.0
        self._pending_voice_audio_b64 = ""
        self._pending_voice_audio_mime = "audio/wav"
        self._retry_voice_audio_b64 = ""
        self._retry_voice_audio_mime = "audio/wav"
        self._retry_voice_transcript = ""
        self._retry_voice_is_game = True
        self._live_stt_inflight = False
        self._ws_live_connected = False
        self._voice_capture_epoch = 0
        self._prewarm_ws = None
        self._prewarm_lock = asyncio.Lock()
        self._prewarm_task = None
        self._voice_last_stt_bytes = 0
        self._voice_state = "idle"
        self._voice_seq = 0
        self._voice_live_transcript = ""
        self._voice_live_level = 0
        self._voice_speech_detected = False
        self._voice_last_transcript = ""
        self._voice_last_tip = None
        self._voice_last_error = ""

    def _clear_retry_voice_payload(self) -> None:
        self._retry_voice_audio_b64 = ""
        self._retry_voice_audio_mime = "audio/wav"
        self._retry_voice_transcript = ""
        self._retry_voice_is_game = True

    def _sweep_stale_temp_files(self, max_age_sec: float = 300.0) -> None:
        now = time.time()
        tmp_dir = tempfile.gettempdir()
        try:
            for entry in os.listdir(tmp_dir):
                if entry.startswith("deck_assist_") and (entry.endswith(".pcm") or entry.endswith(".wav")):
                    full = os.path.join(tmp_dir, entry)
                    if full == self._voice_pcm_path:
                        continue
                    try:
                        if max_age_sec <= 0 or (now - os.path.getmtime(full)) >= max_age_sec:
                            os.unlink(full)
                    except OSError:
                        pass
        except OSError:
            pass
        cfg_dir = os.path.dirname(SETTINGS_FILE)
        if cfg_dir and os.path.isdir(cfg_dir):
            try:
                for entry in os.listdir(cfg_dir):
                    if entry.startswith(".settings_") and entry.endswith(".tmp"):
                        full = os.path.join(cfg_dir, entry)
                        try:
                            if max_age_sec <= 0 or (now - os.path.getmtime(full)) >= min(max_age_sec, 60.0):
                                os.unlink(full)
                        except OSError:
                            pass
            except OSError:
                pass

    async def _main(self):
        await asyncio.to_thread(self._sweep_stale_temp_files, 300.0)
        self._load_settings()
        decky.logger.info("Deck Assist initialized (pure stdlib backend)")

    async def _unload(self):
        await self._wifi.stop()
        await self._close_prewarmed_ws()
        await self.cancel_native_voice_capture()
        await asyncio.to_thread(self._sweep_stale_temp_files, 0.0)
        self._gemini.close()
        self._gemini.clear_cooldowns()
        self._clear_screen_snapshot()
        self._pending_voice_audio_b64 = ""
        self._pending_voice_audio_mime = "audio/wav"
        self._clear_retry_voice_payload()
        self._voice_last_tip = None
        self._voice_last_transcript = ""
        self._voice_last_error = ""
        self._conversation_history.clear()
        self._steam.reset_caches()
        decky.logger.info("Deck Assist unloaded cleanly")

    async def _uninstall(self):
        decky.logger.info("Deck Assist uninstalled")

    async def _migration(self):
        decky.logger.info("Deck Assist migration check complete")

    def _get_mic_sensitivity(self) -> int:
        return normalize_mic_sensitivity(self.settings.get("mic_sensitivity", 75), 75)

    def _get_gate_threshold(self) -> int:
        return gate_threshold_from_sensitivity(self._get_mic_sensitivity())

    def _load_settings(self) -> None:
        if os.path.exists(SETTINGS_FILE):
            try:
                with open(SETTINGS_FILE, "r", encoding="utf-8") as f:
                    loaded = json.load(f)
                if isinstance(loaded, dict):
                    profile = loaded.pop("account_profile", None)
                    self.settings.update(loaded)
                    if isinstance(profile, dict):
                        profile.pop("linked_email", None)
                        self.settings["account_profile"].update(profile)
                    normalize_profile_fields(self.settings["account_profile"])
                    self.settings["mic_sensitivity"] = normalize_mic_sensitivity(
                        self.settings.get("mic_sensitivity", 75), 75
                    )
                    self.settings["screen_vision_enabled"] = bool(
                        self.settings.get("screen_vision_enabled", True)
                    )
                    self.settings["last_focused_id"] = str(self.settings.get("last_focused_id") or "")[:64]
                    for legacy_key in (
                        "voice_trigger_binding",
                        "overlay_enabled",
                        "auto_tips_enabled",
                        "auto_tip_interval_sec",
                        "dialog_toggle_binding",
                        "trackpad_sensitivity",
                        "tts_enabled",
                        "tts_voice",
                        "companion_url",
                        "companion_id_token",
                        "companion_refresh_token",
                        "google_oauth_access_token",
                        "google_refresh_token",
                        "google_oauth_client_id",
                        "google_oauth_client_secret",
                        "google_token_expires_at",
                    ):
                        self.settings.pop(legacy_key, None)
            except Exception as exc:
                decky.logger.error(f"Failed loading settings: {exc}")

    def _save_settings_disk(self) -> None:
        with self._settings_lock:
            cfg_dir = os.path.dirname(SETTINGS_FILE)
            os.makedirs(cfg_dir, exist_ok=True)
            snapshot = json.loads(json.dumps(self.settings))
            fd, tmp_path = tempfile.mkstemp(prefix=".settings_", suffix=".tmp", dir=cfg_dir)
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    json.dump(snapshot, f, indent=2)
                    f.flush()
                    os.fsync(f.fileno())
                try:
                    os.chmod(tmp_path, 0o600)
                except OSError:
                    pass
                os.replace(tmp_path, SETTINGS_FILE)
            except Exception:
                try:
                    if os.path.exists(tmp_path):
                        os.unlink(tmp_path)
                except OSError:
                    pass
                raise

    @staticmethod
    def _mask_secret(value: str) -> str:
        if not value:
            return ""
        if len(value) >= 10:
            return f"{value[:4]}••••{value[-4:]}"
        return "Configured"

    def _get_api_key(self) -> str:
        return (
            os.environ.get("GEMINI_API_KEY", "").strip()
            or str(self.settings.get("gemini_api_key", "")).strip()
        )

    def _public_settings_dict(self) -> dict:
        safe = json.loads(json.dumps(self.settings))
        safe.pop("gemini_api_key", None)
        api_key = self._get_api_key()
        safe["mic_sensitivity"] = self._get_mic_sensitivity()
        safe["gate_threshold"] = self._get_gate_threshold()
        safe["has_api_key"] = bool(api_key)
        safe["key_masked"] = self._mask_secret(api_key)
        return safe

    async def get_settings(self):
        return self._public_settings_dict()

    async def save_settings(self, updated: dict):
        if not isinstance(updated, dict):
            return {"ok": False, "error": "Invalid settings payload"}
        clean = dict(updated)
        for ro_key in ("has_api_key", "key_masked", "gate_threshold", "voice_trigger_binding"):
            clean.pop(ro_key, None)
        if "gemini_api_key" in clean:
            cand_key = str(clean.get("gemini_api_key") or "").strip()
            if not cand_key:
                clean.pop("gemini_api_key", None)
        profile = clean.pop("account_profile", None)
        if "mic_sensitivity" in clean:
            clean["mic_sensitivity"] = normalize_mic_sensitivity(
                clean.get("mic_sensitivity"), self._get_mic_sensitivity()
            )
        if "screen_vision_enabled" in clean:
            clean["screen_vision_enabled"] = bool(clean.get("screen_vision_enabled"))
        if "last_focused_id" in clean:
            clean["last_focused_id"] = str(clean.get("last_focused_id") or "")[:64]
        self.settings.update(clean)
        if isinstance(profile, dict):
            self.settings["account_profile"].update(profile)
        normalize_profile_fields(self.settings["account_profile"])
        await asyncio.to_thread(self._save_settings_disk)
        return {"ok": True, "settings": self._public_settings_dict()}

    async def save_and_verify_api_key(self, raw_key: str):
        clean = str(raw_key or "").strip()
        if len(clean) < 12:
            return {"ok": False, "error": "Enter a valid Gemini API key (starts with AIza...)."}
        check = await asyncio.to_thread(self._gemini.verify_api_key_sync, clean)
        if not check.get("ok"):
            return check
        self.settings["gemini_api_key"] = clean
        await asyncio.to_thread(self._save_settings_disk)
        return {"ok": True, "key_masked": self._mask_secret(clean)}

    async def clear_api_key(self):
        self.settings.pop("gemini_api_key", None)
        await asyncio.to_thread(self._save_settings_disk)
        return {"ok": True}

    async def start_wifi_key_receiver(self):
        return await self._wifi.start()

    async def stop_wifi_key_receiver(self):
        await self._wifi.stop()
        return {"ok": True}

    async def get_wifi_receiver_status(self):
        return await self._wifi.status()

    async def detect_active_game(self, frontend_title: str = "", frontend_appid: int = 0, frontend_meta: str = ""):
        return await asyncio.to_thread(
            self._steam.resolve_game_context_sync, frontend_title, frontend_appid, frontend_meta, False
        )

    def _clear_screen_snapshot(self) -> None:
        self._voice_screen_b64 = ""
        self._voice_screen_mime = ""
        self._voice_screen_ts = 0.0

    def _consume_voice_screen_snapshot(self) -> tuple:
        b64 = self._voice_screen_b64
        mime = self._voice_screen_mime or "image/jpeg"
        ts = self._voice_screen_ts
        self._clear_screen_snapshot()
        if b64 and (time.monotonic() - ts) <= 30.0:
            return (b64, mime)
        return ("", "")

    async def _prefetch_voice_screen_snapshot(self) -> None:
        try:
            b64, mime = await asyncio.to_thread(
                capture_screen_snapshot_sync, self._decky_user, 2.0, decky.logger
            )
            if b64 and self._voice_state == "recording":
                self._voice_screen_b64 = b64
                self._voice_screen_mime = mime or "image/jpeg"
                self._voice_screen_ts = time.monotonic()
        except asyncio.CancelledError:
            pass
        except Exception:
            pass

    async def capture_clean_screen_snapshot(self):
        if not bool(self.settings.get("screen_vision_enabled", True)):
            return {"ok": True, "captured": False}
        try:
            b64, mime = await asyncio.to_thread(
                capture_screen_snapshot_sync, self._decky_user, 1.35, decky.logger
            )
            if b64:
                self._voice_screen_b64 = b64
                self._voice_screen_mime = mime or "image/jpeg"
                self._voice_screen_ts = time.monotonic()
                return {"ok": True, "captured": True}
        except Exception as exc:
            decky.logger.warning(f"Clean screen snapshot failed: {exc}")
        return {"ok": True, "captured": False}

    def _format_history_block(self) -> str:
        if not self._conversation_history:
            return ""
        items = []
        for turn in self._conversation_history[-4:]:
            q = str(turn.get("q") or "")[:140]
            a = str(turn.get("a") or "")[:180]
            g = str(turn.get("game") or "")[:60]
            if q or a:
                prefix = f"[{g}] " if g else ""
                items.append(f'- {prefix}Q: "{q}" -> A: {a}')
        return ("Recent session Q&A (for follow-up context only):\n" + "\n".join(items)) if items else ""

    def _record_history_turn(self, game_title: str, question: str, answer: str, scope: str) -> None:
        self._conversation_history.append({
            "game": str(game_title or "")[:60],
            "q": str(question or "")[:140],
            "a": str(answer or "")[:180],
            "scope": scope,
        })
        if len(self._conversation_history) > 4:
            self._conversation_history = self._conversation_history[-4:]

    async def ask_gemini(
        self,
        prompt: str,
        game_title: str = "",
        scene_context: str = "",
        game_context_json: str = "",
    ):
        if not self._get_api_key():
            return {"error": "Gemini API key not set. Open Decky Menu (•••) -> Deck Assist to add your API key."}
        try:
            ctx = await asyncio.to_thread(self._steam.resolve_game_context_sync, game_title, 0, game_context_json, True)
            resolved_title = ctx["title"]
            is_game = bool(ctx["is_game"])
            vision_enabled = bool(self.settings.get("screen_vision_enabled", True))
            shot_b64, shot_mime = self._consume_voice_screen_snapshot()
            if not vision_enabled:
                shot_b64, shot_mime = ("", "")
            elif not shot_b64:
                shot_b64, shot_mime = await asyncio.to_thread(
                    capture_screen_snapshot_sync, self._decky_user, 2.4, decky.logger
                )
            has_vision = bool(shot_b64 and vision_enabled)
            profile = self.settings.get("account_profile", {})
            normalize_profile_fields(profile)
            spoiler = profile.get("spoiler_policy", "balanced")
            style = profile.get("assistant_style", "concise")
            sys_instr = build_system_instruction(
                self.settings,
                resolved_title,
                scene_context,
                is_game=is_game,
                game_ctx=ctx,
                has_vision=has_vision,
            )
            history_block = self._format_history_block()
            effective = "\n\n".join(
                part
                for part in (
                    history_block,
                    f'Player question: "{prompt}"',
                    f"Answer directly (Spoiler Policy: {spoiler}, Style: {style}).",
                )
                if part
            )
            parts = [{"text": effective}]
            if has_vision:
                parts.insert(0, {"inlineData": {"mimeType": shot_mime or "image/jpeg", "data": shot_b64}})
            raw = await asyncio.to_thread(self._gemini.call_model_sync, parts, sys_instr, True)
            tip_data = normalize_tip(raw, resolved_title, is_game=is_game, used_vision=has_vision)
            self._record_history_turn(resolved_title, prompt, tip_data["tip"], tip_data["contextScope"])
            self._voice_last_tip = tip_data
            self._voice_last_error = ""
            self._voice_seq += 1
            return {"ok": True, "tipData": tip_data}
        except Exception as exc:
            decky.logger.error(f"Gemini error: {exc}")
            self._voice_last_error = str(exc)
            self._voice_seq += 1
            return {"error": str(exc)}

    def _transcribe_audio_snapshot_sync(self, audio_b64: str, mime_type: str = "audio/wav") -> str:
        audio_part = {"inlineData": {"mimeType": mime_type, "data": audio_b64}}
        prompt_part = {
            "text": 'Transcribe spoken words verbatim. Output only spoken words, or "[inaudible]".'
        }
        ordered = self._gemini.ordered_models(("gemini-3.5-transcribe", "gemini-3.1-flash-lite"))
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
                decky.logger.warning(f"Live snapshot STT {model} failed: {msg}")
        return ""

    async def _pcm_pipe_reader_loop(self, proc) -> None:
        if proc is None or proc.stdout is None:
            return
        total_read = 0
        try:
            while self._voice_state == "recording":
                chunk = await proc.stdout.read(640)
                if not chunk:
                    if total_read == 0 and self._voice_state == "recording":
                        err_txt = ""
                        try:
                            if proc.stderr is not None:
                                err_bytes = await asyncio.wait_for(proc.stderr.read(), timeout=0.2)
                                err_txt = err_bytes.decode("utf-8", errors="ignore").strip()
                        except Exception:
                            pass
                        decky.logger.warning(f"Audio pipe {self._voice_backend} closed with 0 bytes: {err_txt[:160]}")
                    break
                if self._voice_state != "recording":
                    break
                total_read += len(chunk)
                self._voice_pcm_buf.extend(chunk)
                if len(self._voice_pcm_buf) > 640000:
                    del self._voice_pcm_buf[:-640000]
                tail = bytes(self._voice_pcm_buf[-1600:])
                level, has_speech = compute_pcm_level_and_speech(tail, self._get_gate_threshold())
                self._voice_live_level = level
                if has_speech:
                    self._voice_speech_detected = True
                if self._ws_audio_queue is not None:
                    if self._ws_audio_queue.full():
                        try:
                            self._ws_audio_queue.get_nowait()
                        except Exception:
                            pass
                    try:
                        self._ws_audio_queue.put_nowait(chunk)
                    except Exception:
                        pass
                if self._voice_new_audio_event is not None:
                    self._voice_new_audio_event.set()
        except asyncio.CancelledError:
            pass
        except Exception as exc:
            decky.logger.warning(f"PCM pipe reader stopped: {exc}")

    async def _open_live_ws_connection(self, timeout_sec: float = 3.5):
        api_key = self._get_api_key()
        if not api_key:
            return None
        host = self._live_ws_host
        port = int(self._live_ws_port or 443)
        ws_path = f"/ws/google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContent?key={urllib.parse.quote(api_key)}"
        writer = None
        try:
            reader, writer = await asyncio.wait_for(
                asyncio.open_connection(host, port, ssl=self._live_ws_ssl),
                timeout=timeout_sec,
            )
            sock = writer.get_extra_info("socket")
            if sock is not None:
                try:
                    sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                except Exception:
                    pass
            ws_key = base64.b64encode(secrets.token_bytes(16)).decode("ascii")
            handshake = (
                f"GET {ws_path} HTTP/1.1\r\n"
                f"Host: {host}\r\n"
                "Upgrade: websocket\r\n"
                "Connection: Upgrade\r\n"
                f"Sec-WebSocket-Key: {ws_key}\r\n"
                "Sec-WebSocket-Version: 13\r\n\r\n"
            ).encode("ascii")
            writer.write(handshake)
            await writer.drain()
            resp_head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), timeout=timeout_sec)
            status_line = resp_head.split(b"\r\n", 1)[0].decode("ascii", errors="ignore")
            if " 101 " not in status_line:
                decky.logger.warning(f"Live WS upgrade rejected ({status_line})")
                writer.close()
                return None

            setup_msg = json.dumps({
                "setup": {
                    "model": "models/gemini-3.5-transcribe-live",
                    "generationConfig": {"responseModalities": ["TEXT"]},
                    "inputAudioTranscription": {"languageCodes": []},
                }
            }).encode("utf-8")
            writer.write(ws_pack_frame(0x1, setup_msg))
            await writer.drain()

            setup_ok = False
            while not setup_ok:
                op, data = await asyncio.wait_for(ws_read_message(reader), timeout=timeout_sec)
                if op == 0x8:
                    code = struct.unpack("!H", data[:2])[0] if len(data) >= 2 else 0
                    reason = data[2:].decode("utf-8", errors="ignore") if len(data) > 2 else ""
                    decky.logger.warning(f"Live WS closed during setup ({code} {reason})")
                    writer.close()
                    return None
                if op == 0x9:
                    writer.write(ws_pack_frame(0xA, data))
                    await writer.drain()
                    continue
                if op in (0x1, 0x2):
                    parsed = json.loads(data.decode("utf-8", errors="ignore"))
                    if "error" in parsed:
                        decky.logger.warning(f"Live WS setup error ({parsed.get('error')})")
                        writer.close()
                        return None
                    if "setupComplete" in parsed:
                        setup_ok = True
            return (reader, writer)
        except Exception as exc:
            decky.logger.warning(f"Live WS connect failed: {exc}")
            if writer is not None:
                try:
                    writer.close()
                except Exception:
                    pass
            return None

    async def _close_prewarmed_ws(self) -> None:
        if self._prewarm_task is not None and not self._prewarm_task.done():
            self._prewarm_task.cancel()
            try:
                await self._prewarm_task
            except BaseException:
                pass
        self._prewarm_task = None
        async with self._prewarm_lock:
            held = self._prewarm_ws
            self._prewarm_ws = None
        if held is not None:
            _, writer, _ = held
            try:
                writer.close()
            except Exception:
                pass

    async def _claim_prewarmed_ws(self):
        async with self._prewarm_lock:
            held = self._prewarm_ws
            self._prewarm_ws = None
        if held is None:
            return None
        reader, writer, created_at = held
        if (time.monotonic() - created_at) > 22.0 or reader.at_eof() or writer.is_closing():
            try:
                writer.close()
            except Exception:
                pass
            return None
        return (reader, writer)

    async def prewarm_live_ws(self):
        if not self._get_api_key():
            return {"ok": False}
        if self._voice_state == "recording":
            return {"ok": False, "busy": True}
        async with self._prewarm_lock:
            held = self._prewarm_ws
            if held is not None:
                reader, writer, created_at = held
                if (time.monotonic() - created_at) <= 18.0 and not reader.at_eof() and not writer.is_closing():
                    return {"ok": True, "warm": True}
                self._prewarm_ws = None
                try:
                    writer.close()
                except Exception:
                    pass
        if self._prewarm_task is not None and not self._prewarm_task.done():
            return {"ok": True, "warming": True}

        async def _warm():
            pair = await self._open_live_ws_connection(timeout_sec=3.5)
            if pair is None:
                return
            reader, writer = pair
            if self._voice_state == "recording":
                try:
                    writer.close()
                except Exception:
                    pass
                return
            async with self._prewarm_lock:
                old = self._prewarm_ws
                self._prewarm_ws = (reader, writer, time.monotonic())
            if old is not None:
                try:
                    old[1].close()
                except Exception:
                    pass
            try:
                await asyncio.to_thread(self._gemini.warm_https_connection)
            except Exception:
                pass

        self._prewarm_task = asyncio.create_task(_warm())
        return {"ok": True}

    @staticmethod
    def _join_transcript_piece(base: str, piece: str) -> str:
        if not piece:
            return base
        if not base:
            return piece
        if base.endswith((" ", "\n")) or piece.startswith((" ", ".", ",", "!", "?", ";", ":", "'", '"', ")", "]", "}")):
            return base + piece
        return base + " " + piece

    async def _live_ws_stream(self) -> bool:
        if not self._get_api_key():
            return False
        capture_epoch = self._voice_capture_epoch
        writer = None
        try:
            pair = await self._claim_prewarmed_ws()
            if pair is None:
                pair = await self._open_live_ws_connection(timeout_sec=3.5)
            if pair is None or capture_epoch != self._voice_capture_epoch:
                if pair is not None:
                    _, early_writer = pair
                    try:
                        early_writer.close()
                    except Exception:
                        pass
                return False
            reader, writer = pair
            self._ws_live_connected = True
            ws_write_lock = asyncio.Lock()

            async def _ws_send(opcode: int, payload: bytes) -> None:
                async with ws_write_lock:
                    if not writer.is_closing():
                        writer.write(ws_pack_frame(opcode, payload))
                        await writer.drain()

            async def _on_ping(ping_payload: bytes) -> None:
                await _ws_send(0xA, ping_payload)

            decky.logger.info("Live WS transcribe session streaming (gemini-3.5-transcribe-live)")
            committed = ""
            interim = ""
            read_offset = 0
            ws_alive = True
            gain_smoother = LivePcmGainSmoother(self._get_mic_sensitivity())

            async def _recv_loop():
                nonlocal committed, interim, ws_alive
                try:
                    while ws_alive and self._voice_state == "recording" and capture_epoch == self._voice_capture_epoch:
                        op, data = await ws_read_message(reader, on_ping=_on_ping)
                        if op == 0x8:
                            code = struct.unpack("!H", data[:2])[0] if len(data) >= 2 else 0
                            reason = data[2:].decode("utf-8", errors="ignore") if len(data) > 2 else ""
                            decky.logger.warning(f"Live WS closed by server ({code} {reason})")
                            ws_alive = False
                            break
                        if op == 0x9:
                            await _ws_send(0xA, data)
                            continue
                        if op in (0x1, 0x2):
                            msg = json.loads(data.decode("utf-8", errors="ignore"))
                            if "error" in msg:
                                decky.logger.warning(f"Live WS server error: {msg.get('error')}")
                                ws_alive = False
                                break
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
                                    committed = self._join_transcript_piece(committed, interim.strip())
                                    interim = ""
                                else:
                                    continue
                            if f_txt:
                                committed = self._join_transcript_piece(committed, f_txt)
                                interim = ""
                            if i_txt:
                                interim = self._join_transcript_piece("", i_txt)
                            combined = " ".join(self._join_transcript_piece(committed, interim).split()).strip()
                            if combined and self._voice_state == "recording" and capture_epoch == self._voice_capture_epoch:
                                self._voice_live_transcript = combined
                except asyncio.CancelledError:
                    ws_alive = False
                except Exception as exc:
                    decky.logger.warning(f"Live WS recv stopped: {exc}")
                    ws_alive = False

            recv_task = asyncio.create_task(_recv_loop())
            pcm_buf = bytearray()
            try:
                if self._voice_is_pipe and self._ws_audio_queue is not None:
                    while ws_alive and self._voice_state == "recording" and capture_epoch == self._voice_capture_epoch:
                        while not self._ws_audio_queue.empty():
                            try:
                                pcm_buf.extend(self._ws_audio_queue.get_nowait())
                            except Exception:
                                break
                        if len(pcm_buf) < 640:
                            try:
                                wait_sec = 0.015 if len(pcm_buf) > 0 else 0.06
                                chunk = await asyncio.wait_for(self._ws_audio_queue.get(), timeout=wait_sec)
                                if chunk:
                                    pcm_buf.extend(chunk)
                            except asyncio.TimeoutError:
                                pass
                        if self._voice_state != "recording" or not ws_alive or capture_epoch != self._voice_capture_epoch:
                            break
                        if not pcm_buf:
                            continue
                        if len(pcm_buf) > 65536:
                            del pcm_buf[:-65536]
                        sens_now = self._get_mic_sensitivity()
                        while len(pcm_buf) > 0 and ws_alive and self._voice_state == "recording" and capture_epoch == self._voice_capture_epoch:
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
                            await _ws_send(0x1, audio_msg)
                else:
                    while ws_alive and self._voice_state == "recording" and capture_epoch == self._voice_capture_epoch and self._voice_pcm_path:
                        await asyncio.sleep(0.02)
                        if self._voice_state != "recording" or capture_epoch != self._voice_capture_epoch or not self._voice_pcm_path:
                            break
                        chunk, read_offset = await asyncio.to_thread(
                            read_pcm_slice_sync, self._voice_pcm_path, read_offset
                        )
                        if chunk:
                            pcm_buf.extend(chunk)
                            if len(pcm_buf) > 65536:
                                del pcm_buf[:-65536]
                            level, has_speech = compute_pcm_level_and_speech(
                                bytes(pcm_buf[-1600:]), self._get_gate_threshold()
                            )
                            self._voice_live_level = level
                            if has_speech:
                                self._voice_speech_detected = True
                            sens_now = self._get_mic_sensitivity()
                            while len(pcm_buf) >= 640 and ws_alive and self._voice_state == "recording" and capture_epoch == self._voice_capture_epoch:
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
                                await _ws_send(0x1, audio_msg)
                if ws_alive and self._voice_state != "recording":
                    try:
                        await _ws_send(0x1, json.dumps({"realtimeInput": {"audioStreamEnd": True}}).encode("utf-8"))
                    except Exception:
                        pass
                return self._voice_state != "recording"
            finally:
                ws_alive = False
                if capture_epoch == self._voice_capture_epoch:
                    self._ws_live_connected = False
                pcm_buf.clear()
                recv_task.cancel()
                try:
                    await recv_task
                except BaseException:
                    pass
        except Exception as exc:
            decky.logger.warning(f"Live WS fallback triggered: {exc}")
            return False
        finally:
            if capture_epoch == self._voice_capture_epoch:
                self._ws_live_connected = False
            if writer is not None:
                try:
                    writer.close()
                except Exception:
                    pass

    async def _run_rest_preview_snapshot(self, pcm_bytes: bytes, capture_epoch: int) -> None:
        if self._live_stt_inflight or self._voice_state != "recording" or capture_epoch != self._voice_capture_epoch:
            return
        self._live_stt_inflight = True
        self._voice_last_stt_bytes = len(pcm_bytes)
        try:
            snap = pcm_bytes[-160000:] if len(pcm_bytes) > 160000 else pcm_bytes
            snap = apply_mic_sensitivity_gain(snap, self._get_mic_sensitivity())
            wav_bytes = pcm16_to_wav(snap, 16000)
            b64 = base64.b64encode(wav_bytes).decode("ascii")
            cleaned = await asyncio.to_thread(self._transcribe_audio_snapshot_sync, b64, "audio/wav")
            if cleaned and self._voice_state == "recording" and capture_epoch == self._voice_capture_epoch:
                self._voice_live_transcript = cleaned
        except Exception as exc:
            decky.logger.warning(f"Live STT preview error: {exc}")
        finally:
            self._live_stt_inflight = False

    async def _live_transcribe_loop(self) -> None:
        ws_task = None
        capture_epoch = self._voice_capture_epoch
        try:
            ws_task = asyncio.create_task(self._live_ws_stream())
            started_at = time.monotonic()

            # Assist with fast REST preview if Live WS is still handshaking past 1.8s so UI shows words promptly.
            while not ws_task.done() and self._voice_state == "recording" and capture_epoch == self._voice_capture_epoch:
                if not self._ws_live_connected and (time.monotonic() - started_at) >= 1.8:
                    pcm_bytes = bytes(self._voice_pcm_buf) if self._voice_is_pipe else b""
                    if len(pcm_bytes) >= 9600 and (len(pcm_bytes) - self._voice_last_stt_bytes) >= 6400:
                        soft_gate = max(2, self._get_gate_threshold() // 2)
                        if self._voice_speech_detected or self._voice_live_level >= soft_gate:
                            await self._run_rest_preview_snapshot(pcm_bytes, capture_epoch)
                await asyncio.sleep(0.08)

            ws_completed = False
            try:
                ws_completed = await ws_task
            except asyncio.CancelledError:
                raise
            except Exception:
                ws_completed = False

            if ws_completed or self._voice_state != "recording" or capture_epoch != self._voice_capture_epoch:
                return

            decky.logger.info("Using REST snapshot live transcription fallback")
            while (
                self._voice_state == "recording"
                and capture_epoch == self._voice_capture_epoch
                and (self._voice_is_pipe or self._voice_pcm_path)
            ):
                if self._voice_new_audio_event is not None:
                    self._voice_new_audio_event.clear()
                    try:
                        await asyncio.wait_for(self._voice_new_audio_event.wait(), timeout=0.06)
                    except asyncio.TimeoutError:
                        pass
                else:
                    await asyncio.sleep(0.06)
                if self._voice_state != "recording" or capture_epoch != self._voice_capture_epoch:
                    break
                if self._voice_is_pipe:
                    pcm_bytes = bytes(self._voice_pcm_buf)
                elif self._voice_pcm_path:
                    raw_bytes = await asyncio.to_thread(read_file_bytes_sync, self._voice_pcm_path)
                    pcm_bytes = extract_pcm_from_audio_bytes(raw_bytes)
                    del raw_bytes
                    level, has_speech = compute_pcm_level_and_speech(pcm_bytes, self._get_gate_threshold())
                    self._voice_live_level = level
                    if has_speech:
                        self._voice_speech_detected = True
                else:
                    break

                soft_gate = max(2, self._get_gate_threshold() // 2)
                tail_has_audio = self._voice_speech_detected or (self._voice_live_level >= soft_gate)
                if not tail_has_audio and len(pcm_bytes) >= 9600:
                    detected, peak_lvl, _ = has_speech_in_pcm(pcm_bytes[-32000:], soft_gate)
                    if detected or peak_lvl >= soft_gate:
                        tail_has_audio = True

                if (
                    tail_has_audio
                    and len(pcm_bytes) >= 9600
                    and (len(pcm_bytes) - self._voice_last_stt_bytes) >= 6400
                    and not self._live_stt_inflight
                    and capture_epoch == self._voice_capture_epoch
                ):
                    await self._run_rest_preview_snapshot(pcm_bytes, capture_epoch)
        except asyncio.CancelledError:
            pass
        finally:
            await self._cancel_task_safely(ws_task)

    @staticmethod
    async def _cancel_task_safely(task) -> None:
        if task is None:
            return
        if not task.done():
            task.cancel()
        try:
            await task
        except BaseException:
            pass

    async def _terminate_voice_process(self, collect_bytes: bool = False) -> bytes:
        proc = self._voice_proc
        tmp_path = self._voice_pcm_path
        is_pipe = self._voice_is_pipe
        self._voice_proc = None
        self._voice_pcm_path = ""
        self._voice_is_pipe = False
        if proc is not None and proc.returncode is None:
            try:
                proc.terminate()
                await asyncio.wait_for(proc.wait(), timeout=0.8)
            except Exception:
                try:
                    proc.kill()
                    await asyncio.wait_for(proc.wait(), timeout=0.4)
                except Exception:
                    pass
        await self._cancel_task_safely(self._pcm_reader_task)
        self._pcm_reader_task = None
        raw_bytes = b""
        if is_pipe:
            if collect_bytes and len(self._voice_pcm_buf) > 0:
                raw_bytes = bytes(self._voice_pcm_buf)
            self._voice_pcm_buf.clear()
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

    async def _cleanup_voice_proc(self, preserve_screen: bool = False) -> None:
        self._voice_capture_epoch += 1
        self._ws_live_connected = False
        await self._cancel_task_safely(self._live_stt_task)
        self._live_stt_task = None
        if not preserve_screen:
            await self._cancel_task_safely(self._screen_capture_task)
            self._screen_capture_task = None
            self._clear_screen_snapshot()
        self._live_stt_inflight = False
        self._ws_audio_queue = None
        self._voice_new_audio_event = None
        await self._cancel_task_safely(self._voice_timeout_task)
        self._voice_timeout_task = None
        await self._terminate_voice_process(collect_bytes=False)

    async def _voice_safety_timeout(self) -> None:
        try:
            await asyncio.sleep(20.0)
            if self._voice_state == "recording":
                decky.logger.info("Voice capture auto-stopped at 20s safety limit")
                await self.cancel_native_voice_capture()
                self._voice_last_error = "Voice recording auto-stopped at 20s limit to protect memory."
                self._voice_seq += 1
        except asyncio.CancelledError:
            pass

    async def get_voice_state(self):
        return {
            "state": self._voice_state,
            "seq": self._voice_seq,
            "backend": self._voice_backend,
            "live_transcript": self._voice_live_transcript,
            "mic_level": self._voice_live_level,
            "gate_threshold": self._get_gate_threshold(),
            "speech_detected": self._voice_speech_detected,
            "transcript": self._voice_last_transcript,
            "tipData": self._voice_last_tip,
            "error": self._voice_last_error,
            "can_retry_last": bool(self._retry_voice_transcript or self._retry_voice_audio_b64),
        }

    async def transcribe_live_preview(self, audio_b64: str, mime_type: str = "audio/wav"):
        if not self._get_api_key() or not audio_b64:
            return {"ok": False, "transcript": ""}
        try:
            audio_bytes = base64.b64decode(audio_b64)
            if mime_type == "audio/wav" and len(audio_bytes) > 46:
                pcm_part = extract_pcm_from_audio_bytes(audio_bytes)
                soft_gate = max(2, self._get_gate_threshold() // 2)
                has_speech, level, _ = has_speech_in_pcm(pcm_part, soft_gate)
                self._voice_live_level = level
                if has_speech:
                    self._voice_speech_detected = True
                if not has_speech:
                    return {"ok": True, "transcript": ""}
            cleaned = await asyncio.to_thread(self._transcribe_audio_snapshot_sync, audio_b64, mime_type)
            if cleaned and self._voice_state == "recording":
                self._voice_live_transcript = cleaned
            return {"ok": True, "transcript": cleaned}
        except Exception:
            return {"ok": False, "transcript": ""}

    async def start_web_live_stream(self):
        if not self._get_api_key():
            return {"ok": False}
        async with self._voice_lock:
            await self._cleanup_voice_proc(preserve_screen=True)
            self._clear_retry_voice_payload()
            self._voice_capture_epoch += 1
            self._voice_last_error = ""
            self._voice_backend = "webaudio"
            self._voice_is_pipe = True
            self._voice_pcm_buf.clear()
            self._voice_live_transcript = ""
            self._voice_live_level = 0
            self._voice_speech_detected = False
            self._voice_last_stt_bytes = 0
            self._live_stt_inflight = False
            self._ws_live_connected = False
            self._ws_audio_queue = asyncio.Queue(maxsize=256)
            self._voice_new_audio_event = asyncio.Event()
            self._voice_state = "recording"
            self._voice_timeout_task = asyncio.create_task(self._voice_safety_timeout())
            self._live_stt_task = asyncio.create_task(self._live_transcribe_loop())
            return {"ok": True}

    async def push_web_live_pcm(self, pcm_b64: str):
        if self._voice_state != "recording" or not pcm_b64:
            return {"ok": False, "live_transcript": self._voice_live_transcript, "ws_connected": self._ws_live_connected}
        try:
            chunk = base64.b64decode(pcm_b64)
            if chunk:
                self._voice_pcm_buf.extend(chunk)
                if len(self._voice_pcm_buf) > 640000:
                    del self._voice_pcm_buf[:-640000]
                if self._ws_audio_queue is not None:
                    if self._ws_audio_queue.full():
                        try:
                            self._ws_audio_queue.get_nowait()
                        except Exception:
                            pass
                    try:
                        self._ws_audio_queue.put_nowait(chunk)
                    except Exception:
                        pass
                if self._voice_new_audio_event is not None:
                    self._voice_new_audio_event.set()
            return {"ok": True, "live_transcript": self._voice_live_transcript, "ws_connected": self._ws_live_connected}
        except Exception:
            return {"ok": False, "live_transcript": self._voice_live_transcript, "ws_connected": self._ws_live_connected}

    async def cancel_native_voice_capture(self):
        async with self._voice_lock:
            await self._cleanup_voice_proc()
            self._voice_state = "idle"
            self._voice_live_transcript = ""
            self._voice_live_level = 0
            self._voice_speech_detected = False
            self._pending_voice_audio_b64 = ""
            self._pending_voice_audio_mime = "audio/wav"
            self._clear_retry_voice_payload()
            return {"ok": True}

    async def reset_native_voice_capture(self):
        if not self._get_api_key():
            return {"ok": False, "error": "Gemini API key not set. Open Gemini API Key below to add your key."}
        keep_screen = bool(self._voice_screen_b64 and (time.monotonic() - self._voice_screen_ts) <= 25.0)
        async with self._voice_lock:
            res = await self._start_native_voice_capture_locked(
                defer_vision=True,
                preserve_screen=keep_screen,
                keep_recording_state=True,
            )
            if not res.get("ok"):
                self._voice_state = "idle"
            self._voice_seq += 1
            return res

    async def start_native_voice_capture(self, defer_vision: bool = True, preserve_screen: bool = False):
        if not self._get_api_key():
            return {"ok": False, "error": "Gemini API key not set. Open Gemini API Key below to add your key."}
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
    ):
        keep_screen = bool(
            preserve_screen and self._voice_screen_b64 and (time.monotonic() - self._voice_screen_ts) <= 25.0
        )
        await self._cleanup_voice_proc(preserve_screen=keep_screen)
        self._voice_capture_epoch += 1
        self._voice_last_error = ""
        self._voice_live_transcript = ""
        self._voice_live_level = 0
        self._voice_speech_detected = False
        self._voice_last_stt_bytes = 0
        self._ws_live_connected = False
        self._pending_voice_audio_b64 = ""
        self._pending_voice_audio_mime = "audio/wav"
        self._clear_retry_voice_payload()
        if keep_recording_state:
            self._voice_state = "recording"
        env = resolve_audio_env(self._decky_user)

        stdbuf_bin = shutil.which("stdbuf")
        candidates = []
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

        if not candidates:
            return {"ok": False, "fallback_web": True, "error": "No SteamOS native audio recorder found."}

        last_err = "Audio recorder failed to start."
        for backend_name, is_pipe, base_cmd in candidates:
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
                    except Exception:
                        pass
                    last_err = f"{backend_name} exited ({proc.returncode}): {err_out[:120]}"
                    decky.logger.warning(last_err)
                    if tmp_path:
                        try:
                            os.unlink(tmp_path)
                        except OSError:
                            pass
                    continue
                self._voice_proc = proc
                self._voice_pcm_path = tmp_path
                self._voice_is_pipe = is_pipe
                self._voice_pcm_buf.clear()
                self._voice_backend = backend_name
                self._voice_live_transcript = ""
                self._voice_live_level = 0
                self._voice_speech_detected = False
                self._voice_last_stt_bytes = 0
                self._live_stt_inflight = False
                self._ws_audio_queue = asyncio.Queue(maxsize=256) if is_pipe else None
                self._voice_new_audio_event = asyncio.Event()
                self._voice_state = "recording"
                if not keep_screen:
                    self._clear_screen_snapshot()
                self._voice_timeout_task = asyncio.create_task(self._voice_safety_timeout())
                if is_pipe:
                    self._pcm_reader_task = asyncio.create_task(self._pcm_pipe_reader_loop(proc))
                self._live_stt_task = asyncio.create_task(self._live_transcribe_loop())
                if not defer_vision and not keep_screen and bool(self.settings.get("screen_vision_enabled", True)):
                    self._screen_capture_task = asyncio.create_task(self._prefetch_voice_screen_snapshot())
                decky.logger.info(f"Native voice capture started ({backend_name}, pipe={is_pipe})")
                return {"ok": True, "backend": backend_name}
            except Exception as exc:
                last_err = f"{backend_name} error: {exc}"
                decky.logger.warning(last_err)
                if tmp_path:
                    try:
                        os.unlink(tmp_path)
                    except OSError:
                        pass

        return {"ok": False, "fallback_web": True, "error": last_err}

    async def _collect_native_wav_b64(self, await_screen_task: bool = False) -> tuple:
        async with self._voice_lock:
            self._voice_state = "thinking"
            if self._voice_new_audio_event is not None:
                self._voice_new_audio_event.set()
            if self._live_stt_task is not None and not self._live_stt_task.done():
                try:
                    await asyncio.wait_for(self._live_stt_task, timeout=0.12)
                except Exception:
                    pass
            await self._cancel_task_safely(self._live_stt_task)
            self._live_stt_task = None
            if await_screen_task and self._screen_capture_task is not None and not self._screen_capture_task.done():
                try:
                    await asyncio.wait_for(self._screen_capture_task, timeout=0.65)
                except Exception:
                    await self._cancel_task_safely(self._screen_capture_task)
            else:
                await self._cancel_task_safely(self._screen_capture_task)
            self._screen_capture_task = None
            self._live_stt_inflight = False
            await self._cancel_task_safely(self._voice_timeout_task)
            self._voice_timeout_task = None
            raw_bytes = await self._terminate_voice_process(collect_bytes=True)

        pcm_bytes = extract_pcm_from_audio_bytes(raw_bytes)
        del raw_bytes
        if len(pcm_bytes) > 640000:
            pcm_bytes = pcm_bytes[-640000:]
        if len(pcm_bytes) < 3200:
            self._voice_state = "idle"
            self._voice_live_transcript = ""
            self._clear_screen_snapshot()
            self._pending_voice_audio_b64 = ""
            self._voice_last_error = "No microphone audio captured. Speak for at least 1 second."
            self._voice_seq += 1
            return ("", self._voice_last_error)

        pcm_bytes = trim_pcm_silence(pcm_bytes, 16000)
        pcm_bytes = apply_mic_sensitivity_gain(pcm_bytes, self._get_mic_sensitivity())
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
    ) -> dict:
        if not self._get_api_key():
            self._voice_state = "idle"
            return {"error": "Gemini API key not set. Open Gemini API Key below to add your key."}
        self._voice_state = "thinking"
        self._pending_voice_audio_b64 = ""
        self._pending_voice_audio_mime = mime_type or "audio/wav"

        audio_bytes = base64.b64decode(audio_b64)
        if mime_type == "audio/wav" and len(audio_bytes) > 46:
            pcm_part = extract_pcm_from_audio_bytes(audio_bytes)
            has_speech, max_lvl, _ = has_speech_in_pcm(pcm_part, 2)
            if not has_speech and not clean_transcript_text(live_hint):
                self._voice_state = "idle"
                self._clear_screen_snapshot()
                self._voice_last_error = (
                    f"No microphone audio detected ({max_lvl}% peak). Check SteamOS mic input or raise Mic Sensitivity."
                )
                self._voice_seq += 1
                return {"error": self._voice_last_error}
            boosted_pcm = apply_mic_sensitivity_gain(pcm_part, self._get_mic_sensitivity())
            if boosted_pcm is not pcm_part:
                audio_b64 = base64.b64encode(pcm16_to_wav(boosted_pcm, 16000)).decode("ascii")

        self._retry_voice_audio_b64 = audio_b64
        self._retry_voice_audio_mime = mime_type or "audio/wav"
        self._retry_voice_transcript = ""
        self._retry_voice_is_game = bool(is_game)

        audio_part = {"inlineData": {"mimeType": mime_type, "data": audio_b64}}
        clean_hint = clean_transcript_text(live_hint)
        cleaned = ""
        transcribe_succeeded = False
        # When live WS already captured words, run 1 quick polish attempt (2.6s) and fall back immediately on 503/timeout.
        # Otherwise run up to 3 fast jittered waves so transient STT 503s recover before falling back to multimodal audio.
        stt_delays = (0.0,) if len(clean_hint) >= 2 else (0.0, 0.25, 0.65)
        stt_timeout = 2.6 if len(clean_hint) >= 2 else 6.5

        for attempt, delay_sec in enumerate(stt_delays):
            if attempt > 0:
                await asyncio.sleep(delay_sec + (secrets.randbelow(120) / 1000.0))
            try:
                t_raw = await asyncio.to_thread(
                    self._gemini.call_single_model_once,
                    "gemini-3.5-transcribe",
                    [
                        audio_part,
                        {"text": 'Transcribe this spoken audio verbatim. Output only the spoken words, or "[inaudible]" if silent or non-speech.'},
                    ],
                    "",
                    False,
                    None,
                    stt_timeout,
                )
                transcribe_succeeded = True
                self._gemini.clear_model_cooldown("gemini-3.5-transcribe")
                cleaned = str(t_raw or "").strip().strip('"').strip("'")
                break
            except Exception as exc:
                msg = str(exc)
                if is_auth_error(msg):
                    self._voice_state = "idle"
                    self._voice_last_error = format_gemini_error(msg)
                    self._voice_seq += 1
                    return {"error": self._voice_last_error, "can_retry_last": True}
                self._gemini.mark_model_cooldown("gemini-3.5-transcribe", msg)
                decky.logger.warning(f"gemini-3.5-transcribe attempt {attempt + 1} failed ({msg})")
                if is_quota_error(msg) or not is_transient_error(msg):
                    break

        if transcribe_succeeded:
            if not cleaned or "[inaudible]" in cleaned.lower() or len(cleaned) < 2:
                if clean_hint:
                    cleaned = clean_hint
                else:
                    self._clear_retry_voice_payload()
                    self._voice_state = "idle"
                    self._voice_last_error = "No clear speech detected. Speak closer to the mic or raise sensitivity."
                    self._voice_seq += 1
                    return {"error": self._voice_last_error, "can_retry_last": False}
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

        self._retry_voice_transcript = cleaned
        vision_enabled = bool(self.settings.get("screen_vision_enabled", True))
        needs_vision = bool(vision_enabled and should_capture_vision(cleaned, is_game=is_game))
        return {
            "ok": True,
            "transcript": cleaned,
            "needs_vision": needs_vision,
            "needs_audio_fallback": False,
        }

    async def stop_and_transcribe_native(self, is_game_hint: bool = True):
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
    ):
        merged_hint = clean_transcript_text(live_hint) or clean_transcript_text(self._voice_live_transcript)
        async with self._voice_lock:
            if self._voice_state == "recording":
                self._voice_state = "thinking"
            await self._cleanup_voice_proc(preserve_screen=True)
        return await self._prepare_audio_transcript_stage(audio_b64, mime_type, merged_hint, is_game=bool(is_game_hint))

    async def complete_voice_assist(
        self,
        transcript: str = "",
        game_title: str = "",
        scene_context: str = "",
        game_context_json: str = "",
        force_vision: bool = False,
        allow_screen_retry: bool = True,
    ):
        if not self._get_api_key():
            self._voice_state = "idle"
            self._pending_voice_audio_b64 = ""
            return {"error": "Gemini API key not set. Open Gemini API Key below to add your key."}
        self._voice_state = "thinking"
        try:
            profile = self.settings.get("account_profile", {})
            normalize_profile_fields(profile)
            spoiler = profile.get("spoiler_policy", "balanced")
            style = profile.get("assistant_style", "concise")
            ctx = await asyncio.to_thread(
                self._steam.resolve_game_context_sync,
                game_title,
                0,
                game_context_json,
                not bool(game_context_json),
            )
            resolved_title = ctx["title"]
            is_game = bool(ctx["is_game"])

            vision_enabled = bool(self.settings.get("screen_vision_enabled", True))
            shot_b64, shot_mime = self._consume_voice_screen_snapshot()
            if not vision_enabled:
                shot_b64, shot_mime = ("", "")
            elif force_vision and not shot_b64:
                shot_b64, shot_mime = await asyncio.to_thread(
                    capture_screen_snapshot_sync, self._decky_user, 1.5, decky.logger
                )

            has_vision = bool(shot_b64 and vision_enabled)
            can_retry_screen = bool(vision_enabled and allow_screen_retry and not has_vision)
            image_part = {"inlineData": {"mimeType": shot_mime or "image/jpeg", "data": shot_b64}} if has_vision else None

            sys_instr = build_system_instruction(
                self.settings,
                resolved_title,
                scene_context,
                is_game=is_game,
                game_ctx=ctx,
                has_vision=has_vision,
                allow_screen_retry=can_retry_screen,
            )
            history_block = self._format_history_block()
            cleaned = str(transcript or "").strip().strip('"').strip("'")

            if cleaned:
                self._pending_voice_audio_b64 = ""
                self._retry_voice_transcript = cleaned
                self._retry_voice_is_game = bool(is_game)
                text_prompt = "\n\n".join(
                    part
                    for part in (
                        history_block,
                        f'Spoken player question: "{cleaned}"',
                        f"Answer directly (Spoiler Policy: {spoiler}, Style: {style}).",
                    )
                    if part
                )
                assist_parts = [image_part, {"text": text_prompt}] if image_part else [{"text": text_prompt}]
                raw = await asyncio.to_thread(
                    self._gemini.call_model_sync,
                    assist_parts,
                    sys_instr,
                    True,
                    ("gemini-4-hydrogen", "gemini-3.1-flash-lite"),
                    TIP_RESPONSE_SCHEMA,
                    9.5,
                )
                tip_data = normalize_tip(raw, resolved_title, is_game=is_game, used_vision=has_vision)
                if can_retry_screen and tip_data.get("needsScreen"):
                    return {"ok": True, "needs_screen_retry": True, "transcript": cleaned}
                self._record_history_turn(resolved_title, cleaned, tip_data["tip"], tip_data["contextScope"])
                self._clear_retry_voice_payload()
                self._voice_last_transcript = cleaned
                self._voice_last_tip = tip_data
                self._voice_last_error = ""
                self._voice_seq += 1
                self._voice_state = "idle"
                return {"ok": True, "transcript": cleaned, "tipData": tip_data}

            pending_audio = self._pending_voice_audio_b64
            pending_mime = self._pending_voice_audio_mime or "audio/wav"
            self._pending_voice_audio_b64 = ""
            if not pending_audio:
                self._voice_state = "idle"
                self._voice_last_error = "No spoken question available. Please try asking again."
                self._voice_seq += 1
                return {"error": self._voice_last_error, "can_retry_last": bool(self._retry_voice_transcript or self._retry_voice_audio_b64)}

            self._retry_voice_audio_b64 = pending_audio
            self._retry_voice_audio_mime = pending_mime
            self._retry_voice_is_game = bool(is_game)
            audio_part = {"inlineData": {"mimeType": pending_mime, "data": pending_audio}}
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
            voice_parts = [audio_part, image_part, {"text": voice_prompt}] if image_part else [audio_part, {"text": voice_prompt}]
            raw = await asyncio.to_thread(
                self._gemini.call_model_sync,
                voice_parts,
                sys_instr,
                True,
                ("gemini-4-hydrogen", "gemini-3.1-flash-lite"),
                VOICE_RESPONSE_SCHEMA,
                9.5,
            )
            cleaned_mm = ""
            try:
                parsed = json.loads(strip_json_fences(raw))
                if isinstance(parsed, dict):
                    cleaned_mm = str(parsed.get("transcript") or "").strip().strip('"').strip("'")
            except Exception:
                cleaned_mm = ""
            if not cleaned_mm or "[inaudible]" in cleaned_mm.lower() or len(cleaned_mm) < 2:
                self._clear_retry_voice_payload()
                self._voice_state = "idle"
                self._voice_last_error = "No clear speech detected. Speak closer to the mic or raise sensitivity."
                self._voice_seq += 1
                return {"error": self._voice_last_error, "can_retry_last": False}

            tip_data = normalize_tip(raw, resolved_title, is_game=is_game, used_vision=has_vision)
            if can_retry_screen and tip_data.get("needsScreen"):
                self._retry_voice_transcript = cleaned_mm
                return {"ok": True, "needs_screen_retry": True, "transcript": cleaned_mm}
            self._record_history_turn(resolved_title, cleaned_mm, tip_data["tip"], tip_data["contextScope"])
            self._clear_retry_voice_payload()
            self._voice_last_transcript = cleaned_mm
            self._voice_last_tip = tip_data
            self._voice_last_error = ""
            self._voice_seq += 1
            self._voice_state = "idle"
            return {"ok": True, "transcript": cleaned_mm, "tipData": tip_data}
        except Exception as exc:
            decky.logger.error(f"Complete voice assist error: {exc}")
            self._voice_state = "idle"
            self._voice_last_error = format_gemini_error(str(exc))
            self._voice_seq += 1
            return {
                "error": self._voice_last_error,
                "can_retry_last": bool(self._retry_voice_transcript or self._retry_voice_audio_b64),
            }
        finally:
            self._pending_voice_audio_b64 = ""

    async def retry_last_voice_assist(
        self,
        game_title: str = "",
        game_context_json: str = "",
        force_vision: bool = False,
        allow_screen_retry: bool = True,
    ):
        if not self._get_api_key():
            self._voice_state = "idle"
            return {"error": "Gemini API key not set. Open Gemini API Key below to add your key."}
        if self._retry_voice_transcript:
            if not force_vision and allow_screen_retry and bool(self.settings.get("screen_vision_enabled", True)):
                if should_capture_vision(self._retry_voice_transcript, is_game=self._retry_voice_is_game):
                    has_fresh_shot = bool(self._voice_screen_b64 and (time.monotonic() - self._voice_screen_ts) <= 15.0)
                    if not has_fresh_shot:
                        return {
                            "ok": True,
                            "needs_screen_retry": True,
                            "transcript": self._retry_voice_transcript,
                        }
            return await self.complete_voice_assist(
                self._retry_voice_transcript,
                game_title,
                "",
                game_context_json,
                force_vision,
                allow_screen_retry,
            )
        if self._retry_voice_audio_b64:
            stage1 = await self._prepare_audio_transcript_stage(
                self._retry_voice_audio_b64,
                self._retry_voice_audio_mime,
                "",
                is_game=self._retry_voice_is_game,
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
        return {"error": "No previous voice question to retry. Tap Ask Gemini by Voice to speak again.", "can_retry_last": False}

    async def stop_native_voice_capture(
        self,
        game_title: str = "",
        scene_context: str = "",
        game_context_json: str = "",
    ):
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
    ):
        if not self._get_api_key():
            self._voice_state = "idle"
            return {"error": "Gemini API key not set. Open Gemini API Key below to add your key."}
        self._voice_state = "thinking"
        try:
            audio_bytes = base64.b64decode(audio_b64)
            if mime_type == "audio/wav" and len(audio_bytes) > 46:
                pcm_part = extract_pcm_from_audio_bytes(audio_bytes)
                has_speech, max_lvl, gate = has_speech_in_pcm(pcm_part, self._get_gate_threshold())
                if not has_speech:
                    self._voice_state = "idle"
                    self._clear_screen_snapshot()
                    self._voice_last_error = (
                        f"Audio stayed below your {gate}% sensitivity gate ({max_lvl}% peak). Raise Mic Sensitivity or speak closer."
                    )
                    self._voice_seq += 1
                    return {"error": self._voice_last_error}
                boosted_pcm = apply_mic_sensitivity_gain(pcm_part, self._get_mic_sensitivity())
                if boosted_pcm is not pcm_part:
                    audio_b64 = base64.b64encode(pcm16_to_wav(boosted_pcm, 16000)).decode("ascii")

            profile = self.settings.get("account_profile", {})
            normalize_profile_fields(profile)
            spoiler = profile.get("spoiler_policy", "balanced")
            style = profile.get("assistant_style", "concise")
            ctx = await asyncio.to_thread(self._steam.resolve_game_context_sync, game_title, 0, game_context_json, True)
            resolved_title = ctx["title"]
            is_game = bool(ctx["is_game"])

            vision_enabled = bool(self.settings.get("screen_vision_enabled", True))
            shot_b64, shot_mime = self._consume_voice_screen_snapshot()
            if not vision_enabled:
                shot_b64, shot_mime = ("", "")
            elif not shot_b64:
                shot_b64, shot_mime = await asyncio.to_thread(
                    capture_screen_snapshot_sync, self._decky_user, 2.4, decky.logger
                )
            has_vision = bool(shot_b64 and vision_enabled)
            image_part = {"inlineData": {"mimeType": shot_mime or "image/jpeg", "data": shot_b64}} if has_vision else None

            sys_instr = build_system_instruction(
                self.settings,
                resolved_title,
                scene_context,
                is_game=is_game,
                game_ctx=ctx,
                has_vision=has_vision,
            )
            history_block = self._format_history_block()
            audio_part = {"inlineData": {"mimeType": mime_type, "data": audio_b64}}

            cleaned = ""
            transcribe_succeeded = False
            transcribe_err = None
            if not self._gemini.is_model_on_cooldown("gemini-3.5-transcribe"):
                try:
                    t_raw = await asyncio.to_thread(
                        self._gemini.call_single_model_once,
                        "gemini-3.5-transcribe",
                        [
                            audio_part,
                            {"text": 'Transcribe this spoken audio verbatim. Output only the spoken words, or "[inaudible]" if silent or non-speech.'},
                        ],
                        "",
                        False,
                        None,
                        9.0,
                    )
                    transcribe_succeeded = True
                    self._gemini.clear_model_cooldown("gemini-3.5-transcribe")
                    cleaned = str(t_raw or "").strip().strip('"').strip("'")
                except Exception as exc:
                    transcribe_err = exc
                    msg = str(exc)
                    if is_auth_error(msg):
                        raise RuntimeError(format_gemini_error(msg))
                    self._gemini.mark_model_cooldown("gemini-3.5-transcribe", msg)
                    decky.logger.warning(f"gemini-3.5-transcribe failed ({msg}), trying multimodal fallback")

            if transcribe_succeeded:
                if not cleaned or "[inaudible]" in cleaned.lower() or len(cleaned) < 2:
                    self._voice_state = "idle"
                    self._voice_last_error = "No clear speech detected. Speak closer to the mic or raise sensitivity."
                    self._voice_seq += 1
                    return {"error": self._voice_last_error}
                text_prompt = "\n\n".join(
                    part
                    for part in (
                        history_block,
                        f'Spoken player question: "{cleaned}"',
                        f"Answer directly (Spoiler Policy: {spoiler}, Style: {style}).",
                    )
                    if part
                )
                assist_parts = [image_part, {"text": text_prompt}] if image_part else [{"text": text_prompt}]
                raw = await asyncio.to_thread(
                    self._gemini.call_model_sync,
                    assist_parts,
                    sys_instr,
                    True,
                    ("gemini-4-hydrogen", "gemini-3.1-flash-lite"),
                    TIP_RESPONSE_SCHEMA,
                    9.5,
                )
                tip_data = normalize_tip(raw, resolved_title, is_game=is_game, used_vision=has_vision)
                self._record_history_turn(resolved_title, cleaned, tip_data["tip"], tip_data["contextScope"])
                self._voice_last_transcript = cleaned
                self._voice_last_tip = tip_data
                self._voice_last_error = ""
                self._voice_seq += 1
                self._voice_state = "idle"
                return {"ok": True, "transcript": cleaned, "tipData": tip_data}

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
            voice_parts = [audio_part, image_part, {"text": voice_prompt}] if image_part else [audio_part, {"text": voice_prompt}]
            try:
                raw = await asyncio.to_thread(
                    self._gemini.call_model_sync,
                    voice_parts,
                    sys_instr,
                    True,
                    ("gemini-4-hydrogen", "gemini-3.1-flash-lite"),
                    VOICE_RESPONSE_SCHEMA,
                    9.5,
                )
            except Exception as exc:
                if transcribe_err and is_auth_error(str(transcribe_err)):
                    raise RuntimeError(format_gemini_error(str(transcribe_err)))
                raise exc

            cleaned = ""
            try:
                parsed = json.loads(strip_json_fences(raw))
                if isinstance(parsed, dict):
                    cleaned = str(parsed.get("transcript") or "").strip().strip('"').strip("'")
            except Exception:
                cleaned = ""
            if not cleaned or "[inaudible]" in cleaned.lower() or len(cleaned) < 2:
                self._voice_state = "idle"
                self._voice_last_error = "No clear speech detected. Speak closer to the mic or raise sensitivity."
                self._voice_seq += 1
                return {"error": self._voice_last_error}

            tip_data = normalize_tip(raw, resolved_title, is_game=is_game, used_vision=has_vision)
            self._record_history_turn(resolved_title, cleaned, tip_data["tip"], tip_data["contextScope"])
            self._voice_last_transcript = cleaned
            self._voice_last_tip = tip_data
            self._voice_last_error = ""
            self._voice_seq += 1
            self._voice_state = "idle"
            return {"ok": True, "transcript": cleaned, "tipData": tip_data}
        except Exception as exc:
            decky.logger.error(f"Voice assist error: {exc}")
            self._voice_state = "idle"
            self._voice_last_error = format_gemini_error(str(exc))
            self._voice_seq += 1
            return {"error": self._voice_last_error}
