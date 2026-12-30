"""Settings persistence (0600 atomic writes), API key masking, temp file cleanup, and Q&A history."""

import copy
import json
import os
import stat
import tempfile
import threading
import time
from typing import Any, Dict, FrozenSet, List, Tuple

from .audio_dsp import gate_threshold_from_sensitivity, normalize_mic_sensitivity
from .config_loader import PROVIDER_IDS, PROVIDER_SPECS, normalize_provider_id
from .prompting import normalize_profile_fields

# BEGIN_DEFAULT_SETTINGS
DEFAULT_SETTINGS: Dict[str, Any] = {
    "mic_sensitivity": 75,
    "voice_activation_mode": "push_to_talk",
    "screen_vision_enabled": True,
    "search_grounding_enabled": True,
    "active_answer_provider": "gemini",
    "last_focused_id": "",
    "account_profile": {
        "gamer_tag": "DeckPlayer",
        "spoiler_policy": "balanced",
        "assistant_style": "concise",
        "custom_context": "Playing on Steam Deck OLED (60fps target, gyro aim enabled).",
    },
}
# END_DEFAULT_SETTINGS

PROVIDER_ENV_VARS: Dict[str, str] = {
    "gemini": "GEMINI_API_KEY",
    "openrouter": "OPENROUTER_API_KEY",
}

WRITABLE_SETTING_KEYS: FrozenSet[str] = frozenset({
    "mic_sensitivity",
    "voice_activation_mode",
    "screen_vision_enabled",
    "search_grounding_enabled",
    "active_answer_provider",
    "last_focused_id",
})

WRITABLE_PROFILE_KEYS: FrozenSet[str] = frozenset({
    "gamer_tag",
    "spoiler_policy",
    "assistant_style",
    "custom_context",
})

VALID_ACTIVATION_MODES: FrozenSet[str] = frozenset({
    "push_to_talk",
    "continuous",
})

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
        self._lock = threading.Lock()
        self._turns: List[Dict[str, str]] = []

    def format_block(self) -> str:
        with self._lock:
            snapshot = list(self._turns[-self._max_turns :])
        if not snapshot:
            return ""
        items: List[str] = []
        for turn in snapshot:
            q = str(turn.get("q") or "")[:140]
            a = str(turn.get("a") or "")[:180]
            g = str(turn.get("game") or "")[:60]
            if q or a:
                prefix = f"[{g}] " if g else ""
                items.append(f'- {prefix}Q: "{q}" -> A: {a}')
        return ("Recent session Q&A (for follow-up context only):\n" + "\n".join(items)) if items else ""

    def record(self, game_title: str, question: str, answer: str, scope: str) -> None:
        entry = {
            "game": str(game_title or "")[:60],
            "q": str(question or "")[:140],
            "a": str(answer or "")[:180],
            "scope": str(scope or "general"),
        }
        with self._lock:
            self._turns.append(entry)
            if len(self._turns) > self._max_turns:
                self._turns = self._turns[-self._max_turns :]

    def clear(self) -> None:
        with self._lock:
            self._turns.clear()


