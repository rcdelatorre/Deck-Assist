import os
import sys
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "py_modules")))

from deck_assist.entity_extraction import (
    build_subject_grounded_question,
    extract_candidate_titles,
    extract_sequel_markers,
    has_explicit_query_subject,
    has_game_entity_signal,
    is_wikipedia_title_relevant,
    sanitize_detected_subject,
    score_steam_store_candidate,
    should_defer_search_for_vision,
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


    def test_v107_query_patterns_and_spinoff_demotion(self):
        cases = [
            ("Does Silksong have a release date?", "silksong"),
            ("Has GTA 6 come out yet?", "gta 6"),
            ("Dota 2 player count", "dota 2"),
            ("What changed in Dota 2 latest patch?", "dota 2"),
            ("What is the price of Silksong?", "silksong"),
            ("Is Hollow Knight Silksong deck verified?", "hollow knight silksong"),
        ]
        for query, expected in cases:
            cands, matches_active = extract_candidate_titles(query, "Elden Ring", True)
            self.assertFalse(matches_active, msg=query)
            self.assertEqual(cands[0].lower(), expected, msg=query)

        # Self-reference words ("steam deck") must not hijack active-game lookup
        deck_cands, deck_active = extract_candidate_titles("Does Steam Deck support OLED HDR?", "Elden Ring", True)
        self.assertTrue(deck_active)
        self.assertEqual(deck_cands, ["Elden Ring"])

        # Unrelated Steam spinoff subtitles must score below the 35 threshold
        lol_spinoff = score_steam_store_candidate(
            ["League of Legends"], "CONVERGENCE: A League of Legends Story", "app"
        )
        self.assertLess(lol_spinoff, 35.0)

    def test_v109_vision_subject_helpers(self):
        self.assertEqual(sanitize_detected_subject("  Stardew Valley\n "), "Stardew Valley")
        self.assertEqual(sanitize_detected_subject("Hades II https://store.steampowered.com/app/1"), "Hades II")
        self.assertEqual(sanitize_detected_subject("this game"), "")
        self.assertEqual(sanitize_detected_subject("SteamOS Home"), "")
        self.assertEqual(sanitize_detected_subject("Steam Deck"), "")
        self.assertEqual(len(sanitize_detected_subject("A" * 120)), 80)

        self.assertFalse(has_explicit_query_subject("What is the latest patch for this game?", "SteamOS Home", False))
        self.assertFalse(has_explicit_query_subject("Is this game released?", "SteamOS Home", False))
        self.assertFalse(has_explicit_query_subject("How much is this on Steam?", "SteamOS Home", False))
        self.assertFalse(has_explicit_query_subject("Is this released?", "Elden Ring", True))
        self.assertFalse(has_explicit_query_subject("Tell me about the game on screen", "Elden Ring", True))
        self.assertTrue(has_explicit_query_subject("What is the latest patch for Stardew Valley?", "SteamOS Home", False))
        self.assertTrue(has_explicit_query_subject("Is Attack on Titan 3 released?", "SteamOS Home", False))
        self.assertTrue(has_explicit_query_subject("What is the latest patch for Elden Ring?", "Elden Ring", True))

        self.assertTrue(should_defer_search_for_vision("What is the latest patch for this game?", True, False, "SteamOS Home"))
        self.assertFalse(should_defer_search_for_vision("What is the latest patch for this game?", False, True, "Stardew Valley"))
        self.assertFalse(should_defer_search_for_vision("What is the latest patch for Stardew Valley?", True, False, "SteamOS Home"))

        self.assertEqual(
            build_subject_grounded_question("What is the latest patch for this game?", "Stardew Valley"),
            "What is the latest patch for Stardew Valley?",
        )
        self.assertEqual(
            build_subject_grounded_question("Is it released yet?", "Attack on Titan 3"),
            "Attack on Titan 3: Is it released yet?",
        )


if __name__ == "__main__":
    unittest.main()
