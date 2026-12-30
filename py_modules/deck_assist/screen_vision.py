"""SteamOS screen capture tiers (DRM kmsgrab, PipeWire, Wayland, X11) and intent gating."""

import base64
import json
import os
import re
import shutil
import subprocess
import tempfile
import time

from .audio_dsp import resolve_audio_env
from .steam_context import get_deck_home_dir


def _debug_log(logger, message: str) -> None:
    if logger is not None and hasattr(logger, "debug"):
        try:
            logger.debug(message)
        except (AttributeError, OSError, TypeError, ValueError):
            # Ignore failing optional logger implementations.
            return


_EXPLICIT_VISUAL_PHRASES = (
    "on screen",
    "on my screen",
    "on the screen",
    "my screen",
    "this screen",
    "see on",
    "do you see",
    "can you see",
    "what do you see",
    "what can you see",
    "looking at",
    "am i looking at",
    "what is this",
    "what's this",
    "whats this",
    "what is that",
    "what's that",
    "whats that",
    "who is this",
    "who's this",
    "whos this",
    "where am i",
    "where is this",
    "how do i beat this",
    "this boss",
    "this enemy",
    "this item",
    "this weapon",
    "this skill",
    "this ability",
    "this icon",
    "this symbol",
    "this sign",
    "this glyph",
    "this door",
    "this gate",
    "this puzzle",
    "this quest",
    "this menu",
    "this error",
    "this dialog",
    "this dialogue",
    "this prompt",
    "this page",
    "this game",
    "right here",
    "in front of me",
    "highlighted",
    "selected game",
    "store page",
    "health bar",
    "stamina bar",
    "status effect",
    "minimap",
)

_VISUAL_TOKENS = frozenset(
    {
        "screen",
        "hud",
        "ui",
        "icon",
        "icons",
        "symbol",
        "symbols",
        "buff",
        "debuff",
        "overlay",
        "screenshot",
        "showing",
        "visible",
        "appears",
        "appearing",
        "displayed",
        "displaying",
        "read",
        "reading",
        "inventory",
        "equipped",
        "loadout",
        "minimap",
        "compass",
        "crosshair",
        "indicator",
        "gauge",
        "meter",
        "popup",
        "warning",
        "tooltip",
        "banner",
        "thumbnail",
        "cover",
    }
)


def should_capture_vision(transcript: str, is_game: bool = True) -> bool:
    """Heuristic gate determining whether a question needs a live screen peek."""
    q = " ".join(str(transcript or "").strip().lower().split())
    if not q:
        return False
    if any(phrase in q for phrase in _EXPLICIT_VISUAL_PHRASES):
        return True
    words = set(re.findall(r"[a-z0-9']+", q))
    if words & _VISUAL_TOKENS:
        return True
    return bool(
        not is_game
        and ("library" in words or "home" in words or "store" in words)
        and (words & {"see", "look", "show", "selected", "here", "this", "what"})
    )


def _list_drm_cards() -> list:
    active_cards = []
    all_cards = []

    try:
        if os.path.isdir("/dev/dri"):
            for name in sorted(os.listdir("/dev/dri")):
                if re.match(r"^card\d+$", name):
                    all_cards.append(os.path.join("/dev/dri", name))
    except OSError:
        pass

    try:
        if os.path.isdir("/sys/class/drm"):
            for entry in sorted(os.listdir("/sys/class/drm")):
                m = re.match(r"^(card\d+)-.+$", entry)
                if not m:
                    continue
                card_dev = os.path.join("/dev/dri", m.group(1))
                if not os.path.exists(card_dev) or card_dev in active_cards:
                    continue

                ep = os.path.join("/sys/class/drm", entry, "enabled")
                sp = os.path.join("/sys/class/drm", entry, "status")
                enabled_txt = ""
                status_txt = ""

                try:
                    if os.path.isfile(ep):
                        with open(ep, "r", encoding="utf-8", errors="ignore") as f:
                            enabled_txt = f.read().strip().lower()
                except OSError:
                    pass

                try:
                    if os.path.isfile(sp):
                        with open(sp, "r", encoding="utf-8", errors="ignore") as f:
                            status_txt = f.read().strip().lower()
                except OSError:
                    pass

                if enabled_txt == "enabled" or status_txt == "connected":
                    active_cards.append(card_dev)
    except OSError:
        pass

    for card in all_cards:
        if card not in active_cards:
            active_cards.append(card)

    return active_cards