class SettingsStore:
    """Manages plugin settings, multi-provider API key retrieval/masking, and atomic 0600 disk writes."""

    def __init__(self, settings_file: str, logger: Any = None):
        self.settings_file = settings_file
        self._logger = logger
        self._lock = threading.RLock()
        self.data: Dict[str, Any] = copy.deepcopy(DEFAULT_SETTINGS)
        self.data.setdefault("provider_keys", {})

    def _log_warning(self, message: str) -> None:
        if self._logger is not None and hasattr(self._logger, "warning"):
            try:
                self._logger.warning(message)
            except Exception:
                pass

    def _tighten_mode(self, path: str, mode: int, label: str) -> None:
        if os.name != "posix":
            return
        try:
            current_mode = stat.S_IMODE(os.stat(path).st_mode)
            if current_mode != mode:
                os.chmod(path, mode)
        except OSError as exc:
            self._log_warning(f"Unable to enforce {oct(mode)} permissions on {label}: {exc}")

    @staticmethod
    def mask_secret(value: str) -> str:
        if not value:
            return ""
        if len(value) >= 10:
            return f"{value[:4]}••••{value[-4:]}"
        return "Configured"

    def _sync_provider_keys_map(self) -> Dict[str, str]:
        raw_map = self.data.get("provider_keys")
        clean_map: Dict[str, str] = {}
        if isinstance(raw_map, dict):
            for pid in PROVIDER_IDS:
                val = str(raw_map.get(pid) or "").strip()
                if val:
                    clean_map[pid] = val
        legacy_gemini = str(self.data.get("gemini_api_key") or "").strip()
        if legacy_gemini and "gemini" not in clean_map:
            clean_map["gemini"] = legacy_gemini
        if "gemini" in clean_map:
            self.data["gemini_api_key"] = clean_map["gemini"]
        else:
            self.data.pop("gemini_api_key", None)
        self.data["provider_keys"] = clean_map
        return clean_map

    def get_api_key(self, provider: str = "gemini") -> str:
        pid = normalize_provider_id(provider)
        env_name = PROVIDER_ENV_VARS.get(pid, "")
        env_val = os.environ.get(env_name, "").strip() if env_name else ""
        if env_val:
            return env_val
        with self._lock:
            keys_map = self._sync_provider_keys_map()
            return keys_map.get(pid, "")

    def set_provider_key(self, provider: str, raw_key: str) -> str:
        pid = normalize_provider_id(provider)
        clean = str(raw_key or "").strip()
        with self._lock:
            keys_map = self._sync_provider_keys_map()
            if clean:
                keys_map[pid] = clean
                if pid == "gemini":
                    self.data["gemini_api_key"] = clean
            else:
                keys_map.pop(pid, None)
                if pid == "gemini":
                    self.data.pop("gemini_api_key", None)
            self.data["provider_keys"] = keys_map
        return self.mask_secret(clean)

    def clear_provider_key(self, provider: str) -> None:
        pid = normalize_provider_id(provider)
        with self._lock:
            keys_map = self._sync_provider_keys_map()
            keys_map.pop(pid, None)
            if pid == "gemini":
                self.data.pop("gemini_api_key", None)
            self.data["provider_keys"] = keys_map
            if self.get_active_answer_provider() == pid and pid != "gemini":
                self.data["active_answer_provider"] = "gemini"

    def get_active_answer_provider(self) -> str:
        with self._lock:
            raw = self.data.get("active_answer_provider", "gemini")
        return normalize_provider_id(raw)

    def get_effective_answer_provider(self) -> Tuple[str, str]:
        with self._lock:
            selected = self.get_active_answer_provider()
            selected_key = self.get_api_key(selected)
            if selected_key:
                return (selected, selected_key)
            gemini_key = self.get_api_key("gemini")
            return ("gemini", gemini_key)

    def get_mic_sensitivity(self) -> int:
        with self._lock:
            return normalize_mic_sensitivity(self.data.get("mic_sensitivity", 75), 75)

    def get_gate_threshold(self) -> int:
        return gate_threshold_from_sensitivity(self.get_mic_sensitivity())

    def load(self) -> None:
        if not os.path.exists(self.settings_file):
            return
        self._tighten_mode(self.settings_file, 0o600, "settings.json")
        try:
            with open(self.settings_file, "r", encoding="utf-8") as f:
                loaded = json.load(f)
            if isinstance(loaded, dict):
                with self._lock:
                    profile = loaded.pop("account_profile", None)
                    self.data.update(loaded)
                    if isinstance(profile, dict):
                        profile.pop("linked_email", None)
                        self.data["account_profile"].update(profile)
                    normalize_profile_fields(self.data["account_profile"])
                    self.data["mic_sensitivity"] = normalize_mic_sensitivity(
                        self.data.get("mic_sensitivity", 75), 75
                    )
                    mode = str(self.data.get("voice_activation_mode") or "push_to_talk")
                    self.data["voice_activation_mode"] = (
                        mode if mode in VALID_ACTIVATION_MODES else "push_to_talk"
                    )
                    self.data["screen_vision_enabled"] = bool(
                        self.data.get("screen_vision_enabled", True)
                    )
                    self.data["search_grounding_enabled"] = bool(
                        self.data.get("search_grounding_enabled", True)
                    )
                    self.data["active_answer_provider"] = normalize_provider_id(
                        self.data.get("active_answer_provider", "gemini")
                    )
                    self.data["last_focused_id"] = str(self.data.get("last_focused_id") or "")[:64]
                    self._sync_provider_keys_map()
                    for legacy_key in LEGACY_SETTINGS_KEYS:
                        self.data.pop(legacy_key, None)
        except Exception as exc:
            if self._logger is not None:
                self._logger.error(f"Failed loading settings: {exc}")

    def save_disk(self) -> None:
        with self._lock:
            self._sync_provider_keys_map()
            cfg_dir = os.path.dirname(self.settings_file)
            os.makedirs(cfg_dir, mode=0o700, exist_ok=True)
            self._tighten_mode(cfg_dir, 0o700, "settings directory")
            snapshot = copy.deepcopy(self.data)
            fd, tmp_path = tempfile.mkstemp(prefix=".settings_", suffix=".tmp", dir=cfg_dir)
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    json.dump(snapshot, f, indent=2)
                    f.flush()
                    os.fsync(f.fileno())
                self._tighten_mode(tmp_path, 0o600, "temporary settings file")
                os.replace(tmp_path, self.settings_file)
            except Exception:
                try:
                    if os.path.exists(tmp_path):
                        os.unlink(tmp_path)
                except OSError:
                    pass
                raise

    def build_provider_status(self) -> Dict[str, Dict[str, Any]]:
        status: Dict[str, Dict[str, Any]] = {}
        with self._lock:
            for pid in PROVIDER_IDS:
                key = self.get_api_key(pid)
                status[pid] = {
                    "has_key": bool(key),
                    "key_masked": self.mask_secret(key),
                    "label": str(PROVIDER_SPECS[pid].get("label") or pid),
                    "model_display": str(PROVIDER_SPECS[pid].get("modelDisplay") or ""),
                }
        return status

    def public_dict(self) -> Dict[str, Any]:
        with self._lock:
            safe = copy.deepcopy(self.data)
            safe.pop("gemini_api_key", None)
            safe.pop("provider_keys", None)
            gemini_key = self.get_api_key("gemini")
            safe["mic_sensitivity"] = self.get_mic_sensitivity()
            safe["gate_threshold"] = self.get_gate_threshold()
            safe["has_api_key"] = bool(gemini_key)
            safe["key_masked"] = self.mask_secret(gemini_key)
            safe["active_answer_provider"] = self.get_active_answer_provider()
            safe["provider_status"] = self.build_provider_status()
            return safe

    def apply_update(self, updated: Dict[str, Any]) -> Dict[str, Any]:
        with self._lock:
            clean: Dict[str, Any] = {}
            for key in WRITABLE_SETTING_KEYS:
                if key in updated:
                    clean[key] = updated[key]

            if "mic_sensitivity" in clean:
                clean["mic_sensitivity"] = normalize_mic_sensitivity(
                    clean.get("mic_sensitivity"), self.get_mic_sensitivity()
                )
            if "voice_activation_mode" in clean:
                mode = str(clean.get("voice_activation_mode") or "").strip()
                clean["voice_activation_mode"] = (
                    mode if mode in VALID_ACTIVATION_MODES else self.data.get("voice_activation_mode", "push_to_talk")
                )
            if "screen_vision_enabled" in clean:
                clean["screen_vision_enabled"] = bool(clean.get("screen_vision_enabled"))
            if "search_grounding_enabled" in clean:
                clean["search_grounding_enabled"] = bool(clean.get("search_grounding_enabled"))
            if "active_answer_provider" in clean:
                clean["active_answer_provider"] = normalize_provider_id(clean.get("active_answer_provider"))
            if "last_focused_id" in clean:
                clean["last_focused_id"] = str(clean.get("last_focused_id") or "")[:64]

            self.data.update(clean)

            profile = updated.get("account_profile")
            if isinstance(profile, dict):
                filtered_profile = {
                    k: profile[k] for k in WRITABLE_PROFILE_KEYS if k in profile
                }
                if filtered_profile:
                    self.data["account_profile"].update(filtered_profile)
            normalize_profile_fields(self.data["account_profile"])
            self._sync_provider_keys_map()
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
