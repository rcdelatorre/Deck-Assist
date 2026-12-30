from concurrent.futures import ThreadPoolExecutor
import http.client
import os
import ssl
import sys
import threading
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(__file__)), "py_modules"))

from deck_assist.http_pool import PooledHttpsTransport
from deck_assist.public_http import collect_futures_with_deadline, get_timed_out_futures_count


class _FakeSock:
    def __init__(self):
        self.timeouts = []

    def settimeout(self, t):
        self.timeouts.append(t)


class _FakeConn:
    def __init__(self):
        self.closed = False
        self.sock = _FakeSock()

    def close(self):
        self.closed = True


class _ChunkedResp:
    def __init__(self, chunks, closed=True):
        self._chunks = list(chunks)
        self._closed = closed

    def read1(self, _n):
        if not self._chunks:
            return b""
        return self._chunks.pop(0)

    def isclosed(self):
        return self._closed


class HttpPoolTests(unittest.TestCase):
    def test_release_respects_max_size_and_clear_idle_closes_all(self):
        transport = PooledHttpsTransport(host="example.com", ssl_context=ssl.create_default_context())
        transport._is_conn_alive = lambda _c: True  # type: ignore[assignment]
        conns = [_FakeConn() for _ in range(transport.POOL_MAX_SIZE + 2)]
        for c in conns:
            transport.release(c)  # type: ignore[arg-type]
        self.assertTrue(conns[0].closed)
        self.assertTrue(conns[1].closed)
        self.assertEqual(len(transport._idle_conns), transport.POOL_MAX_SIZE)
        transport.clear_idle()
        self.assertEqual(len(transport._idle_conns), 0)
        for c in conns:
            self.assertTrue(c.closed)

    def test_is_immediate_drop_classification(self):
        self.assertTrue(PooledHttpsTransport._is_immediate_drop(http.client.RemoteDisconnected("closed")))
        self.assertTrue(PooledHttpsTransport._is_immediate_drop(BrokenPipeError()))
        self.assertTrue(PooledHttpsTransport._is_immediate_drop(ConnectionResetError()))
        self.assertTrue(PooledHttpsTransport._is_immediate_drop(ssl.SSLEOFError()))
        self.assertFalse(PooledHttpsTransport._is_immediate_drop(TimeoutError()))

    def test_read_sse_stream_parses_chunked_events_and_abort(self):
        transport = PooledHttpsTransport(host="example.com", ssl_context=ssl.create_default_context())
        transport._is_conn_alive = lambda _c: True  # type: ignore[assignment]
        conn = _FakeConn()
        resp = _ChunkedResp([b'data: {"text":"hi"}\r\n', b"\r\ndata: ", b'{"text":"!"}\n'])
        seen_events = []

        def flush(lines, parts, state):
            if lines:
                seen_events.append(list(lines))
                parts.append(lines[0])
                lines.clear()
                state["saw_event"] = True

        parts, saw_bytes = transport._read_sse_stream(
            conn,  # type: ignore[arg-type]
            resp,  # type: ignore[arg-type]
            flush,
            {"saw_event": False},
            first_byte_timeout_sec=2.0,
            total_deadline=time.monotonic() + 5.0,
            abort_event=None,
            label="Test",
        )
        self.assertTrue(saw_bytes)
        self.assertEqual(len(seen_events), 2)
        self.assertEqual(len(parts), 2)

        abort = threading.Event()
        abort.set()
        with self.assertRaises(RuntimeError):
            transport._read_sse_stream(
                _FakeConn(),  # type: ignore[arg-type]
                _ChunkedResp([b"data: x\n\n"]),  # type: ignore[arg-type]
                flush,
                {"saw_event": False},
                first_byte_timeout_sec=2.0,
                total_deadline=time.monotonic() + 5.0,
                abort_event=abort,
                label="Test",
            )

    def test_collect_futures_with_deadline_tracks_timeouts(self):
        before = get_timed_out_futures_count()
        logs = []

        class _Logger:
            def debug(self, msg):
                logs.append(msg)

        def fast():
            return "ok"

        def slow():
            time.sleep(0.4)
            return "late"

        def boom():
            raise ValueError("fail")

        with ThreadPoolExecutor(max_workers=3) as pool:
            res = collect_futures_with_deadline(
                [
                    ("fast", pool.submit(fast)),
                    ("slow", pool.submit(slow)),
                    ("boom", pool.submit(boom)),
                ],
                timeout_sec=0.08,
                logger=_Logger(),
            )
        self.assertEqual(res, [("fast", "ok")])
        self.assertGreaterEqual(get_timed_out_futures_count(), before + 1)
        self.assertTrue(any("slow" in line for line in logs))
        self.assertTrue(any("boom" in line for line in logs))


if __name__ == "__main__":
    unittest.main()
