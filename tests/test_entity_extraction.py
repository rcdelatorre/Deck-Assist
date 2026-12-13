import os
import sys
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "py_modules")))

from deck_assist.entity_extraction import (
    extract_candidate_titles,
    extract_sequel_markers,
    has_game_entity_signal,
    is_wikipedia_title_relevant,
    score_steam_store_candidate,
)


class EntityExtractionTests(unittest.TestCase):
    def test_lowercase_stt_and_sequel_digit_preservation(self):
        cands_dota, active_dota = extract_candidate_titles(
            "what is the latest patch for dota 2 game", "SteamOS Home", False
        )
        self.assertFalse(active_dota)
        self.assertEqual(cands_dota[0].lower(), "dota 2")

        cands_aot, active_aot = extract_candidate_titles(
            "tell me about attack on titan 3 game", "Elden Ring", True
        )
        self.assertFalse(active_aot)
        self.assertEqual(cands_aot[0].lower(), "attack on titan 3")

        cands_silk, _ = extract_candidate_titles(
            "when did hollow knight silksong release", "SteamOS Home", False
        )
        self.assertEqual(cands_silk[0].lower(), "hollow knight silksong")

        self.assertEqual(extract_sequel_markers("Attack on Titan 3"), ["3"])
        self.assertEqual(extract_sequel_markers("Grand Theft Auto IV"), ["4"])
        self.assertEqual(extract_sequel_markers("Attack on Titan (season 3)"), [])

    def test_steam_store_disambiguation_prefers_exact_sequel_and_demotes_dlc(self):
        cands = ["attack on titan 3"]
        s_match = score_steam_store_candidate(cands, "Attack on Titan 3 / A.O.T. 3", "app")
        s_wrong_seq = score_steam_store_candidate(cands, "Attack on Titan 2", "app")
        s_dlc = score_steam_store_candidate(cands, "Attack on Titan 3 - Soundtrack OST", "app")
        s_bundle = score_steam_store_candidate(cands, "Attack on Titan 3", "bundle")

        self.assertGreater(s_match, 120.0)
        self.assertGreater(s_match, s_wrong_seq)
        self.assertLess(s_wrong_seq, 35.0)
        self.assertGreater(s_match, s_dlc)
        self.assertLess(s_bundle, 0.0)

    def test_wikipedia_title_relevance_rejects_false_positives(self):
        self.assertFalse(
            is_wikipedia_title_relevant(
                "what is the latest patch for dota 2 game",
                "Deadlock (video game)",
                "Upcoming multiplayer game by Valve",
                "Deadlock is an upcoming third-person shooter hero game.",
                ["dota 2"],
            )
        )
        self.assertFalse(
            is_wikipedia_title_relevant(
                "tell me about attack on titan 3 game",
                "Attack on Titan season 3",
                "Season of anime television series",
                "The third season of Attack on Titan premiered in July 2018.",
                ["attack on titan 3"],
            )
        )
        self.assertTrue(
            is_wikipedia_title_relevant(
                "tell me about hades 2 game",
                "Hades II",
                "2025 action roguelike video game",
                "Hades II is a roguelike action role-playing video game developed by Supergiant Games.",
                ["hades 2"],
            )
        )

    def test_has_game_entity_signal(self):
        self.assertTrue(has_game_entity_signal("tell me about attack on titan 3 game", is_game=False))
        self.assertFalse(has_game_entity_signal("what is the capital of Japan", is_game=False))
        self.assertTrue(has_game_entity_signal("how do I parry", is_game=True))


if __name__ == "__main__":
    unittest.main()
