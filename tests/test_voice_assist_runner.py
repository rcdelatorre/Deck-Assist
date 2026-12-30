import asyncio
import os
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(__file__)), "py_modules"))

from deck_assist.settings_store import ConversationHistory, SettingsStore
from deck_assist.voice_assist_runner import (
    execute_complete_voice_assist,
    execute_text_assist,
    execute_transcribe_and_assist,
)


class _RetryBox:
    def __init__(self):
        self.transcript = ""
        self.audio_b64 = ""
        self.audio_mime = ""
        self.is_game = False

    def clear(self):
        self.transcript = ""
        self.audio_b64 = ""
        self.audio_mime = ""


class _FakeSteam:
    def resolve_game_context_sync(self, game_title, _appid, _meta, _flag):
        return {"title": game_title or "Elden Ring", "is_game": True, "appid": 1245620}


class VoiceAssistRunnerTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.store = SettingsStore(os.path.join(self._tmp.name, "settings.json"))
        self.history = ConversationHistory()
        self.steam = _FakeSteam()

    def tearDown(self):
        self._tmp.cleanup()

    def test_execute_text_assist_missing_key_and_success_and_error(self):
        async def run():
            res_missing = await execute_text_assist(
                settings=self.store,
                gemini=object(),
                steam=self.steam,
                history=self.history,
                openai_compat=None,
                decky_user="",
                active_pid="gemini",
                provider_label="Gemini",
                prompt="Hi",
                game_title="Elden Ring",
                scene_context="",
                game_context_json="",
                consume_screen_fn=lambda: ("", ""),
                capture_screen_fn=lambda *a: ("", ""),
                on_success_fn=lambda _t: None,
                on_error_fn=lambda _e: None,
            )
            self.assertIn("Gemini Voice key", res_missing["error"])

            self.store.set_provider_key("gemini", "AIzaSyFakeKey123456789")
            seen = []

            async def fake_turn(**_kw):
                return ({"title": "OK", "tip": "Do it", "contextScope": "game"}, False)

            with patch("deck_assist.voice_assist_runner.run_text_qa_turn", side_effect=fake_turn):
                ok_res = await execute_text_assist(
                    settings=self.store,
                    gemini=object(),
                    steam=self.steam,
                    history=self.history,
                    openai_compat=None,
                    decky_user="",
                    active_pid="gemini",
                    provider_label="Gemini",
                    prompt="Help",
                    game_title="Elden Ring",
                    scene_context="",
                    game_context_json="",
                    consume_screen_fn=lambda: ("", ""),
                    capture_screen_fn=lambda *a: ("", ""),
                    on_success_fn=lambda t: seen.append(t),
                    on_error_fn=lambda _e: None,
                )
            self.assertTrue(ok_res["ok"])
            self.assertEqual(len(seen), 1)

            errs = []

            async def boom(**_kw):
                raise RuntimeError("HTTP 503 overloaded")

            with patch("deck_assist.voice_assist_runner.run_text_qa_turn", side_effect=boom):
                err_res = await execute_text_assist(
                    settings=self.store,
                    gemini=object(),
                    steam=self.steam,
                    history=self.history,
                    openai_compat=None,
                    decky_user="",
                    active_pid="gemini",
                    provider_label="Gemini",
                    prompt="Help",
                    game_title="Elden Ring",
                    scene_context="",
                    game_context_json="",
                    consume_screen_fn=lambda: ("", ""),
                    capture_screen_fn=lambda *a: ("", ""),
                    on_success_fn=lambda _t: None,
                    on_error_fn=lambda e: errs.append(e),
                )
            self.assertIn("error", err_res)
            self.assertEqual(len(errs), 1)

        asyncio.run(run())

    def test_execute_complete_voice_assist_missing_audio_and_mm_fallback(self):
        async def run():
            retry = _RetryBox()
            cleared = []
            errors = []

            def rec_err(msg, clear_retry=False):
                errors.append((msg, clear_retry))
                return {"error": msg}

            miss = await execute_complete_voice_assist(
                settings=self.store,
                gemini=object(),
                steam=self.steam,
                history=self.history,
                openai_compat=None,
                decky_user="",
                retry_payload=retry,
                pending_audio_b64="",
                pending_audio_mime="audio/wav",
                active_pid="gemini",
                provider_label="Gemini",
                transcript="",
                game_title="Elden Ring",
                scene_context="",
                game_context_json="",
                force_vision=False,
                allow_screen_retry=True,
                consume_screen_fn=lambda: ("", ""),
                capture_screen_fn=lambda *a: ("", ""),
                multimodal_turn_fn=None,
                on_status_fn=lambda _s: None,
                on_clear_status_fn=lambda: cleared.append("status"),
                on_clear_pending_audio_fn=lambda: cleared.append("audio"),
                on_tip_success_fn=lambda _t, _tx: None,
                on_record_error_fn=rec_err,
            )
            self.assertIn("No spoken question", miss["error"])
            self.assertIn("status", cleared)
            self.assertIn("audio", cleared)

            async def mm_ok(**_kw):
                return ({"title": "MM", "tip": "Watch the windup", "contextScope": "game"}, "How to dodge?", False)

            successes = []
            res_mm = await execute_complete_voice_assist(
                settings=self.store,
                gemini=object(),
                steam=self.steam,
                history=self.history,
                openai_compat=None,
                decky_user="",
                retry_payload=retry,
                pending_audio_b64="AA==",
                pending_audio_mime="audio/wav",
                active_pid="gemini",
                provider_label="Gemini",
                transcript="",
                game_title="Elden Ring",
                scene_context="",
                game_context_json="",
                force_vision=False,
                allow_screen_retry=False,
                consume_screen_fn=lambda: ("", ""),
                capture_screen_fn=lambda *a: ("", ""),
                multimodal_turn_fn=mm_ok,
                on_status_fn=lambda _s: None,
                on_clear_status_fn=lambda: None,
                on_clear_pending_audio_fn=lambda: None,
                on_tip_success_fn=lambda t, tx: successes.append((t, tx)),
                on_record_error_fn=rec_err,
            )
            self.assertTrue(res_mm["ok"])
            self.assertEqual(res_mm["transcript"], "How to dodge?")
            self.assertEqual(len(successes), 1)

        asyncio.run(run())

    def test_execute_transcribe_and_assist_prep_error_auth_and_mm_path(self):
        async def run():
            prep_errs = []
            with patch("deck_assist.voice_assist_runner.prepare_audio_for_stt", return_value=("", "Mic too quiet")):
                r1 = await execute_transcribe_and_assist(
                    settings=self.store,
                    gemini=object(),
                    steam=self.steam,
                    history=self.history,
                    openai_compat=None,
                    decky_user="",
                    active_pid="gemini",
                    provider_label="Gemini",
                    audio_b64="AA==",
                    mime_type="audio/wav",
                    game_title="Elden Ring",
                    scene_context="",
                    game_context_json="",
                    consume_screen_fn=lambda: ("", ""),
                    clear_screen_fn=lambda: None,
                    capture_screen_fn=lambda *a: ("", ""),
                    transcribe_fn=None,
                    multimodal_turn_fn=None,
                    on_prep_error_fn=lambda e: prep_errs.append(e),
                    on_tip_success_fn=lambda _t, _tx: None,
                    on_record_error_fn=lambda m: {"error": m},
                )
            self.assertEqual(r1["error"], "Mic too quiet")
            self.assertEqual(prep_errs, ["Mic too quiet"])

            async def auth_fail(*_a, **_kw):
                return (False, "", "HTTP 401", "Invalid Gemini API key")

            with patch("deck_assist.voice_assist_runner.prepare_audio_for_stt", return_value=("AA==", "")):
                r2 = await execute_transcribe_and_assist(
                    settings=self.store,
                    gemini=object(),
                    steam=self.steam,
                    history=self.history,
                    openai_compat=None,
                    decky_user="",
                    active_pid="gemini",
                    provider_label="Gemini",
                    audio_b64="AA==",
                    mime_type="audio/wav",
                    game_title="Elden Ring",
                    scene_context="",
                    game_context_json="",
                    consume_screen_fn=lambda: ("", ""),
                    clear_screen_fn=lambda: None,
                    capture_screen_fn=lambda *a: ("", ""),
                    transcribe_fn=auth_fail,
                    multimodal_turn_fn=None,
                    on_prep_error_fn=lambda _e: None,
                    on_tip_success_fn=lambda _t, _tx: None,
                    on_record_error_fn=lambda m: {"error": m},
                )
            self.assertEqual(r2["error"], "Invalid Gemini API key")

            async def stt_miss(*_a, **_kw):
                return (False, "", "HTTP 503", "")

            async def mm_ok(**_kw):
                return ({"title": "MM", "tip": "Use fire.", "contextScope": "game"}, "Weakness?", False)

            with patch("deck_assist.voice_assist_runner.prepare_audio_for_stt", return_value=("AA==", "")):
                r3 = await execute_transcribe_and_assist(
                    settings=self.store,
                    gemini=object(),
                    steam=self.steam,
                    history=self.history,
                    openai_compat=None,
                    decky_user="",
                    active_pid="gemini",
                    provider_label="Gemini",
                    audio_b64="AA==",
                    mime_type="audio/wav",
                    game_title="Elden Ring",
                    scene_context="",
                    game_context_json="",
                    consume_screen_fn=lambda: ("", ""),
                    clear_screen_fn=lambda: None,
                    capture_screen_fn=lambda *a: ("", ""),
                    transcribe_fn=stt_miss,
                    multimodal_turn_fn=mm_ok,
                    on_prep_error_fn=lambda _e: None,
                    on_tip_success_fn=lambda _t, _tx: None,
                    on_record_error_fn=lambda m: {"error": m},
                )
            self.assertTrue(r3["ok"])
            self.assertEqual(r3["transcript"], "Weakness?")

        asyncio.run(run())


if __name__ == "__main__":
    unittest.main()
