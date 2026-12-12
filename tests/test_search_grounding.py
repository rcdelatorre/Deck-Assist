import asyncio
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "py_modules")))

from deck_assist.qa_pipeline import run_text_qa_turn
from deck_assist.search_grounding import (
    SEARCH_QUOTA_FALLBACK_NOTE,
    SEARCH_UNAVAILABLE_FALLBACK_NOTE,
    clean_prose_fallback,
    extract_grounding_sources,
    extract_json_object,
    get_search_fallback_note,
    is_search_stub_tip,
    is_search_tool_rejection,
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
        use_search=False,
    ):
        self.calls.append(
            {
                "sys_instr": sys_instr,
                "json_mode": json_mode,
                "schema": schema,
                "use_search": use_search,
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

        # Explicit SteamOS / ProtonDB override still grounds
        self.assertTrue(should_use_web_search("Latest SteamOS 3.7 battery fix patch notes", is_game=False, search_enabled=True))

        # Visual screen questions must stay on Screen Vision unless paired with explicit live signal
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

        # Visual + explicit live patch override triggers Stage A
        self.assertTrue(
            should_use_web_search("How do I beat this boss after the latest nerf?", is_game=True, search_enabled=True)
        )

    def test_normal_gameplay_and_toggle_off(self):
        normal = [
            "How do I parry Margit?",
            "What does Scarlet Rot do?",
            "Where is the Moonlight Greatsword in Ranni's quest?",
        ]
        for q in normal:
            self.assertFalse(should_use_web_search(q, is_game=True, search_enabled=True), msg=f"Expected False: {q}")

        self.assertFalse(
            should_use_web_search("Latest Elden Ring patch notes today", is_game=True, search_enabled=False)
        )

    def test_extract_json_object_and_sources_and_rejection(self):
        fenced = 'Sure! Here is what I found:\n```json\n{"title":"Patch 1.12","tip":"Boss HP reduced {slightly} in \\"phase 1\\".","actionCue":"Update game","category":"Answer","contextScope":"game"}\n```\nHope that helps!'
        parsed = extract_json_object(fenced)
        self.assertIsNotNone(parsed)
        self.assertEqual(parsed["title"], "Patch 1.12")
        self.assertIn('"phase 1"', parsed["tip"])

        self.assertIsNone(extract_json_object("No JSON at all here"))
        self.assertEqual(clean_prose_fallback("## **Quick** Answer\nUse `ice`."), "Quick Answer Use ice.")

        chunks = [
            {"web": {"title": "Elden Ring Wiki", "uri": "https://eldenring.wiki.fextralife.com/Patches"}},
            {"web": {"title": "Elden Ring Wiki", "uri": "https://eldenring.wiki.fextralife.com/Other"}},
            {"web": {"title": "", "uri": "https://www.protondb.com/app/1245620"}},
            {"web": {"title": "", "uri": "https://vertexaisearch.cloud.google.com/grounding-api-redirect/abc"}},
            {"web": {"title": "SteamDB", "uri": "https://steamdb.info/"}},
            {"web": {"title": "Fourth Ignored", "uri": "https://example.com"}},
        ]
        self.assertEqual(extract_grounding_sources(chunks, max_sources=3), ["Elden Ring Wiki", "protondb.com", "SteamDB"])

        self.assertTrue(is_search_tool_rejection("HTTP 400 INVALID_ARGUMENT: google_search tool unsupported"))
        self.assertFalse(is_search_tool_rejection("HTTP 503 Service Unavailable"))
        self.assertFalse(is_search_tool_rejection("HTTP 400 INVALID_ARGUMENT: bad image mimeType"))
        self.assertEqual(get_search_fallback_note("429 RESOURCE_EXHAUSTED"), SEARCH_QUOTA_FALLBACK_NOTE)
        self.assertEqual(
            get_search_fallback_note("HTTP 400 INVALID_ARGUMENT: google_search tool unsupported"),
            SEARCH_UNAVAILABLE_FALLBACK_NOTE,
        )
        self.assertEqual(get_search_fallback_note("HTTP 503 Service Unavailable"), "")
        self.assertTrue(is_search_stub_tip("Let me verify live info."))
        self.assertFalse(is_search_stub_tip("Astro Bot won Game of the Year at The Game Awards 2024."))

    def test_qa_pipeline_two_stage_and_zero_overhead_toggle_off(self):
        tmpdir = tempfile.TemporaryDirectory()
        try:
            store = SettingsStore(os.path.join(tmpdir.name, "settings.json"))
            history = ConversationHistory()
            ctx = {"title": "Elden Ring", "is_game": True}

            # 1. Toggle OFF: zero search schema/prompt overhead
            store.apply_update({"search_grounding_enabled": False})
            client_off = RecordingGeminiClient(
                [(json.dumps({"title": "Latest", "tip": "Check notes.", "actionCue": "Read changelog", "category": "Answer", "contextScope": "game", "needsScreen": False}), {})]
            )
            tip_off, needs_scr = asyncio.run(
                run_text_qa_turn(client_off, store.data, history, ctx, "What is the latest Elden Ring patch?")
            )
            self.assertFalse(needs_scr)
            self.assertFalse(tip_off["usedSearch"])
            self.assertEqual(len(client_off.calls), 1)
            self.assertFalse(client_off.calls[0]["use_search"])
            self.assertNotIn("needsWebSearch", client_off.calls[0]["schema"]["properties"])
            self.assertNotIn("SMART WEB SEARCH", client_off.calls[0]["sys_instr"])

            # 2. Normal gameplay with Toggle ON: 1 ungrounded call
            store.apply_update({"search_grounding_enabled": True})
            client_norm = RecordingGeminiClient(
                [(json.dumps({"title": "Parry", "tip": "Watch the downward wrist twitch.", "actionCue": "L2 on drop", "category": "Combat", "contextScope": "game", "needsScreen": False, "needsWebSearch": False}), {})]
            )
            tip_norm, _ = asyncio.run(
                run_text_qa_turn(client_norm, store.data, history, ctx, "How do I parry Margit?")
            )
            self.assertEqual(len(client_norm.calls), 1)
            self.assertFalse(client_norm.calls[0]["use_search"])
            self.assertFalse(tip_norm["usedSearch"])
            self.assertIn("needsWebSearch", client_norm.calls[0]["schema"]["properties"])

            # 3. Stage A trigger: immediate 1-pass grounded call
            client_stage_a = RecordingGeminiClient(
                [(
                    json.dumps({"title": "Patch 1.12.3", "tip": "Rolling Sparks ash damage was tuned down.", "actionCue": "Swap AoW", "category": "Build", "contextScope": "game"}),
                    {"grounding_chunks": [{"web": {"title": "Bandai Namco", "uri": "https://bandainamcoent.com"}}]},
                )]
            )
            tip_a, _ = asyncio.run(
                run_text_qa_turn(client_stage_a, store.data, history, ctx, "Was Rolling Sparks nerfed in the latest patch?")
            )
            self.assertEqual(len(client_stage_a.calls), 1)
            self.assertTrue(client_stage_a.calls[0]["use_search"])
            self.assertIsNone(client_stage_a.calls[0]["schema"])
            self.assertTrue(tip_a["usedSearch"])
            self.assertEqual(tip_a["searchSources"], ["Bandai Namco"])

            # 4. Stage B escalation: ungrounded pass returns needsWebSearch=true -> 1 grounded retry
            client_stage_b = RecordingGeminiClient(
                [
                    (json.dumps({"title": "Checking", "tip": "Let me verify live info.", "actionCue": "Hold on", "category": "General", "contextScope": "general", "needsScreen": False, "needsWebSearch": True}), {}),
                    (
                        json.dumps({"title": "GotY Winner", "tip": "Winner verified via web search.", "actionCue": "View summary", "category": "General", "contextScope": "general"}),
                        {"grounding_chunks": [{"web": {"title": "The Game Awards", "uri": "https://thegameawards.com"}}]},
                    ),
                ]
            )
            tip_b, _ = asyncio.run(
                run_text_qa_turn(client_stage_b, store.data, history, ctx, "Who won Best Indie Game?")
            )
            self.assertEqual(len(client_stage_b.calls), 2)
            self.assertFalse(client_stage_b.calls[0]["use_search"])
            self.assertTrue(client_stage_b.calls[1]["use_search"])
            self.assertTrue(tip_b["usedSearch"])
            self.assertEqual(tip_b["searchSources"], ["The Game Awards"])

            # 5. Stage A Search 429 quota fallback -> falls back cleanly with searchNote
            client_a_quota = RecordingGeminiClient(
                [
                    RuntimeError("HTTP 429 RESOURCE_EXHAUSTED: You exceeded your current quota"),
                    (json.dumps({"title": "Patch Overview", "tip": "Rolling Sparks was adjusted in patch 1.12.3 based on prior notes.", "actionCue": "Test post-patch damage", "category": "Build", "contextScope": "game", "needsScreen": False}), {}),
                ]
            )
            tip_a_q, _ = asyncio.run(
                run_text_qa_turn(client_a_quota, store.data, history, ctx, "Was Rolling Sparks nerfed in the latest patch?")
            )
            self.assertEqual(len(client_a_quota.calls), 2)
            self.assertTrue(client_a_quota.calls[0]["use_search"])
            self.assertFalse(client_a_quota.calls[1]["use_search"])
            self.assertFalse(tip_a_q["usedSearch"])
            self.assertEqual(tip_a_q["searchNote"], SEARCH_QUOTA_FALLBACK_NOTE)

            # 6a. Stage B Search 429 quota fallback with substantive first tip -> reuses first pass cleanly
            client_b_quota_reuse = RecordingGeminiClient(
                [
                    (json.dumps({"title": "Best Indie Game", "tip": "Balatro won Best Indie Game at The Game Awards 2024.", "actionCue": "Check TGA archive", "category": "General", "contextScope": "general", "needsScreen": False, "needsWebSearch": True}), {}),
                    RuntimeError("HTTP 429 RESOURCE_EXHAUSTED: quota exceeded"),
                ]
            )
            tip_b_reuse, _ = asyncio.run(
                run_text_qa_turn(client_b_quota_reuse, store.data, history, ctx, "Who won Best Indie Game?")
            )
            self.assertEqual(len(client_b_quota_reuse.calls), 2)
            self.assertFalse(tip_b_reuse["usedSearch"])
            self.assertFalse(tip_b_reuse["needsWebSearch"])
            self.assertIn("Balatro", tip_b_reuse["tip"])
            self.assertEqual(tip_b_reuse["searchNote"], SEARCH_QUOTA_FALLBACK_NOTE)

            # 6b. Stage B Search 429 quota fallback with stub first tip -> runs clean ungrounded retry
            client_b_quota_stub = RecordingGeminiClient(
                [
                    (json.dumps({"title": "Checking", "tip": "Let me verify live info.", "actionCue": "Hold on", "category": "General", "contextScope": "general", "needsScreen": False, "needsWebSearch": True}), {}),
                    RuntimeError("HTTP 429 RESOURCE_EXHAUSTED: quota exceeded"),
                    (json.dumps({"title": "Best Indie Game", "tip": "Balatro won Best Indie Game at The Game Awards 2024.", "actionCue": "Check TGA archive", "category": "General", "contextScope": "general", "needsScreen": False}), {}),
                ]
            )
            tip_b_stub, _ = asyncio.run(
                run_text_qa_turn(client_b_quota_stub, store.data, history, ctx, "Who won Best Indie Game?")
            )
            self.assertEqual(len(client_b_quota_stub.calls), 3)
            self.assertFalse(tip_b_stub["usedSearch"])
            self.assertIn("Balatro", tip_b_stub["tip"])
            self.assertEqual(tip_b_stub["searchNote"], SEARCH_QUOTA_FALLBACK_NOTE)
        finally:
            tmpdir.cleanup()


if __name__ == "__main__":
    unittest.main()
