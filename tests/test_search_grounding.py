import asyncio
import json
import os
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "py_modules")))

from deck_assist.qa_pipeline import run_text_qa_turn
from deck_assist.search_grounding import (
    clean_prose_fallback,
    extract_json_object,
    is_search_stub_tip,
    should_use_web_search,
)
from deck_assist.settings_store import ConversationHistory, SettingsStore


class RecordingGeminiClient:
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
        self.calls.append(
            {
                "prompt": "\n".join(text_parts),
                "sys_instr": sys_instr,
                "json_mode": json_mode,
                "schema": schema,
            }
        )
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


class SearchGroundingTests(unittest.TestCase):
    def test_stage_a_positive_triggers(self):
        positives = [
            "What changed in the latest Elden Ring patch?",
            "Were summons nerfed in patch 1.12?",
            "Are Helldivers 2 servers down right now?",
            "Any active redeem codes for Honkai Star Rail today?",
            "Check ProtonDB rating for Dragon's Dogma 2",
            "When does Monster Hunter Wilds release?",
            "Is Cyberpunk 2077 on sale on Steam right now?",
            "Google this boss spawn rate in 2026",
            "What is the current meta build this month?",
            "What is the Dota 2 current meta tier list?",
            "What is the best build right now?",
            "what is the latest patch for dota 2 game",
            "tell me about attack on titan 3 game",
            "when did attack on titan 3 release?",
            "who developed attack on titan 3?",
            "is attack on titan 3 official or fan made?",
            "Is Hollow Knight Silksong deck verified?",
            "What is the install size of Elden Ring?",
            "What is the newest hero in Dota 2?",
            "Has GTA 6 come out yet?",
            "What is the price of Silksong?",
        ]
        for q in positives:
            self.assertTrue(should_use_web_search(q, is_game=True, search_enabled=True), msg=f"Expected True: {q}")

    def test_hardware_telemetry_and_visual_exclusions(self):
        telemetry = [
            "What is my battery percentage right now?",
            "Why is my APU temperature 75C today?",
            "Should I lower TDP to 10 watts or change FPS cap?",
            "How loud is the fan RPM right now?",
            "How much free storage do I have?",
        ]
        for q in telemetry:
            self.assertFalse(should_use_web_search(q, is_game=True, search_enabled=True), msg=f"Expected False: {q}")

        self.assertTrue(should_use_web_search("Latest SteamOS 3.7 battery fix patch notes", is_game=False, search_enabled=True))

        visual_only = [
            "What is this icon on my screen today?",
            "How do I beat this boss?",
            "What debuff is showing on my HUD right now?",
            "What game is selected in my library?",
        ]
        for q in visual_only:
            self.assertFalse(
                should_use_web_search(q, is_game=False if "library" in q else True, search_enabled=True),
                msg=f"Expected Vision priority False: {q}",
            )

        self.assertTrue(
            should_use_web_search("How do I beat this boss after the latest nerf?", is_game=True, search_enabled=True)
        )

    def test_normal_gameplay_and_toggle_off(self):
        normal = [
            "How do I parry Margit?",
            "What does Scarlet Rot do?",
            "Where is the Moonlight Greatsword in Ranni's quest?",
            "Tell me about Malenia",
        ]
        for q in normal:
            self.assertFalse(should_use_web_search(q, is_game=True, search_enabled=True), msg=f"Expected False: {q}")

        self.assertFalse(
            should_use_web_search("Latest Elden Ring patch notes today", is_game=True, search_enabled=False)
        )

    def test_extract_json_object_and_stub_detection(self):
        fenced = 'Sure! Here is what I found:\n```json\n{"title":"Patch 1.12","tip":"Boss HP reduced {slightly} in \\"phase 1\\".","actionCue":"Update game","category":"Answer","contextScope":"game"}\n```\nHope that helps!'
        parsed = extract_json_object(fenced)
        self.assertIsNotNone(parsed)
        self.assertEqual(parsed["title"], "Patch 1.12")
        self.assertIn('"phase 1"', parsed["tip"])

        self.assertIsNone(extract_json_object("No JSON at all here"))
        self.assertEqual(clean_prose_fallback("## **Quick** Answer\nUse `ice`."), "Quick Answer Use ice.")
        self.assertTrue(is_search_stub_tip("Let me verify live info."))
        self.assertFalse(is_search_stub_tip("Astro Bot won Game of the Year at The Game Awards 2024."))

    def test_qa_pipeline_free_api_prefetch_and_stage_b_escalation(self):
        tmpdir = tempfile.TemporaryDirectory()
        try:
            store = SettingsStore(os.path.join(tmpdir.name, "settings.json"))
            history = ConversationHistory()
            ctx = {"title": "Elden Ring", "appid": 1245620, "is_game": True}

            # 1. Toggle OFF: zero search schema/prompt overhead & zero API fetches
            store.apply_update({"search_grounding_enabled": False})
            client_off = RecordingGeminiClient(
                [(json.dumps({"title": "Latest", "tip": "Check notes.", "actionCue": "Read changelog", "category": "Answer", "contextScope": "game", "needsScreen": False}), {})]
            )
            with patch("deck_assist.qa_pipeline.gather_free_live_context") as fetch_mock_off:
                tip_off, needs_scr = asyncio.run(
                    run_text_qa_turn(client_off, store.data, history, ctx, "What is the latest Elden Ring patch?")
                )
            fetch_mock_off.assert_not_called()
            self.assertFalse(needs_scr)
            self.assertFalse(tip_off["usedSearch"])
            self.assertEqual(len(client_off.calls), 1)
            self.assertNotIn("needsWebSearch", client_off.calls[0]["schema"]["properties"])
            self.assertNotIn("SMART WEB SEARCH", client_off.calls[0]["sys_instr"])
            self.assertIn("Current Date (UTC):", client_off.calls[0]["sys_instr"])

            # 2. Normal gameplay with Toggle ON: 1 ungrounded call with needsWebSearch available
            store.apply_update({"search_grounding_enabled": True})
            client_norm = RecordingGeminiClient(
                [(json.dumps({"title": "Parry", "tip": "Watch the downward wrist twitch.", "actionCue": "L2 on drop", "category": "Combat", "contextScope": "game", "needsScreen": False, "needsWebSearch": False}), {})]
            )
            with patch("deck_assist.qa_pipeline.gather_free_live_context") as fetch_mock_norm:
                tip_norm, _ = asyncio.run(
                    run_text_qa_turn(client_norm, store.data, history, ctx, "How do I parry Margit?")
                )
            fetch_mock_norm.assert_not_called()
            self.assertEqual(len(client_norm.calls), 1)
            self.assertFalse(tip_norm["usedSearch"])
            self.assertIn("needsWebSearch", client_norm.calls[0]["schema"]["properties"])
            self.assertIn("Current Date (UTC):", client_norm.calls[0]["sys_instr"])

            # 3. Stage A trigger: pre-fetches free APIs first -> single schema-enforced Gemini call
            client_stage_a = RecordingGeminiClient(
                [(
                    json.dumps({"title": "Patch 1.12.3", "tip": "Rolling Sparks ash damage was tuned down.", "actionCue": "Swap AoW", "category": "Build", "contextScope": "game", "needsScreen": False}),
                    {},
                )]
            )
            fake_game_ctx = {
                "contextBlock": "VERIFIED PUBLIC GAMING API DATA FOR ELDEN RING (AppID 1245620):\nLatest Steam News: Calibration 1.12.3 nerfed Rolling Sparks.",
                "sources": ["Steam News"],
            }
            with patch("deck_assist.qa_pipeline.gather_free_live_context", return_value=fake_game_ctx) as fetch_a:
                tip_a, _ = asyncio.run(
                    run_text_qa_turn(client_stage_a, store.data, history, ctx, "Was Rolling Sparks nerfed in the latest patch?")
                )
            fetch_a.assert_called_once()
            self.assertEqual(len(client_stage_a.calls), 1)
            self.assertIsNotNone(client_stage_a.calls[0]["schema"])
            self.assertIn("LIVE PUBLIC API DATA ATTACHED", client_stage_a.calls[0]["sys_instr"])
            self.assertIn("Calibration 1.12.3", client_stage_a.calls[0]["prompt"])
            self.assertTrue(tip_a["usedSearch"])
            self.assertEqual(tip_a["searchSources"], ["Steam News"])

            # 4. Stage B escalation: first pass sets needsWebSearch=true -> fetches Wikipedia -> re-runs with context
            client_stage_b = RecordingGeminiClient(
                [
                    (json.dumps({"title": "Checking", "tip": "Let me verify live info.", "actionCue": "Hold on", "category": "General", "contextScope": "general", "needsScreen": False, "needsWebSearch": True}), {}),
                    (json.dumps({"title": "GotY Winner", "tip": "Astro Bot won Game of the Year at The Game Awards 2024.", "actionCue": "View summary", "category": "General", "contextScope": "general", "needsScreen": False}), {}),
                ]
            )
            fake_wiki_ctx = {
                "contextBlock": "VERIFIED PUBLIC OPEN-KNOWLEDGE API DATA:\nWikipedia — The Game Awards 2024: Astro Bot won Game of the Year.",
                "sources": ["Wikipedia"],
            }
            with patch("deck_assist.qa_pipeline.gather_free_live_context", return_value=fake_wiki_ctx) as fetch_b:
                tip_b, _ = asyncio.run(
                    run_text_qa_turn(client_stage_b, store.data, history, ctx, "Who won Game of the Year at The Game Awards 2024?")
                )
            fetch_b.assert_called_once()
            self.assertEqual(fetch_b.call_args.kwargs.get("prefer_game_news"), True)
            self.assertEqual(len(client_stage_b.calls), 2)
            self.assertIn("Astro Bot won Game of the Year", client_stage_b.calls[1]["prompt"])
            self.assertTrue(tip_b["usedSearch"])
            self.assertEqual(tip_b["searchSources"], ["Wikipedia"])

            # 4b. Stage B in-game recipe/patch escalation forwards prefer_game_news=True
            stardew_ctx = {"title": "Stardew Valley", "appid": 413150, "is_game": True}
            client_stardew = RecordingGeminiClient(
                [
                    (json.dumps({"title": "Checking", "tip": "Let me verify live info.", "actionCue": "Hold on", "category": "Build", "contextScope": "game", "needsScreen": False, "needsWebSearch": True}), {}),
                    (json.dumps({"title": "Update 1.6 Recipe", "tip": "Stardew Valley 1.6 is live; check exact recipe in crafting tab.", "actionCue": "Open crafting menu", "category": "Build", "contextScope": "game", "needsScreen": False}), {}),
                ]
            )
            with patch(
                "deck_assist.qa_pipeline.gather_free_live_context",
                return_value={"contextBlock": "VERIFIED STEAM NEWS: Update 1.6.15 released.", "sources": ["Steam News"]},
            ) as fetch_stardew:
                tip_stardew, _ = asyncio.run(
                    run_text_qa_turn(client_stardew, store.data, history, stardew_ctx, "How do I craft a Dehydrator?")
                )
            fetch_stardew.assert_called_once_with(
                "How do I craft a Dehydrator?",
                "Stardew Valley",
                413150,
                True,
                prefer_game_news=True,
            )
            self.assertTrue(tip_stardew["usedSearch"])
            self.assertEqual(tip_stardew["searchSources"], ["Steam News"])

            # 5a. Stage B empty context + substantive first tip -> retains first answer cleanly in 1 Gemini call
            client_b_empty_keep = RecordingGeminiClient(
                [
                    (json.dumps({"title": "Best Indie Game", "tip": "Balatro won Best Indie Game at The Game Awards 2024.", "actionCue": "Check TGA archive", "category": "General", "contextScope": "general", "needsScreen": False, "needsWebSearch": True}), {}),
                ]
            )
            with patch("deck_assist.qa_pipeline.gather_free_live_context", return_value={"contextBlock": "", "sources": []}):
                tip_b_keep, _ = asyncio.run(
                    run_text_qa_turn(client_b_empty_keep, store.data, history, ctx, "Who won Best Indie Game?")
                )
            self.assertEqual(len(client_b_empty_keep.calls), 1)
            self.assertFalse(tip_b_keep["usedSearch"])
            self.assertFalse(tip_b_keep["needsWebSearch"])
            self.assertIn("Balatro", tip_b_keep["tip"])

            # 5b. Stage B empty context + stub first tip -> runs one clean non-search retry
            client_b_empty_stub = RecordingGeminiClient(
                [
                    (json.dumps({"title": "Checking", "tip": "Let me verify live info.", "actionCue": "Hold on", "category": "General", "contextScope": "general", "needsScreen": False, "needsWebSearch": True}), {}),
                    (json.dumps({"title": "Best Indie Game", "tip": "Balatro won Best Indie Game at The Game Awards 2024.", "actionCue": "Check TGA archive", "category": "General", "contextScope": "general", "needsScreen": False}), {}),
                ]
            )
            with patch("deck_assist.qa_pipeline.gather_free_live_context", return_value={"contextBlock": "", "sources": []}):
                tip_b_stub, _ = asyncio.run(
                    run_text_qa_turn(client_b_empty_stub, store.data, history, ctx, "Who won Best Indie Game?")
                )
            self.assertEqual(len(client_b_empty_stub.calls), 2)
            self.assertFalse(tip_b_stub["usedSearch"])
            self.assertIn("LIVE WEB LOOKUP UNAVAILABLE", client_b_empty_stub.calls[1]["sys_instr"])
            self.assertTrue(tip_b_stub.get("searchNote"))
            self.assertIn("Balatro", tip_b_stub["tip"])

            # 6. Stage A empty context sets searchUnavailable rule and searchNote disclosure
            client_a_empty = RecordingGeminiClient(
                [
                    (json.dumps({"title": "Unverified", "tip": "Cannot verify latest patch right now.", "actionCue": "Check Steam", "category": "Answer", "contextScope": "game", "needsScreen": False}), {}),
                ]
            )
            with patch("deck_assist.qa_pipeline.gather_free_live_context", return_value={"contextBlock": "", "sources": []}):
                tip_a_empty, _ = asyncio.run(
                    run_text_qa_turn(client_a_empty, store.data, history, ctx, "What is the latest patch for Dota 2?")
                )
            self.assertEqual(len(client_a_empty.calls), 1)
            self.assertFalse(tip_a_empty["usedSearch"])
            self.assertIn("LIVE WEB LOOKUP UNAVAILABLE", client_a_empty.calls[0]["sys_instr"])
            self.assertTrue(tip_a_empty.get("searchNote"))
        finally:
            tmpdir.cleanup()

    def test_v109_vision_first_grounding_and_subject_escalation(self):
        tmpdir = tempfile.TemporaryDirectory()
        try:
            store = SettingsStore(os.path.join(tmpdir.name, "settings.json"))
            history = ConversationHistory()
            home_ctx = {"title": "SteamOS Home", "appid": 0, "is_game": False}
            fake_shot = "AAAA"

            # 1. Deictic live query on SteamOS Home with vision defers Stage-A,
            #    uses detectedSubject even if model forgot needsWebSearch=true (safety net).
            client_home_vision = RecordingGeminiClient(
                [
                    (
                        json.dumps({
                            "title": "Latest Patch",
                            "tip": "Stardew Valley 1.5 added Ginger Island.",
                            "actionCue": "Check updates",
                            "category": "Answer",
                            "contextScope": "game",
                            "needsScreen": False,
                            "needsWebSearch": False,
                            "detectedSubject": "Stardew Valley",
                        }),
                        {},
                    ),
                    (
                        json.dumps({
                            "title": "Stardew Valley 1.6.15",
                            "tip": "Stardew Valley 1.6.15 is the latest live Steam patch.",
                            "actionCue": "Update via Steam",
                            "category": "Answer",
                            "contextScope": "game",
                            "needsScreen": False,
                        }),
                        {},
                    ),
                ]
            )
            with patch(
                "deck_assist.qa_pipeline.gather_free_live_context",
                return_value={
                    "contextBlock": "VERIFIED STEAM NEWS: Stardew Valley 1.6.15 released.",
                    "sources": ["Steam News"],
                },
            ) as fetch_mock:
                tip_out, needs_scr = asyncio.run(
                    run_text_qa_turn(
                        client_home_vision,
                        store.data,
                        history,
                        home_ctx,
                        "What is the latest patch for this game?",
                        shot_b64=fake_shot,
                        shot_mime="image/jpeg",
                        vision_enabled=True,
                        allow_screen_retry=False,
                    )
                )
            self.assertFalse(needs_scr)
            self.assertEqual(len(client_home_vision.calls), 2)
            self.assertIn("detectedSubject", client_home_vision.calls[0]["schema"]["properties"])
            self.assertIn("detectedSubject", client_home_vision.calls[0]["sys_instr"])
            fetch_mock.assert_called_once_with(
                "What is the latest patch for Stardew Valley?",
                "Stardew Valley",
                0,
                True,
                prefer_game_news=True,
            )
            self.assertIn('Visually identified subject on screen: "Stardew Valley"', client_home_vision.calls[1]["prompt"])
            self.assertTrue(tip_out["usedSearch"])
            self.assertEqual(tip_out["detectedSubject"], "Stardew Valley")

            # 2. Cross-title overlay query while inside Elden Ring clears active_app_id for detectedSubject
            elden_ctx = {"title": "Elden Ring", "appid": 1245620, "is_game": True}
            client_cross = RecordingGeminiClient(
                [
                    (
                        json.dumps({
                            "title": "Checking",
                            "tip": "Let me verify live info.",
                            "actionCue": "Hold on",
                            "category": "Answer",
                            "contextScope": "general",
                            "needsScreen": False,
                            "needsWebSearch": True,
                            "detectedSubject": "Attack on Titan 3",
                        }),
                        {},
                    ),
                    (
                        json.dumps({
                            "title": "Release Status",
                            "tip": "Live public APIs show no verified Steam release for Attack on Titan 3.",
                            "actionCue": "Check Steam Store",
                            "category": "Answer",
                            "contextScope": "general",
                            "needsScreen": False,
                        }),
                        {},
                    ),
                ]
            )
            with patch(
                "deck_assist.qa_pipeline.gather_free_live_context",
                return_value={"contextBlock": "", "sources": []},
            ) as fetch_cross:
                tip_cross, _ = asyncio.run(
                    run_text_qa_turn(
                        client_cross,
                        store.data,
                        history,
                        elden_ctx,
                        "Is this game released?",
                        shot_b64=fake_shot,
                        shot_mime="image/jpeg",
                        vision_enabled=True,
                    )
                )
            fetch_cross.assert_called_once_with(
                "Is Attack on Titan 3 released?",
                "Attack on Titan 3",
                0,
                True,
                prefer_game_news=True,
            )
            self.assertFalse(tip_cross["usedSearch"])
            self.assertTrue(tip_cross.get("searchNote"))
            self.assertEqual(tip_cross.get("detectedSubject"), "Attack on Titan 3")

            # 3. Direct named query with screenshot still uses fast 1-call Stage-A path
            client_direct = RecordingGeminiClient(
                [
                    (
                        json.dumps({
                            "title": "Patch 1.6.15",
                            "tip": "Stardew Valley 1.6.15 is out now.",
                            "actionCue": "Update game",
                            "category": "Answer",
                            "contextScope": "game",
                            "needsScreen": False,
                        }),
                        {},
                    ),
                ]
            )
            with patch(
                "deck_assist.qa_pipeline.gather_free_live_context",
                return_value={"contextBlock": "VERIFIED STEAM NEWS: 1.6.15.", "sources": ["Steam News"]},
            ) as fetch_direct:
                tip_direct, _ = asyncio.run(
                    run_text_qa_turn(
                        client_direct,
                        store.data,
                        history,
                        home_ctx,
                        "What is the latest patch for Stardew Valley?",
                        shot_b64=fake_shot,
                        shot_mime="image/jpeg",
                        vision_enabled=True,
                    )
                )
            fetch_direct.assert_called_once()
            self.assertEqual(len(client_direct.calls), 1)
            self.assertTrue(tip_direct["usedSearch"])

            # 4. Deictic live query WITHOUT shot yet defers Stage-A so needsScreen peek fires cleanly
            client_peek = RecordingGeminiClient(
                [
                    (
                        json.dumps({
                            "title": "Checking screen",
                            "tip": "Need to see the screen.",
                            "actionCue": "Peeking screen",
                            "category": "Answer",
                            "contextScope": "general",
                            "needsScreen": True,
                        }),
                        {},
                    ),
                ]
            )
            with patch("deck_assist.qa_pipeline.gather_free_live_context") as fetch_peek:
                _tip_peek, wants_retry = asyncio.run(
                    run_text_qa_turn(
                        client_peek,
                        store.data,
                        history,
                        home_ctx,
                        "What is the latest patch for this game?",
                        shot_b64="",
                        vision_enabled=True,
                        allow_screen_retry=True,
                    )
                )
            fetch_peek.assert_not_called()
            self.assertTrue(wants_retry)

            # 5. Non-temporal visual question does NOT trigger live search escalation
            client_visual = RecordingGeminiClient(
                [
                    (
                        json.dumps({
                            "title": "Buff Icon",
                            "tip": "That shield icon indicates active guard boost.",
                            "actionCue": "Keep guarding",
                            "category": "Mechanics",
                            "contextScope": "game",
                            "needsScreen": False,
                            "needsWebSearch": False,
                            "detectedSubject": "Elden Ring",
                        }),
                        {},
                    ),
                ]
            )
            with patch("deck_assist.qa_pipeline.gather_free_live_context") as fetch_vis:
                tip_vis, _ = asyncio.run(
                    run_text_qa_turn(
                        client_visual,
                        store.data,
                        history,
                        elden_ctx,
                        "What does this icon mean?",
                        shot_b64=fake_shot,
                        shot_mime="image/jpeg",
                        vision_enabled=True,
                    )
                )
            fetch_vis.assert_not_called()
            self.assertFalse(tip_vis["usedSearch"])
        finally:
            tmpdir.cleanup()


if __name__ == "__main__":
    unittest.main()
