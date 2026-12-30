"""Loads shared gemini_config.json with resilient built-in fallback defaults."""

import copy
import json
import logging
import os
from typing import Any, Dict

_LOG = logging.getLogger(__name__)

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
                "detectedSubject": 'Exact game or app title visible in the attached screen image when the player asks about it without naming it (e.g. "Stardew Valley", "Attack on Titan 3"); otherwise empty string "".',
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
                "detectedSubject": 'Exact game or app title visible in the attached screen image when the player asks about it without naming it (e.g. "Stardew Valley", "Attack on Titan 3"); otherwise empty string "".',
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
    except (OSError, json.JSONDecodeError, ValueError, TypeError) as exc:
        _LOG.warning("Failed reading gemini_config.json, using fallback defaults: %s", exc)
    return cfg


_FALLBACK_PROVIDER_CONFIG: Dict[str, Any] = {
    "defaultAnswerProvider": "gemini",
    "answerProviderOrder": ["gemini", "openrouter"],
    "providers": {
        "gemini": {
            "id": "gemini",
            "label": "Google Gemini",
            "shortLabel": "Gemini",
            "model": "gemini-4-hydrogen",
            "modelDisplay": "Gemini Flash",
            "apiType": "gemini",
            "host": "generativelanguage.googleapis.com",
            "verifyPath": "/v1beta/models?pageSize=1",
            "chatPath": "",
            "extraHeaders": {},
            "keyPrefix": "AIza",
            "placeholder": "AIza...",
            "minKeyLength": 20,
            "docsUrl": "https://aistudio.google.com/app/apikey",
            "docsLabel": "aistudio.google.com/app/apikey",
            "altDocsUrl": "https://console.cloud.google.com/projectselector2/apis/credentials",
            "altDocsLabel": "Cloud Console Project Credentials",
            "apiEnableUrl": "https://console.cloud.google.com/apis/library/generativelanguage.googleapis.com",
            "apiEnableLabel": "Generative Language API",
            "freeTierNote": "Free tier · Voice STT + Screen Vision",
            "setupInstructions": "Create a free Google Gemini API key on a phone, PC, or Desktop browser at AI Studio or Cloud Console (Gaming Mode blocks Google AI Studio).",
            "supportsVoice": True,
            "supportsVision": True,
        },
        "openrouter": {
            "id": "openrouter",
            "label": "OpenRouter",
            "shortLabel": "OpenRouter",
            "model": "openrouter/free",
            "modelDisplay": "OpenRouter Free Vision",
            "apiType": "openai_compat",
            "host": "openrouter.ai",
            "verifyPath": "/api/v1/key",
            "chatPath": "/api/v1/chat/completions",
            "extraHeaders": {
                "HTTP-Referer": "https://github.com/rcdelatorre/Deck-Assist",
                "X-Title": "Deck Assist",
            },
            "keyPrefix": "sk-or-",
            "placeholder": "sk-or-...",
            "minKeyLength": 20,
            "docsUrl": "https://openrouter.ai/settings/keys",
            "docsLabel": "openrouter.ai/settings/keys",
            "altDocsUrl": "",
            "altDocsLabel": "",
            "apiEnableUrl": "",
            "apiEnableLabel": "",
            "freeTierNote": "Free tier ($0 router) · Screen Vision Included",
            "setupInstructions": "Open OpenRouter Keys on a phone or PC, create an API key ($0 free router works without a card), and paste your sk-or-... key.",
            "supportsVoice": False,
            "supportsVision": True,
        },
    },
}


def load_provider_config() -> Dict[str, Any]:
    cfg = copy.deepcopy(_FALLBACK_PROVIDER_CONFIG)
    candidate = os.path.join(os.path.dirname(os.path.abspath(__file__)), "provider_config.json")
    if not os.path.isfile(candidate):
        return cfg
    try:
        with open(candidate, "r", encoding="utf-8") as fh:
            loaded = json.load(fh)
        if not isinstance(loaded, dict):
            return cfg
        if isinstance(loaded.get("defaultAnswerProvider"), str) and loaded["defaultAnswerProvider"] in cfg["providers"]:
            cfg["defaultAnswerProvider"] = loaded["defaultAnswerProvider"]
        if isinstance(loaded.get("answerProviderOrder"), list):
            order = [str(p) for p in loaded["answerProviderOrder"] if str(p) in cfg["providers"]]
            if order:
                cfg["answerProviderOrder"] = order
        if isinstance(loaded.get("providers"), dict):
            for pid, pspec in loaded["providers"].items():
                if pid in cfg["providers"] and isinstance(pspec, dict):
                    cfg["providers"][pid].update(pspec)
    except (OSError, json.JSONDecodeError, ValueError, TypeError) as exc:
        _LOG.warning("Failed reading provider_config.json, using fallback defaults: %s", exc)
    return cfg


GEMINI_CONFIG: Dict[str, Any] = load_gemini_config()
PROVIDER_CONFIG: Dict[str, Any] = load_provider_config()
PROVIDER_IDS: tuple = tuple(PROVIDER_CONFIG["answerProviderOrder"])
PROVIDER_SPECS: Dict[str, Dict[str, Any]] = PROVIDER_CONFIG["providers"]
ALLOWED_PROVIDER_HOSTS: frozenset = frozenset(
    str(spec.get("host") or "") for spec in PROVIDER_SPECS.values() if spec.get("host")
)


def normalize_provider_id(provider: Any) -> str:
    clean = str(provider or "").strip().lower()
    if clean in PROVIDER_SPECS:
        return clean
    return str(PROVIDER_CONFIG.get("defaultAnswerProvider") or "gemini")


def get_provider_spec(provider: Any) -> Dict[str, Any]:
    return PROVIDER_SPECS[normalize_provider_id(provider)]

