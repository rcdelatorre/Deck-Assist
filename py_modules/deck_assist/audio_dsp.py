"""PCM16 audio framing, silence trimming, speech gating, and PipeWire/Pulse environment resolution."""

import math
import os
import pwd
import re
import struct


def normalize_mic_sensitivity(raw, fallback: int = 75) -> int:
    if raw is None or isinstance(raw, bool):
        return fallback
    try:
        val = int(round(float(raw)))
        return max(0, min(100, val))
    except Exception:
        return fallback


def gate_threshold_from_sensitivity(mic_sensitivity: int) -> int:
    sens = normalize_mic_sensitivity(mic_sensitivity, 75)
    return max(5, min(55, int(round(55 - sens * 0.50))))


def pcm16_to_wav(pcm_bytes: bytes, sample_rate: int = 16000) -> bytes:
    data_size = len(pcm_bytes)
    header = struct.pack(
        "<4sI4s4sIHHIIHH4sI",
        b"RIFF",
        36 + data_size,
        b"WAVE",
        b"fmt ",
        16,
        1,
        1,
        sample_rate,
        sample_rate * 2,
        2,
        16,
        b"data",
        data_size,
    )
    return header + pcm_bytes


def extract_pcm_from_audio_bytes(raw_bytes: bytes) -> bytes:
    if raw_bytes[:4] == b"RIFF" and len(raw_bytes) > 44:
        idx = raw_bytes.find(b"data", 12, 256)
        if idx != -1 and idx + 8 <= len(raw_bytes):
            return raw_bytes[idx + 8 :]
        return raw_bytes[44:]
    return raw_bytes


def trim_pcm_silence(pcm_bytes: bytes, sample_rate: int = 16000) -> bytes:
    sample_count = len(pcm_bytes) // 2
    if sample_count < sample_rate // 2:
        return pcm_bytes
    samples = struct.unpack("<" + "h" * sample_count, pcm_bytes[: sample_count * 2])
    peak = max((abs(s) for s in samples), default=0)
    if peak < 150:
        return pcm_bytes
    thresh = max(120, int(peak * 0.06))
    first = 0
    while first < sample_count and abs(samples[first]) < thresh:
        first += 1
    last = sample_count - 1
    while last > first and abs(samples[last]) < thresh:
        last -= 1
    pad = int(sample_rate * 0.2)
    start = max(0, first - pad)
    end = min(sample_count, last + pad + 1)
    if end - start < int(sample_rate * 0.35):
        return pcm_bytes
    return pcm_bytes[start * 2 : end * 2]


def compute_pcm_level_and_speech(pcm_bytes: bytes, gate_threshold: int) -> tuple:
    tail = pcm_bytes[-16000:] if len(pcm_bytes) > 16000 else pcm_bytes
    sample_count = len(tail) // 2
    if sample_count <= 0:
        return (0, False)
    samples = struct.unpack("<" + "h" * sample_count, tail[: sample_count * 2])
    peak = max((abs(s) for s in samples), default=0)
    sq_sum = 0.0
    for s in samples:
        sq_sum += s * s
    rms = math.sqrt(sq_sum / sample_count)
    level = min(100, int((rms / 32768.0) * 550.0))
    peak_pct = min(100, int((peak / 32768.0) * 260.0))
    return (level, (level >= gate_threshold) or (peak_pct >= gate_threshold + 12))


def has_speech_in_pcm(pcm_bytes: bytes, gate_threshold: int) -> tuple:
    sample_count = len(pcm_bytes) // 2
    if sample_count <= 0:
        return (False, 0, gate_threshold)
    samples = struct.unpack("<" + "h" * sample_count, pcm_bytes[: sample_count * 2])
    win = 800  # 50ms window @ 16kHz
    max_level = 0
    max_peak_pct = 0
    for start in range(0, sample_count, win):
        seg = samples[start : start + win]
        if not seg:
            continue
        seg_peak = max((abs(s) for s in seg), default=0)
        seg_sq = 0.0
        for s in seg:
            seg_sq += s * s
        seg_rms = math.sqrt(seg_sq / len(seg))
        lvl = min(100, int((seg_rms / 32768.0) * 550.0))
        pk_pct = min(100, int((seg_peak / 32768.0) * 260.0))
        if lvl > max_level:
            max_level = lvl
        if pk_pct > max_peak_pct:
            max_peak_pct = pk_pct
    detected = (max_level >= gate_threshold) or (max_peak_pct >= gate_threshold + 12)
    return (detected, max(max_level, max_peak_pct), gate_threshold)


