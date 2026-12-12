"""Loads shared gemini_config.json with resilient built-in fallback defaults."""

import copy
import json
import os
from typing import Any, Dict

_FALLBACK_CONFIG: Dict[str, Any] = {
    "models": {
        "assistant": ["gemini-4-hydrogen", "gemini-3.1-flash-lite"],
        "transcribeRest": ["gemini-3.5-transcribe", "gemini-3.1-flash-lite"],
        "liveWs": "models/gemini-3.5-transcribe-live",
    },
    "timeouts": {
        "totalBudgetSec": 30.0,
        "firstByteTimeoutSec": 9.5,
        "streamCapSec": 16.5,
        "connectTimeoutSec": 3.5,
        "sttPolishCapSec": 2.6,
        "poolIdleTtlSec": 18.0,
        "transientCooldownSec": 15.0,
        "quotaCooldownSec": 180.0,
    },
    "searchGrounding": {
        "maxSources": 3,
    },
    "categories": [
        "Answer",
        "Overview",
        "Lore",
        "Combat",
        "Exploration",
        "Build",
        "Mechanics",
        "Navigation",
        "SteamOS",
        "General",
    ],
    "schemas": {
        "tip": {
            "required": ["title", "tip", "actionCue", "category", "contextScope"],
            "descriptions": {
                "title": "Short 2 to 6 word title directly summarizing the user question.",
                "tip": "Direct, helpful, accurate answer to the exact user question following the active Style and Spoiler Policy.",
                "actionCue": "Brief key takeaway or next action (max 10 words).",
                "category": "One of: Answer, Overview, Lore, Combat, Exploration, Build, Mechanics, Navigation, SteamOS, General.",
                "contextScope": 'Set to "game" if the question is about the active game, or "general" if about SteamOS/hardware, a different game, or general topic.',
                "needsScreen": "Set true ONLY when no screen image is attached yet AND seeing the current screen is required to answer accurately; otherwise false.",
                "needsWebSearch": "Set true ONLY if answering accurately strictly requires live or post-cutoff web info (recent patches, current events, server status, release dates, latest facts); otherwise false.",
            },
        },
        "voiceTip": {
            "required": ["transcript", "title", "tip", "actionCue", "category", "contextScope"],
            "descriptions": {
                "transcript": 'Exact verbatim words spoken by the player in the audio clip, or "[inaudible]" if silent or unclear.',
                "title": "Short 2 to 6 word title directly summarizing the user question.",
                "tip": "Direct, accurate answer to the exact spoken question following the active Style and Spoiler Policy.",
                "actionCue": "Brief key takeaway or next action (max 10 words).",
                "category": "One of: Answer, Overview, Lore, Combat, Exploration, Build, Mechanics, Navigation, SteamOS, General.",
                "contextScope": 'Set to "game" if the question is about the active game, or "general" if about SteamOS/hardware, a different game, or general topic.',
                "needsScreen": "Set true ONLY when no screen image is attached yet AND seeing the current screen is required to answer accurately; otherwise false.",
                "needsWebSearch": "Set true ONLY if answering accurately strictly requires live or post-cutoff web info (recent patches, current events, server status, release dates, latest facts); otherwise false.",
            },
        },
    },
}


def load_gemini_config() -> Dict[str, Any]:
    cfg = copy.deepcopy(_FALLBACK_CONFIG)
    candidate = os.path.join(os.path.dirname(os.path.abspath(__file__)), "gemini_config.json")
    if not os.path.isfile(candidate):
        return cfg
    try:
        with open(candidate, "r", encoding="utf-8") as fh:
            loaded = json.load(fh)
        if not isinstance(loaded, dict):
            return cfg
        for section in ("models", "timeouts", "searchGrounding", "schemas"):
            if isinstance(loaded.get(section), dict):
                cfg[section].update(loaded[section])
        if isinstance(loaded.get("categories"), list) and loaded["categories"]:
            cfg["categories"] = [str(c) for c in loaded["categories"] if str(c).strip()]
    except Exception:
        pass
    return cfg


GEMINI_CONFIG: Dict[str, Any] = load_gemini_config()
