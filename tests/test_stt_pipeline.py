import base64
import struct
import sys
import unittest
from pathlib import Path
from unittest import mock

PY_MODULES = str(Path(__file__).resolve().parents[1] / "py_modules")
if PY_MODULES not in sys.path:
    sys.path.insert(0, PY_MODULES)

from deck_assist.audio_dsp import pcm16_to_wav
from deck_assist.gemini_client import GeminiClient
from deck_assist.stt_pipeline import (
    extract_transcript_from_voice_json,
    prepare_audio_for_stt,
    transcribe_audio_clip,
)


def _wav_b64(amplitude: int, frames: int = 8000) -> str:
    pcm = struct.pack("<" + "h" * frames, *([amplitude] * frames))
    return base64.b64encode(pcm16_to_wav(pcm, 16000)).decode("ascii")


class FakeGeminiForStt:
    TRANSCRIBE_REST_MODELS = ("model-a", "model-b")

    def __init__(self, behavior):
        self._behavior = behavior
        self.calls = []
        self.cooldowns = set()

    def is_model_on_cooldown(self, model: str) -> bool:
        return model in self.cooldowns

    def mark_model_cooldown(self, model: str, _msg: str) -> None:
        self.cooldowns.add(model)

    def clear_model_cooldown(self, model: str) -> None:
        self.cooldowns.discard(model)

    def call_single_model_once(self, model, parts, sys_instr, json_mode, schema, timeout_sec):
        self.calls.append(model)
        return self._behavior(model, len(self.calls))


class SttPipelineTests(unittest.IsolatedAsyncioTestCase):
    def test_prepare_audio_for_stt_gating_and_gain(self):
        silent_b64 = _wav_b64(0)
        prepared, err = prepare_audio_for_stt(silent_b64, "audio/wav", "", 75, gate_threshold=18, enforce_gate=True)
        self.assertEqual(prepared, "")
        self.assertIn("sensitivity gate", err)

        # Quiet audio allowed when live_hint exists and enforce_gate is False
        prepared_hint, err_hint = prepare_audio_for_stt(
            silent_b64, "audio/wav", "How do I parry?", 75, gate_threshold=18, enforce_gate=False
        )
        self.assertTrue(prepared_hint)
        self.assertEqual(err_hint, "")

        # Audible quiet speech gets gain-boosted when sensitivity is high
        quiet_speech = _wav_b64(3500)
        boosted, err_ok = prepare_audio_for_stt(quiet_speech, "audio/wav", "", 90, gate_threshold=10, enforce_gate=True)
        self.assertEqual(err_ok, "")
        self.assertNotEqual(boosted, quiet_speech)

    async def test_transcribe_audio_clip_auth_error_stops_immediately(self):
        def fail_auth(_model, _count):
            raise RuntimeError("HTTP 401 invalid API key")

        gemini = FakeGeminiForStt(fail_auth)
        with mock.patch.object(GeminiClient, "TRANSCRIBE_REST_MODELS", ("model-a", "model-b")):
            ok, txt, exc, friendly = await transcribe_audio_clip(gemini, _wav_b64(5000), "audio/wav")
        self.assertFalse(ok)
        self.assertEqual(txt, "")
        self.assertIsNotNone(exc)
        self.assertTrue(friendly)
        self.assertEqual(gemini.calls, ["model-a"])

    async def test_transcribe_audio_clip_falls_back_to_secondary_model(self):
        def flaky(model, _count):
            if model == "model-a":
                raise RuntimeError("HTTP 503 service unavailable")
            return '"Where is the shrine?"'

        gemini = FakeGeminiForStt(flaky)
        logger = mock.MagicMock()
        with mock.patch.object(GeminiClient, "TRANSCRIBE_REST_MODELS", ("model-a", "model-b")):
            ok, txt, exc, friendly = await transcribe_audio_clip(
                gemini, _wav_b64(5000), "audio/wav", live_hint="", allow_retries=False, logger=logger
            )
        self.assertTrue(ok)
        self.assertEqual(txt, "Where is the shrine?")
        self.assertIsNone(exc)
        self.assertIsNone(friendly)
        self.assertEqual(gemini.calls, ["model-a", "model-b"])
        logger.warning.assert_called()

    def test_extract_transcript_from_voice_json(self):
        self.assertEqual(
            extract_transcript_from_voice_json('{"transcript": " \\"Test phrase\\" "}'),
            "Test phrase",
        )
        self.assertEqual(extract_transcript_from_voice_json("not json"), "")


if __name__ == "__main__":
    unittest.main()
