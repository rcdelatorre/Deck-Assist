import sys
import unittest
from pathlib import Path

PY_MODULES = str(Path(__file__).resolve().parents[1] / "py_modules")
if PY_MODULES not in sys.path:
    sys.path.insert(0, PY_MODULES)

from deck_assist.qr_encoder import encode_qr_rows


class QrEncoderTests(unittest.TestCase):
    def test_hash_pin_url_produces_valid_square_matrix_with_finder_patterns(self):
        rows = encode_qr_rows("http://192.168.1.42:54321/#pin=123456")
        self.assertTrue(rows)
        size = len(rows)
        self.assertGreaterEqual(size, 21)
        self.assertEqual((size - 17) % 4, 0)
        for row in rows:
            self.assertEqual(len(row), size)
            self.assertTrue(set(row).issubset({"0", "1"}))
        # Top-left finder pattern border
        self.assertEqual(rows[0][:7], "1111111")
        self.assertEqual(rows[6][:7], "1111111")
        # Top-right finder pattern border
        self.assertEqual(rows[0][-7:], "1111111")
        # Bottom-left finder pattern border
        self.assertEqual(rows[-1][:7], "1111111")

    def test_empty_and_long_inputs_behave_safely(self):
        empty_rows = encode_qr_rows("")
        self.assertEqual(len(empty_rows), 21)
        for row in empty_rows:
            self.assertEqual(len(row), 21)
            self.assertTrue(set(row).issubset({"0", "1"}))
        long_rows = encode_qr_rows("https://example.com/" + ("a" * 300))
        self.assertIsInstance(long_rows, list)


if __name__ == "__main__":
    unittest.main()