def _list_wayland_displays(rdir: str) -> list:
    gamescope_socks = []
    other_socks = []
    if not rdir or not os.path.isdir(rdir):
        return []
    try:
        for name in sorted(os.listdir(rdir)):
            if name.endswith(".lock"):
                continue
            if name.startswith("gamescope-"):
                gamescope_socks.append(name)
            elif name.startswith("wayland-"):
                other_socks.append(name)
    except OSError:
        pass
    return gamescope_socks + other_socks


def _list_x11_displays() -> list:
    displays = []
    if os.path.isdir("/tmp/.X11-unix"):
        try:
            nums = []
            for name in os.listdir("/tmp/.X11-unix"):
                if name.startswith("X") and name[1:].isdigit():
                    nums.append(int(name[1:]))
            for num in sorted(set(nums)):
                displays.append(f":{num}")
        except OSError:
            pass
    env_disp = os.environ.get("DISPLAY", "").strip()
    if env_disp and env_disp not in displays:
        displays.append(env_disp)
    return displays


def _resolve_display_env(decky_user: str = "") -> dict:
    env = resolve_audio_env(decky_user)
    rdir = env.get("XDG_RUNTIME_DIR", "")

    if not env.get("XAUTHORITY"):
        xauth_candidates = []
        if rdir and os.path.isdir(rdir):
            xauth_candidates.append(os.path.join(rdir, "Xauthority"))
            try:
                for name in sorted(os.listdir(rdir)):
                    if name.startswith("xauth_"):
                        xauth_candidates.append(os.path.join(rdir, name))
            except OSError:
                pass

        home_dir = get_deck_home_dir(decky_user)
        if home_dir:
            xauth_candidates.append(os.path.join(home_dir, ".Xauthority"))

        for cand in xauth_candidates:
            if cand and os.path.isfile(cand):
                env["XAUTHORITY"] = cand
                break

    wayland_socks = _list_wayland_displays(rdir)
    if wayland_socks and not env.get("WAYLAND_DISPLAY"):
        env["WAYLAND_DISPLAY"] = wayland_socks[0]

    x11_disps = _list_x11_displays()
    if x11_disps and not env.get("DISPLAY"):
        env["DISPLAY"] = x11_disps[0]

    return env


def _find_pipewire_video_targets(env: dict) -> list:
    targets = []
    seen = set()

    def _add(prop: str, val: str):
        key = (prop, val)
        if val and key not in seen:
            seen.add(key)
            targets.append(key)

    pw_dump_bin = shutil.which("pw-dump")
    if pw_dump_bin and env.get("XDG_RUNTIME_DIR"):
        try:
            proc = subprocess.run(
                [pw_dump_bin],
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                timeout=0.55,
            )
            if proc.returncode == 0 and proc.stdout:
                nodes = json.loads(proc.stdout.decode("utf-8", errors="ignore"))
                running = []
                other = []

                for obj in nodes if isinstance(nodes, list) else []:
                    if not isinstance(obj, dict) or obj.get("type") != "PipeWire:Interface:Node":
                        continue

                    info = obj.get("info") or {}
                    props = info.get("props") or {}
                    media_cls = str(props.get("media.class") or "").lower()
                    node_name = str(props.get("node.name") or "")
                    app_name = str(props.get("application.name") or "")
                    is_video = "video" in media_cls or "gamescope" in node_name.lower() or "gamescope" in app_name.lower()
                    if not is_video:
                        continue

                    node_id = obj.get("id")
                    state = str(info.get("state") or "").lower()
                    bucket = running if (state == "running" or "gamescope" in node_name.lower()) else other
                    if node_id is not None:
                        bucket.append(("path", str(node_id)))
                    if node_name:
                        bucket.append(("target-object", node_name))

                for prop, val in running + other:
                    _add(prop, val)
        except (OSError, subprocess.SubprocessError, json.JSONDecodeError, ValueError):
            pass

    _add("target-object", "gamescope")
    return targets[:4]


