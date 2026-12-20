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

    def test_voice_requires_gemini_key_even_with_custom_provider_and_routes_to_selected_provider(self):
        class StubCompat:
            def __init__(self, has_openrouter: bool):
                self._has_openrouter = has_openrouter
                self.calls = []

            def has_key(self, pid: str) -> bool:
                return pid == "openrouter" and self._has_openrouter

            def call_answer_sync(self, provider_id, parts, system_instruction="", include_search_field=False, timeout_sec=12.0):
                self.calls.append((provider_id, parts))
                return json.dumps({
                    "title": "OpenRouter Strategy",
                    "tip": "Parry the horizontal sweep.",
                    "actionCue": "Use shield parry",
                    "category": "Combat",
                    "contextScope": "game",
                    "needsScreen": False,
                })

        # Without Gemini key, voice start is blocked even when OpenRouter key + active provider are set
        with tempfile.TemporaryDirectory() as locked_dir:
            locked_store = SettingsStore(os.path.join(locked_dir, "settings.json"))
            locked_store.set_provider_key("openrouter", "sk-or-v1-FakeOpenRouterKey1234")
            locked_store.apply_update({"active_answer_provider": "openrouter"})
            locked_live = LiveWsPool(locked_store.get_api_key, lambda: locked_store.get_mic_sensitivity())
            locked_ctrl = VoiceSessionController(
                settings=locked_store,
                gemini=StubGeminiClient({}),
                live_ws=locked_live,
                steam=self.steam,
                history=self.history,
                openai_compat=StubCompat(True),
            )
            with patch.dict(os.environ, {"GEMINI_API_KEY": ""}, clear=False):
                start_res = asyncio.run(locked_ctrl.start_native_voice_capture())
                self.assertFalse(start_res["ok"])
                self.assertIn("Gemini", start_res["error"])

        # With Gemini key + OpenRouter key, live transcript routes to OpenRouter
        self.store.set_provider_key("openrouter", "sk-or-v1-FakeOpenRouterKey1234")
        self.store.apply_update({"active_answer_provider": "openrouter"})
        compat = StubCompat(True)
        ctrl = VoiceSessionController(
            settings=self.store,
            gemini=StubGeminiClient({}),
            live_ws=self.live_ws,
            steam=self.steam,
            history=self.history,
            openai_compat=compat,
        )
        res = asyncio.run(
            ctrl.complete_voice_assist("How do I parry this?", "Elden Ring", "", '{"is_game":true}', False, False)
        )
        self.assertTrue(res["ok"])
        self.assertEqual(res["tipData"]["title"], "OpenRouter Strategy")
        self.assertEqual(res["tipData"]["providerId"], "openrouter")
        self.assertEqual(res["tipData"]["providerLabel"], "OpenRouter")
        self.assertEqual(compat.calls[0][0], "openrouter")

    def test_bidirectional_provider_fallback_and_attribution(self):
        class StubCompat:
            def __init__(self, has_openrouter: bool, response: str = "", error: str = ""):
                self._has_openrouter = has_openrouter
                self.response = response
                self.error = error
                self.calls = 0

            def has_key(self, pid: str) -> bool:
                return pid == "openrouter" and self._has_openrouter

            def call_answer_sync(self, provider_id, parts, system_instruction="", include_search_field=False, timeout_sec=12.0):
                self.calls += 1
                if self.error:
                    raise RuntimeError(self.error)
                return self.response

        class FailingGemini:
            def __init__(self, error: str):
                self.error = error

            def _get_api_key(self):
                return "AIzaSyFakeKeyForTests123"

            def call_model_sync(self, *args, **kwargs):
                raise RuntimeError(self.error)

        # 1) OpenRouter fails -> falls back to Gemini, preserves saved active_answer_provider, and emits fallbackNote
        self.store.set_provider_key("openrouter", "sk-or-v1-FakeOpenRouterKey1234")
        self.store.apply_update({"active_answer_provider": "openrouter"})
        failing_or = StubCompat(True, error="OpenRouter returned an empty stream response")
        status_updates = []
        ctrl1 = VoiceSessionController(
            settings=self.store,
            gemini=StubGeminiClient({
                "title": "Gemini Fallback Tip",
                "tip": "Heal behind the pillar.",
                "actionCue": "Use flask",
                "category": "Combat",
                "contextScope": "game",
                "needsScreen": False,
            }),
            live_ws=self.live_ws,
            steam=self.steam,
            history=self.history,
            openai_compat=failing_or,
        )
        ctrl1._update_thinking_status = lambda msg: status_updates.append(msg)
        res1 = asyncio.run(
            ctrl1.complete_voice_assist("How do I heal safely?", "Elden Ring", "", '{"is_game":true}', False, False)
        )
        self.assertTrue(res1["ok"])
        self.assertEqual(res1["tipData"]["providerId"], "gemini")
        self.assertEqual(res1["tipData"]["providerLabel"], "Gemini")
        self.assertIn("OpenRouter returned an empty response", res1["tipData"]["fallbackNote"])
        self.assertIn("answered with Gemini", res1["tipData"]["fallbackNote"])
        self.assertTrue(any("falling back to Gemini" in s for s in status_updates))
        self.assertEqual(self.store.get_active_answer_provider(), "openrouter")

        # 2) Gemini 503 fails + OpenRouter key saved -> falls back to OpenRouter with fallbackNote
        self.store.apply_update({"active_answer_provider": "gemini"})
        working_or = StubCompat(
            True,
            response=json.dumps({
                "title": "OpenRouter Backup Tip",
                "tip": "Bait the lunge then counter.",
                "actionCue": "Step back",
                "category": "Combat",
                "contextScope": "game",
                "needsScreen": False,
            }),
        )
        ctrl2 = VoiceSessionController(
            settings=self.store,
            gemini=FailingGemini("HTTP 503 model unavailable"),
            live_ws=self.live_ws,
            steam=self.steam,
            history=self.history,
            openai_compat=working_or,
        )
        res2 = asyncio.run(
            ctrl2.complete_voice_assist("How do I punish the lunge?", "Elden Ring", "", '{"is_game":true}', False, False)
        )
        self.assertTrue(res2["ok"])
        self.assertEqual(res2["tipData"]["providerId"], "openrouter")
        self.assertEqual(res2["tipData"]["providerLabel"], "OpenRouter")
        self.assertEqual(res2["tipData"]["fallbackNote"], "Gemini busy — answered with OpenRouter.")
        self.assertEqual(self.store.get_active_answer_provider(), "gemini")

        # 3) Gemini auth error (403) does NOT silently fall back to OpenRouter
        auth_ctrl = VoiceSessionController(
            settings=self.store,
            gemini=FailingGemini("HTTP 403 API_KEY_INVALID"),
            live_ws=self.live_ws,
            steam=self.steam,
            history=self.history,
            openai_compat=working_or,
        )
        res_auth = asyncio.run(
            auth_ctrl.complete_voice_assist("How do I dodge?", "Elden Ring", "", '{"is_game":true}', False, False)
        )
        self.assertFalse(res_auth.get("ok", False))
        self.assertIn("rejected", res_auth["error"])

        # 4) OpenRouter selected WITHOUT OpenRouter key routes cleanly to Gemini with zero fallbackNote
        no_or_compat = StubCompat(False, error="should not be called")
        self.store.apply_update({"active_answer_provider": "openrouter"})
        ctrl3 = VoiceSessionController(
            settings=self.store,
            gemini=StubGeminiClient({
                "title": "Direct Gemini Tip",
                "tip": "Roll forward at impact.",
                "actionCue": "Roll in",
                "category": "Combat",
                "contextScope": "game",
                "needsScreen": False,
            }),
            live_ws=self.live_ws,
            steam=self.steam,
            history=self.history,
            openai_compat=no_or_compat,
        )
        res3 = asyncio.run(
            ctrl3.complete_voice_assist("How do I dodge?", "Elden Ring", "", '{"is_game":true}', False, False)
        )
        self.assertTrue(res3["ok"])
        self.assertEqual(no_or_compat.calls, 0)
        self.assertEqual(res3["tipData"]["providerId"], "gemini")
        self.assertNotIn("fallbackNote", res3["tipData"])

        # 5) Combined error when both OpenRouter and Gemini fail
        ctrl4 = VoiceSessionController(
            settings=self.store,
            gemini=FailingGemini("HTTP 503 unavailable"),
            live_ws=self.live_ws,
            steam=self.steam,
            history=self.history,
            openai_compat=failing_or,
        )
        res4 = asyncio.run(
            ctrl4.complete_voice_assist("Help me", "Elden Ring", "", '{"is_game":true}', False, False)
        )
        self.assertFalse(res4.get("ok", False))
        self.assertIn("Fallback to Gemini also failed", res4["error"])


