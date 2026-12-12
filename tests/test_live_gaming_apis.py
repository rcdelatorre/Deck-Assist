import asyncio
import json
import os
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "py_modules")))

from deck_assist.live_gaming_apis import (
    _fetch_json_sync,
    clean_snippet,
    clear_cache,
    detect_live_gaming_intent,
    fetch_live_gaming_context,
    fetch_protondb_summary,
    fetch_steam_news,
    fetch_steam_player_count,
    fetch_steam_store_details,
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

        dirty = "<p>Big [b]Patch 1.12[/b] note</p> https://store.steampowered.com/news/123 &amp; balance tweaks"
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
                                "title": "[h1]Calibration 1.12.3[/h1]",
                                "contents": "<p>Reduced damage of Rolling Sparks. https://example.com</p>",
                                "date": 1720000000,
                            }
                        ]
                    }
                }
            if "appdetails" in url:
                return {
                    "1245620": {
                        "success": True,
                        "data": {
                            "release_date": {"coming_soon": False, "date": "Feb 24, 2022"},
                            "price_overview": {"final_formatted": "$41.99", "initial_formatted": "$59.99", "discount_percent": 30},
                            "metacritic": {"score": 94},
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
        self.assertIn("Calibration 1.12.3", news)
        self.assertNotIn("https://", news)
        store_txt = fetch_steam_store_details(1245620, fetch_fn=fake_fetch) or ""
        self.assertIn("$41.99 (30% off from $59.99)", store_txt)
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


if __name__ == "__main__":
    unittest.main()