def _is_non_black_jpeg(jpeg_bytes: bytes, env: dict) -> bool:
    if not isinstance(jpeg_bytes, (bytes, bytearray)):
        return False
    if len(jpeg_bytes) < 1200 or len(jpeg_bytes) > 650_000:
        return False
    if jpeg_bytes[:2] != b"\xff\xd8":
        return False

    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        return len(jpeg_bytes) > 8500

    try:
        proc = subprocess.run(
            [
                ffmpeg_bin,
                "-loglevel",
                "quiet",
                "-f",
                "image2pipe",
                "-vcodec",
                "mjpeg",
                "-i",
                "-",
                "-vf",
                "scale=32:18",
                "-f",
                "rawvideo",
                "-pix_fmt",
                "gray",
                "-",
            ],
            input=bytes(jpeg_bytes),
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=0.55,
        )

        raw = proc.stdout
        if proc.returncode == 0 and len(raw) >= 64:
            max_luma = max(raw)
            mean_luma = sum(raw) / len(raw)
            bright_px = sum(1 for b in raw if b > 18)
            if max_luma < 14 or (mean_luma < 3.0 and bright_px < 6):
                return False
            return True
    except (OSError, subprocess.SubprocessError, ValueError):
        pass

    return len(jpeg_bytes) > 8500


def _try_capture_cmd(cmd: list, run_env: dict, timeout_s: float = 0.7, logger=None) -> str:
    try:
        proc = subprocess.run(
            cmd,
            env=run_env,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=timeout_s,
        )
        if proc.returncode == 0 and _is_non_black_jpeg(proc.stdout, run_env):
            return base64.b64encode(proc.stdout).decode("ascii")
    except (OSError, subprocess.SubprocessError) as exc:
        _debug_log(logger, f"Screen capture command failed ({cmd[0] if cmd else '?'}): {exc}")
    return ""


def _capture_tier_kmsgrab(ffmpeg_bin: str, env: dict, deadline: float, logger=None) -> str:
    for card_dev in _list_drm_cards()[:2]:
        if time.monotonic() >= deadline:
            break
        for vf_chain in (
            "hwmap=derive_device=vaapi,hwdownload,format=bgr0,scale=896:-1",
            "hwmap=derive_device=vaapi,scale_vaapi=w=896:h=-2:format=nv12,hwdownload,format=nv12",
            "hwdownload,format=bgr0,scale=896:-1",
        ):
            if time.monotonic() >= deadline:
                break
            b64 = _try_capture_cmd(
                [
                    ffmpeg_bin,
                    "-loglevel",
                    "quiet",
                    "-device",
                    card_dev,
                    "-f",
                    "kmsgrab",
                    "-i",
                    "-",
                    "-frames:v",
                    "1",
                    "-vf",
                    vf_chain,
                    "-q:v",
                    "6",
                    "-f",
                    "image2pipe",
                    "-vcodec",
                    "mjpeg",
                    "-",
                ],
                env,
                timeout_s=0.65,
                logger=logger,
            )
            if b64:
                return b64
    return ""


def _capture_tier_pipewire(gst_bin: str, env: dict, deadline: float, logger=None) -> str:
    if not env.get("XDG_RUNTIME_DIR") or time.monotonic() >= deadline:
        return ""
    for prop_name, prop_val in _find_pipewire_video_targets(env):
        if time.monotonic() >= deadline:
            break
        tmp_jpg = ""
        try:
            fd, tmp_jpg = tempfile.mkstemp(prefix="decky_shot_", suffix=".jpg")
            os.close(fd)
            subprocess.run(
                [
                    gst_bin,
                    "-q",
                    "-e",
                    "pipewiresrc",
                    f"{prop_name}={prop_val}",
                    "num-buffers=1",
                    "!",
                    "videoconvert",
                    "!",
                    "videoscale",
                    "!",
                    "video/x-raw,width=896",
                    "!",
                    "jpegenc",
                    "quality=74",
                    "!",
                    "filesink",
                    f"location={tmp_jpg}",
                ],
                env=env,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=0.65,
            )
            if os.path.isfile(tmp_jpg):
                with open(tmp_jpg, "rb") as f:
                    img_bytes = f.read()
                if _is_non_black_jpeg(img_bytes, env):
                    return base64.b64encode(img_bytes).decode("ascii")
        except (OSError, subprocess.SubprocessError) as exc:
            _debug_log(logger, f"PipeWire screen capture failed ({prop_name}={prop_val}): {exc}")
        finally:
            if tmp_jpg and os.path.exists(tmp_jpg):
                try:
                    os.unlink(tmp_jpg)
                except OSError:
                    pass
    return ""


