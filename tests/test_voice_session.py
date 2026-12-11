import asyncio
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "py_modules")))

from deck_assist.live_ws import LiveWsPool
from deck_assist.settings_store import ConversationHistory, SettingsStore
from deck_assist.steam_context import SteamContextResolver
from deck_assist.voice_session import RetryVoicePayload, VoiceSessionController, VoiceState


class StubGeminiClient:
    def __init__(self, payload: dict):
        self.payload = payload

    def call_model_sync(self, *args, **kwargs):
        return json.dumps(self.payload)


class VoiceSessionTests(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.store = SettingsStore(os.path.join(self.tmpdir.name, "settings.json"))
        self.store.apply_update({"gemini_api_key": "AIzaSyFakeKeyForTests123"})
        self.history = ConversationHistory()
        self.steam = SteamContextResolver()
        self.live_ws = LiveWsPool(self.store.get_api_key, lambda: self.store.get_mic_sensitivity())

    def tearDown(self):
        self.tmpdir.cleanup()

    def test_retry_last_voice_assist_with_transcript_and_needs_screen(self):
        gemini = StubGeminiClient({
            "title": "Boss Phase 2",
            "tip": "Dodge through the left slash.",
            "actionCue": "Roll left",
            "category": "Combat",
            "contextScope": "game",
            "needsScreen": False,
        })
        ctrl = VoiceSessionController(
            settings=self.store,
            gemini=gemini,
            live_ws=self.live_ws,
            steam=self.steam,
            history=self.history,
        )
        ctrl._retry = RetryVoicePayload(transcript="How do I dodge phase 2?", is_game=True)

        async def run():
            res = await ctrl.retry_last_voice_assist("Elden Ring", '{"is_game":true}', False, True)
            self.assertTrue(res["ok"])
            self.assertEqual(res["tipData"]["title"], "Boss Phase 2")
            self.assertFalse(ctrl._retry.has_retryable())

            # Visual retry question should request screen capture when none is cached
            ctrl._retry = RetryVoicePayload(transcript="What is this icon on my screen?", is_game=True)
            vision_res = await ctrl.retry_last_voice_assist("Elden Ring", '{"is_game":true}', False, True)
            self.assertTrue(vision_res["ok"])
            self.assertTrue(vision_res["needs_screen_retry"])
            ctrl._retry.clear()

            # Test empty retry fails cleanly
            empty_res = await ctrl.retry_last_voice_assist("Elden Ring", "{}", False, True)
            self.assertFalse(empty_res.get("ok", False))
            self.assertIn("No previous", empty_res["error"])

        asyncio.run(run())

    def test_unload_cancels_tracked_background_tasks(self):
        gemini = StubGeminiClient({})
        ctrl = VoiceSessionController(
            settings=self.store,
            gemini=gemini,
            live_ws=self.live_ws,
            steam=self.steam,
            history=self.history,
        )

        async def run():
            never_done = ctrl._track_task(asyncio.sleep(60))
            self.assertEqual(len(ctrl._background_tasks), 1)
            await ctrl.unload()
            self.assertTrue(never_done.cancelled() or never_done.done())
            self.assertEqual(ctrl._voice_state, VoiceState.IDLE.value)

        asyncio.run(run())


if __name__ == "__main__":
    unittest.main()
