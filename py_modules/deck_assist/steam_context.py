"""Steam library detection, /proc process scanning, and /sys SteamOS hardware telemetry."""

import json
import os
import pwd
import re
import shutil
import struct
import time

IGNORED_STEAM_APPIDS = {
    "0",
    "228980",
    "1070560",
    "1391110",
    "1493710",
    "1628350",
    "1826330",
    "2180100",
    "2805730",
}


def is_non_game_title(title: str) -> bool:
    lower = str(title or "").strip().lower()
    return lower in (
        "",
        "steamos session",
        "steamos home",
        "steam deck session",
        "steam",
        "home",
        "library",
        "desktop",
        "unknown",
    )


def _debug_log(logger, message: str) -> None:
    if logger is not None and hasattr(logger, "debug"):
        try:
            logger.debug(message)
        except (AttributeError, OSError, TypeError, ValueError):
            # Ignore failing optional logger implementations.
            return


def get_deck_home_dir(decky_user: str = "") -> str:
    user_name = decky_user or os.environ.get("SUDO_USER", "") or "deck"
    if user_name and user_name != "root":
        try:
            return pwd.getpwnam(user_name).pw_dir
        except KeyError:
            pass
    if os.path.isdir("/home/deck"):
        return "/home/deck"
    return os.path.expanduser("~")


def format_proton_label(raw_name: str) -> str:
    clean = str(raw_name or "").strip()
    if not clean:
        return ""
    mapping = {
        "proton_experimental": "Proton Experimental",
        "proton_hotfix": "Proton Hotfix",
        "proton_9": "Proton 9",
        "proton_8": "Proton 8",
        "proton_7": "Proton 7",
    }
    lower = clean.lower()
    if lower in mapping:
        return mapping[lower]
    return clean.replace("_", " ") if lower.startswith("proton_") else clean


def parse_json_dict(raw) -> dict:
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                return parsed
        except (json.JSONDecodeError, TypeError, ValueError):
            pass
    return {}


