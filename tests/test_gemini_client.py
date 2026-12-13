import os
import sys
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "py_modules")))

from deck_assist.gemini_client import (
    GeminiClient,
    build_system_instruction,
    format_gemini_error,
    is_auth_error,
    is_quota_error,
    is_transient_error,
    normalize_tip,
    pick_preferred_error,
)
from deck_assist.http_pool import PooledHttpsTransport
from deck_assist.live_ws import join_transcript_piece, ws_pack_frame


class GeminiClientTests(unittest.TestCase):
    def test_error_classification_and_formatting(self):
        self.assertTrue(is_auth_error("HTTP 403 PERMISSION_DENIED: API_KEY_INVALID"))
        self.assertFalse(is_auth_error("HTTP 4000 port busy"))
        self.assertTrue(is_quota_error("HTTP 429 RESOURCE_EXHAUSTED: quota exceeded"))
        self.assertTrue(is_transient_error("HTTP 503 Service Unavailable"))
        self.assertIn("rate limit", format_gemini_error("429 resource_exhausted").lower())
        self.assertIn("rejected", format_gemini_error("HTTP 401 UNAUTHENTICATED").lower())

    def test_pick_preferred_error_prioritizes_auth_then_non_quota(self):
        auth_pick = pick_preferred_error([RuntimeError("HTTP 429 quota"), RuntimeError("HTTP 403 API_KEY_INVALID")])
        self.assertIn("403", str(auth_pick))
        non_quota_pick = pick_preferred_error([RuntimeError("HTTP 429 quota"), RuntimeError("HTTP 503 unavailable")])
        self.assertIn("503", str(non_quota_pick))
        self.assertNotIn("429", str(non_quota_pick))

    def test_cooldown_ordering(self):
        client = GeminiClient(lambda: "AIza-test")
        try:
            client.mark_model_cooldown("gemini-4-hydrogen", "HTTP 503 unavailable")
            ordered = client.ordered_models(("gemini-4-hydrogen", "gemini-3.1-flash-lite"))
            self.assertEqual(ordered[0], "gemini-3.1-flash-lite")

            client.clear_model_cooldown("gemini-4-hydrogen")
            client.mark_model_cooldown("gemini-4-hydrogen", "HTTP 429 quota exceeded")
            ordered_quota = client.ordered_models(("gemini-4-hydrogen", "gemini-3.1-flash-lite"))
            self.assertEqual(ordered_quota, ["gemini-3.1-flash-lite"])
        finally:
            client.close()

    def test_build_system_instruction_and_vision_modes(self):
        settings = {
            "screen_vision_enabled": True,
            "account_profile": {
                "gamer_tag": "DeckPlayer",
                "spoiler_policy": "strict",
                "assistant_style": "tactical",
                "custom_context": "Prefer parry timings",
            },
        }
        instr = build_system_instruction(
            settings=settings,
            game_title="Elden Ring",
            scene_context="Limgrave Gatefront",
            is_game=True,
            has_vision=False,
            allow_screen_retry=True,
        )
        self.assertIn("Elden Ring", instr)
        self.assertIn("STRICT ZERO-SPOILER GUARD", instr)
        self.assertIn("TACTICAL STYLE", instr)
        self.assertIn("needsScreen=true", instr)

        disabled_settings = {
            "screen_vision_enabled": False,
            "account_profile": {
                "gamer_tag": "DeckPlayer",
                "spoiler_policy": "balanced",
                "assistant_style": "concise",
                "custom_context": "",
            },
        }
        disabled_vision = build_system_instruction(
            settings=disabled_settings,
            game_title="SteamOS Home",
            scene_context="",
            is_game=False,
            has_vision=False,
            allow_screen_retry=True,
        )
        self.assertIn("SCREEN VISION OFF", disabled_vision)

        expected_markers = {
            "step_by_step": "STEP-BY-STEP STYLE",
            "theorycraft": "BUILD & NUMBERS STYLE",
            "beginner": "BEGINNER COACH STYLE",
            "deck_tuner": "DECK & CONTROLS STYLE",
            "lore": "LORE & SECRETS STYLE",
            "invalid_style": "CONCISE HUD STYLE",
        }
        for style_key, marker in expected_markers.items():
            styled_instr = build_system_instruction(
                settings={
                    "screen_vision_enabled": False,
                    "account_profile": {
                        "gamer_tag": "DeckPlayer",
                        "spoiler_policy": "balanced",
                        "assistant_style": style_key,
                        "custom_context": "",
                    },
                },
                game_title="Elden Ring",
                scene_context="",
                is_game=True,
                has_vision=False,
                allow_screen_retry=False,
            )
            self.assertIn(marker, styled_instr)

    def test_normalize_tip_handles_fences_and_fallback(self):
        fenced = '```json\n{"title":"Dodge Timing","tip":"Roll into the sweep.","actionCue":"Watch elbow raise","category":"Combat","contextScope":"game","needsScreen":false}\n```'
        tip = normalize_tip(fenced, "Elden Ring", is_game=True, used_vision=False)
        self.assertEqual(tip["title"], "Dodge Timing")
        self.assertEqual(tip["category"], "Combat")
        self.assertEqual(tip["contextScope"], "game")

        bad_cat = '{"title":"Deck Fan","tip":"Lower TDP to 10W.","actionCue":"Cap at 40 FPS","category":"BadCat","contextScope":"general","needsScreen":true}'
        tip2 = normalize_tip(bad_cat, "Elden Ring", is_game=True, used_vision=True)
        self.assertEqual(tip2["category"], "Answer")
        self.assertEqual(tip2["contextScope"], "general")
        self.assertTrue(tip2["usedVision"])
        self.assertTrue(tip2["needsScreen"])

    def test_sse_event_filters_thought_parts(self):
        payload = '{"candidates":[{"content":{"parts":[{"thought":true,"text":"internal reasoning"},{"text":"final answer"}]}}],"usageMetadata":{"totalTokenCount":42}}'
        lines = [payload]
        text_parts = []
        state = {}
        PooledHttpsTransport.flush_sse_event(lines, text_parts, state)
        self.assertEqual("".join(text_parts), "final answer")
        self.assertTrue(state.get("saw_candidate"))

    def test_search_grounding_instruction_and_normalize_tip(self):
        off_instr = build_system_instruction(
            settings={"screen_vision_enabled": True, "search_grounding_enabled": False, "account_profile": {}},
            game_title="Elden Ring",
            scene_context="",
            is_game=True,
            allow_search_retry=True,
            has_live_context=False,
        )
        self.assertNotIn("needsWebSearch", off_instr)

        grounded_instr = build_system_instruction(
            settings={"screen_vision_enabled": True, "search_grounding_enabled": True, "account_profile": {}},
            game_title="Elden Ring",
            scene_context="",
            is_game=True,
            allow_search_retry=False,
            has_live_context=True,
        )
        self.assertIn("LIVE PUBLIC API DATA ATTACHED", grounded_instr)

        tip = normalize_tip(
            'Here you go: {"title":"Verified Patch","tip":"Stamina cost reduced.","actionCue":"Update now","category":"Combat","contextScope":"game"}',
            "Elden Ring",
            is_game=True,
            used_vision=False,
            used_search=True,
            search_sources=["Steam News"],
        )
        self.assertTrue(tip["usedSearch"])
        self.assertEqual(tip["searchSources"], ["Steam News"])

    def test_live_ws_helpers(self):
        joined = join_transcript_piece("How do I beat", "this boss?")
        self.assertEqual(joined, "How do I beat this boss?")
        frame = ws_pack_frame(0x1, b"hi")
        self.assertEqual(frame[0], 0x81)
        self.assertEqual(frame[1] & 0x80, 0x80)
        self.assertEqual(frame[1] & 0x7F, 2)


if __name__ == "__main__":
    unittest.main()
