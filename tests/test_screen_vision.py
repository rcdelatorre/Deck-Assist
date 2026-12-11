import sys
import unittest
from pathlib import Path
from unittest import mock

PY_MODULES = str(Path(__file__).resolve().parents[1] / "py_modules")
if PY_MODULES not in sys.path:
    sys.path.insert(0, PY_MODULES)

from deck_assist.screen_vision import _is_non_black_jpeg, should_capture_vision


class ScreenVisionTests(unittest.TestCase):
    def test_should_capture_vision_detects_visual_vs_general_queries(self):
        self.assertFalse(should_capture_vision("", is_game=True))
        self.assertTrue(should_capture_vision("What is on my screen right now?", is_game=True))
        self.assertTrue(should_capture_vision("How do I beat this boss?", is_game=True))
        self.assertTrue(should_capture_vision("What does this status effect icon mean?", is_game=True))
        self.assertTrue(should_capture_vision("What game do I have selected in library?", is_game=False))
        self.assertFalse(should_capture_vision("Where can I find the Moonlight Greatsword?", is_game=True))
        self.assertFalse(should_capture_vision("How do I enable 45 FPS cap on Steam Deck?", is_game=False))

    def test_is_non_black_jpeg_validates_headers_size_and_luma(self):
        self.assertFalse(_is_non_black_jpeg(b"not-a-jpeg" * 200, {}))
        self.assertFalse(_is_non_black_jpeg(b"\xff\xd8tiny", {}))
        fake_jpg = b"\xff\xd8" + b"\x10" * 10_000

        with mock.patch("deck_assist.screen_vision.shutil.which", return_value=None):
            self.assertTrue(_is_non_black_jpeg(fake_jpg, {}))
            self.assertFalse(_is_non_black_jpeg(b"\xff\xd8" + b"\x10" * 3000, {}))

        black_proc = mock.Mock(returncode=0, stdout=bytes([1] * 576))
        with mock.patch("deck_assist.screen_vision.shutil.which", return_value="/usr/bin/ffmpeg"), mock.patch(
            "deck_assist.screen_vision.subprocess.run", return_value=black_proc
        ):
            self.assertFalse(_is_non_black_jpeg(fake_jpg, {}))

        bright_proc = mock.Mock(returncode=0, stdout=bytes([80] * 576))
        with mock.patch("deck_assist.screen_vision.shutil.which", return_value="/usr/bin/ffmpeg"), mock.patch(
            "deck_assist.screen_vision.subprocess.run", return_value=bright_proc
        ):
            self.assertTrue(_is_non_black_jpeg(fake_jpg, {}))


if __name__ == "__main__":
    unittest.main()
