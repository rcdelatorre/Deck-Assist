import asyncio
import base64
import json
import os
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "py_modules")))

from deck_assist.live_ws import LiveWsPool
from deck_assist.qa_pipeline import transcribe_audio_clip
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


class VoiceFallbackParityTests(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.store = SettingsStore(os.path.join(self.tmpdir.name, "settings.json"))
        self.store.apply_update({"gemini_api_key": "AIzaSyFakeKeyForTests123"})
        self.history = ConversationHistory()
        self.steam = SteamContextResolver()
        self.live_ws = LiveWsPool(self.store.get_api_key, lambda: self.store.get_mic_sensitivity())

    def tearDown(self):
        self.tmpdir.cleanup()

    def test_multimodal_fallback_escalates_live_search_via_heuristic_gate(self):
        class SequentialGemini:
            def __init__(self):
                self.calls = []
                self.responses = [
                    # Pass 1: multimodal voice returns transcript + stale guess with needsWebSearch=False
                    json.dumps({
                        "transcript": "What is the latest patch for Dota 2?",
                        "title": "Dota 2 Patch",
                        "tip": "Patch 7.37d is the latest.",
                        "actionCue": "Check Steam",
                        "category": "Answer",
                        "contextScope": "general",
                        "needsScreen": False,
                        "needsWebSearch": False,
                    }),
                    # Pass 2: escalated Stage-2 call receives live Steam News context
                    json.dumps({
                        "title": "Dota 2 Patch 7.42a",
                        "tip": "The latest Dota 2 patch is 7.42a.",
                        "actionCue": "Review 7.42a notes",
                        "category": "Answer",
                        "contextScope": "general",
                        "needsScreen": False,
                    }),
                ]

            def call_model_with_meta_sync(self, parts, sys_instr, json_mode, models, schema, total_budget_sec):
                text_parts = [p.get("text", "") for p in parts if isinstance(p, dict) and "text" in p]
                self.calls.append({"prompt": "\n".join(text_parts), "sys_instr": sys_instr})
                return (self.responses.pop(0), {})

        gemini = SequentialGemini()
        ctrl = VoiceSessionController(
            settings=self.store,
            gemini=gemini,
            live_ws=self.live_ws,
            steam=self.steam,
            history=self.history,
        )
        ctrl._pending_voice_audio_b64 = base64.b64encode(b"RIFF" + b"\x00" * 64).decode("ascii")
        ctrl._pending_voice_audio_mime = "audio/wav"

        async def run():
            fake_ctx = {
                "contextBlock": "VERIFIED PUBLIC GAMING API DATA FOR Dota 2 (AppID 570):\nSteam News: 7.42a Update",
                "sources": ["Steam News"],
            }
            with patch("deck_assist.qa_pipeline.gather_free_live_context", return_value=fake_ctx):
                res = await ctrl.complete_voice_assist("", "SteamOS Home", "", '{"is_game":false}', False, False)
            self.assertTrue(res["ok"])
            self.assertEqual(res["transcript"], "What is the latest patch for Dota 2?")
            self.assertTrue(res["tipData"]["usedSearch"])
            self.assertEqual(res["tipData"]["searchSources"], ["Steam News"])
            self.assertIn("7.42a", res["tipData"]["tip"])
            self.assertEqual(len(gemini.calls), 2)

        asyncio.run(run())

    def test_transcribe_audio_clip_falls_back_to_secondary_stt_model(self):
        class FallbackSttGemini:
            def __init__(self):
                self.attempted = []

            def is_model_on_cooldown(self, _model):
                return False

            def mark_model_cooldown(self, _model, _msg):
                pass

            def clear_model_cooldown(self, _model):
                pass

            def call_single_model_once(self, model, parts, sys_instr, json_mode, schema, timeout_sec):
                self.attempted.append(model)
                if len(self.attempted) == 1:
                    raise RuntimeError("HTTP 503 unavailable")
                return "What is the latest patch for Dota 2?"

        gemini = FallbackSttGemini()
        audio_b64 = base64.b64encode(b"fake").decode("ascii")
        ok, cleaned, _err, auth_err = asyncio.run(
            transcribe_audio_clip(gemini, audio_b64, "audio/wav", "", allow_retries=False)
        )
        self.assertTrue(ok)
        self.assertIsNone(auth_err)
        self.assertEqual(cleaned, "What is the latest patch for Dota 2?")
        self.assertEqual(len(gemini.attempted), 2)


if __name__ == "__main__":
    unittest.main()
