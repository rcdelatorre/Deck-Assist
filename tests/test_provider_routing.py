"""Unit tests for provider_routing.py fallback logging and stt_pipeline.py helpers."""

import asyncio
import base64
import os
import struct
import sys
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "py_modules")))

from deck_assist import provider_routing, qa_pipeline, stt_pipeline
from deck_assist.audio_dsp import pcm16_to_wav


class _RecordingLogger:
    def __init__(self) -> None:
        self.warnings = []
        self.debugs = []

    def warning(self, msg: str) -> None:
        self.warnings.append(str(msg))

    def debug(self, msg: str) -> None:
        self.debugs.append(str(msg))


class _FakeGemini:
    def __init__(self, key: str = "AIzaTestKey", fn=None, raise_key_err: bool = False) -> None:
        self._key = key
        self._fn = fn
        self._raise_key_err = raise_key_err

    def _get_api_key(self) -> str:
        if self._raise_key_err:
            raise RuntimeError("settings unavailable")
        return self._key

    def call_model_with_meta_sync(
        self, parts, sys_instr, json_mode, models, schema, total_budget_sec
    ):
        if self._fn is not None:
            return self._fn()
        return ('{"title":"ok","tip":"Use dodge"}', {"provider": "gemini", "model": "gemini-4-hydrogen"})


class _FakeOpenAiCompat:
    def __init__(self, keys=None, fn=None) -> None:
        self._keys = set(keys or [])
        self._fn = fn

    def has_key(self, pid: str) -> bool:
        return pid in self._keys

    def call_answer_sync(self, pid, parts, sys_instr, include_search_field, timeout_sec):
        if self._fn is not None:
            return self._fn(pid)
        return '{"title":"or","tip":"Parry now"}'


class ProviderRoutingTests(unittest.TestCase):
    def test_qa_pipeline_reexports_split_symbols(self) -> None:
        for name in (
            "prepare_audio_for_stt",
            "transcribe_audio_clip",
            "extract_transcript_from_voice_json",
            "_resolve_answer_provider",
            "_has_gemini_key",
            "_resolve_fallback_provider",
            "_call_model_turn",
            "_call_model_turn_with_fallback",
        ):
            self.assertTrue(hasattr(qa_pipeline, name), f"Missing re-export: {name}")

    def test_resolve_answer_provider_requires_saved_key(self) -> None:
        compat_with_key = _FakeOpenAiCompat(keys={"openrouter"})
        compat_empty = _FakeOpenAiCompat(keys=set())
        self.assertEqual(
            provider_routing.resolve_answer_provider(
                {"active_answer_provider": "openrouter"}, compat_with_key
            ),
            "openrouter",
        )
        self.assertEqual(
            provider_routing.resolve_answer_provider(
                {"active_answer_provider": "openrouter"}, compat_empty
            ),
            "gemini",
        )
        self.assertEqual(
            provider_routing.resolve_answer_provider(
                {"active_answer_provider": "gemini"}, compat_with_key, explicit_provider="openrouter"
            ),
            "openrouter",
        )

    def test_has_gemini_key_logs_exception_on_debug(self) -> None:
        logger = _RecordingLogger()
        gemini = _FakeGemini(raise_key_err=True)
        self.assertFalse(provider_routing.has_gemini_key(gemini, logger=logger))
        self.assertEqual(len(logger.debugs), 1)
        self.assertIn("settings unavailable", logger.debugs[0])

    def test_resolve_fallback_provider_blocks_gemini_auth_error(self) -> None:
        gemini = _FakeGemini(key="AIzaValid")
        compat = _FakeOpenAiCompat(keys={"openrouter"})
        self.assertEqual(
            provider_routing.resolve_fallback_provider(
                "openrouter", gemini, compat, "HTTP 503 upstream busy"
            ),
            "gemini",
        )
        self.assertEqual(
            provider_routing.resolve_fallback_provider(
                "gemini", gemini, compat, "HTTP 503 Service Unavailable"
            ),
            "openrouter",
        )
        self.assertIsNone(
            provider_routing.resolve_fallback_provider(
                "gemini", gemini, compat, "HTTP 401 API key not valid"
            )
        )
        self.assertIsNone(
            provider_routing.resolve_fallback_provider(
                "openrouter", _FakeGemini(key=""), compat, "HTTP 503 busy"
            )
        )

    def test_call_model_turn_with_fallback_logs_warning_and_status(self) -> None:
        logger = _RecordingLogger()
        statuses = []
        gemini = _FakeGemini(key="AIzaValid")

        def _fail_or(_pid):
            raise RuntimeError("HTTP 503 busy")

        compat = _FakeOpenAiCompat(keys={"openrouter"}, fn=_fail_or)
        raw, meta = asyncio.run(
            provider_routing.call_model_turn_with_fallback(
                gemini,
                [{"text": "hi"}],
                "sys",
                True,
                None,
                12.0,
                openai_compat=compat,
                answer_provider="openrouter",
                on_status=statuses.append,
                logger=logger,
            )
        )
        self.assertIn("Use dodge", raw)
        self.assertEqual(meta["provider"], "gemini")
        self.assertEqual(meta["provider_label"], "Gemini")
        self.assertTrue(meta["fallback_note"])
        self.assertEqual(
            logger.warnings,
            ["[provider] OpenRouter failed (HTTP 503 busy); falling back to Gemini"],
        )
        self.assertEqual(statuses, ["OpenRouter unavailable — falling back to Gemini..."])

    def test_call_model_turn_with_fallback_both_fail_raises_combined_error(self) -> None:
        logger = _RecordingLogger()

        def _fail_gemini():
            raise RuntimeError("HTTP 429 rate limited")

        def _fail_or(_pid):
            raise RuntimeError("HTTP 503 busy")

        gemini = _FakeGemini(key="AIzaValid", fn=_fail_gemini)
        compat = _FakeOpenAiCompat(keys={"openrouter"}, fn=_fail_or)
        with self.assertRaises(RuntimeError) as ctx:
            asyncio.run(
                provider_routing.call_model_turn_with_fallback(
                    gemini,
                    [{"text": "hi"}],
                    "sys",
                    True,
                    None,
                    12.0,
                    openai_compat=compat,
                    answer_provider="openrouter",
                    logger=logger,
                )
            )
        self.assertIn("Fallback to Gemini also failed", str(ctx.exception))
        self.assertEqual(len(logger.warnings), 1)

    def test_stt_pipeline_prepare_audio_and_extract_transcript(self) -> None:
        silent_pcm = struct.pack("<" + "h" * 1600, *([0] * 1600))
        silent_b64 = base64.b64encode(pcm16_to_wav(silent_pcm, 16000)).decode("ascii")

        out_b64, err = stt_pipeline.prepare_audio_for_stt(
            silent_b64, "audio/wav", "", 75, gate_threshold=18, enforce_gate=True
        )
        self.assertEqual(out_b64, "")
        self.assertIn("18% sensitivity gate", err)

        out_hint_b64, err_hint = stt_pipeline.prepare_audio_for_stt(
            silent_b64, "audio/wav", "how do I heal", 75, gate_threshold=18, enforce_gate=False
        )
        self.assertTrue(out_hint_b64)
        self.assertEqual(err_hint, "")

        self.assertEqual(
            stt_pipeline.extract_transcript_from_voice_json('{"transcript": "  parry timing  "}'),
            "parry timing",
        )
        self.assertEqual(stt_pipeline.extract_transcript_from_voice_json("not json"), "")


if __name__ == "__main__":
    unittest.main()
