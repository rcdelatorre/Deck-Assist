import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

BACKEND_DIR = str(Path(__file__).resolve().parents[1])
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)


def _install_mock_decky(settings_dir: str):
    fake_decky = types.ModuleType("decky")
    fake_decky.DECKY_PLUGIN_SETTINGS_DIR = settings_dir
    fake_decky.DECKY_USER = "deck"
    fake_logger = mock.MagicMock()
    fake_decky.logger = fake_logger
    return fake_decky


class MainPluginBoundaryTests(unittest.IsolatedAsyncioTestCase):
    def _load_plugin_in_tmpdir(self, tmpdir: str):
        fake_decky = _install_mock_decky(tmpdir)
        with mock.patch.dict(sys.modules, {"decky": fake_decky}):
            sys.modules.pop("main", None)
            import main as plugin_main

            plugin_main.SETTINGS_FILE = os.path.join(tmpdir, "settings.json")
            return plugin_main.Plugin(), fake_decky

    async def test_save_settings_rejects_non_dict_and_ignores_raw_api_keys(self):
        clean_env = {
            k: v for k, v in os.environ.items() if k not in ("GEMINI_API_KEY", "OPENROUTER_API_KEY")
        }
        with mock.patch.dict(os.environ, clean_env, clear=True), tempfile.TemporaryDirectory() as tmpdir:
            plugin, _ = self._load_plugin_in_tmpdir(tmpdir)

            bad = await plugin.save_settings("not-a-dict")  # type: ignore[arg-type]
            self.assertFalse(bad["ok"])

            plugin._store.set_provider_key("gemini", "AIzaSyKeepThisRealKey12345")
            res = await plugin.save_settings({
                "mic_sensitivity": 88,
                "gemini_api_key": "AIzaSyInjectedKey999999",
                "provider_keys": {"openrouter": "sk-or-injected-999999"},
                "unknown_flag": True,
            })
            self.assertTrue(res["ok"])
            self.assertEqual(res["settings"]["mic_sensitivity"], 88)
            self.assertEqual(plugin._store.get_api_key("gemini"), "AIzaSyKeepThisRealKey12345")
            self.assertEqual(plugin._store.get_api_key("openrouter"), "")
            self.assertNotIn("unknown_flag", plugin._store.data)

    async def test_save_and_verify_provider_key_blocks_bad_format_without_network(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            plugin, _ = self._load_plugin_in_tmpdir(tmpdir)
            with mock.patch.object(plugin._gemini, "verify_api_key_sync") as mock_verify:
                res = await plugin.save_and_verify_provider_key("gemini", "bad-key")
                self.assertFalse(res["ok"])
                mock_verify.assert_not_called()

    async def test_save_and_verify_provider_key_does_not_auto_switch_openrouter(self):
        clean_env = {
            k: v for k, v in os.environ.items() if k not in ("GEMINI_API_KEY", "OPENROUTER_API_KEY")
        }
        with mock.patch.dict(os.environ, clean_env, clear=True), tempfile.TemporaryDirectory() as tmpdir:
            plugin, _ = self._load_plugin_in_tmpdir(tmpdir)
            self.assertEqual(plugin._store.get_active_answer_provider(), "gemini")
            with mock.patch.object(
                plugin._openai_compat, "verify_api_key_sync", return_value={"ok": True}
            ) as mock_verify:
                res = await plugin.save_and_verify_provider_key(
                    "openrouter", "sk-or-v1-ValidOpenRouterTestKey987654"
                )
            mock_verify.assert_called_once()
            self.assertTrue(res["ok"])
            self.assertEqual(res["active_answer_provider"], "gemini")
            self.assertEqual(plugin._store.get_active_answer_provider(), "gemini")
            self.assertTrue(res["provider_status"]["openrouter"]["has_key"])

    async def test_prewarm_live_ws_uses_public_is_recording_method(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            plugin, _ = self._load_plugin_in_tmpdir(tmpdir)
            with mock.patch.object(plugin._live_ws, "prewarm", new_callable=mock.AsyncMock) as mock_prewarm:
                mock_prewarm.return_value = {"ok": True}
                await plugin.prewarm_live_ws()
                kwargs = mock_prewarm.call_args.kwargs
                self.assertEqual(kwargs["is_busy_fn"], plugin._voice.is_recording)
                self.assertFalse(kwargs["is_busy_fn"]())


if __name__ == "__main__":
    unittest.main()
