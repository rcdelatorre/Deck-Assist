"""Settings persistence (0600 atomic writes), API key masking, temp file cleanup, and Q&A history."""

import json
import os
import tempfile
import threading
import time
from typing import Any, Dict, List, Optional

from .audio_dsp import gate_threshold_from_sensitivity, normalize_mic_sensitivity
from .prompting import normalize_profile_fields

# BEGIN_DEFAULT_SETTINGS
DEFAULT_SETTINGS: Dict[str, Any] = {
    "mic_sensitivity": 68,
    "voice_activation_mode": "push_to_talk",
    "screen_vision_enabled": True,
    "search_grounding_enabled": True,
    "last_focused_id": "",
    "account_profile": {
        "gamer_tag": "DeckPlayer",
        "spoiler_policy": "full",
        "assistant_style": "concise",
        "custom_context": "Playing on Steam Deck OLED (60fps target, gyro aim enabled).",
    },
}
# END_DEFAULT_SETTINGS

LEGACY_SETTINGS_KEYS = (
    "voice_trigger_binding",
    "overlay_enabled",
    "auto_tips_enabled",
    "auto_tip_interval_sec",
    "dialog_toggle_binding",
    "trackpad_sensitivity",
    "tts_enabled",
    "tts_voice",
    "companion_url",
    "companion_id_token",
    "companion_refresh_token",
    "google_oauth_access_token",
    "google_refresh_token",
    "google_oauth_client_id",
    "google_oauth_client_secret",
    "google_token_expires_at",
)


class ConversationHistory:
    """Bounded 4-turn rolling Q&A context window."""

    def __init__(self, max_turns: int = 4):
        self._max_turns = max(1, int(max_turns))
        self._turns: List[Dict[str, str]] = []

    def format_block(self) -> str:
        if not self._turns:
            return ""
        items: List[str] = []
        for turn in self._turns[-self._max_turns :]:
            q = str(turn.get("q") or "")[:140]
            a = str(turn.get("a") or "")[:180]
            g = str(turn.get("game") or "")[:60]
            if q or a:
                prefix = f"[{g}] " if g else ""
                items.append(f'- {prefix}Q: "{q}" -> A: {a}')
        return ("Recent session Q&A (for follow-up context only):\n" + "\n".join(items)) if items else ""

    def record(self, game_title: str, question: str, answer: str, scope: str) -> None:
        self._turns.append({
            "game": str(game_title or "")[:60],
            "q": str(question or "")[:140],
            "a": str(answer or "")[:180],
            "scope": str(scope or "general"),
        })
        if len(self._turns) > self._max_turns:
            self._turns = self._turns[-self._max_turns :]

    def clear(self) -> None:
        self._turns.clear()