def format_telemetry_lines(ctx: dict) -> list:
    if not isinstance(ctx, dict):
        return []
    lines = []
    aid = int(ctx.get("appId") or ctx.get("appid") or 0)
    verified = str(ctx.get("deckVerified") or "").strip()
    proton = str(ctx.get("protonVersion") or "").strip()
    meta_parts = []
    if aid > 0:
        meta_parts.append(f"AppID {aid}")
    if verified:
        meta_parts.append(f"Deck {verified}")
    if proton:
        meta_parts.append(f"Runtime: {proton}")
    if meta_parts:
        lines.append("Steam Metadata: " + " · ".join(meta_parts))

    pt = ctx.get("playtimeHours")
    rpt = ctx.get("recentPlaytimeHours")
    ach_u = ctx.get("achievementsUnlocked")
    ach_t = ctx.get("achievementsTotal")
    prog_parts = []
    if isinstance(pt, (int, float)):
        pt_txt = f"{float(pt):.1f}h total"
        if isinstance(rpt, (int, float)):
            pt_txt += f" ({float(rpt):.1f}h recent)"
        prog_parts.append(pt_txt)
    if isinstance(ach_u, (int, float)) and isinstance(ach_t, (int, float)) and int(ach_t) > 0:
        prog_parts.append(f"Achievements {int(ach_u)}/{int(ach_t)}")
    rec_ach = [str(x).strip()[:60] for x in (ctx.get("recentAchievements") or [])[:4] if str(x).strip()]
    if rec_ach:
        prog_parts.append("Recent unlocks: " + ", ".join(rec_ach))
    if prog_parts:
        lines.append("Player Progression: " + " · ".join(prog_parts))

    dlcs = [str(x).strip()[:60] for x in (ctx.get("installedDlcs") or [])[:6] if str(x).strip()]
    if dlcs:
        lines.append("Installed DLCs: " + ", ".join(dlcs))

    rp = str(ctx.get("richPresence") or "").strip()
    if rp:
        lines.append(f"Steam Rich Presence: {rp}")

    layout = str(ctx.get("controllerLayout") or "").strip()
    cloud = str(ctx.get("cloudStatus") or "").strip()
    if layout or cloud:
        lines.append(
            " · ".join(
                p for p in (f"Controller Layout: {layout}" if layout else "", f"Cloud: {cloud}" if cloud else "") if p
            )
        )

    perf = ctx.get("performance")
    if isinstance(perf, dict) and perf:
        p_parts = []
        if perf.get("hardwareModel"):
            p_parts.append(str(perf["hardwareModel"]))
        if isinstance(perf.get("fpsLimit"), (int, float)) and perf["fpsLimit"] > 0:
            p_parts.append(f"{int(round(perf['fpsLimit']))} FPS cap")
        if isinstance(perf.get("refreshHz"), (int, float)) and perf["refreshHz"] > 0:
            p_parts.append(f"{int(round(perf['refreshHz']))}Hz")
        if isinstance(perf.get("tdpWatts"), (int, float)) and perf["tdpWatts"] > 0:
            p_parts.append(f"{int(round(perf['tdpWatts']))}W TDP")
        if perf.get("scalingFilter"):
            p_parts.append(f"Scaling: {perf['scalingFilter']}")
        if isinstance(perf.get("batteryPct"), (int, float)):
            p_parts.append(f"Battery {int(round(perf['batteryPct']))}%")
        if isinstance(perf.get("powerDrawWatts"), (int, float)) and perf["powerDrawWatts"] > 0:
            p_parts.append(f"{float(perf['powerDrawWatts']):.1f}W draw")
        if isinstance(perf.get("apuTempC"), (int, float)) and perf["apuTempC"] > 0:
            p_parts.append(f"APU {int(round(perf['apuTempC']))}°C")
        if isinstance(perf.get("fanRpm"), (int, float)) and perf["fanRpm"] > 0:
            p_parts.append(f"Fan {int(round(perf['fanRpm']))} RPM")
        if isinstance(perf.get("freeStorageGb"), (int, float)) and perf["freeStorageGb"] >= 0:
            p_parts.append(f"{int(round(perf['freeStorageGb']))}GB free")
        if p_parts:
            lines.append("SteamOS Live Telemetry: " + " · ".join(p_parts))
    return lines


