from concurrent.futures import ThreadPoolExecutor
import json
import os
import sys
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "py_modules")))

from deck_assist.config_loader import (
    ALLOWED_PROVIDER_HOSTS,
    GEMINI_CONFIG,
    PROVIDER_CONFIG,
    get_provider_spec,
    load_gemini_config,
    load_provider_config,
    normalize_provider_id,
)
from deck_assist.public_http import (
    TtlCache,
    _MAX_RESPONSE_BYTES,
    clean_markup_snippet,
    collect_futures_with_deadline,
    fetch_allowlisted_json,
)
from deck_assist.qr_encoder import encode_qr_rows


class FakeTransport:
    def __init__(self, result=None, exc=None):
        self.result = result
        self.exc = exc
        self.calls = 0

    def get_bytes(self, path_and_query, headers=None, timeout_sec=2.4, max_bytes=262144):
        self.calls += 1
        if self.exc is not None:
            raise self.exc
        return self.result


class PublicHttpTests(unittest.TestCase):
    def test_ttl_cache_fresh_negative_stale_and_eviction(self):
        cache = TtlCache(ttl_sec=0.05, max_entries=2, stale_ttl_sec=0.3, negative_ttl_sec=0.1)
        self.assertEqual(cache.lookup("k1"), ("miss", None))

        cache.set("k1", {"v": 1})
        self.assertEqual(cache.lookup("k1"), ("fresh", {"v": 1}))
        self.assertEqual(cache.get("k1"), {"v": 1})

        # After ttl expires, positive entry remains available as stale
        time.sleep(0.06)
        self.assertEqual(cache.lookup("k1"), ("stale", {"v": 1}))
        self.assertIsNone(cache.get("k1"))

        # set_negative on a stale positive entry preserves stale payload during cooldown
        cache.set_negative("k1", ttl_sec=0.08)
        self.assertEqual(cache.lookup("k1"), ("fresh", {"v": 1}))

        # Pure negative entry returns ('neg', None)
        cache.set_negative("neg_key", ttl_sec=0.2)
        self.assertEqual(cache.lookup("neg_key"), ("neg", None))

        # Adding third item evicts oldest entry to honor max_entries
        cache.set("k3", {"v": 3})
        self.assertEqual(len(cache), 2)
        cache.clear()
        self.assertEqual(len(cache), 0)

        # LRU keeps recently read entry over older untouched entry
        lru = TtlCache(ttl_sec=60.0, max_entries=2, stale_ttl_sec=60.0, negative_ttl_sec=60.0)
        lru.set("a", 1)
        lru.set("b", 2)
        self.assertEqual(lru.get("a"), 1)
        lru.set("c", 3)
        self.assertEqual(lru.get("a"), 1)
        self.assertIsNone(lru.get("b"))
        self.assertEqual(lru.get("c"), 3)

    def test_clean_markup_snippet_strips_html_bbcode_and_urls(self):
        raw = (
            "{STEAM_CLAN_IMAGE}/123/banner.png "
            "[h2]Patch &amp; Notes[/h2] <b>Updated</b> "
            "See https://example.com/notes for details."
        )
        cleaned = clean_markup_snippet(raw, max_len=120, strip_bbcode=True)
        self.assertEqual(cleaned, "Patch & Notes Updated See for details.")

        truncated = clean_markup_snippet("A" * 50, max_len=12)
        self.assertEqual(len(truncated), 12)
        self.assertTrue(truncated.endswith("…"))

    def test_fetch_allowlisted_json_blocks_unsafe_urls_and_handles_failures(self):
        allowed = frozenset({"api.steampowered.com"})
        cache = TtlCache(ttl_sec=60.0, stale_ttl_sec=120.0, negative_ttl_sec=60.0)

        with patch("deck_assist.public_http._get_host_transport") as mock_get:
            self.assertIsNone(fetch_allowlisted_json("http://api.steampowered.com/a", allowed, cache))
            self.assertIsNone(fetch_allowlisted_json("https://evil.example/a", allowed, cache))
            self.assertIsNone(fetch_allowlisted_json("https://api.steampowered.com:8443/a", allowed, cache))
            self.assertIsNone(fetch_allowlisted_json("https://user:pass@api.steampowered.com/a", allowed, cache))
            mock_get.assert_not_called()

        url = "https://api.steampowered.com/ISteamNews/GetNewsForApp/v2/?appid=570"
        ok_transport = FakeTransport(result=(200, json.dumps({"ok": True}).encode("utf-8")))
        with patch("deck_assist.public_http._get_host_transport", return_value=ok_transport):
            self.assertEqual(fetch_allowlisted_json(url, allowed, cache), {"ok": True})
            # Second call hits fresh cache without touching transport
            self.assertEqual(fetch_allowlisted_json(url, allowed, cache), {"ok": True})
        self.assertEqual(ok_transport.calls, 1)

        # Oversized body triggers negative cache and returns None on fresh miss
        oversized_url = "https://api.steampowered.com/oversized"
        big_transport = FakeTransport(result=(200, b"x" * (_MAX_RESPONSE_BYTES + 1)))
        with patch("deck_assist.public_http._get_host_transport", return_value=big_transport):
            self.assertIsNone(fetch_allowlisted_json(oversized_url, allowed, cache))
            self.assertEqual(cache.lookup(oversized_url), ("neg", None))

        # Stale-on-error fallback on transient OSError
        stale_cache = TtlCache(ttl_sec=0.01, stale_ttl_sec=5.0, negative_ttl_sec=5.0)
        stale_cache.set(url, {"cached": "stale_ok"})
        time.sleep(0.02)
        err_transport = FakeTransport(exc=OSError("connection reset"))
        with patch("deck_assist.public_http._get_host_transport", return_value=err_transport):
            self.assertEqual(fetch_allowlisted_json(url, allowed, stale_cache), {"cached": "stale_ok"})

        # Malformed JSON returns None on miss and caches negative
        bad_json_url = "https://api.steampowered.com/badjson"
        bad_transport = FakeTransport(result=(200, b"{not-json"))
        with patch("deck_assist.public_http._get_host_transport", return_value=bad_transport):
            self.assertIsNone(fetch_allowlisted_json(bad_json_url, allowed, cache))
            self.assertEqual(cache.lookup(bad_json_url), ("neg", None))

    def test_collect_futures_with_deadline_isolates_errors_and_timeouts(self):
        self.assertEqual(collect_futures_with_deadline([], timeout_sec=0.1), [])

        def fast_ok():
            return {"ok": 1}

        def boom():
            raise RuntimeError("boom")

        def slow():
            time.sleep(0.5)
            return {"late": True}

        with ThreadPoolExecutor(max_workers=3) as pool:
            tasks = [
                ("fast", pool.submit(fast_ok)),
                ("err", pool.submit(boom)),
                ("slow", pool.submit(slow)),
            ]
            results = collect_futures_with_deadline(tasks, timeout_sec=0.1)
        self.assertEqual(results, [("fast", {"ok": 1})])