class SettingsStore:
    """Manages plugin settings, API key retrieval/masking, and atomic 0600 disk writes."""

    def __init__(self, settings_file: str, logger: Any = None):
        self.settings_file = settings_file
        self._logger = logger
        self._lock = threading.Lock()
        self.data: Dict[str, Any] = json.loads(json.dumps(DEFAULT_SETTINGS))

    @staticmethod
    def mask_secret(value: str) -> str:
        if not value:
            return ""
        if len(value) >= 10:
            return f"{value[:4]}••••{value[-4:]}"
        return "Configured"

    def get_api_key(self) -> str:
        return (
            os.environ.get("GEMINI_API_KEY", "").strip()
            or str(self.data.get("gemini_api_key", "")).strip()
        )

    def get_mic_sensitivity(self) -> int:
        return normalize_mic_sensitivity(self.data.get("mic_sensitivity", 75), 75)

    def get_gate_threshold(self) -> int:
        return gate_threshold_from_sensitivity(self.get_mic_sensitivity())

    def load(self) -> None:
        if not os.path.exists(self.settings_file):
            return
        try:
            with open(self.settings_file, "r", encoding="utf-8") as f:
                loaded = json.load(f)
            if isinstance(loaded, dict):
                profile = loaded.pop("account_profile", None)
                self.data.update(loaded)
                if isinstance(profile, dict):
                    profile.pop("linked_email", None)
                    self.data["account_profile"].update(profile)
                normalize_profile_fields(self.data["account_profile"])
                self.data["mic_sensitivity"] = normalize_mic_sensitivity(
                    self.data.get("mic_sensitivity", 75), 75
                )
                self.data["screen_vision_enabled"] = bool(
                    self.data.get("screen_vision_enabled", True)
                )
                self.data["search_grounding_enabled"] = bool(
                    self.data.get("search_grounding_enabled", True)
                )
                self.data["last_focused_id"] = str(self.data.get("last_focused_id") or "")[:64]
                for legacy_key in LEGACY_SETTINGS_KEYS:
                    self.data.pop(legacy_key, None)
        except Exception as exc:
            if self._logger is not None:
                self._logger.error(f"Failed loading settings: {exc}")

    def save_disk(self) -> None:
        with self._lock:
            cfg_dir = os.path.dirname(self.settings_file)
            os.makedirs(cfg_dir, exist_ok=True)
            snapshot = json.loads(json.dumps(self.data))
            fd, tmp_path = tempfile.mkstemp(prefix=".settings_", suffix=".tmp", dir=cfg_dir)
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    json.dump(snapshot, f, indent=2)
                    f.flush()
                    os.fsync(f.fileno())
                try:
                    os.chmod(tmp_path, 0o600)
                except OSError:
                    pass
                os.replace(tmp_path, self.settings_file)
            except Exception:
                try:
                    if os.path.exists(tmp_path):
                        os.unlink(tmp_path)
                except OSError:
                    pass
                raise

    def public_dict(self) -> Dict[str, Any]:
        safe = json.loads(json.dumps(self.data))
        safe.pop("gemini_api_key", None)
        api_key = self.get_api_key()
        safe["mic_sensitivity"] = self.get_mic_sensitivity()
        safe["gate_threshold"] = self.get_gate_threshold()
        safe["has_api_key"] = bool(api_key)
        safe["key_masked"] = self.mask_secret(api_key)
        return safe

    def apply_update(self, updated: Dict[str, Any]) -> Dict[str, Any]:
        clean = dict(updated)
        for ro_key in ("has_api_key", "key_masked", "gate_threshold", "voice_trigger_binding"):
            clean.pop(ro_key, None)
        if "gemini_api_key" in clean:
            cand_key = str(clean.get("gemini_api_key") or "").strip()
            if not cand_key:
                clean.pop("gemini_api_key", None)
        profile = clean.pop("account_profile", None)
        if "mic_sensitivity" in clean:
            clean["mic_sensitivity"] = normalize_mic_sensitivity(
                clean.get("mic_sensitivity"), self.get_mic_sensitivity()
            )
        if "screen_vision_enabled" in clean:
            clean["screen_vision_enabled"] = bool(clean.get("screen_vision_enabled"))
        if "search_grounding_enabled" in clean:
            clean["search_grounding_enabled"] = bool(clean.get("search_grounding_enabled"))
        if "last_focused_id" in clean:
            clean["last_focused_id"] = str(clean.get("last_focused_id") or "")[:64]
        self.data.update(clean)
        if isinstance(profile, dict):
            self.data["account_profile"].update(profile)
        normalize_profile_fields(self.data["account_profile"])
        return self.public_dict()

    def sweep_stale_temp_files(self, max_age_sec: float = 300.0, active_pcm_path: str = "") -> None:
        now = time.time()
        tmp_dir = tempfile.gettempdir()
        try:
            for entry in os.listdir(tmp_dir):
                if entry.startswith("deck_assist_") and (entry.endswith(".pcm") or entry.endswith(".wav")):
                    full = os.path.join(tmp_dir, entry)
                    if active_pcm_path and full == active_pcm_path:
                        continue
                    try:
                        if max_age_sec <= 0 or (now - os.path.getmtime(full)) >= max_age_sec:
                            os.unlink(full)
                    except OSError:
                        pass
        except OSError:
            pass
        cfg_dir = os.path.dirname(self.settings_file)
        if cfg_dir and os.path.isdir(cfg_dir):
            try:
                for entry in os.listdir(cfg_dir):
                    if entry.startswith(".settings_") and entry.endswith(".tmp"):
                        full = os.path.join(cfg_dir, entry)
                        try:
                            if max_age_sec <= 0 or (now - os.path.getmtime(full)) >= min(max_age_sec, 60.0):
                                os.unlink(full)
                        except OSError:
                            pass
            except OSError:
                pass
