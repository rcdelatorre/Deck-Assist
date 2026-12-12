import os
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "py_modules")))

from deck_assist.open_web_apis import (
    _fetch_json_sync,
    build_open_web_query,
    clean_web_snippet,
    clear_open_web_cache,
    fetch_hn_stories,
    fetch_open_web_context,
    fetch_wikipedia_summary,
    should_query_hn,
)
from deck_assist.search_grounding import gather_free_live_context


class OpenWebApisTests(unittest.TestCase):
    def setUp(self):
        clear_open_web_cache()

    def test_query_building_sanitization_and_hn_gating(self):
        self.assertEqual(
            clean_web_snippet("<p>Astro Bot &amp; friends https://example.com/award</p>", 80),
            "Astro Bot & friends",
        )
        self.assertEqual(
            build_open_web_query("Please look up who won Game of the Year 2024 on Wikipedia?", "Elden Ring", True),
            "who won Game of the Year 2024",
        )
        self.assertEqual(build_open_web_query("release date?", "Hades II", True), "Hades II release date")
        self.assertTrue(should_query_hn("Is Mesa Vulkan driver fixed on SteamOS 3.7?"))
        self.assertFalse(should_query_hn("Who won Game of the Year at The Game Awards 2024?"))

    def test_allowlist_blocks_insecure_or_untrusted_hosts(self):
        self.assertIsNone(_fetch_json_sync("http://en.wikipedia.org/w/api.php?action=query"))
        self.assertIsNone(_fetch_json_sync("https://127.0.0.1/api"))
        self.assertIsNone(_fetch_json_sync("https://evil.example.com/search"))

    def test_wikipedia_hn_formatters_and_context_routing(self):
        seen_urls = []

        def fake_fetch(url: str):
            seen_urls.append(url)
            if "en.wikipedia.org/w/api.php" in url:
                return {
                    "query": {
                        "pages": {
                            "78265110": {
                                "index": 1,
                                "title": "The Game Awards 2024",
                                "description": "2024 video game awards ceremony",
                                "extract": "The Game Awards 2024 honored the best video games of 2024. Astro Bot won Game of the Year. https://thegameawards.com",
                            }
                        }
                    }
                }
            if "en.wikipedia.org/api/rest_v1/page/summary/" in url:
                return {
                    "title": "The Game Awards 2024",
                    "description": "2024 video game awards ceremony",
                    "extract": "The Game Awards 2024 honored the best video games of 2024; Astro Bot won Game of the Year. https://thegameawards.com",
                }
            if "hn.algolia.com/api/v1/search" in url:
                return {
                    "hits": [
                        {
                            "title": "Valve details SteamOS Vulkan shader pipeline",
                            "created_at": "2025-11-10T12:00:00Z",
                            "points": 312,
                        }
                    ]
                }
            return None

        wiki = fetch_wikipedia_summary("The Game Awards 2024", fetch_fn=fake_fetch) or ""
        self.assertIn("Wikipedia — The Game Awards 2024", wiki)
        self.assertIn("Astro Bot won Game of the Year", wiki)
        self.assertNotIn("https://", wiki)

        hn = fetch_hn_stories("SteamOS Vulkan shader", fetch_fn=fake_fetch) or ""
        self.assertIn("Hacker News Tech Discussions", hn)
        self.assertIn("[2025-11-10] Valve details SteamOS Vulkan shader pipeline (312 pts)", hn)

        general_ctx = fetch_open_web_context(
            "Who won Game of the Year at The Game Awards 2024?",
            game_title="SteamOS Home",
            is_game=False,
            fetch_fn=fake_fetch,
        )
        self.assertEqual(general_ctx["sources"], ["Wikipedia"])
        self.assertIn("Astro Bot won Game of the Year", general_ctx["contextBlock"])

        tech_ctx = fetch_open_web_context(
            "Any updates on SteamOS Vulkan drivers?",
            game_title="SteamOS Home",
            is_game=False,
            fetch_fn=fake_fetch,
        )
        self.assertEqual(tech_ctx["sources"], ["Wikipedia", "Hacker News"])
        self.assertIn("Hacker News Tech Discussions", tech_ctx["contextBlock"])

    def test_gather_free_live_context_prefers_gaming_apis_then_open_web(self):
        with (
            patch(
                "deck_assist.search_grounding.fetch_live_gaming_context",
                return_value={"contextBlock": "VERIFIED STEAM DATA", "sources": ["Steam Store"]},
            ) as gaming_mock,
            patch(
                "deck_assist.search_grounding.fetch_open_web_context",
                return_value={"contextBlock": "VERIFIED WIKI DATA", "sources": ["Wikipedia"]},
            ) as web_mock,
        ):
            res_game = gather_free_live_context("How much does Elden Ring cost on Steam?", "Elden Ring", 1245620, True)
            self.assertEqual(res_game["sources"], ["Steam Store"])
            gaming_mock.assert_called_once()
            web_mock.assert_not_called()

            gaming_mock.reset_mock()
            res_web = gather_free_live_context("Who won Game of the Year 2024?", "SteamOS Home", 0, False)
            self.assertEqual(res_web["sources"], ["Wikipedia"])
            gaming_mock.assert_not_called()
            web_mock.assert_called_once()


if __name__ == "__main__":
    unittest.main()
