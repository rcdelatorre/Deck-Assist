import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(__file__)), "py_modules"))

from deck_assist.prompting import (
    TIP_RESPONSE_SCHEMA,
    TIP_RESPONSE_WITH_SEARCH_SCHEMA,
    VOICE_RESPONSE_SCHEMA,
    VOICE_RESPONSE_WITH_SEARCH_SCHEMA,
    build_system_instruction,
    format_provider_error,
    has_http_code,
    is_auth_error,
    is_quota_error,
    is_transient_error,
    normalize_profile_fields,
    normalize_tip,
)


class PromptingTests(unittest.TestCase):
    def test_schemas_include_expected_fields(self):
        self.assertNotIn("transcript", TIP_RESPONSE_SCHEMA["properties"])
        self.assertIn("needsWebSearch", TIP_RESPONSE_WITH_SEARCH_SCHEMA["properties"])
        self.assertIn("transcript", VOICE_RESPONSE_SCHEMA["properties"])
        self.assertIn("detectedSubject", VOICE_RESPONSE_WITH_SEARCH_SCHEMA["properties"])

    def test_normalize_profile_fields_clamps_invalid_values(self):
        profile = {"spoiler_policy": "INVALID", "assistant_style": "verbose"}
        normalize_profile_fields(profile)
        self.assertEqual(profile["spoiler_policy"], "balanced")
        self.assertEqual(profile["assistant_style"], "concise")

        valid = {"spoiler_policy": "STRICT", "assistant_style": "tactical"}
        normalize_profile_fields(valid)
        self.assertEqual(valid["spoiler_policy"], "strict")
        self.assertEqual(valid["assistant_style"], "tactical")

    def test_error_classifiers_and_formatter(self):
        self.assertTrue(has_http_code("Gemini HTTP 503: overloaded", (503,)))
        self.assertFalse(has_http_code("Error code 5030", (503,)))
        self.assertTrue(is_auth_error("HTTP 401 API_KEY_INVALID"))
        self.assertTrue(is_quota_error("HTTP 429 RESOURCE_EXHAUSTED"))
        self.assertTrue(is_transient_error("HTTP 503 temporarily unavailable"))
        self.assertIn("OpenRouter", format_provider_error("HTTP 401 unauthorized", "OpenRouter"))

    def test_build_system_instruction_and_normalize_tip(self):
        settings = {
            "account_profile": {
                "gamer_tag": "DeckPlayer",
                "spoiler_policy": "strict",
                "assistant_style": "concise",
            },
            "search_grounding_enabled": True,
            "screen_vision_enabled": True,
        }
        sys_instr = build_system_instruction(
            settings,
            "Elden Ring",
            "Boss arena",
            is_game=True,
            has_vision=False,
            allow_screen_retry=True,
            has_live_context=True,
        )
        self.assertIn("Elden Ring", sys_instr)
        self.assertIn("ON-DEMAND SCREEN VISION AVAILABLE (NO IMAGE ATTACHED YET)", sys_instr)

        tip = normalize_tip(
            '{"title":"Roll Left","tip":"Dodge into the sweep.","actionCue":"Press B","category":"Combat","contextScope":"game"}',
            "Elden Ring",
            is_game=True,
            used_vision=False,
            used_search=True,
            search_sources=[{"title": "Steam", "url": "https://store.steampowered.com"}],
            provider_id="openrouter",
            provider_label="OpenRouter",
        )
        self.assertEqual(tip["title"], "Roll Left")
        self.assertTrue(tip["usedSearch"])
        self.assertEqual(tip["providerLabel"], "OpenRouter")


if __name__ == "__main__":
    unittest.main()
