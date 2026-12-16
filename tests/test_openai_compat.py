import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "py_modules")))

from deck_assist.config_loader import ALLOWED_PROVIDER_HOSTS, PROVIDER_IDS, PROVIDER_SPECS
from deck_assist.http_pool import PooledHttpsTransport
from deck_assist.openai_compat_client import (
    OpenAICompatClient,
    adjust_compat_payload_for_retry,
    validate_provider_key_format,
)
from deck_assist.prompting import build_fallback_note, format_provider_error


class OpenAICompatClientTests(unittest.TestCase):
    def test_provider_specs_are_free_vision_only_and_allowlisted(self):
        self.assertEqual(tuple(PROVIDER_IDS), ("gemini", "openrouter"))
        for pid in PROVIDER_IDS:
            spec = PROVIDER_SPECS[pid]
            self.assertTrue(spec.get("supportsVision"))
            self.assertIn(spec.get("host"), ALLOWED_PROVIDER_HOSTS)

    def test_validate_provider_key_format(self):
        self.assertFalse(validate_provider_key_format("gemini", "ya29.bad")[0])
        self.assertTrue(validate_provider_key_format("gemini", "AIzaSyFakeKey1234567890")[0])
        self.assertFalse(validate_provider_key_format("openrouter", "sk-1234567890123456")[0])
        self.assertTrue(validate_provider_key_format("openrouter", "sk-or-v1-1234567890123456")[0])

    def test_format_provider_error_and_fallback_note(self):
        msg = format_provider_error('HTTP 402: You need a subscription to access this', 'External AI')
        self.assertIn('billing/credit', msg)
        self.assertIn('OpenRouter', msg)

        note_empty = build_fallback_note("openrouter", "gemini", "OpenRouter returned an empty stream response")
        self.assertEqual(note_empty, "OpenRouter returned an empty response — answered with Gemini.")
        note_quota = build_fallback_note("gemini", "openrouter", "HTTP 429 RESOURCE_EXHAUSTED")
        self.assertEqual(note_quota, "Gemini rate-limited — answered with OpenRouter.")

    def test_blocks_unallowlisted_host(self):
        client = OpenAICompatClient(lambda _pid: "sk-or-v1-1234567890123456")
        with self.assertRaises(RuntimeError):
            client._get_transport("evil.example.com")

    def test_extract_openai_choice_issue_detects_choice_errors_refusal_and_filter(self):
        self.assertIn(
            "HTTP 502",
            PooledHttpsTransport.extract_openai_choice_issue(
                {"choices": [{"error": {"code": 502, "message": "Provider overloaded"}}]},
                "OpenRouter",
            ),
        )
        self.assertIn(
            "refused",
            PooledHttpsTransport.extract_openai_choice_issue(
                {"choices": [{"message": {"refusal": "Policy restriction"}}]},
                "OpenRouter",
            ),
        )
        self.assertIn(
            "filtered",
            PooledHttpsTransport.extract_openai_choice_issue(
                {"choices": [{"finish_reason": "content_filter"}]},
                "OpenRouter",
            ),
        )

    def test_adjust_compat_payload_for_retry_strips_incompatible_fields(self):
        payload = {
            "model": "openrouter/free",
            "response_format": {"type": "json_object"},
            "reasoning": {"effort": "none", "exclude": True},
        }
        should_retry, needs_backoff = adjust_compat_payload_for_retry(
            payload, "OpenRouter returned an empty stream response"
        )
        self.assertTrue(should_retry)
        self.assertFalse(needs_backoff)
        self.assertNotIn("response_format", payload)
        self.assertIn("reasoning", payload)

        payload2 = {
            "model": "openrouter/free",
            "response_format": {"type": "json_object"},
            "reasoning": {"effort": "none", "exclude": True},
        }
        should_retry2, _ = adjust_compat_payload_for_retry(
            payload2, "HTTP 400: unsupported parameter reasoning"
        )
        self.assertTrue(should_retry2)
        self.assertNotIn("response_format", payload2)
        self.assertNotIn("reasoning", payload2)

    def test_build_messages_supports_vision_and_json_contract(self):
        msgs = OpenAICompatClient.build_messages(
            parts=[
                {"inlineData": {"mimeType": "image/jpeg", "data": "QUFB"}},
                {"text": "What icon is that?"},
            ],
            system_instruction="Help the player.",
            include_search_field=True,
        )
        self.assertEqual(len(msgs), 2)
        self.assertEqual(msgs[0]["role"], "system")
        self.assertIn("needsWebSearch", msgs[0]["content"])
        self.assertEqual(msgs[1]["role"], "user")
        self.assertIsInstance(msgs[1]["content"], list)
        self.assertEqual(msgs[1]["content"][0]["type"], "image_url")
        self.assertEqual(msgs[1]["content"][0]["image_url"]["url"], "data:image/jpeg;base64,QUFB")
        self.assertEqual(msgs[1]["content"][1]["text"], "What icon is that?")

    def test_call_answer_sync_sends_reasoning_exclusion_and_retries_without_response_format(self):
        calls = []

        class StubTransport:
            def post_openai_request(self, **kwargs):
                calls.append(kwargs["payload"])
                if len(calls) == 1:
                    raise RuntimeError("OpenRouter returned an empty stream response")
                return '{"title":"Tip","tip":"Dodge left.","actionCue":"Roll","category":"Combat","contextScope":"game","needsScreen":false}'

        client = OpenAICompatClient(lambda pid: "sk-or-v1-1234567890123456" if pid == "openrouter" else "")
        with mock.patch.object(client, "_get_transport", return_value=StubTransport()):
            out = client.call_answer_sync(
                "openrouter",
                [{"text": "How do I dodge?"}],
                system_instruction="Be brief.",
                include_search_field=False,
            )
        self.assertIn("Dodge left", out)
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0]["max_tokens"], 1400)
        self.assertEqual(calls[0]["reasoning"], {"effort": "none", "exclude": True})
        self.assertIn("response_format", calls[0])
        self.assertNotIn("response_format", calls[1])


if __name__ == "__main__":
    unittest.main()