def _capture_tier_wayland(grim_bin: str, env: dict, deadline: float, logger=None) -> str:
    if time.monotonic() >= deadline:
        return ""
    for w_sock in _list_wayland_displays(env.get("XDG_RUNTIME_DIR", ""))[:3]:
        if time.monotonic() >= deadline:
            break
        w_env = dict(env)
        w_env["WAYLAND_DISPLAY"] = w_sock
        b64 = _try_capture_cmd([grim_bin, "-t", "jpeg", "-q", "72", "-"], w_env, timeout_s=0.65, logger=logger)
        if b64:
            return b64
    return ""


def _capture_tier_x11(ffmpeg_bin, import_bin, env: dict, deadline: float, logger=None) -> str:
    for disp in _list_x11_displays()[:4]:
        if time.monotonic() >= deadline:
            break
        x_env = dict(env)
        x_env["DISPLAY"] = disp
        if ffmpeg_bin:
            b64 = _try_capture_cmd(
                [
                    ffmpeg_bin,
                    "-loglevel",
                    "quiet",
                    "-f",
                    "x11grab",
                    "-draw_mouse",
                    "0",
                    "-i",
                    disp,
                    "-frames:v",
                    "1",
                    "-vf",
                    "scale=896:-1",
                    "-q:v",
                    "6",
                    "-f",
                    "image2pipe",
                    "-vcodec",
                    "mjpeg",
                    "-",
                ],
                x_env,
                timeout_s=0.65,
                logger=logger,
            )
            if b64:
                return b64
        if import_bin and time.monotonic() < deadline:
            b64 = _try_capture_cmd(
                [import_bin, "-window", "root", "-resize", "896x560", "-quality", "72", "jpg:-"],
                x_env,
                timeout_s=0.65,
                logger=logger,
            )
            if b64:
                return b64
    return ""


def capture_screen_snapshot_sync(decky_user: str = "", max_budget_sec: float = 2.4, logger=None) -> tuple:
    env = _resolve_display_env(decky_user)
    deadline = time.monotonic() + max(0.8, min(3.0, float(max_budget_sec)))
    ffmpeg_bin = shutil.which("ffmpeg")
    gst_bin = shutil.which("gst-launch-1.0")
    grim_bin = shutil.which("grim")
    import_bin = shutil.which("import")

    # Tier 1: DRM/KMS scanout via ffmpeg kmsgrab (captures Gamescope Home + Games + Overlay directly)
    if ffmpeg_bin:
        b64 = _capture_tier_kmsgrab(ffmpeg_bin, env, deadline, logger=logger)
        if b64:
            return (b64, "image/jpeg")

    # Tier 2: Gamescope / PipeWire video node via GStreamer
    if gst_bin:
        b64 = _capture_tier_pipewire(gst_bin, env, deadline, logger=logger)
        if b64:
            return (b64, "image/jpeg")

    # Tier 3: Wayland screencopy via grim
    if grim_bin:
        b64 = _capture_tier_wayland(grim_bin, env, deadline, logger=logger)
        if b64:
            return (b64, "image/jpeg")

    # Tier 4: X11 / XWayland across all sockets rejecting solid-black surfaces
    b64 = _capture_tier_x11(ffmpeg_bin, import_bin, env, deadline, logger=logger)
    if b64:
        return (b64, "image/jpeg")

    if logger is not None:
        logger.info("Screen vision capture returned no non-black frame across DRM/PipeWire/Wayland/X11")

    return ("", "")
