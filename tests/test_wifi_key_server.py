import asyncio
import json
import sys
import unittest
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from unittest import mock

PY_MODULES = str(Path(__file__).resolve().parents[1] / "py_modules")
if PY_MODULES not in sys.path:
    sys.path.insert(0, PY_MODULES)

from deck_assist.wifi_key_server import MAX_FAILED_PIN_ATTEMPTS, WifiKeyReceiver


def _base_url(url: str) -> str:
    parts = urllib.parse.urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}"


def _http_request(url: str, method: str = "GET", data: bytes | None = None, headers: dict | None = None):
    req = urllib.request.Request(url, data=data, method=method, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=3) as resp:
            return resp.status, resp.read().decode("utf-8", errors="ignore"), dict(resp.headers.items())
    except urllib.error.HTTPError as err:
        return err.code, err.read().decode("utf-8", errors="ignore"), dict(err.headers.items())


class WifiKeyServerTests(unittest.IsolatedAsyncioTestCase):
    async def test_pin_validation_lockout_and_save_lifecycle(self):
        saved_keys = []

        async def save_and_verify(key: str, _provider: str) -> dict:
            saved_keys.append(key)
            return {"ok": True, "key_masked": "AIza...Test"}

        receiver = WifiKeyReceiver(save_and_verify, lambda _provider: (bool(saved_keys), "AIza...Test"))
        with mock.patch("deck_assist.wifi_key_server.get_lan_ip", return_value="127.0.0.1"):
            started = await receiver.start()
            self.assertTrue(started["ok"])
            self.assertEqual(len(started["pin"]), 6)
            self.assertIn("/#pin=", started["url"])
            self.assertTrue(started["qr_rows"])

            base_url = _base_url(started["url"])
            # Wrong PIN query returns 403
            code, _, _ = await asyncio.to_thread(_http_request, f"{base_url}/?pin=000000")
            self.assertEqual(code, 403)

            # GET / serves the setup shell without embedding the secret PIN, with CSP nonce
            code, html_body, resp_headers = await asyncio.to_thread(_http_request, f"{base_url}/")
            self.assertEqual(code, 200)
            self.assertIn("Verify &amp; Save to Steam Deck", html_body)
            self.assertNotIn(started["pin"], html_body)
            csp = resp_headers.get("Content-Security-Policy", "")
            self.assertIn("'nonce-", csp)
            self.assertNotIn("unsafe-inline", csp)
            self.assertEqual(resp_headers.get("Referrer-Policy"), "no-referrer")

            # Valid POST /save stores key and stops server
            payload = json.dumps({"pin": started["pin"], "api_key": "AIzaTestKey123456789012345"}).encode("utf-8")
            code, body, _ = await asyncio.to_thread(
                _http_request,
                f"{base_url}/save",
                "POST",
                payload,
                {"Content-Type": "application/json", "Origin": base_url},
            )
            self.assertEqual(code, 200)
            self.assertTrue(json.loads(body)["ok"])
            self.assertEqual(saved_keys, ["AIzaTestKey123456789012345"])
            await asyncio.sleep(0.05)
            status = await receiver.status()
            self.assertFalse(status["active"])
            await receiver.stop()

    async def test_pin_lockout_after_max_failed_attempts(self):
        async def save_and_verify(_key: str, _provider: str) -> dict:
            return {"ok": False, "error": "bad"}

        receiver = WifiKeyReceiver(save_and_verify, lambda _provider: (False, ""))
        with mock.patch("deck_assist.wifi_key_server.get_lan_ip", return_value="127.0.0.1"):
            started = await receiver.start()
            self.assertTrue(started["ok"])
            base_url = _base_url(started["url"])
            for _ in range(MAX_FAILED_PIN_ATTEMPTS):
                code, _, _ = await asyncio.to_thread(_http_request, f"{base_url}/?pin=999999")
                self.assertEqual(code, 403)
            await asyncio.sleep(0.05)
            status = await receiver.status()
            self.assertFalse(status["active"])
            self.assertIn("invalid PIN", status["last_result"])
            await receiver.stop()

    async def test_start_for_custom_provider_renders_provider_links_and_dispatches_provider_id(self):
        saved_calls = []

        async def save_and_verify(key: str, provider: str = "gemini") -> dict:
            saved_calls.append((provider, key))
            return {"ok": True, "key_masked": "sk-o••••Test"}

        receiver = WifiKeyReceiver(save_and_verify, lambda _provider="gemini": (False, ""))
        with mock.patch("deck_assist.wifi_key_server.get_lan_ip", return_value="127.0.0.1"):
            started = await receiver.start(provider="openrouter")
            self.assertTrue(started["ok"])
            self.assertEqual(started["provider"], "openrouter")

            base_url = _base_url(started["url"])
            code, html_body, _ = await asyncio.to_thread(_http_request, f"{base_url}/")
            self.assertEqual(code, 200)
            self.assertIn("openrouter.ai/settings/keys", html_body)

            payload = json.dumps({
                "pin": started["pin"],
                "provider": "openrouter",
                "api_key": "sk-or-v1-ValidOpenRouterKey1234",
            }).encode("utf-8")
            code, body, _ = await asyncio.to_thread(
                _http_request,
                f"{base_url}/save",
                "POST",
                payload,
                {"Content-Type": "application/json"},
            )
            self.assertEqual(code, 200)
            self.assertTrue(json.loads(body)["ok"])
            self.assertEqual(saved_calls, [("openrouter", "sk-or-v1-ValidOpenRouterKey1234")])
            await receiver.stop()

    async def test_http_error_edges_and_security_headers(self):
        async def save_and_verify(_key: str, _provider: str) -> dict:
            return {"ok": True, "key_masked": "AIza...Test"}

        receiver = WifiKeyReceiver(save_and_verify, lambda _provider: (False, ""))
        with mock.patch("deck_assist.wifi_key_server.get_lan_ip", return_value="127.0.0.1"):
            started = await receiver.start()
            self.assertTrue(started["ok"])
            base_url = _base_url(started["url"])

            # Unknown path returns 404
            code, _, _ = await asyncio.to_thread(_http_request, f"{base_url}/does-not-exist")
            self.assertEqual(code, 404)

            # Invalid Host header rejected with 403
            code, _, _ = await asyncio.to_thread(
                _http_request, f"{base_url}/", "GET", None, {"Host": "evil.example"}
            )
            self.assertEqual(code, 403)

            # Cross-origin POST /save rejected with 403
            payload = json.dumps({"pin": started["pin"], "api_key": "AIzaTestKey123456789012345"}).encode("utf-8")
            code, _, _ = await asyncio.to_thread(
                _http_request,
                f"{base_url}/save",
                "POST",
                payload,
                {"Content-Type": "application/json", "Origin": "http://evil.example"},
            )
            self.assertEqual(code, 403)

            # Non-JSON POST /save rejected with 415
            code, _, _ = await asyncio.to_thread(
                _http_request,
                f"{base_url}/save",
                "POST",
                b"pin=000000&api_key=abc",
                {"Content-Type": "application/x-www-form-urlencoded"},
            )
            self.assertEqual(code, 415)

            # Malformed Content-Length returns 400 (raw socket)
            parts = urllib.parse.urlsplit(base_url)
            reader, writer = await asyncio.open_connection(parts.hostname, parts.port)
            writer.write(
                (
                    f"POST /save HTTP/1.1\r\n"
                    f"Host: {parts.netloc}\r\n"
                    f"Content-Type: application/json\r\n"
                    f"Content-Length: not-a-number\r\n\r\n"
                ).encode("ascii")
            )
            await writer.drain()
            raw_resp = await asyncio.wait_for(reader.read(1024), timeout=3.0)
            writer.close()
            self.assertIn(b"400 Bad Request", raw_resp)

            # Wrong PIN on POST /save returns 403
            bad_pin = json.dumps({"pin": "000000", "api_key": "AIzaTestKey123456789012345"}).encode("utf-8")
            code, _, _ = await asyncio.to_thread(
                _http_request, f"{base_url}/save", "POST", bad_pin, {"Content-Type": "application/json"}
            )
            self.assertEqual(code, 403)

            # Malformed JSON returns 400 Bad Request
            code, _, _ = await asyncio.to_thread(
                _http_request, f"{base_url}/save", "POST", b"{bad-json", {"Content-Type": "application/json"}
            )
            self.assertEqual(code, 400)

            # Oversized body rejected cleanly (413 or 400)
            huge = b"x" * 10000
            code, _, _ = await asyncio.to_thread(
                _http_request, f"{base_url}/save", "POST", huge, {"Content-Type": "application/json"}
            )
            self.assertIn(code, (400, 413))

            # Concurrent connection cap rejects new requests with 503
            receiver._active_connections = 8
            code, _, _ = await asyncio.to_thread(_http_request, f"{base_url}/")
            self.assertEqual(code, 503)
            receiver._active_connections = 0
            await receiver.stop()


if __name__ == "__main__":
    unittest.main()
