import asyncio
import base64
import json
import sys
import unittest
from pathlib import Path
from unittest import mock

BACKEND_DIR = str(Path(__file__).resolve().parents[1])
PY_MODULES_DIR = str(Path(BACKEND_DIR) / "py_modules")
for p in (BACKEND_DIR, PY_MODULES_DIR):
    if p not in sys.path:
        sys.path.insert(0, p)

from deck_assist.audio_dsp import LivePcmGainSmoother
from deck_assist.native_capture import NativeCaptureRunner, cancel_task_safely
from deck_assist.settings_store import SettingsStore


def _make_runner(transcripts=None, recording=True, epoch=1, logger=None):
    store = SettingsStore("/tmp/deck_assist_test_nc_settings.json")
    transcripts = transcripts if transcripts is not None else []
    state = {"recording": recording, "epoch": epoch}
    runner = NativeCaptureRunner(
        settings=store,
        gemini=mock.MagicMock(),
        live_ws=mock.MagicMock(),
        decky_user="deck",
        is_recording_fn=lambda: state["recording"],
        get_epoch_fn=lambda: state["epoch"],
        on_transcript_fn=lambda txt, ep: transcripts.append((txt, ep)),
        on_level_fn=lambda _lvl, _sp: None,
        track_task_fn=lambda coro: asyncio.create_task(coro),
        logger=logger,
    )
    return runner, state


class NativeCaptureTests(unittest.IsolatedAsyncioTestCase):
    async def test_cancel_task_safely_swallows_cancel_and_logs_teardown_error(self):
        await cancel_task_safely(None)

        async def never_ends():
            await asyncio.sleep(60)

        t_cancel = asyncio.create_task(never_ends())
        await cancel_task_safely(t_cancel)
        self.assertTrue(t_cancel.cancelled())

        async def fails():
            raise RuntimeError("boom")

        logger = mock.MagicMock()
        t_fail = asyncio.create_task(fails())
        await asyncio.sleep(0)
        await cancel_task_safely(t_fail, logger=logger)
        logger.debug.assert_called_once()
        self.assertIn("boom", logger.debug.call_args.args[0])

    def test_handle_ws_message_updates_interim_final_turn_complete_and_errors(self):
        transcripts = []
        logger = mock.MagicMock()
        runner, _ = _make_runner(transcripts=transcripts, logger=logger)

        alive, committed, interim = runner._handle_ws_message(
            json.dumps({"serverContent": {"interimInputTranscription": {"text": "how do"}}}).encode(),
            "",
            "",
            1,
        )
        self.assertTrue(alive)
        self.assertEqual(committed, "")
        self.assertEqual(interim, "how do")
        self.assertEqual(transcripts[-1], ("how do", 1))

        alive, committed, interim = runner._handle_ws_message(
            json.dumps({"serverContent": {"turnComplete": True}}).encode(),
            committed,
            interim,
            1,
        )
        self.assertTrue(alive)
        self.assertEqual(committed, "how do")
        self.assertEqual(interim, "")

        alive, committed, interim = runner._handle_ws_message(
            json.dumps({"serverContent": {"inputTranscription": {"text": "I parry"}}}).encode(),
            committed,
            interim,
            1,
        )
        self.assertTrue(alive)
        self.assertEqual(committed, "how do I parry")
        self.assertEqual(transcripts[-1], ("how do I parry", 1))

        alive, _, _ = runner._handle_ws_message(
            json.dumps({"error": {"message": "quota exceeded"}}).encode(),
            committed,
            interim,
            1,
        )
        self.assertFalse(alive)
        logger.warning.assert_called_once()

    async def test_send_pcm_slices_chunks_at_3200_bytes_and_respects_min_remaining(self):
        runner, _ = _make_runner()
        sent = []

        async def fake_send(opcode, payload):
            sent.append((opcode, json.loads(payload.decode("utf-8"))))

        buf = bytearray(b"\x01\x00" * 2000)  # 4000 bytes
        await runner._send_pcm_slices(
            buf,
            640,
            LivePcmGainSmoother(75),
            75,
            1,
            lambda: True,
            fake_send,
        )
        # First slice takes 3200 bytes, leaving 800 (>= 640), so second slice drains the remaining 800 bytes.
        self.assertEqual(len(sent), 2)
        self.assertEqual(len(buf), 0)
        first_pcm = base64.b64decode(sent[0][1]["realtimeInput"]["audio"]["data"])
        second_pcm = base64.b64decode(sent[1][1]["realtimeInput"]["audio"]["data"])
        self.assertEqual(len(first_pcm), 3200)
        self.assertEqual(len(second_pcm), 800)

        # Below min_remaining leaves buffer untouched.
        small = bytearray(b"\x00" * 100)
        await runner._send_pcm_slices(
            small,
            640,
            LivePcmGainSmoother(75),
            75,
            1,
            lambda: True,
            fake_send,
        )
        self.assertEqual(len(sent), 2)
        self.assertEqual(len(small), 100)

    def test_build_recorder_candidates_prefers_parecord_and_wraps_pw_cat_with_stdbuf(self):
        runner, _ = _make_runner()
        bins = {
            "stdbuf": "/usr/bin/stdbuf",
            "parecord": "/usr/bin/parecord",
            "pw-cat": "/usr/bin/pw-cat",
            "arecord": "/usr/bin/arecord",
            "pw-record": "/usr/bin/pw-record",
        }
        with mock.patch("deck_assist.native_capture.shutil.which", side_effect=lambda name: bins.get(name)):
            candidates = runner._build_recorder_candidates()
        self.assertEqual([c[0] for c in candidates], ["parecord", "pw-cat", "arecord", "pw-record"])
        self.assertEqual(candidates[1][2][0], "/usr/bin/stdbuf")
        self.assertEqual(candidates[1][2][1], "-o0")
        self.assertFalse(candidates[3][1])


if __name__ == "__main__":
    unittest.main()