class SteamContextResolver:
    """Caches Steam library manifests, shortcuts, Proton tools, and live session state."""

    def __init__(self, decky_user: str = "", logger=None):
        self._decky_user = decky_user
        self._logger = logger
        self._appid_title_cache: dict = {}
        self._library_dirs_cache: list = []
        self._library_dirs_cache_ts = 0.0
        self._compat_tool_cache: dict = {}
        self._shortcuts_cache = None
        self._shortcuts_cache_ts = 0.0
        self._last_game_context: dict = {}
        self._last_game_context_key = None
        self._last_game_context_ts = 0.0

    def reset_caches(self) -> None:
        self._appid_title_cache.clear()
        self._compat_tool_cache.clear()
        self._library_dirs_cache = []
        self._shortcuts_cache = None
        self._last_game_context = {}

    def get_steam_library_dirs(self) -> list:
        now = time.monotonic()
        if self._library_dirs_cache and (now - self._library_dirs_cache_ts) < 120.0:
            return self._library_dirs_cache
        home = get_deck_home_dir(self._decky_user)
        roots = [
            os.path.join(home, ".local", "share", "Steam", "steamapps"),
            os.path.join(home, ".steam", "steam", "steamapps"),
            os.path.join(home, ".steam", "root", "steamapps"),
        ]
        seen = []
        for r in roots:
            if os.path.isdir(r) and r not in seen:
                seen.append(r)
            vdf = os.path.join(r, "libraryfolders.vdf")
            if os.path.isfile(vdf):
                try:
                    with open(vdf, "r", encoding="utf-8", errors="ignore") as f:
                        vdf_txt = f.read()
                    for lib_path in re.findall(r'"path"\s+"([^"]+)"', vdf_txt):
                        cand = os.path.join(lib_path.replace("\\\\", "/"), "steamapps")
                        if os.path.isdir(cand) and cand not in seen:
                            seen.append(cand)
                except OSError as exc:
                    _debug_log(self._logger, f"Failed reading libraryfolders.vdf ({vdf}): {exc}")
        self._library_dirs_cache = seen
        self._library_dirs_cache_ts = now
        return seen

    def lookup_steam_appid_name(self, appid: int) -> str:
        if appid <= 0 or str(appid) in IGNORED_STEAM_APPIDS:
            return ""
        if appid in self._appid_title_cache:
            return self._appid_title_cache[appid]
        for lib_dir in self.get_steam_library_dirs():
            acf_path = os.path.join(lib_dir, f"appmanifest_{appid}.acf")
            if os.path.isfile(acf_path):
                try:
                    with open(acf_path, "r", encoding="utf-8", errors="ignore") as f:
                        txt = f.read()
                    m = re.search(r'"name"\s+"([^"]+)"', txt)
                    if m:
                        name = m.group(1).strip()
                        if name and not name.lower().startswith("proton ") and "steam linux runtime" not in name.lower():
                            if len(self._appid_title_cache) >= 64:
                                oldest_key = next(iter(self._appid_title_cache))
                                self._appid_title_cache.pop(oldest_key, None)
                            self._appid_title_cache[appid] = name
                            return name
                except OSError as exc:
                    _debug_log(self._logger, f"Failed reading appmanifest {acf_path}: {exc}")
        return ""

    def read_steam_compat_tool_sync(self, appid: int) -> str:
        now = time.monotonic()
        cached = self._compat_tool_cache.get(appid)
        if cached and (now - cached[0]) < 30.0:
            return cached[1]
        home = get_deck_home_dir(self._decky_user)
        label = ""
        for rel in (".local/share/Steam/config/config.vdf", ".steam/steam/config/config.vdf", ".steam/root/config/config.vdf"):
            cfg_path = os.path.join(home, rel)
            if not os.path.isfile(cfg_path):
                continue
            try:
                with open(cfg_path, "r", encoding="utf-8", errors="ignore") as f:
                    txt = f.read()
                m_block = re.search(r'"CompatToolMapping"\s*\{', txt)
                if not m_block:
                    continue
                sub = txt[m_block.end() : m_block.end() + 24000]
                for aid_key in ([str(appid)] if appid > 0 else []) + ["0"]:
                    pat = rf'"{re.escape(aid_key)}"\s*\{{[^}}]*?"name"\s+"([^"]+)"'
                    m_name = re.search(pat, sub, re.DOTALL)
                    if m_name and m_name.group(1).strip():
                        label = format_proton_label(m_name.group(1).strip())
                        break
                if label:
                    break
            except OSError as exc:
                _debug_log(self._logger, f"Failed reading compat tool config ({cfg_path}): {exc}")
        if len(self._compat_tool_cache) >= 16:
            oldest = next(iter(self._compat_tool_cache))
            self._compat_tool_cache.pop(oldest, None)
        self._compat_tool_cache[appid] = (now, label)
        return label

    def load_non_steam_shortcuts_sync(self) -> list:
        now = time.monotonic()
        if self._shortcuts_cache is not None and (now - self._shortcuts_cache_ts) < 60.0:
            return self._shortcuts_cache
        parsed = []
        home = get_deck_home_dir(self._decky_user)
        userdata_dirs = [
            os.path.join(home, ".local", "share", "Steam", "userdata"),
            os.path.join(home, ".steam", "steam", "userdata"),
        ]
        for ud in userdata_dirs:
            if not os.path.isdir(ud):
                continue
            try:
                user_ids = [d for d in os.listdir(ud) if d.isdigit()]
            except OSError as exc:
                _debug_log(self._logger, f"Failed listing Steam userdata ({ud}): {exc}")
                continue
            for uid in user_ids:
                sc_path = os.path.join(ud, uid, "config", "shortcuts.vdf")
                if not os.path.isfile(sc_path):
                    continue
                try:
                    with open(sc_path, "rb") as f:
                        raw = f.read(524288)
                    entries = re.split(b"\x00\x02appid", raw)
                    for chunk in entries[1:]:
                        if len(chunk) < 8:
                            continue
                        sc_appid_signed = struct.unpack("<i", chunk[:4])[0]
                        sc_appid_u32 = sc_appid_signed & 0xFFFFFFFF
                        m_name = re.search(b"\x01appname\x00([^\x00]{1,120})\x00", chunk, re.IGNORECASE)
                        if not m_name:
                            continue
                        app_name = m_name.group(1).decode("utf-8", errors="ignore").strip()
                        m_exe = re.search(b"\x01exe\x00([^\x00]{1,220})\x00", chunk, re.IGNORECASE)
                        exe_str = m_exe.group(1).decode("utf-8", errors="ignore").strip().strip('"') if m_exe else ""
                        exe_base = os.path.basename(exe_str).lower() if exe_str else ""
                        parsed.append((app_name, sc_appid_u32, sc_appid_signed, exe_base))
                except (OSError, struct.error, ValueError) as exc:
                    _debug_log(self._logger, f"Failed parsing shortcuts.vdf ({sc_path}): {exc}")
        self._shortcuts_cache = parsed
        self._shortcuts_cache_ts = now
        return parsed

    def read_non_steam_shortcut_sync(self, appid: int = 0, cmd_blob: str = "") -> tuple:
        cmd_lower = cmd_blob.lower()
        for app_name, sc_appid_u32, sc_appid_signed, exe_base in self.load_non_steam_shortcuts_sync():
            if appid > 0 and (appid == sc_appid_u32 or appid == sc_appid_signed):
                return (app_name, sc_appid_u32)
            if cmd_lower and exe_base and len(exe_base) >= 4 and exe_base in cmd_lower:
                return (app_name, sc_appid_u32)
        return ("", 0)

    def detect_running_steam_game_sync(self) -> tuple:
        if not os.path.isdir("/proc"):
            return ("", 0, "")
        try:
            pids = [entry for entry in os.listdir("/proc") if entry.isdigit()]
        except OSError:
            return ("", 0, "")
        fallback_folder = ""
        proton_hint = ""
        cmd_snippets = []
        for pid in pids:
            cmd_path = f"/proc/{pid}/cmdline"
            try:
                with open(cmd_path, "rb") as f:
                    raw_cmd = f.read(4096)
                if not raw_cmd:
                    continue
                cmd_str = raw_cmd.replace(b"\x00", b" ").decode("utf-8", errors="ignore")
            except OSError:
                continue

            lower_cmd = cmd_str.lower()
            if "proton" in lower_cmd and not proton_hint:
                m_pr = re.search(r"steamapps/common/(Proton[^/\\]+|GE-Proton[^/\\]+)", cmd_str, re.IGNORECASE)
                if m_pr:
                    proton_hint = m_pr.group(1).strip()

            m_reaper = re.search(r"AppId=(\d+)", cmd_str)
            if m_reaper:
                aid_str = m_reaper.group(1)
                if aid_str not in IGNORED_STEAM_APPIDS:
                    aid = int(aid_str)
                    name = self.lookup_steam_appid_name(aid)
                    if name:
                        return (name, aid, proton_hint)
                    sc_name, sc_aid = self.read_non_steam_shortcut_sync(aid, cmd_str)
                    if sc_name:
                        return (sc_name, sc_aid or aid, proton_hint)

            if any(tok in lower_cmd for tok in ("steamapps/common/", "proton", ".exe", "gamescope", "reaper")):
                cmd_snippets.append(cmd_str[:300])
                m_folder = re.search(r"steamapps/common/([^/\\]+)", cmd_str)
                if m_folder and not fallback_folder:
                    cand_folder = m_folder.group(1).strip()
                    if cand_folder and "proton" not in cand_folder.lower() and "steamlinuxruntime" not in cand_folder.lower():
                        fallback_folder = cand_folder
                env_path = f"/proc/{pid}/environ"
                try:
                    with open(env_path, "rb") as f:
                        raw_env = f.read(8192)
                    env_str = raw_env.replace(b"\x00", b"\n").decode("utf-8", errors="ignore")
                    m_env = re.search(r"(?:SteamAppId|SteamGameId)=(\d+)", env_str)
                    if m_env and m_env.group(1) not in IGNORED_STEAM_APPIDS:
                        aid = int(m_env.group(1))
                        name = self.lookup_steam_appid_name(aid)
                        if name:
                            return (name, aid, proton_hint)
                        sc_name, sc_aid = self.read_non_steam_shortcut_sync(aid, cmd_str)
                        if sc_name:
                            return (sc_name, sc_aid or aid, proton_hint)
                except OSError:
                    pass

        if cmd_snippets:
            sc_name, sc_aid = self.read_non_steam_shortcut_sync(0, " ".join(cmd_snippets))
            if sc_name:
                return (sc_name, sc_aid, proton_hint)
        if fallback_folder:
            return (fallback_folder, 0, proton_hint)
        return ("", 0, proton_hint)

    def read_steamos_hardware_telemetry_sync(self) -> dict:
        perf: dict = {}
        try:
            board = ""
            prod = ""
            for p, key in (
                ("/sys/devices/virtual/dmi/id/board_name", "board"),
                ("/sys/devices/virtual/dmi/id/product_name", "prod"),
            ):
                if os.path.isfile(p):
                    with open(p, "r", encoding="utf-8", errors="ignore") as f:
                        val = f.read().strip()
                        if key == "board":
                            board = val
                        else:
                            prod = val
            combined_hw = f"{prod} {board}".lower()
            if "galileo" in combined_hw:
                perf["hardwareModel"] = "Steam Deck OLED"
            elif "jupiter" in combined_hw:
                perf["hardwareModel"] = "Steam Deck LCD"
            elif prod:
                perf["hardwareModel"] = prod[:36]
        except OSError as exc:
            _debug_log(self._logger, f"Failed reading DMI hardware model: {exc}")

        try:
            for bat in ("BAT1", "BAT0"):
                bdir = f"/sys/class/power_supply/{bat}"
                if not os.path.isdir(bdir):
                    continue
                cap_p = os.path.join(bdir, "capacity")
                if os.path.isfile(cap_p):
                    with open(cap_p, "r", encoding="utf-8", errors="ignore") as f:
                        perf["batteryPct"] = int(f.read().strip())
                pow_p = os.path.join(bdir, "power_now")
                if os.path.isfile(pow_p):
                    with open(pow_p, "r", encoding="utf-8", errors="ignore") as f:
                        uw = int(f.read().strip())
                        if uw > 0:
                            perf["powerDrawWatts"] = round(uw / 1_000_000.0, 1)
                break
        except (OSError, ValueError) as exc:
            _debug_log(self._logger, f"Failed reading battery telemetry: {exc}")

        try:
            if os.path.isdir("/sys/class/hwmon"):
                for hdir in sorted(os.listdir("/sys/class/hwmon")):
                    full = os.path.join("/sys/class/hwmon", hdir)
                    name_p = os.path.join(full, "name")
                    if not os.path.isfile(name_p):
                        continue
                    with open(name_p, "r", encoding="utf-8", errors="ignore") as f:
                        hname = f.read().strip().lower()
                    if hname in ("amdgpu", "k10temp", "zenpower") and "apuTempC" not in perf:
                        tp = os.path.join(full, "temp1_input")
                        if os.path.isfile(tp):
                            with open(tp, "r", encoding="utf-8", errors="ignore") as tf:
                                perf["apuTempC"] = int(round(int(tf.read().strip()) / 1000.0))
                    if hname in ("steamdeck_hwmon", "jupiter", "galileo") and "fanRpm" not in perf:
                        fp = os.path.join(full, "fan1_input")
                        if os.path.isfile(fp):
                            with open(fp, "r", encoding="utf-8", errors="ignore") as ff:
                                rpm = int(ff.read().strip())
                                if rpm >= 0:
                                    perf["fanRpm"] = rpm
        except (OSError, ValueError) as exc:
            _debug_log(self._logger, f"Failed reading hwmon telemetry: {exc}")

        try:
            home = get_deck_home_dir(self._decky_user)
            du = shutil.disk_usage(home if os.path.isdir(home) else "/")
            perf["freeStorageGb"] = int(round(du.free / (1024 ** 3)))
        except OSError as exc:
            _debug_log(self._logger, f"Failed reading free storage: {exc}")

        return perf

    def _resolve_active_title_sync(self, clean_title: str, aid: int) -> tuple:
        det_title, det_aid, proc_proton = ("", 0, "")
        if is_non_game_title(clean_title) and aid <= 0:
            det_title, det_aid, proc_proton = self.detect_running_steam_game_sync()
        resolved_title = ""
        resolved_aid = aid or det_aid
        source = "none"
        is_game = False

        if not is_non_game_title(clean_title):
            resolved_title, is_game, source = (clean_title, True, "steam_ui")
        elif aid > 0:
            acf_name = self.lookup_steam_appid_name(aid)
            if acf_name:
                resolved_title, is_game, source = (acf_name, True, "steam_acf")
            else:
                sc_name, sc_aid = self.read_non_steam_shortcut_sync(aid, "")
                if sc_name:
                    resolved_title, resolved_aid, is_game, source = (sc_name, sc_aid or aid, True, "shortcut_vdf")
        if not resolved_title and det_title:
            resolved_title, resolved_aid, is_game, source = (det_title, det_aid or aid, True, "proc")
        if not resolved_title:
            resolved_title, resolved_aid, is_game = ("SteamOS Home", 0, False)
        return (resolved_title, resolved_aid, is_game, source, proc_proton)

    def resolve_game_context_sync(
        self,
        frontend_title: str = "",
        frontend_appid: int = 0,
        frontend_meta=None,
        force_refresh: bool = False,
    ) -> dict:
        meta = parse_json_dict(frontend_meta)
        clean_title = str(frontend_title or meta.get("title") or meta.get("gameTitle") or "").strip()[:120]
        try:
            aid = int(frontend_appid or meta.get("appid") or meta.get("appId") or 0)
        except (TypeError, ValueError):
            aid = 0

        cache_key = (clean_title, aid)
        now = time.monotonic()
        if (
            not force_refresh
            and self._last_game_context
            and self._last_game_context_key == cache_key
            and (now - self._last_game_context_ts) < 4.0
        ):
            return self._last_game_context

        resolved_title, resolved_aid, is_game, source, proc_proton = self._resolve_active_title_sync(clean_title, aid)

        proton_ver = str(meta.get("protonVersion") or "").strip()
        if is_game and not proton_ver:
            proton_ver = self.read_steam_compat_tool_sync(resolved_aid) or (
                format_proton_label(proc_proton) if proc_proton else ""
            )

        hw_perf = self.read_steamos_hardware_telemetry_sync()
        fe_perf = meta.get("performance") if isinstance(meta.get("performance"), dict) else {}
        ctx = {
            "title": resolved_title,
            "gameTitle": resolved_title,
            "appid": resolved_aid,
            "appId": resolved_aid,
            "is_game": is_game,
            "isGame": is_game,
            "source": source,
            "playtimeHours": meta.get("playtimeHours"),
            "recentPlaytimeHours": meta.get("recentPlaytimeHours"),
            "achievementsUnlocked": meta.get("achievementsUnlocked"),
            "achievementsTotal": meta.get("achievementsTotal"),
            "recentAchievements": meta.get("recentAchievements") if isinstance(meta.get("recentAchievements"), list) else [],
            "installedDlcs": meta.get("installedDlcs") if isinstance(meta.get("installedDlcs"), list) else [],
            "richPresence": str(meta.get("richPresence") or "").strip()[:140],
            "deckVerified": str(meta.get("deckVerified") or "").strip()[:24],
            "protonVersion": proton_ver[:48],
            "controllerLayout": str(meta.get("controllerLayout") or "").strip()[:100],
            "cloudStatus": str(meta.get("cloudStatus") or "").strip()[:40],
            "performance": {**hw_perf, **fe_perf},
        }
        self._last_game_context = ctx
        self._last_game_context_key = cache_key
        self._last_game_context_ts = now
        return ctx
