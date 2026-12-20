import asyncio
import os
import sys
from typing import Any, Dict

import decky

PY_MODULES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "py_modules")
if os.path.isdir(PY_MODULES) and PY_MODULES not in sys.path:
    sys.path.insert(0, PY_MODULES)

from deck_assist.config_loader import normalize_provider_id
from deck_assist.gemini_client import GeminiClient
from deck_assist.live_ws import LiveWsPool
from deck_assist.openai_compat_client import OpenAICompatClient, validate_provider_key_format
from deck_assist.settings_store import ConversationHistory, SettingsStore
from deck_assist.steam_context import SteamContextResolver
from deck_assist.voice_session import VoiceSessionController, VoiceState
from deck_assist.wifi_key_server import WifiKeyReceiver

SETTINGS_FILE = os.path.join(decky.DECKY_PLUGIN_SETTINGS_DIR, "settings.json")


class Plugin:
    """Clean Decky Loader backend entrypoint delegating to modular Deck Assist services."""

    def __init__(self):
        self._decky_user = getattr(decky, "DECKY_USER", "")
        self._store = SettingsStore(SETTINGS_FILE, logger=decky.logger)
        self.settings = self._store.data
        self._gemini = GeminiClient(self._store.get_api_key, logger=decky.logger)
        self._openai_compat = OpenAICompatClient(
            self._store.get_api_key,
            self._gemini.ssl_context,
            logger=decky.logger,
        )
        self._live_ws = LiveWsPool(
            self._store.get_api_key,
            self._gemini.ssl_context,
            logger=decky.logger,
        )
        self._steam = SteamContextResolver(self._decky_user, logger=decky.logger)
        self._history = ConversationHistory(max_turns=4)
        self._voice = VoiceSessionController(
            settings=self._store,
            gemini=self._gemini,
            live_ws=self._live_ws,
            steam=self._steam,
            history=self._history,
            decky_user=self._decky_user,
            logger=decky.logger,
            openai_compat=self._openai_compat,
        )
        self._wifi = WifiKeyReceiver(
            save_and_verify_fn=lambda raw_key, provider="gemini": self.save_and_verify_provider_key(provider, raw_key),
            get_status_key_info_fn=lambda provider="gemini": (
                bool(self._store.get_api_key(provider)),
                self._store.mask_secret(self._store.get_api_key(provider)),
            ),
            logger=decky.logger,
        )

    async def _main(self):
        await asyncio.to_thread(self._store.sweep_stale_temp_files, 300.0, self._voice._voice_pcm_path)
        self._store.load()
        self.settings = self._store.data
        decky.logger.info("Deck Assist initialized (pure stdlib modular backend)")

    async def _unload(self):
        await self._wifi.stop()
        await self._voice.unload()
        await asyncio.to_thread(self._store.sweep_stale_temp_files, 0.0, "")
        self._gemini.close()
        self._openai_compat.close()
        self._gemini.clear_cooldowns()
        self._history.clear()
        self._steam.reset_caches()
        decky.logger.info("Deck Assist unloaded cleanly")

    async def _uninstall(self):
        decky.logger.info("Deck Assist uninstalled")

    async def _migration(self):
        decky.logger.info("Deck Assist migration check complete")

    # ── Settings & API Key Endpoints ──────────────────────────────────────────

    async def get_settings(self) -> Dict[str, Any]:
        return self._store.public_dict()

    async def save_settings(self, updated: Dict[str, Any]) -> Dict[str, Any]:
        if not isinstance(updated, dict):
            return {"ok": False, "error": "Invalid settings payload"}
        public = self._store.apply_update(updated)
        await asyncio.to_thread(self._store.save_disk)
        return {"ok": True, "settings": public}

    async def save_and_verify_provider_key(self, provider: str, raw_key: str) -> Dict[str, Any]:
        pid = normalize_provider_id(provider)
        ok, clean, fmt_err = validate_provider_key_format(pid, raw_key)
        if not ok:
            return {"ok": False, "error": fmt_err}
        if pid == "gemini":
            check = await asyncio.to_thread(self._gemini.verify_api_key_sync, clean)
        else:
            check = await asyncio.to_thread(self._openai_compat.verify_api_key_sync, pid, clean)
        if not check.get("ok"):
            return check
        masked = self._store.set_provider_key(pid, clean)
        if pid != "gemini":
            self._store.data["active_answer_provider"] = pid
        await asyncio.to_thread(self._store.save_disk)
        return {
            "ok": True,
            "provider": pid,
            "key_masked": masked,
            "provider_status": self._store.build_provider_status(),
            "active_answer_provider": self._store.get_active_answer_provider(),
        }

    async def clear_provider_key(self, provider: str) -> Dict[str, Any]:
        pid = normalize_provider_id(provider)
        self._store.clear_provider_key(pid)
        await asyncio.to_thread(self._store.save_disk)
        return {
            "ok": True,
            "provider": pid,
            "provider_status": self._store.build_provider_status(),
            "active_answer_provider": self._store.get_active_answer_provider(),
        }

    async def save_and_verify_api_key(self, raw_key: str) -> Dict[str, Any]:
        return await self.save_and_verify_provider_key("gemini", raw_key)

    async def clear_api_key(self) -> Dict[str, Any]:
        return await self.clear_provider_key("gemini")

    # ── Wi-Fi QR Key Receiver Endpoints ───────────────────────────────────────

    async def start_wifi_key_receiver(self, provider: str = "gemini") -> Dict[str, Any]:
        return await self._wifi.start(provider=provider)

    async def stop_wifi_key_receiver(self) -> Dict[str, Any]:
        await self._wifi.stop()
        return {"ok": True}

    async def get_wifi_receiver_status(self) -> Dict[str, Any]:
        return await self._wifi.status()

    # ── Steam Telemetry & Screen Vision Endpoints ─────────────────────────────

    async def detect_active_game(
        self, frontend_title: str = "", frontend_appid: int = 0, frontend_meta: str = ""
    ) -> Dict[str, Any]:
        return await asyncio.to_thread(
            self._steam.resolve_game_context_sync, frontend_title, frontend_appid, frontend_meta, False
        )

    async def capture_clean_screen_snapshot(self) -> Dict[str, Any]:
        return await self._voice.capture_clean_screen_snapshot()

    # ── Voice Capture & Gemini Assist Endpoints ───────────────────────────────

    async def prewarm_live_ws(self) -> Dict[str, Any]:
        return await self._live_ws.prewarm(
            is_busy_fn=lambda: self._voice._voice_state == VoiceState.RECORDING.value,
            warm_https_fn=self._gemini.warm_https_connection,
        )

    async def get_voice_state(self) -> Dict[str, Any]:
        return await self._voice.get_voice_state()

    async def transcribe_live_preview(self, audio_b64: str, mime_type: str = "audio/wav") -> Dict[str, Any]:
        return await self._voice.transcribe_live_preview(audio_b64, mime_type)

    async def start_web_live_stream(self) -> Dict[str, Any]:
        return await self._voice.start_web_live_stream()

    async def push_web_live_pcm(self, pcm_b64: str) -> Dict[str, Any]:
        return await self._voice.push_web_live_pcm(pcm_b64)

    async def start_native_voice_capture(self, defer_vision: bool = True, preserve_screen: bool = False) -> Dict[str, Any]:
        return await self._voice.start_native_voice_capture(defer_vision=defer_vision, preserve_screen=preserve_screen)

    async def reset_native_voice_capture(self) -> Dict[str, Any]:
        return await self._voice.reset_native_voice_capture()

    async def cancel_native_voice_capture(self) -> Dict[str, Any]:
        return await self._voice.cancel_native_voice_capture()

    async def stop_and_transcribe_native(self, is_game_hint: bool = True) -> Dict[str, Any]:
        return await self._voice.stop_and_transcribe_native(is_game_hint=is_game_hint)

    async def prepare_web_voice_assist(
        self, audio_b64: str, mime_type: str = "audio/wav", live_hint: str = "", is_game_hint: bool = True
    ) -> Dict[str, Any]:
        return await self._voice.prepare_web_voice_assist(audio_b64, mime_type, live_hint, is_game_hint=is_game_hint)

    async def complete_voice_assist(
        self,
        transcript: str = "",
        game_title: str = "",
        scene_context: str = "",
        game_context_json: str = "",
        force_vision: bool = False,
        allow_screen_retry: bool = True,
    ) -> Dict[str, Any]:
        return await self._voice.complete_voice_assist(
            transcript, game_title, scene_context, game_context_json, force_vision, allow_screen_retry
        )

    async def retry_last_voice_assist(
        self,
        game_title: str = "",
        game_context_json: str = "",
        force_vision: bool = False,
        allow_screen_retry: bool = True,
    ) -> Dict[str, Any]:
        return await self._voice.retry_last_voice_assist(
            game_title, game_context_json, force_vision, allow_screen_retry
        )

    async def stop_native_voice_capture(
        self, game_title: str = "", scene_context: str = "", game_context_json: str = ""
    ) -> Dict[str, Any]:
        return await self._voice.stop_native_voice_capture(game_title, scene_context, game_context_json)

    async def transcribe_and_assist(
        self,
        audio_b64: str,
        mime_type: str = "audio/wav",
        game_title: str = "",
        scene_context: str = "",
        game_context_json: str = "",
    ) -> Dict[str, Any]:
        return await self._voice.transcribe_and_assist(
            audio_b64, mime_type, game_title, scene_context, game_context_json
        )

    async def ask_gemini(
        self, prompt: str, game_title: str = "", scene_context: str = "", game_context_json: str = ""
    ) -> Dict[str, Any]:
        return await self._voice.ask_gemini(prompt, game_title, scene_context, game_context_json)

    async def ask_assist(
        self, prompt: str, game_title: str = "", scene_context: str = "", game_context_json: str = ""
    ) -> Dict[str, Any]:
        return await self._voice.ask_gemini(prompt, game_title, scene_context, game_context_json)