def apply_mic_sensitivity_gain(pcm_bytes: bytes, mic_sensitivity: int) -> bytes:
    sens = normalize_mic_sensitivity(mic_sensitivity, 75)
    sample_count = len(pcm_bytes) // 2
    if sample_count <= 0 or sens <= 55:
        return pcm_bytes
    samples = struct.unpack("<" + "h" * sample_count, pcm_bytes[: sample_count * 2])
    peak = max((abs(s) for s in samples), default=0)
    if peak <= 0 or peak >= 20000:
        return pcm_bytes
    max_gain = 1.0 + ((sens - 55) / 45.0) * 2.5
    safe_cap = 27500.0 / float(peak)
    gain = min(max_gain, safe_cap)
    if gain <= 1.05:
        return pcm_bytes
    scaled = [max(-32768, min(32767, int(round(s * gain)))) for s in samples]
    return struct.pack("<" + "h" * sample_count, *scaled)


def clean_transcript_text(raw: str) -> str:
    cleaned = str(raw or "").strip().strip('"').strip("'").strip()
    if not cleaned or len(cleaned) < 2:
        return ""
    if "[inaudible]" in cleaned.lower():
        return ""
    if re.match(r"^\d{1,2}:\d{2}(:\d{2})?$", cleaned):
        return ""
    return cleaned


def read_pcm_slice_sync(path: str, offset: int) -> tuple:
    if not path or not os.path.exists(path):
        return (b"", offset)
    try:
        with open(path, "rb") as f:
            if offset == 0:
                head = f.read(256)
                if head[:4] == b"RIFF" and len(head) >= 44:
                    idx = head.find(b"data", 12, 256)
                    data_start = (idx + 8) if idx != -1 else 44
                    f.seek(data_start)
                    chunk = f.read()
                    return (chunk, data_start + len(chunk))
                f.seek(0)
                chunk = f.read()
                return (chunk, len(chunk))
            f.seek(offset)
            chunk = f.read()
            return (chunk, offset + len(chunk))
    except Exception:
        return (b"", offset)


def read_file_bytes_sync(path: str) -> bytes:
    if not path or not os.path.exists(path):
        return b""
    try:
        with open(path, "rb") as f:
            return f.read()
    except Exception:
        return b""


def resolve_audio_env(decky_user: str = "") -> dict:
    env = os.environ.copy()
    target_uid = None
    user_name = decky_user or os.environ.get("SUDO_USER", "") or "deck"
    if user_name != "root":
        try:
            target_uid = pwd.getpwnam(user_name).pw_uid
        except Exception:
            target_uid = None

    def _has_audio_sockets(rdir: str) -> bool:
        return os.path.isdir(rdir) and (
            os.path.exists(os.path.join(rdir, "pulse", "native"))
            or os.path.exists(os.path.join(rdir, "pipewire-0"))
        )

    runtime_dir = f"/run/user/{target_uid}" if target_uid is not None else ""
    if not _has_audio_sockets(runtime_dir):
        runtime_dir = ""
        try:
            for entry in sorted(os.listdir("/run/user")):
                if not entry.isdigit() or entry == "0":
                    continue
                cand = os.path.join("/run/user", entry)
                if _has_audio_sockets(cand):
                    runtime_dir = cand
                    target_uid = int(entry)
                    break
        except Exception:
            pass
        if not runtime_dir and os.path.isdir("/run/user/1000"):
            runtime_dir = "/run/user/1000"
            target_uid = 1000

    if runtime_dir and os.path.isdir(runtime_dir):
        env["XDG_RUNTIME_DIR"] = runtime_dir
        env["PIPEWIRE_RUNTIME_DIR"] = runtime_dir
        pulse_sock = os.path.join(runtime_dir, "pulse", "native")
        if os.path.exists(pulse_sock):
            env["PULSE_SERVER"] = f"unix:{pulse_sock}"
        dbus_sock = os.path.join(runtime_dir, "bus")
        if os.path.exists(dbus_sock):
            env["DBUS_SESSION_BUS_ADDRESS"] = f"unix:path={dbus_sock}"

    if target_uid is not None:
        try:
            pw_dir = pwd.getpwuid(target_uid).pw_dir
            for cookie_rel in (".config/pulse/cookie", ".pulse-cookie"):
                cookie_path = os.path.join(pw_dir, cookie_rel)
                if os.path.isfile(cookie_path):
                    env["PULSE_COOKIE"] = cookie_path
                    break
        except Exception:
            pass
    return env
