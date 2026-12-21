import json
import os
import struct
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

PY_MODULES = str(Path(__file__).resolve().parents[1] / "py_modules")
if PY_MODULES not in sys.path:
    sys.path.insert(0, PY_MODULES)

from deck_assist.steam_context import (
    SteamContextResolver,
    format_proton_label,
    format_telemetry_lines,
    is_non_game_title,
)


class SteamContextTests(unittest.TestCase):
    def test_is_non_game_title_and_proton_labels(self):
        self.assertTrue(is_non_game_title(""))
        self.assertTrue(is_non_game_title("SteamOS Home"))
        self.assertTrue(is_non_game_title("LIBRARY"))
        self.assertFalse(is_non_game_title("Hades II"))

        self.assertEqual(format_proton_label("proton_experimental"), "Proton Experimental")
        self.assertEqual(format_proton_label("proton_hotfix"), "Proton Hotfix")
        self.assertEqual(format_proton_label("proton_10_beta"), "proton 10 beta")
        self.assertEqual(format_proton_label("GE-Proton9-20"), "GE-Proton9-20")

    def test_parses_vdf_acf_and_binary_shortcuts(self):
        with tempfile.TemporaryDirectory() as tmp:
            steamapps = Path(tmp) / ".local/share/Steam/steamapps"
            sd_steamapps = Path(tmp) / "sd/SteamLibrary/steamapps"
            cfg_dir = Path(tmp) / ".local/share/Steam/config"
            userdata_cfg = Path(tmp) / ".local/share/Steam/userdata/123456/config"
            for d in (steamapps, sd_steamapps, cfg_dir, userdata_cfg):
                d.mkdir(parents=True, exist_ok=True)

            (steamapps / "libraryfolders.vdf").write_text(
                f'"libraryfolders"\n{{\n  "0"\n  {{\n    "path" "{tmp}/sd/SteamLibrary"\n  }}\n}}\n',
                encoding="utf-8",
            )
            (sd_steamapps / "appmanifest_1245620.acf").write_text(
                '"AppState"\n{\n  "appid" "1245620"\n  "name" "Elden Ring"\n}\n',
                encoding="utf-8",
            )
            (steamapps / "appmanifest_228980.acf").write_text(
                '"AppState"\n{\n  "appid" "228980"\n  "name" "Steamworks Common Redistributables"\n}\n',
                encoding="utf-8",
            )
            (cfg_dir / "config.vdf").write_text(
                '"InstallConfigStore"\n{\n  "Software"\n  {\n    "Valve"\n    {\n      "Steam"\n      {\n        "CompatToolMapping"\n        {\n          "1245620"\n          {\n            "name" "proton_experimental"\n          }\n        }\n      }\n    }\n  }\n}\n',
                encoding="utf-8",
            )

            shortcut_aid = 0x80000042
            shortcut_blob = (
                b"\x00shortcuts\x00"
                b"\x000\x00"
                + b"\x02appid"
                + struct.pack("<I", shortcut_aid)
                + b"\x01appname\x00Chiaki4Deck\x00"
                + b"\x01exe\x00\"/usr/bin/chiaki-ng\"\x00"
                + b"\x08\x08"
            )
            (userdata_cfg / "shortcuts.vdf").write_bytes(shortcut_blob)

            resolver = SteamContextResolver()
            with mock.patch("deck_assist.steam_context.get_deck_home_dir", return_value=tmp):
                self.assertEqual(resolver.lookup_steam_appid_name(1245620), "Elden Ring")
                self.assertEqual(resolver.lookup_steam_appid_name(228980), "")
                self.assertEqual(resolver.read_steam_compat_tool_sync(1245620), "Proton Experimental")
                sc_name, sc_id = resolver.read_non_steam_shortcut_sync(appid=shortcut_aid)
                self.assertEqual(sc_name, "Chiaki4Deck")
                self.assertEqual(sc_id, shortcut_aid)

                cmd_name, cmd_id = resolver.read_non_steam_shortcut_sync(
                    appid=0, cmd_blob="/usr/bin/chiaki-ng --fullscreen"
                )
                self.assertEqual(cmd_name, "Chiaki4Deck")
                self.assertEqual(cmd_id, shortcut_aid)

                ctx = resolver.resolve_game_context_sync(
                    frontend_title="",
                    frontend_appid=1245620,
                    frontend_meta=json.dumps(
                        {
                            "playtimeHours": 42.5,
                            "achievementsUnlocked": 18,
                            "achievementsTotal": 42,
                            "deckVerified": "Verified",
                            "performance": {"fpsLimit": 40, "refreshHz": 80},
                        }
                    ),
                    force_refresh=True,
                )
                self.assertTrue(ctx["is_game"])
                self.assertEqual(ctx["title"], "Elden Ring")
                self.assertEqual(ctx["source"], "steam_acf")
                self.assertEqual(ctx["protonVersion"], "Proton Experimental")
                lines = format_telemetry_lines(ctx)
                joined = "\n".join(lines)
                self.assertIn("AppID 1245620", joined)
                self.assertIn("Deck Verified", joined)
                self.assertIn("Achievements 18/42", joined)
                self.assertIn("40 FPS cap", joined)

    def test_malformed_files_and_meta_degrade_gracefully_with_debug_log(self):
        debug_msgs = []

        class StubLogger:
            def debug(self, msg: str):
                debug_msgs.append(msg)

        with tempfile.TemporaryDirectory() as tmp:
            userdata_cfg = Path(tmp) / ".local/share/Steam/userdata/999/config"
            userdata_cfg.mkdir(parents=True, exist_ok=True)
            # Truncated binary shortcut blob missing int32 payload
            (userdata_cfg / "shortcuts.vdf").write_bytes(b"\x00shortcuts\x00\x000\x00\x02appid\x01")

            resolver = SteamContextResolver(logger=StubLogger())
            with mock.patch("deck_assist.steam_context.get_deck_home_dir", return_value=tmp):
                self.assertEqual(resolver.lookup_steam_appid_name(999999), "")
                self.assertEqual(resolver.read_steam_compat_tool_sync(999999), "")
                sc_name, sc_id = resolver.read_non_steam_shortcut_sync(appid=0x80000001)
                self.assertEqual((sc_name, sc_id), ("", 0))

                ctx = resolver.resolve_game_context_sync(
                    frontend_title="SteamOS Home",
                    frontend_appid=0,
                    frontend_meta="{not valid json",
                    force_refresh=True,
                )
                self.assertFalse(ctx["is_game"])
                self.assertEqual(ctx["title"], "SteamOS Home")

                # Force cache refresh (uptime-independent) and simulate unreadable shortcuts.vdf -> logs via injected logger
                resolver._shortcuts_cache = None
                resolver._shortcuts_cache_ts = 0.0
                with mock.patch("builtins.open", side_effect=OSError("permission denied")):
                    self.assertEqual(resolver.read_non_steam_shortcut_sync(appid=0x80000001), ("", 0))
                self.assertTrue(any("shortcuts.vdf" in m for m in debug_msgs))


if __name__ == "__main__":
    unittest.main()
