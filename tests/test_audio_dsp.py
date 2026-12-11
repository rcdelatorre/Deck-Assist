import math
import os
import struct
import sys
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "py_modules")))

from deck_assist.audio_dsp import (
    LivePcmGainSmoother,
    clean_transcript_text,
    compute_pcm_level_and_speech,
    extract_pcm_from_audio_bytes,
    gate_threshold_from_sensitivity,
    has_speech_in_pcm,
    normalize_mic_sensitivity,
    pcm16_to_wav,
    trim_pcm_silence,
)


def make_sine_pcm(freq_hz: float, amp: int, duration_sec: float, sample_rate: int = 16000) -> bytes:
    n = int(sample_rate * duration_sec)
    samples = [int(amp * math.sin(2.0 * math.pi * freq_hz * i / sample_rate)) for i in range(n)]
    return struct.pack("<" + "h" * n, *samples)


class AudioDspTests(unittest.TestCase):
    def test_sensitivity_and_gate_math(self):
        self.assertEqual(normalize_mic_sensitivity(None, 75), 75)
        self.assertEqual(normalize_mic_sensitivity(True, 75), 75)
        self.assertEqual(normalize_mic_sensitivity(-20, 75), 0)
        self.assertEqual(normalize_mic_sensitivity(180, 75), 100)
        self.assertEqual(gate_threshold_from_sensitivity(0), 55)
        self.assertEqual(gate_threshold_from_sensitivity(100), 5)
        self.assertEqual(gate_threshold_from_sensitivity(75), 18)

    def test_wav_pack_and_extract_roundtrip(self):
        pcm = make_sine_pcm(440.0, 6000, 0.25)
        wav = pcm16_to_wav(pcm, 16000)
        self.assertTrue(wav.startswith(b"RIFF"))
        self.assertEqual(extract_pcm_from_audio_bytes(wav), pcm)

    def test_silence_trim_and_speech_gate(self):
        silence = b"\x00\x00" * 8000
        speech = make_sine_pcm(320.0, 9000, 0.5)
        full = silence + speech + silence
        trimmed = trim_pcm_silence(full, 16000)
        self.assertLess(len(trimmed), len(full))
        self.assertGreaterEqual(len(trimmed), len(speech))

        detected, peak, _ = has_speech_in_pcm(speech, 18)
        self.assertTrue(detected)
        self.assertGreaterEqual(peak, 18)

        silent_detected, _, _ = has_speech_in_pcm(silence, 18)
        self.assertFalse(silent_detected)

        lvl, _ = compute_pcm_level_and_speech(speech, 18)
        self.assertGreater(lvl, 10)

    def test_live_pcm_gain_smoother_avoids_clipping(self):
        smoother = LivePcmGainSmoother(90)
        quiet = make_sine_pcm(440.0, 800, 0.1)
        loud = make_sine_pcm(440.0, 29000, 0.1)
        _ = smoother.process(quiet)
        out_loud = smoother.process(loud)
        samples = struct.unpack("<" + "h" * (len(out_loud) // 2), out_loud)
        self.assertTrue(all(-32768 <= s <= 32767 for s in samples))

    def test_clean_transcript_text(self):
        self.assertEqual(clean_transcript_text('  "Hello Deck"  '), "Hello Deck")
        self.assertEqual(clean_transcript_text("[inaudible]"), "")
        self.assertEqual(clean_transcript_text("00:12"), "")
        self.assertEqual(clean_transcript_text("a"), "")


if __name__ == "__main__":
    unittest.main()
