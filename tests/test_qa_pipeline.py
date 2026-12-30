import asyncio
import json
import os
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(__file__)), "py_modules"))

from deck_assist.qa_pipeline import (
    UNVERIFIED_SEARCH_NOTE,
    escalate_search_from_existing_tip,
    run_multimodal_voice_qa_turn,
    run_text_qa_turn,
)
from deck_assist.settings_store import ConversationHistory


class _StubGemini:
    def __init__(self, responses):
        self._responses = list(responses)
        self.calls = []

    def _get_api_key(self):
        return "AIzaSyFakeKeyForTests123"

    def call_model_with_meta_sync(self, parts, sys_instr, json_mode, models, schema, total_budget_sec):
        self.calls.append((parts, sys_instr, schema))
        raw = self._responses.pop(0)
        return (raw, {"provider": "gemini"})


def _tip_json(title="Answer", tip="Try rolling left.", scope="game", needs_screen=False, needs_search=False, subject=""):
    return json.dumps(
        {
            "title": title,
            "tip": tip,
            "actionCue": "Press B",
            "category": "Combat",
            "contextScope": scope,
            "needsScreen": needs_screen,
            "needsWebSearch": needs_search,
            "detectedSubject": subject,
        }
    )


def _voice_json(transcript="How do I win?", tip="Dodge left.", needs_screen=False, needs_search=False):
    return json.dumps(
        {
            "transcript": transcript,
            "title": "Tip",
            "tip": tip,
            "actionCue": "Dodge",
            "category": "Combat",
            "contextScope": "game",
            "needsScreen": needs_screen,
            "needsWebSearch": needs_search,
        }
    )


class QaPipelineTests(unittest.TestCase):
    def _base_settings(self, search=True, vision=True):
        return {
            "account_profile": {"gamer_tag": "Deck", "spoiler_policy": "balanced", "assistant_style": "concise"},
            "search_grounding_enabled": search,
            "screen_vision_enabled": vision,
        }

    def test_run_text_qa_turn_stage_a_search_and_history_record(self):
        async def run():
            gemini = _StubGemini([_tip_json(title="Patch Notes", tip="Latest patch is 1.12.")])
            history = ConversationHistory()
            ctx = {"title": "Elden Ring", "is_game": True, "appid": 1245620}
            with patch(
                "deck_assist.qa_pipeline.gather_free_live_context",
                return_value={"contextBlock": "Steam News: Patch 1.12", "sources": [{"title": "Steam", "url": "https://store.steampowered.com"}]},
            ):
                tip, needs_retry = await run_text_qa_turn(
                    gemini=gemini,
                    settings_data=self._base_settings(),
                    history=history,
                    ctx=ctx,
                    question_text="What is the latest Elden Ring patch?",
                    force_search=True,
                )
            self.assertFalse(needs_retry)
            self.assertTrue(tip["usedSearch"])
            self.assertIn("patch is 1.12", history.format_block())

        asyncio.run(run())

    def test_run_text_qa_turn_returns_needs_screen_retry_without_history(self):
        async def run():
            gemini = _StubGemini([_tip_json(needs_screen=True)])
            history = ConversationHistory()
            ctx = {"title": "Elden Ring", "is_game": True, "appid": 1245620}
            tip, needs_retry = await run_text_qa_turn(
                gemini=gemini,
                settings_data=self._base_settings(search=False),
                history=history,
                ctx=ctx,
                question_text="What is this icon?",
                allow_screen_retry=True,
            )
            self.assertTrue(needs_retry)
            self.assertTrue(tip["needsScreen"])
            self.assertEqual(history.format_block(), "")

        asyncio.run(run())

    def test_escalate_search_handles_stub_fallback_and_unverified_note(self):
        async def run():
            gemini = _StubGemini([_tip_json(title="Fallback", tip="Best estimate without live data.")])
            history = ConversationHistory()
            ctx = {"title": "Hades II", "is_game": True, "appid": 1145350}
            existing = {"tip": "Let me check online for the latest patch.", "contextScope": "game", "detectedSubject": ""}
            with patch("deck_assist.qa_pipeline.gather_free_live_context", return_value={"contextBlock": "", "sources": []}):
                out = await escalate_search_from_existing_tip(
                    gemini=gemini,
                    settings_data=self._base_settings(),
                    history=history,
                    ctx=ctx,
                    question_text="Latest Hades II patch?",
                    existing_tip=existing,
                )
            self.assertEqual(out["searchNote"], UNVERIFIED_SEARCH_NOTE)
            self.assertEqual(len(gemini.calls), 1)

            non_stub = {
                "title": "Answer",
                "tip": "Try Zeus boons for chain lightning DPS and pair them with dash-strike upgrades for boss fights.",
                "contextScope": "game",
                "needsWebSearch": True,
            }
            with patch("deck_assist.qa_pipeline.gather_free_live_context", return_value={"contextBlock": "", "sources": []}):
                kept = await escalate_search_from_existing_tip(
                    gemini=gemini,
                    settings_data=self._base_settings(),
                    history=history,
                    ctx=ctx,
                    question_text="Boons advice?",
                    existing_tip=non_stub,
                )
            self.assertEqual(kept["searchNote"], UNVERIFIED_SEARCH_NOTE)
            self.assertFalse(kept["needsWebSearch"])
            self.assertEqual(len(gemini.calls), 1)

        asyncio.run(run())

    def test_run_multimodal_voice_qa_turn_paths(self):
        async def run():
            ctx = {"title": "Elden Ring", "is_game": True, "appid": 1245620}
            history = ConversationHistory()

            # Inaudible rejected
            g_inaudible = _StubGemini([_voice_json(transcript="[inaudible]")])
            tip, tx, retry = await run_multimodal_voice_qa_turn(
                g_inaudible, self._base_settings(), history, ctx, "AA==", "audio/wav"
            )
            self.assertIsNone(tip)
            self.assertEqual(tx, "")
            self.assertFalse(retry)

            # needsScreen triggers retry without recording history
            g_retry = _StubGemini([_voice_json(transcript="What is this?", needs_screen=True)])
            tip2, tx2, retry2 = await run_multimodal_voice_qa_turn(
                g_retry, self._base_settings(), history, ctx, "AA==", "audio/wav", allow_screen_retry=True
            )
            self.assertIsNotNone(tip2)
            self.assertEqual(tx2, "What is this?")
            self.assertTrue(retry2)
            self.assertEqual(history.format_block(), "")

            # Normal turn records history
            g_ok = _StubGemini([_voice_json(transcript="How to parry?", tip="Tap L2 right before impact.")])
            tip3, tx3, retry3 = await run_multimodal_voice_qa_turn(
                g_ok, self._base_settings(search=False), history, ctx, "AA==", "audio/wav"
            )
            self.assertIsNotNone(tip3)
            self.assertEqual(tx3, "How to parry?")
            self.assertFalse(retry3)
            self.assertIn("How to parry?", history.format_block())

        asyncio.run(run())


if __name__ == "__main__":
    unittest.main()
