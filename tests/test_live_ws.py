import asyncio
import os
import ssl
import struct
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(__file__)), "py_modules"))

from deck_assist.live_ws import LiveWsPool, join_transcript_piece, ws_pack_frame, ws_read_message


def _build_server_frame(opcode: int, payload: bytes, fin: bool = True) -> bytes:
    header = bytearray([(0x80 if fin else 0x00) | (opcode & 0x0F)])
    length = len(payload)
    if length < 126:
        header.append(length)
    elif length < 65536:
        header.append(126)
        header.extend(struct.pack("!H", length))
    else:
        header.append(127)
        header.extend(struct.pack("!Q", length))
    return bytes(header) + payload


class LiveWsTests(unittest.TestCase):
    def test_ws_pack_frame_masks_payload_and_handles_extended_lengths(self):
        for size in (0, 5, 200):
            payload = b"a" * size
            frame = ws_pack_frame(0x1, payload)
            self.assertEqual(frame[0], 0x81)
            self.assertTrue(frame[1] & 0x80)
            offset = 2
            length = frame[1] & 0x7F
            if length == 126:
                length = struct.unpack("!H", frame[2:4])[0]
                offset = 4
            self.assertEqual(length, size)
            mask = frame[offset : offset + 4]
            body = frame[offset + 4 :]
            unmasked = bytes(body[i] ^ mask[i & 3] for i in range(len(body)))
            self.assertEqual(unmasked, payload)

    def test_ws_read_message_reassembles_fragments_and_responds_to_ping(self):
        async def run():
            reader = asyncio.StreamReader()
            pongs = []

            async def on_ping(data: bytes):
                pongs.append(data)

            reader.feed_data(_build_server_frame(0x1, b"hello ", fin=False))
            reader.feed_data(_build_server_frame(0x9, b"hb", fin=True))
            reader.feed_data(_build_server_frame(0x0, b"world", fin=True))
            reader.feed_eof()

            opcode, payload = await ws_read_message(reader, on_ping=on_ping)
            self.assertEqual(opcode, 0x1)
            self.assertEqual(payload, b"hello world")
            self.assertEqual(pongs, [b"hb"])

        asyncio.run(run())

    def test_ws_read_message_returns_close_and_standalone_ping(self):
        async def run():
            reader = asyncio.StreamReader()
            reader.feed_data(_build_server_frame(0x9, b"ok", fin=True))
            reader.feed_data(_build_server_frame(0x8, b"\x03\xe8", fin=True))
            reader.feed_eof()
            self.assertEqual(await ws_read_message(reader), (0x9, b"ok"))
            self.assertEqual(await ws_read_message(reader), (0x8, b"\x03\xe8"))

        asyncio.run(run())

    def test_join_transcript_piece_handles_spacing_and_punctuation(self):
        self.assertEqual(join_transcript_piece("", "Hello"), "Hello")
        self.assertEqual(join_transcript_piece("Hello", ""), "Hello")
        self.assertEqual(join_transcript_piece("Hello", "world"), "Hello world")
        self.assertEqual(join_transcript_piece("Hello", "!"), "Hello!")
        self.assertEqual(join_transcript_piece("Hello ", "world"), "Hello world")

    def test_live_ws_pool_prewarm_skips_when_missing_key_or_busy(self):
        async def run():
            ctx = ssl.create_default_context()
            pool = LiveWsPool(lambda: "", ctx)
            res = await pool.prewarm(is_busy_fn=lambda: False)
            self.assertFalse(res.get("ok"))

            pool_busy = LiveWsPool(lambda: "AIzaSyFakeKey1234567890", ctx)
            res_busy = await pool_busy.prewarm(is_busy_fn=lambda: True)
            self.assertFalse(res_busy.get("ok"))

        asyncio.run(run())


if __name__ == "__main__":
    unittest.main()