class VoiceEndToEndEdgeTests(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.store = SettingsStore(os.path.join(self.tmpdir.name, "settings.json"))
        self.store.apply_update({"gemini_api_key": "AIzaSyFakeKeyForTests123"})
        self.history = ConversationHistory()
        self.steam = SteamContextResolver()
        self.live_ws = LiveWsPool(self.store.get_api_key, lambda: self.store.get_mic_sensitivity())

    def tearDown(self):
        self.tmpdir.cleanup()

    def _make_loud_wav_b64(self) -> str:
        import struct

        samples = [12000 if (i % 20) < 10 else -12000 for i in range(3200)]
        pcm = struct.pack(f"<{len(samples)}h", *samples)
        header = struct.pack(
            "<4sI4s4sIHHIIHH4sI",
            b"RIFF",
            36 + len(pcm),
            b"WAVE",
            b"fmt ",
            16,
            1,
            1,
            16000,
            32000,
            2,
            16,
            b"data",
            len(pcm),
        )
        return base64.b64encode(header + pcm).decode("ascii")

    def _make_silent_wav_b64(self) -> str:
        import struct

        pcm = b"\x00" * 6400
        header = struct.pack(
            "<4sI4s4sIHHIIHH4sI",
            b"RIFF",
            36 + len(pcm),
            b"WAVE",
            b"fmt ",
            16,
            1,
            1,
            16000,
            32000,
            2,
            16,
            b"data",
            len(pcm),
        )
        return base64.b64encode(header + pcm).decode("ascii")

    def test_transcribe_and_assist_v109_detected_subject_multimodal_parity(self):
        class SequentialGemini:
            def __init__(self):
                self.calls = []
                self.responses = [
                    # Pass 1: multimodal fallback detects Stardew Valley, omits needsWebSearch
                    json.dumps({
                        "transcript": "What is the latest patch for this game?",
                        "title": "Outdated Patch",
                        "tip": "Stardew Valley 1.5 is out.",
                        "actionCue": "Update",
                        "category": "Answer",
                        "contextScope": "game",
                        "needsScreen": False,
                        "needsWebSearch": False,
                        "detectedSubject": "Stardew Valley",
                    }),
                    # Pass 2: escalated search grounds against Stardew Valley Steam News
                    json.dumps({
                        "title": "Stardew Valley 1.6.15",
                        "tip": "Stardew Valley 1.6.15 is the latest Steam patch.",
                        "actionCue": "Update via Steam",
                        "category": "Answer",
                        "contextScope": "game",
                        "needsScreen": False,
                    }),
                ]

            def call_model_with_meta_sync(self, parts, sys_instr, json_mode, models, schema, total_budget_sec):
                text_parts = [p.get("text", "") for p in parts if isinstance(p, dict) and "text" in p]
                self.calls.append("\n".join(text_parts))
                return (self.responses.pop(0), {})

        gemini = SequentialGemini()
        ctrl = VoiceSessionController(
            settings=self.store,
            gemini=gemini,
            live_ws=self.live_ws,
            steam=self.steam,
            history=self.history,
        )
        ctrl._voice_screen_b64 = base64.b64encode(b"\xff\xd8\xff\xe0fakejpeg").decode("ascii")
        ctrl._voice_screen_mime = "image/jpeg"
        import time as _t

        ctrl._voice_screen_ts = _t.monotonic()

        async def run():
            fake_ctx = {
                "contextBlock": "VERIFIED STEAM NEWS: Stardew Valley 1.6.15 released.",
                "sources": ["Steam News"],
            }
            with patch(
                "deck_assist.voice_session.transcribe_audio_clip",
                return_value=(False, "", "HTTP 503 busy", None),
            ), patch(
                "deck_assist.qa_pipeline.gather_free_live_context",
                return_value=fake_ctx,
            ) as fetch_mock:
                res = await ctrl.transcribe_and_assist(
                    self._make_loud_wav_b64(), "audio/wav", "SteamOS Home", "", '{"is_game":false}'
                )
            self.assertTrue(res["ok"])
            self.assertEqual(res["tipData"]["detectedSubject"], "Stardew Valley")
            self.assertTrue(res["tipData"]["usedSearch"])
            self.assertEqual(res["tipData"]["searchSources"], ["Steam News"])
            fetch_mock.assert_called_once_with(
                "What is the latest patch for Stardew Valley?",
                "Stardew Valley",
                0,
                True,
                prefer_game_news=True,
            )
            state = await ctrl.get_voice_state()
            self.assertEqual(state["state"], VoiceState.IDLE.value)
            self.assertEqual(state["transcript"], "What is the latest patch for this game?")
            self.assertEqual(state["tipData"]["title"], "Stardew Valley 1.6.15")
            self.assertGreaterEqual(state["seq"], 1)

        asyncio.run(run())

    def test_transcribe_and_assist_gate_auth_and_empty_error_paths(self):
        ctrl = VoiceSessionController(
            settings=self.store,
            gemini=StubGeminiClient({}),
            live_ws=self.live_ws,
            steam=self.steam,
            history=self.history,
        )

        async def run():
            # 1) Silent audio rejected by sensitivity gate
            silent_res = await ctrl.transcribe_and_assist(self._make_silent_wav_b64(), "audio/wav", "Elden Ring")
            self.assertIn("error", silent_res)
            state = await ctrl.get_voice_state()
            self.assertEqual(state["state"], VoiceState.IDLE.value)
            self.assertTrue(state["error"])

            # 2) Auth error stops before multimodal fallback
            with patch(
                "deck_assist.voice_session.transcribe_audio_clip",
                return_value=(False, "", "HTTP 403 API_KEY_INVALID", "Gemini API key was rejected."),
            ), patch("deck_assist.voice_session.capture_screen_snapshot_sync", return_value=("", "")), patch(
                "deck_assist.voice_session.run_multimodal_voice_qa_turn"
            ) as mm_mock:
                auth_res = await ctrl.transcribe_and_assist(self._make_loud_wav_b64(), "audio/wav", "Elden Ring")
            self.assertIn("rejected", auth_res["error"])
            mm_mock.assert_not_called()

            # 3) Empty/inaudible transcript from STT records error
            with patch(
                "deck_assist.voice_session.transcribe_audio_clip",
                return_value=(True, "[inaudible]", "", None),
            ), patch("deck_assist.voice_session.capture_screen_snapshot_sync", return_value=("", "")):
                empty_res = await ctrl.transcribe_and_assist(self._make_loud_wav_b64(), "audio/wav", "Elden Ring")
            self.assertIn("No clear speech", empty_res["error"])

            # 4) Missing Gemini key returns immediately
            with tempfile.TemporaryDirectory() as no_key_dir:
                empty_store = SettingsStore(os.path.join(no_key_dir, "settings.json"))
                no_key_ctrl = VoiceSessionController(
                    settings=empty_store,
                    gemini=StubGeminiClient({}),
                    live_ws=LiveWsPool(empty_store.get_api_key, lambda: 75),
                    steam=self.steam,
                    history=self.history,
                )
                with patch.dict(os.environ, {"GEMINI_API_KEY": ""}, clear=False):
                    nk_res = await no_key_ctrl.transcribe_and_assist(self._make_loud_wav_b64(), "audio/wav")
                self.assertIn("Gemini Voice key", nk_res["error"])

        asyncio.run(run())

    def test_complete_voice_assist_missing_audio_and_needs_screen_retry(self):
        ctrl = VoiceSessionController(
            settings=self.store,
            gemini=StubGeminiClient({
                "title": "Need Screen",
                "tip": "I need to look at your screen.",
                "actionCue": "Capture screen",
                "category": "Combat",
                "contextScope": "game",
                "needsScreen": True,
            }),
            live_ws=self.live_ws,
            steam=self.steam,
            history=self.history,
        )

        async def run():
            # Neither transcript nor pending audio
            miss = await ctrl.complete_voice_assist("", "Elden Ring", "", '{"is_game":true}', False, True)
            self.assertIn("No spoken question", miss["error"])

            # needsScreen retry preserves transcript in _retry for subsequent retry
            retry_res = await ctrl.complete_voice_assist(
                "What is this debuff icon?", "Elden Ring", "", '{"is_game":true}', False, True
            )
            self.assertTrue(retry_res["ok"])
            self.assertTrue(retry_res["needs_screen_retry"])
            self.assertEqual(ctrl._retry.transcript, "What is this debuff icon?")

            # push_web_live_pcm rejects gracefully while idle
            push_res = await ctrl.push_web_live_pcm(base64.b64encode(b"\x00\x00" * 160).decode("ascii"))
            self.assertFalse(push_res["ok"])

        asyncio.run(run())

    def test_stop_native_voice_capture_live_hint_fallback_rules(self):
        ctrl = VoiceSessionController(
            settings=self.store,
            gemini=StubGeminiClient({
                "title": "Fallback Tip",
                "tip": "Use fire pots.",
                "actionCue": "Throw fire pot",
                "category": "Combat",
                "contextScope": "game",
                "needsScreen": False,
            }),
            live_ws=self.live_ws,
            steam=self.steam,
            history=self.history,
        )
        ctrl._voice_live_transcript = "How do I beat this tree boss?"

        async def run():
            # Generic failure WITH live_hint falls back to ask_gemini(live_hint)
            with patch.object(
                ctrl, "_collect_native_wav_b64", return_value=(self._make_loud_wav_b64(), "")
            ), patch.object(
                ctrl, "transcribe_and_assist", return_value={"error": "Upstream STT failure"}
            ), patch.object(
                ctrl, "ask_gemini", return_value={"ok": True, "tipData": {"title": "Fallback Tip"}}
            ) as ask_mock:
                res_fb = await ctrl.stop_native_voice_capture("Elden Ring")
            self.assertTrue(res_fb["ok"])
            ask_mock.assert_called_once()
            self.assertEqual(ask_mock.call_args.args[0], "How do I beat this tree boss?")

            # "no speech" / "sensitivity gate" / "temporarily busy" MUST NOT fall back
            for blocked_err in (
                "No speech detected.",
                "Audio below sensitivity gate.",
                "AI is temporarily busy.",
            ):
                with patch.object(
                    ctrl, "_collect_native_wav_b64", return_value=(self._make_loud_wav_b64(), "")
                ), patch.object(
                    ctrl, "transcribe_and_assist", return_value={"error": blocked_err}
                ), patch.object(ctrl, "ask_gemini") as no_ask_mock:
                    res_no = await ctrl.stop_native_voice_capture("Elden Ring")
                self.assertEqual(res_no["error"], blocked_err)
                no_ask_mock.assert_not_called()

        asyncio.run(run())


if __name__ == "__main__":
    unittest.main()