class ConfigLoaderTests(unittest.TestCase):
    def test_loaded_configs_contain_required_fields_and_detected_subject(self):
        self.assertIn("assistant", GEMINI_CONFIG["models"])
        self.assertIn("detectedSubject", GEMINI_CONFIG["schemas"]["tip"]["descriptions"])
        self.assertIn("detectedSubject", GEMINI_CONFIG["schemas"]["voiceTip"]["descriptions"])
        self.assertIn("generativelanguage.googleapis.com", ALLOWED_PROVIDER_HOSTS)
        self.assertIn("openrouter.ai", ALLOWED_PROVIDER_HOSTS)
        self.assertEqual(PROVIDER_CONFIG["defaultAnswerProvider"], "gemini")

    def test_missing_config_file_falls_back_cleanly(self):
        with patch("deck_assist.config_loader.os.path.isfile", return_value=False):
            gcfg = load_gemini_config()
            pcfg = load_provider_config()
        self.assertIn("detectedSubject", gcfg["schemas"]["tip"]["descriptions"])
        self.assertEqual(pcfg["defaultAnswerProvider"], "gemini")

    def test_corrupt_config_json_falls_back_cleanly(self):
        with patch("deck_assist.config_loader.os.path.isfile", return_value=True), patch(
            "builtins.open", side_effect=OSError("unreadable")
        ):
            gcfg = load_gemini_config()
            pcfg = load_provider_config()
        self.assertTrue(gcfg["models"]["assistant"])
        self.assertIn("openrouter", pcfg["providers"])

    def test_normalize_and_get_provider_spec(self):
        self.assertEqual(normalize_provider_id("  OpenRouter  "), "openrouter")
        self.assertEqual(normalize_provider_id("unknown"), "gemini")
        self.assertEqual(normalize_provider_id(None), "gemini")
        self.assertEqual(get_provider_spec("openrouter")["host"], "openrouter.ai")
        self.assertEqual(get_provider_spec("bogus")["id"], "gemini")


class QrEncoderTests(unittest.TestCase):
    def test_encode_qr_rows_versions_geometry_and_finder_patterns(self):
        short_rows = encode_qr_rows("http://1.2.3.4:8/?pin=1")
        # Version 1 is 21x21; longer URLs scale up cleanly
        self.assertGreaterEqual(len(short_rows), 21)
        self.assertEqual((len(short_rows) - 17) % 4, 0)
        for row in short_rows:
            self.assertEqual(len(row), len(short_rows))
            self.assertTrue(set(row).issubset({"0", "1"}))

        size = len(short_rows)
        # Top-left, top-right, bottom-left 7x7 finder outer borders are dark
        for top, left in ((0, 0), (0, size - 7), (size - 7, 0)):
            self.assertEqual(short_rows[top][left : left + 7], "1111111")
            self.assertEqual(short_rows[top + 6][left : left + 7], "1111111")
            self.assertEqual(short_rows[top + 3][left + 2 : left + 5], "111")

        # Multi-block higher version URL with UTF-8 and over-length truncation safety
        med_rows = encode_qr_rows("http://192.168.100.200:48123/?pin=123456&provider=openrouter")
        self.assertGreaterEqual(len(med_rows), 29)
        self.assertEqual(len(med_rows), len(med_rows[0]))

        over_rows = encode_qr_rows("https://example.com/" + ("é" * 150))
        self.assertEqual(len(over_rows), 41)  # capped at Version 6 (41x41)
        self.assertTrue(all(len(r) == 41 for r in over_rows))


if __name__ == "__main__":
    unittest.main()
