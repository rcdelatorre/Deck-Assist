import asyncio
import json
import os
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "py_modules")))

from concurrent.futures import ThreadPoolExecutor
import time

from deck_assist.public_http import TtlCache, collect_futures_with_deadline

from deck_assist.live_gaming_apis import (
    _fetch_json_sync,
    clean_snippet,
    clear_cache,
    detect_live_gaming_intent,
    extract_relevant_news_excerpt,
    fetch_live_gaming_context,
    fetch_protondb_summary,
    fetch_steam_news,
    fetch_steam_player_count,
    fetch_steam_store_details,
    prewarm_active_game_cache,
    resolve_steam_app,
)
from deck_assist.qa_pipeline import run_text_qa_turn
from deck_assist.settings_store import ConversationHistory, SettingsStore


class StubGeminiClient:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def call_model_with_meta_sync(
        self,
        parts,
        sys_instr,
        json_mode,
        models,
        schema,
        total_budget_sec,
    ):
        text_parts = [p.get("text", "") for p in parts if isinstance(p, dict) and "text" in p]
        self.calls.append({"prompt": "\n".join(text_parts), "schema": schema, "sys_instr": sys_instr})
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


class LiveGamingApisTests(unittest.TestCase):
    def setUp(self):
        clear_cache()

    def test_intent_detection_and_sanitization(self):
        intents = detect_live_gaming_intent(
            "Check ProtonDB rating, latest patch notes, current price, and player count for Elden Ring"
        )
        self.assertEqual(intents, {"proton": True, "news": True, "store": True, "players": True})
        self.assertEqual(detect_live_gaming_intent("How do I parry Margit?"), {"proton": False, "news": False, "store": False, "players": False})
        self.assertTrue(detect_live_gaming_intent("What is the best build right now?")["news"])
        self.assertTrue(detect_live_gaming_intent("Show me the Dota 2 current meta tier list")["news"])

        dirty = "<p>Big {STEAM_CLAN_IMAGE}/399/banner.png [b]Patch 1.12[/b] note</p> https://store.steampowered.com/news/123 &amp; balance tweaks"
        self.assertEqual(clean_snippet(dirty, 80), "Big Patch 1.12 note & balance tweaks")

    def test_allowlist_blocks_non_gaming_or_http_urls(self):
        self.assertIsNone(_fetch_json_sync("http://store.steampowered.com/api/storesearch/?term=hades"))
        self.assertIsNone(_fetch_json_sync("https://127.0.0.1/latest"))
        self.assertIsNone(_fetch_json_sync("https://evil.example.com/api"))

    def test_formatters_and_live_context_aggregator(self):
        calls = []

        def fake_fetch(url: str):
            calls.append(url)
            if "storesearch" in url:
                return {
                    "items": [
                        {"type": "dlc", "id": 999, "name": "Soundtrack"},
                        {"type": "app", "id": 1245620, "name": "ELDEN RING"},
                    ]
                }
            if "protondb.com" in url:
                return {"tier": "gold", "trendingTier": "platinum", "confidence": "strong", "total": 420}
            if "GetNewsForApp" in url:
                return {
                    "appnews": {
                        "newsitems": [
                            {
                                "title": "New Hero Spotlight: Largo",
                                "contents": "Lore spotlight and cosmetic bundle.",
                                "date": 1731000000,
                                "tags": ["announcement"],
                            },
                            {
                                "title": "[h1]7.42a Gameplay Patch[/h1]",
                                "contents": "<p>{STEAM_CLAN_IMAGE}/399/hero.png Map and hero balance adjustments. " + ("x" * 340) + " https://example.com</p>",
                                "date": 1730500000,
                                "tags": ["patchnotes"],
                            },
                            {
                                "title": "Winter Treasure Sale",
                                "contents": "Cosmetic chest available.",
                                "date": 1730800000,
                                "tags": [],
                            },
                        ]
                    }
                }
            if "appdetails" in url:
                return {
                    "1245620": {
                        "success": True,
                        "data": {
                            "developers": ["FromSoftware, Inc."],
                            "publishers": ["Bandai Namco Entertainment"],
                            "genres": [{"description": "Action"}, {"description": "RPG"}],
                            "release_date": {"coming_soon": False, "date": "Feb 24, 2022"},
                            "price_overview": {"final_formatted": "$41.99", "initial_formatted": "$59.99", "discount_percent": 30},
                            "metacritic": {"score": 94},
                            "short_description": "Rise, Tarnished, and claim the Elden Ring.",
                        },
                    }
                }
            if "GetNumberOfCurrentPlayers" in url:
                return {"response": {"result": 1, "player_count": 51234}}
            return None

        resolved = resolve_steam_app("Elden Ring", fetch_fn=fake_fetch)
        self.assertEqual(resolved, (1245620, "ELDEN RING"))
        self.assertIn("tier=gold", fetch_protondb_summary(1245620, fetch_fn=fake_fetch) or "")
        news = fetch_steam_news(1245620, fetch_fn=fake_fetch) or ""
        self.assertIn("7.42a Gameplay Patch", news)
        self.assertNotIn("https://", news)
        self.assertNotIn("STEAM_CLAN_IMAGE", news)
        top_patch_line = next(line for line in news.splitlines() if "7.42a Gameplay Patch" in line)
        self.assertGreater(len(top_patch_line), 300)
        store_txt = fetch_steam_store_details(1245620, fetch_fn=fake_fetch) or ""
        self.assertIn("Developer: FromSoftware, Inc.", store_txt)
        self.assertIn("Genres: Action, RPG", store_txt)
        self.assertIn("$41.99 (30% off from $59.99)", store_txt)
        self.assertIn("Summary: Rise, Tarnished", store_txt)
        self.assertIn("51,234", fetch_steam_player_count(1245620, fetch_fn=fake_fetch) or "")

        ctx_result = fetch_live_gaming_context(
            "Check ProtonDB rating and Steam sale price for Elden Ring",
            game_title="SteamOS Home",
            active_app_id=0,
            is_game=False,
            fetch_fn=fake_fetch,
        )
        self.assertEqual(ctx_result["sources"], ["ProtonDB", "Steam Store"])
        self.assertIn("AppID 1245620", ctx_result["contextBlock"])
        self.assertIn("tier=gold", ctx_result["contextBlock"])
        self.assertIn("$41.99", ctx_result["contextBlock"])

        forced_news = fetch_live_gaming_context(
            "How do I craft a Dehydrator?",
            game_title="Elden Ring",
            active_app_id=1245620,
            is_game=True,
            force_news=True,
            fetch_fn=fake_fetch,
        )
        self.assertEqual(forced_news["sources"], ["Steam News"])
        self.assertIn("7.42a Gameplay Patch", forced_news["contextBlock"])

    def test_qa_pipeline_stage_a_prefetch_injects_gaming_apis_in_single_call(self):
        tmpdir = tempfile.TemporaryDirectory()
        try:
            store = SettingsStore(os.path.join(tmpdir.name, "settings.json"))
            history = ConversationHistory()
            ctx = {"title": "Elden Ring", "appid": 1245620, "is_game": True}
            client = StubGeminiClient(
                [
                    (
                        json.dumps(
                            {
                                "title": "Elden Ring ProtonDB & Patch",
                                "tip": "Rated Gold on ProtonDB (trending Platinum) and Calibration 1.12.3 is live.",
                                "actionCue": "Use default Proton settings",
                                "category": "Answer",
                                "contextScope": "game",
                                "needsScreen": False,
                            }
                        ),
                        {},
                    ),
                ]
            )
            fake_ctx = {
                "contextBlock": "VERIFIED PUBLIC GAMING API DATA FOR ELDEN RING (AppID 1245620):\nProtonDB: tier=gold",
                "sources": ["ProtonDB", "Steam News"],
            }
            with patch("deck_assist.qa_pipeline.gather_free_live_context", return_value=fake_ctx):
                tip_data, needs_scr = asyncio.run(
                    run_text_qa_turn(
                        client,
                        store.data,
                        history,
                        ctx,
                        "Check ProtonDB rating and latest patch for Elden Ring",
                    )
                )
            self.assertEqual(len(client.calls), 1)
            self.assertFalse(needs_scr)
            self.assertTrue(tip_data["usedSearch"])
            self.assertEqual(tip_data["searchSources"], ["ProtonDB", "Steam News"])
            self.assertEqual(tip_data.get("searchNote", ""), "")
            self.assertIn("ProtonDB: tier=gold", client.calls[0]["prompt"])
        finally:
            tmpdir.cleanup()

    def test_ttl_cache_thread_safety_and_eviction(self):
        cache = TtlCache(ttl_sec=60.0, max_entries=8)
        errors = []

        def worker(worker_id: int) -> None:
            try:
                for step in range(40):
                    key = f"k-{(worker_id * 5 + step) % 16}"
                    cache.set(key, {"worker": worker_id, "step": step})
                    _ = cache.get(key)
            except Exception as exc:  # pragma: no cover
                errors.append(exc)

        threads = [threading.Thread(target=worker, args=(idx,)) for idx in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        self.assertEqual(errors, [])
        self.assertLessEqual(len(cache), 8)
        expired_cache = TtlCache(ttl_sec=-1.0, max_entries=4, stale_ttl_sec=60.0, negative_ttl_sec=30.0)
        expired_cache.set("old", {"v": 1})
        self.assertIsNone(expired_cache.get("old"))
        status, stale_val = expired_cache.lookup("old")
        self.assertEqual(status, "stale")
        self.assertEqual(stale_val, {"v": 1})

        # Negative caching blocks repeated failed hits and preserves stale value on existing entry
        expired_cache.set_negative("old")
        status_after_neg, val_after_neg = expired_cache.lookup("old")
        self.assertEqual(status_after_neg, "fresh")
        self.assertEqual(val_after_neg, {"v": 1})
        expired_cache.set_negative("missing")
        self.assertEqual(expired_cache.lookup("missing")[0], "neg")

    def test_shared_deadline_and_query_aware_news_excerpt(self):
        with ThreadPoolExecutor(max_workers=2) as pool:
            f_fast = pool.submit(lambda: "fast-ok")
            f_slow1 = pool.submit(lambda: (time.sleep(0.35), "slow-1")[1])
            f_slow2 = pool.submit(lambda: (time.sleep(0.35), "slow-2")[1])
            start = time.monotonic()
            results = collect_futures_with_deadline(
                [("fast", f_fast), ("slow1", f_slow1), ("slow2", f_slow2)],
                timeout_sec=0.1,
            )
            elapsed = time.monotonic() - start
            self.assertLess(elapsed, 0.25)
            self.assertEqual(results, [("fast", "fast-ok")])

        long_patch = (
            "[p]General map lighting and cosmetic polish across all arenas.[/p]\n"
            + ("[p]Minor UI tooltip cleanup and audio mixer tuning.[/p]\n" * 10)
            + "[p]Added Dehydrator machine: crafts Dried Fruit from 5 Fruit and Coal in 1 day.[/p]\n"
            + "[p]Fixed multiplayer cursor bug.[/p]"
        )
        excerpt = extract_relevant_news_excerpt(long_patch, question="How do I craft a Dehydrator?", max_len=240)
        self.assertIn("Dehydrator", excerpt)
        self.assertIn("5 Fruit", excerpt)

        warmed_urls = []
        prewarm_active_game_cache(
            570,
            fetch_fn=lambda url: (warmed_urls.append(url), None)[1],
        )
        self.assertEqual(len(warmed_urls), 4)  # Steam News (official + fallback), Store, ProtonDB

    def test_v107_news_recency_isolation_and_transient_negative_ttl(self):
        # 1. Release/newest-hero intent without "game" keyword, while ignoring TV anime seasons
        self.assertTrue(detect_live_gaming_intent("Is Attack on Titan 3 released?", is_game=False)["store"])
        self.assertFalse(detect_live_gaming_intent("Is Attack on Titan season 3 released?", is_game=False)["store"])
        self.assertTrue(detect_live_gaming_intent("What is the newest hero in Dota 2?", is_game=False)["news"])

        # 2. Stale >60d patchnotes item must NOT outrank a fresh update, and stale announcements trigger fallback feed
        now_ts = int(time.time())
        seen_urls = []

        def stale_news_fetch(url: str):
            seen_urls.append(url)
            if "feeds=steam_community_announcements" in url:
                return {
                    "appnews": {
                        "newsitems": [
                            {
                                "title": "Old Balance Patch",
                                "contents": "Old changelog body.",
                                "date": now_ts - (95 * 86400),
                                "tags": ["patchnotes"],
                            }
                        ]
                    }
                }
            if "GetNewsForApp" in url:
                return {
                    "appnews": {
                        "newsitems": [
                            {
                                "title": "7.42a Update",
                                "contents": "New hero and map changes.",
                                "date": now_ts - (2 * 86400),
                                "tags": [],
                            }
                        ]
                    }
                }
            return None

        merged_news = fetch_steam_news(570, fetch_fn=stale_news_fetch, prioritize_patches=True, question="latest patch") or ""
        self.assertEqual(len(seen_urls), 2)
        self.assertTrue(merged_news.splitlines()[1].startswith("- ["))
        self.assertIn("7.42a Update", merged_news.splitlines()[1])

        # 3. Unresolved external game query must never poison lookup with active_app_id
        poison_ctx = fetch_live_gaming_context(
            "Does Silksong have a release date?",
            game_title="Elden Ring",
            active_app_id=1245620,
            is_game=True,
            fetch_fn=lambda url: {"items": []} if "storesearch" in url else {"unexpected": True},
        )
        self.assertEqual(poison_ctx["contextBlock"], "")

        # 4. Short custom negative TTL expires rapidly for transient Wi-Fi drops
        short_cache = TtlCache(ttl_sec=60.0, max_entries=4, negative_ttl_sec=45.0)
        short_cache.set_negative("blip", ttl_sec=0.05)
        self.assertEqual(short_cache.lookup("blip")[0], "neg")
        time.sleep(0.08)
        self.assertEqual(short_cache.lookup("blip")[0], "miss")


if __name__ == "__main__":
    unittest.main()
