import json
import os
import sys
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "py_modules")))

from deck_assist.sse_parsers import (
    extract_gemini_candidate_text,
    extract_openai_choice_issue,
    extract_openai_text,
    flush_gemini_sse_event,
    flush_openai_sse_event,
)


class SseParsersTests(unittest.TestCase):
    def test_extract_gemini_candidate_text_filters_thoughts_and_malformed_parts(self):
        self.assertEqual(extract_gemini_candidate_text({}), "")
        self.assertEqual(extract_gemini_candidate_text({"candidates": []}), "")

        payload = {
            "candidates": [
                {
                    "content": {
                        "parts": [
                            {"thought": True, "text": "hidden chain of thought"},
                            "not-a-dict",
                            {"text": ""},
                            {"text": "Hello "},
                            {"text": "world"},
                        ]
                    }
                }
            ]
        }
        self.assertEqual(extract_gemini_candidate_text(payload), "Hello world")

    def test_flush_gemini_sse_event_edge_cases(self):
        text_parts = []
        state = {"saw_event": False, "saw_candidate": False, "block_reason": ""}

        # Empty lines and [DONE] are no-ops
        flush_gemini_sse_event([], text_parts, state)
        self.assertFalse(state["saw_event"])

        lines = ["[DONE]"]
        flush_gemini_sse_event(lines, text_parts, state)
        self.assertEqual(lines, [])
        self.assertFalse(state["saw_event"])

        # Malformed JSON and non-dict JSON are skipped safely
        lines = ["{not-json"]
        flush_gemini_sse_event(lines, text_parts, state)
        self.assertTrue(state["saw_event"])
        self.assertEqual(text_parts, [])

        lines = ["[1, 2, 3]"]
        flush_gemini_sse_event(lines, text_parts, state)
        self.assertEqual(text_parts, [])

        # promptFeedback blockReason recorded
        lines = [json.dumps({"promptFeedback": {"blockReason": "SAFETY"}})]
        flush_gemini_sse_event(lines, text_parts, state)
        self.assertEqual(state["block_reason"], "SAFETY")

        # Multi-line valid candidate payload accumulates cleanly
        raw_evt = json.dumps({
            "candidates": [{"content": {"parts": [{"thought": True, "text": "skip"}, {"text": "Answer"}]}}]
        })
        lines = [raw_evt[:15], raw_evt[15:]]
        flush_gemini_sse_event(lines, text_parts, state)
        self.assertTrue(state["saw_candidate"])
        self.assertEqual(text_parts, ["Answer"])

        # Inline error raises RuntimeError with code/status/message
        err_lines = [json.dumps({"error": {"code": 503, "status": "UNAVAILABLE", "message": "Overloaded"}})]
        with self.assertRaises(RuntimeError) as ctx:
            flush_gemini_sse_event(err_lines, text_parts, state)
        self.assertIn("Gemini HTTP 503: UNAVAILABLE Overloaded", str(ctx.exception))

    def test_extract_openai_text_variants(self):
        self.assertEqual(extract_openai_text({}), "")
        self.assertEqual(extract_openai_text({"choices": ["bad"]}), "")

        self.assertEqual(
            extract_openai_text({"choices": [{"delta": {"content": "stream chunk"}}]}),
            "stream chunk",
        )
        self.assertEqual(
            extract_openai_text({
                "choices": [{"delta": {"content": [{"text": "part1"}, "skip", {"text": "part2"}]}}]
            }),
            "part1part2",
        )
        self.assertEqual(
            extract_openai_text({"choices": [{"message": {"content": "full message"}}]}),
            "full message",
        )
        self.assertEqual(
            extract_openai_text({"choices": [{"text": "legacy completion"}]}),
            "legacy completion",
        )

    def test_extract_openai_choice_issue_and_flush_openai_sse_event(self):
        self.assertEqual(extract_openai_choice_issue({}), "")
        self.assertEqual(
            extract_openai_choice_issue({"choices": [{"error": {"code": 429, "message": "Rate limited"}}]}, "OpenRouter"),
            "OpenRouter HTTP 429: Rate limited",
        )
        self.assertEqual(
            extract_openai_choice_issue({"choices": [{"message": {"refusal": "Cannot comply"}}]}, "OpenRouter"),
            "OpenRouter refused response: Cannot comply",
        )
        self.assertEqual(
            extract_openai_choice_issue({"choices": [{"finish_reason": "content_filter"}]}, "OpenRouter"),
            "OpenRouter filtered response",
        )

        text_parts = []
        state = {"saw_event": False, "saw_candidate": False, "choice_issue": ""}

        # [DONE] is ignored
        flush_openai_sse_event(["[DONE]"], text_parts, state, "OpenRouter")
        self.assertFalse(state["saw_event"])

        # Refusal records choice_issue without raising
        refusal_evt = json.dumps({"choices": [{"message": {"refusal": "Policy block"}}]})
        flush_openai_sse_event([refusal_evt], text_parts, state, "OpenRouter")
        self.assertTrue(state["saw_candidate"])
        self.assertIn("refused response", state["choice_issue"])

        # Normal chunk appends text
        chunk_evt = json.dumps({"choices": [{"delta": {"content": "Parry now"}}]})
        flush_openai_sse_event([chunk_evt], text_parts, state, "OpenRouter")
        self.assertEqual(text_parts, ["Parry now"])

        # Choice-level HTTP error raises RuntimeError
        choice_err_evt = json.dumps({"choices": [{"error": {"code": 502, "message": "Upstream down"}}]})
        with self.assertRaises(RuntimeError) as ctx_choice:
            flush_openai_sse_event([choice_err_evt], text_parts, state, "OpenRouter")
        self.assertIn("OpenRouter HTTP 502: Upstream down", str(ctx_choice.exception))

        # Top-level dict error raises RuntimeError
        top_err_dict = json.dumps({"error": {"code": 401, "message": "Invalid key"}})
        with self.assertRaises(RuntimeError) as ctx_top_dict:
            flush_openai_sse_event([top_err_dict], text_parts, state, "OpenRouter")
        self.assertIn("OpenRouter HTTP 401: Invalid key", str(ctx_top_dict.exception))

        # Top-level non-dict error raises RuntimeError
        top_err_str = json.dumps({"error": "upstream crash"})
        with self.assertRaises(RuntimeError) as ctx_top_str:
            flush_openai_sse_event([top_err_str], text_parts, state, "OpenRouter")
        self.assertIn("OpenRouter: upstream crash", str(ctx_top_str.exception))


if __name__ == "__main__":
    unittest.main()
