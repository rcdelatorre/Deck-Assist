import os
import stat
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "py_modules")))

from deck_assist.settings_store import ConversationHistory, SettingsStore


class SettingsStoreTests(unittest.TestCase):
    def test_mask_secret(self):
        self.assertEqual(SettingsStore.mask_secret(""), "")
        self.assertEqual(SettingsStore.mask_secret("short"), "Configured")
        self.assertEqual(SettingsStore.mask_secret("AIzaSyTestKey1234"), "AIza••••1234")

    def test_load_save_atomic_and_update_clamping(self):
        clean_env = {k: v for k, v in os.environ.items() if k != "GEMINI_API_KEY"}
        with mock.patch.dict(os.environ, clean_env, clear=True):
            with tempfile.TemporaryDirectory() as tmpdir:
                cfg_path = os.path.join(tmpdir, "settings.json")
                store = SettingsStore(cfg_path)
                store.set_provider_key("gemini", "AIzaSyExampleKey9999")
                pub = store.apply_update({
                    "mic_sensitivity": 140,
                    "voice_activation_mode": "invalid_mode",
                    "gemini_api_key": "AIzaShouldBeIgnored12345",
                    "provider_keys": {"openrouter": "sk-or-should-be-ignored"},
                    "rogue_field": "nope",
                    "has_api_key": False,  # Read-only must be ignored
                    "account_profile": {
                        "assistant_style": "tactical",
                        "spoiler_policy": "strict",
                        "unexpected_profile_key": "nope",
                    },
                })
                self.assertEqual(pub["mic_sensitivity"], 100)
                self.assertEqual(pub["gate_threshold"], 5)
                self.assertEqual(pub["voice_activation_mode"], "push_to_talk")
                self.assertTrue(pub["has_api_key"])
                self.assertEqual(store.get_api_key("gemini"), "AIzaSyExampleKey9999")
                self.assertEqual(store.get_api_key("openrouter"), "")
                self.assertNotIn("gemini_api_key", pub)
                self.assertNotIn("rogue_field", pub)
                self.assertNotIn("rogue_field", store.data)
                self.assertNotIn("unexpected_profile_key", pub["account_profile"])
                self.assertEqual(pub["account_profile"]["assistant_style"], "tactical")

                store.save_disk()
                self.assertTrue(os.path.exists(cfg_path))
                if os.name == "posix":
                    mode = stat.S_IMODE(os.stat(cfg_path).st_mode)
                    self.assertEqual(mode, 0o600)

                reloaded = SettingsStore(cfg_path)
                reloaded.load()
                self.assertEqual(reloaded.get_api_key(), "AIzaSyExampleKey9999")
                self.assertEqual(reloaded.get_mic_sensitivity(), 100)
                self.assertEqual(reloaded.data["account_profile"]["spoiler_policy"], "strict")

                with mock.patch.dict(os.environ, {"GEMINI_API_KEY": "AIzaEnvOverrideKey"}, clear=False):
                    self.assertEqual(reloaded.get_api_key(), "AIzaEnvOverrideKey")

    def test_conversation_history_bounded(self):
        history = ConversationHistory(max_turns=2)
        history.record("GameA", "Q1", "A1", "game")
        history.record("GameA", "Q2", "A2", "game")
        history.record("GameB", "Q3", "A3", "game")
        block = history.format_block()
        self.assertNotIn("Q1", block)
        self.assertIn("Q2", block)
        self.assertIn("Q3", block)

    def test_multi_provider_keys_and_active_provider(self):
        clean_env = {
            k: v
            for k, v in os.environ.items()
            if k not in ("GEMINI_API_KEY", "OPENROUTER_API_KEY")
        }
        with mock.patch.dict(os.environ, clean_env, clear=True):
            with tempfile.TemporaryDirectory() as tmpdir:
                cfg_path = os.path.join(tmpdir, "settings.json")
                store = SettingsStore(cfg_path)
                store.set_provider_key("openrouter", "sk-or-v1-TestOpenRouterKey12345")
                pub = store.apply_update({"active_answer_provider": "openrouter"})
                self.assertEqual(pub["active_answer_provider"], "openrouter")
                self.assertTrue(pub["provider_status"]["openrouter"]["has_key"])
                self.assertFalse(pub["has_api_key"])
                self.assertEqual(store.get_api_key("openrouter"), "sk-or-v1-TestOpenRouterKey12345")

                # Unknown or legacy provider IDs fall back safely to gemini
                for stale_id in ("legacy-provider", "unknown-ai"):
                    stale_pub = store.apply_update({"active_answer_provider": stale_id})
                    self.assertEqual(stale_pub["active_answer_provider"], "gemini")

                # Clearing provider key removes only that provider
                store.set_provider_key("openrouter", "")
                self.assertEqual(store.get_api_key("openrouter"), "")
                self.assertFalse(store.build_provider_status()["openrouter"]["has_key"])

    def test_corrupt_disk_json_and_extreme_clamping_recover_safely(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            cfg_path = os.path.join(tmpdir, "settings.json")
            with open(cfg_path, "w", encoding="utf-8") as fh:
                fh.write("{corrupt json!!!")
            store = SettingsStore(cfg_path)
            store.load()
            self.assertEqual(store.get_mic_sensitivity(), 75)

            with open(cfg_path, "w", encoding="utf-8") as fh:
                fh.write('["not", "a", "dict"]')
            store2 = SettingsStore(cfg_path)
            store2.load()
            self.assertEqual(store2.get_mic_sensitivity(), 75)

            pub_low = store.apply_update({"mic_sensitivity": -50})
            self.assertEqual(pub_low["mic_sensitivity"], 0)
            self.assertEqual(pub_low["gate_threshold"], 55)

            pub_nan = store.apply_update({"mic_sensitivity": "not-a-number"})
            self.assertEqual(pub_nan["mic_sensitivity"], 0)


if __name__ == "__main__":
    unittest.main()
