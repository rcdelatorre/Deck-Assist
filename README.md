<div align="center">

# Deck Assist

**Your voice-first AI gaming companion right inside the Steam Deck Quick Access Menu (`•••`).**

[![Decky Loader](https://img.shields.io/badge/Decky%20Loader-API%20v1-38bdf8?style=flat-square)](https://decky.xyz)
[![SteamOS](https://img.shields.io/badge/SteamOS-Gaming%20Mode%20%26%20Desktop-1e293b?style=flat-square)](https://store.steampowered.com/steamos)
[![License](https://img.shields.io/badge/License-Apache%202.0-22c55e?style=flat-square)](./LICENSE)
[![Python](https://img.shields.io/badge/Backend-Zero--Dep%20Python%203.11-f59e0b?style=flat-square)](#architecture)

</div>

---

Deck Assist lets you ask questions out loud with your Steam Deck's built-in microphone while playing any Steam or non-Steam game—without leaving Gaming Mode or typing on an on-screen keyboard.

It automatically understands **what game you are playing**, reads **SteamOS hardware & game telemetry** (playtime, achievements, Proton version, battery, APU temperature, FPS cap), and can even **briefly peek at your screen** only when your question depends on what you're looking at.

---

## Table of Contents

- [Key Features](#key-features)
- [Before You Start: What You Need](#before-you-start-what-you-need)
- [Granular Installation Guide (No Coding Required)](#granular-installation-guide-no-coding-required)
  - [Method 1: Install Directly on Steam Deck (Easiest Manual Install)](#method-1-install-directly-on-steam-deck-easiest-manual-install)
  - [Method 2: Install Using Desktop Mode File Manager](#method-2-install-using-desktop-mode-file-manager)
- [First-Time Setup: Voice Engine Key & Optional Answer AI](#first-time-setup-voice-engine-key--optional-answer-ai)
- [How to Use Deck Assist While Gaming](#how-to-use-deck-assist-while-gaming)
- [Customizing Style, Spoilers, Mic & Screen Vision](#customizing-style-spoilers-mic--screen-vision)
- [Troubleshooting & Frequently Asked Questions](#troubleshooting--frequently-asked-questions)
- [Privacy & Security](#privacy--security)
- [For Developers: Building From Source & Decky Store Checklist](#for-developers-building-from-source--decky-store-checklist)
- [Versioning & Changelog](#versioning--changelog)

---

## Key Features

- **Hands-Free Voice Q&A Inside `•••` Menu**: Tap **Ask Deck Assist by Voice**, speak naturally, see live transcribed words in real time, and tap **Stop & Send**.
- **Voice + Multi-Provider Free Vision Answer AI**: A free **Google Gemini** API key powers voice transcription out of the box (and handles answers automatically). You can optionally add a free-tier vision key for **OpenRouter** (`openrouter/free`) inside **AI Setup** and switch Answer AI providers anytime. When both keys are configured, Deck Assist automatically falls back bidirectionally (**OpenRouter ↔ Gemini**) on transient failures/empty responses and displays an inline notice showing which provider answered (without altering your saved preference).
- **Smart Screen Vision (Auto-Peek)**: When you ask *"What is this icon?"* or *"How do I beat this boss?"*, every supported Answer AI provider supports screen vision: Deck Assist briefly tucks away the Quick Access Menu so it doesn't cover your game or blur your Steam Library, captures one clean frame, and reopens automatically. General questions skip the peek completely.
- **Smart Web Search (100% Free Public APIs)**: Grounds answers with live **Steam Store, Steam News, Steam Concurrent Players, ProtonDB, Wikipedia, and Hacker News** public JSON APIs **only** when a question needs recent patches, prices, player counts, ProtonDB compatibility, or real-world facts—zero search API keys or paid grounding tiers required.
- **Game & Hardware Context Awareness**: Detects running Steam games, non-Steam shortcuts, Proton runtime, achievements, playtime, FPS cap, battery percentage, and APU temperature.
- **Spoiler Guard**: Choose **Strict (No Spoilers)**, **Balanced**, or **Full Walkthrough** so you never get late-game story or boss spoilers unless you want them.
- **Assistant Styles**: Switch between **Concise HUD** (3-second callouts), **Tactical**, **Step-by-Step**, **Build & Numbers**, **Beginner Coach**, **Deck & Controls**, and **Lore & Secrets**.
- **Phone QR-Code Wi-Fi Setup**: Steam Gaming Mode's built-in browser blocks provider API key consoles. Deck Assist spins up a temporary PIN-locked local Wi-Fi web page (plain HTTP on trusted local Wi-Fi only, auto-closing after 5 minutes) with a QR code so you can paste any provider key from your phone or PC in seconds.
- **100% Controller Friendly**: Smart D-Pad and joystick auto-centering keeps every control—including the bottom `Detected Steam Context` card and long reading responses—comfortably visible above SteamOS's persistent bottom bar.
- **Zero Python Dependencies**: Runs completely on SteamOS's built-in Python 3.11 standard library—no extra `pip` installs or fragile native wheels.

---

## Before You Start: What You Need

1. A **Steam Deck** (LCD or OLED) running SteamOS with **[Decky Loader](https://decky.xyz)** already installed.
2. A **free Google Gemini API key** (starts with `AIza...`) from [Google AI Studio](https://aistudio.google.com/app/apikey). **Required** for voice speech-to-text—and works as your complete Voice + Answer assistant on its own.
3. *(Optional)* A free-tier vision-capable Answer AI key if you want another model to answer your transcribed voice questions:

| Provider | Model Used | Free Tier & Screen Vision | Where to Create a Key |
| --- | --- | --- | --- |
| **Google Gemini** *(Voice + Default Answer)* | `gemini-4-hydrogen` / `gemini-3.1-flash-lite` | Free tier · Voice STT + Screen Vision | [aistudio.google.com/app/apikey](https://aistudio.google.com/app/apikey) |
| **OpenRouter** *(Optional Answer AI)* | `openrouter/free` | Free `$0` router · Screen Vision Included | [openrouter.ai/settings/keys](https://openrouter.ai/settings/keys) |

4. Your Steam Deck and phone/PC connected to the **same home Wi-Fi network** (for QR-code key transfer).

---

## Granular Installation Guide (No Coding Required)

### Method 1: Install Directly on Steam Deck (Easiest Manual Install)

Follow every step below in order. You do **not** need a keyboard, mouse, or terminal.

1. **Download the Release Zip**
   - On your Steam Deck (switch to Desktop Mode briefly, or download on a PC and transfer to your Deck's `Downloads` folder), download the latest `deck-assist-vX.Y.Z.zip` from the **Releases** page on GitHub (or export **Download Decky Install .zip** from the configurator).
   - Keep it as a `.zip` file—**do not unzip it**.
2. **Return to Gaming Mode & Enable SteamOS Developer Mode**
   - Press the **STEAM** button on the left side of your Steam Deck.
   - Select **Settings** → **System**.
   - Scroll down and turn **Enable Developer Mode** **ON**.
3. **Enable Decky Loader's Developer Menu**
   - Press the **Quick Access (`•••`)** button on the right side of your Steam Deck.
   - Scroll down to the **Plug icon (Decky)** tab at the bottom.
   - Tap the **Gear icon (Settings)** in the top-right corner of the Decky panel.
   - Under **General**, turn **Developer Mode** **ON**.
   - Close and reopen the **`•••`** menu if needed; a new **Developer** tab will now appear inside Decky Settings.
4. **Install the Plugin Zip**
   - Open **`•••`** → **Decky (Plug icon)** → **Gear icon (Settings)** → **Developer**.
   - Select **Install Plugin from ZIP** (or **Install from URL** if using a direct release zip URL).
   - Browse to your `Downloads` folder and select `deck-assist-vX.Y.Z.zip`.
   - Confirm installation when prompted.
5. **Open Deck Assist**
   - Press **`•••`** → **Decky (Plug icon)** → **Deck Assist**.
   - You should immediately see the **Ask Deck Assist by Voice** button and the unified **AI Setup** section (**Gemini** / **OpenRouter**).

### Method 2: Install Using Desktop Mode File Manager

If you prefer copying the folder manually:

1. Switch to **Desktop Mode** (**STEAM** → **Power** → **Switch to Desktop**).
2. Extract the downloaded `.zip` so you have a folder named `deck-assist` containing `plugin.json`, `main.py`, `py_modules/`, and `dist/index.js`.
3. Open **Dolphin** (file manager) and click the address bar (or enable *Show Hidden Files* with `Ctrl + H`).
4. Navigate to `/home/deck/homebrew/plugins/`.
5. Copy the entire `deck-assist` folder into `/home/deck/homebrew/plugins/deck-assist/`.
   - Double-check that `plugin.json` is directly inside `~/homebrew/plugins/deck-assist/plugin.json` (not nested inside an extra `deck-assist/deck-assist/` folder).
6. Switch back to **Gaming Mode** (double-click *Return to Gaming Mode* on the desktop).
7. Open **`•••`** → **Decky** → **Deck Assist**.

---

## First-Time Setup: Voice Engine Key & Optional Answer AI

> **Why is Gemini required even if I use another Answer AI?**
> Deck Assist is a voice-first assistant. Your **Gemini** key transcribes spoken microphone audio quickly with zero paid add-ons (and answers questions out of the box). If you add a free key for **OpenRouter**, Gemini handles voice input and forwards your question (plus screen vision if needed) to OpenRouter. Voice capture stays locked until your Gemini key is saved.

1. Make sure your Steam Deck and your **phone or PC** are on the **same Wi-Fi network**.
2. On your Steam Deck, open **`•••`** → **Decky** → **Deck Assist**.
3. Under **AI Setup** (with **Gemini** selected), press **A** on **Wi-Fi Key Setup (QR)**.
   - A QR code and a local Wi-Fi link (e.g., `http://192.168.1.42:54321/#pin=123456`) will appear.
4. On your **phone**:
   - Point your camera at the QR code on your Steam Deck screen and tap the link (or type the URL into your browser).
   - Tap the link on that page to open **[Google AI Studio API Keys](https://aistudio.google.com/app/apikey)** (or **[Cloud Console Credentials](https://console.cloud.google.com/projectselector2/apis/credentials)** if you already have a Google Cloud key—make sure *Generative Language API* is enabled).
   - Sign in with Google, create/copy your `AIza...` key, return to the Deck Assist tab on your phone, paste the key, and tap **Verify & Save to Steam Deck**.
5. Within 1–2 seconds, your Steam Deck will show **Gemini Active**, and the temporary Wi-Fi setup server closes automatically.
6. *(Optional)* To answer with **OpenRouter**, switch to the **OpenRouter** tab inside **AI Setup** and follow the identical **Wi-Fi Key Setup (QR)** or password input flow using the OpenRouter link shown in the card.

*(Prefer typing or pasting directly in Desktop Mode? You can also paste any key into the password box inside the plugin and press **Save & Verify Key**.)*

---

## How to Use Deck Assist While Gaming

1. While playing a game (or browsing SteamOS Home/Library), press **`•••`** → **Decky** → **Deck Assist**.
2. Press **A** on **Ask Deck Assist by Voice**.
3. Speak your question into the Steam Deck microphone (you'll see the **mic meter** move and **live words** appear as you talk).
   - Tap **Retry Voice** if you stumbled over a word and want to start the recording over cleanly.
4. Press **A** on **Stop & Send**.
   - If a temporary network drop interrupts a turn, tap **Retry Last Question** to resend your captured question in one tap without re-speaking.
5. If your question asks about something visual on screen (and **Screen Vision Context** is enabled), Deck Assist will briefly tuck the menu aside for ~0.4 seconds to grab a clean screenshot, then reopen automatically with your answer.
6. **Reading Long Answers With the D-Pad**:
   - Press **D-Pad Down** onto the **Assistant Response** box so its blue focus border lights up.
   - Each **D-Pad Down / Up** press scrolls half a screen at a time so you never lose your place while reading!

---

## Customizing Style, Spoilers, Mic & Screen Vision

Open the **Voice & Preferences** section (and tap **? Guide** in the header anytime for an interactive controller-navigable guide):

| Setting | Options / Range | What It Does |
| --- | --- | --- |
| **Mic Sensitivity** | `0% – 100%` (Default: `75%`) | Adjusts the noise gate threshold and soft-voice boost. Raise if you play in a quiet room and speak softly; lower if fan or room noise triggers false speech detection. |
| **Assistant Style** | **Concise HUD** / **Tactical** / **Step-by-Step** / **Build & Numbers** / **Beginner Coach** / **Deck & Controls** / **Lore & Secrets** | Controls answer structure and focus—from 3-second HUD callouts, numbered checklists, and stat math to beginner-friendly coaching, handheld Deck controls, or world lore. Default: `concise`. |
| **Spoiler Guard** | **Strict** / **Balanced** / **Full Walkthrough** | Controls whether late-game boss names, story twists, and endings can be mentioned. Default: `balanced`. |
| **Screen Vision Context** | **On** / **Off** (Default: `On`) | Allows smart on-demand screen peeks only when your question needs visual context (HUD icons, menus, puzzles, unnamed enemies). |
| **Smart Web Search** | **On** / **Off** (Default: `On`) | Enables two-stage live lookups via free public **Steam, ProtonDB, Wikipedia, and Hacker News** JSON APIs only when your question needs patches, prices, compatibility, or real-world facts. Disable for zero extra lookup overhead. |

---

## Troubleshooting & Frequently Asked Questions

<details>
<summary><strong>1. "Audio stayed below your X% sensitivity gate"</strong></summary>

- Speak slightly closer to the top edge of the Steam Deck (where the dual microphones sit) or raise **Mic Sensitivity** in **Voice & Preferences**.
- Make sure SteamOS hasn't muted your microphone under `••• -> Audio` or Desktop Mode sound settings.

</details>

<details>
<summary><strong>2. Screen Vision says it could not capture a live screen frame</strong></summary>

- Some third-party DRM overlays or external display modes restrict KMS/PipeWire framebuffer readback.
- Verify **Screen Vision Context** is **On**, and ensure `ffmpeg` / PipeWire (included on stock SteamOS) are available. Even if frame capture is unavailable on a specific layer, Deck Assist still uses your active game title, achievements, Rich Presence, and SteamOS telemetry.

</details>

<details>
<summary><strong>3. "Gemini / provider servers are temporarily busy (HTTP 503)" or empty response</strong></summary>

- **Automatic Bidirectional Fallback**: If **OpenRouter** returns an empty response or upstream error (after an automatic compatibility retry), Deck Assist falls back to **Gemini** automatically for that answer. Likewise, if **Gemini** hits a transient `429`/`503`/timeout outage and you have an OpenRouter key saved, it falls back to **OpenRouter** (never silently masking an invalid Gemini API key). Every response card displays the answering provider in its context header and shows an inline amber notice whenever fallback occurred, while keeping your saved **AI Setup** toggle untouched. If **OpenRouter** is selected before saving an OpenRouter key, Deck Assist routes directly to **Gemini**.
- When using **Gemini** for answers, Deck Assist also hedges across Gemini models (`gemini-4-hydrogen` and `gemini-3.1-flash-lite`).
- **Note on Smart Web Search**: Smart Web Search uses **100% free, zero-key public JSON APIs** (**Steam Store, Steam News, Steam Concurrent Players, ProtonDB, Wikipedia, and Hacker News**) instead of paid search grounding—so it works seamlessly across every supported provider without consuming search quota.

</details>

<details>
<summary><strong>4. Phone cannot open the Wi-Fi QR setup link</strong></summary>

- Confirm your phone is connected to the **exact same Wi-Fi SSID** as your Steam Deck (and not on cellular data or an isolated guest network with AP client isolation enabled).
- If your router blocks device-to-device traffic on LAN, switch to SteamOS Desktop Mode once and paste your API key directly into the plugin's setup box.

</details>

<details>
<summary><strong>5. Where are my API keys stored?</strong></summary>

- Locally on your Steam Deck inside `~/homebrew/settings/deck-assist/settings.json` with restrictive file permissions (`0600`). You can delete any key anytime by tapping **Remove Gemini Key** or **Remove OpenRouter Key** inside **AI Setup**.

</details>

---

## Privacy & Security

- **Direct-to-Provider Architecture**: Your Steam Deck communicates directly over HTTPS/TLS with your configured provider (`generativelanguage.googleapis.com` for Voice + Gemini answers, and optionally `openrouter.ai` when selected as Answer AI). There is **no** intermediate third-party cloud server collecting your voice, screenshots, or API keys.
- **No Persistent Audio or Screenshots**: Recorded microphone audio is held only for the current question and deleted immediately after processing. Screen snapshots exist only in memory during visual questions and expire after 30 seconds.
- **Hardened Wi-Fi Setup**: The temporary LAN setup server uses a random 6-digit PIN verified with constant-time comparison, locks out automatically after 8 invalid attempts, and shuts itself down on completion or after 5 minutes.

See [docs/PRIVACY_AND_SECURITY.md](./docs/PRIVACY_AND_SECURITY.md) for full details.

---

## Architecture

- **Frontend (`src/`)**: Modular TypeScript + React UI (`"strict": true`, `"noImplicitAny": true`) using `@decky/api` & `@decky/ui`:
  - `src/index.tsx`, `src/api.ts`, `src/types.ts`, `src/state/qamStore.ts` — QAM entry point, Decky RPC bindings, shared provider specs, and navigation/voice state store.
  - `src/hooks/useQamFocusNavigation.ts`, `src/hooks/useScreenPeek.ts`, `src/hooks/useVoiceAssistantActions.ts`, `src/hooks/useWebAudioCapture.ts` — D-Pad focus restoration, QAM Auto-Peek screen capture coordination, voice turn lifecycle, and Web Audio capture fallback.
  - `src/components/` (`VoiceControlSection.tsx`, `ResponseCard.tsx`, `ApiKeySection.tsx`, `PreferencesSection.tsx`, `PreferencesGuideModal.tsx`, `SteamContextCard.tsx`, `Icons.tsx`) — Modular QAM panels and controller-navigable guide modal.
  - `src/utils/` (`audio.ts`, `qamScroll.ts`, `steamClient.ts`, `tipFormatting.ts`) — PCM/WAV encoding, smart QAM scroll clamping, Steam client context extraction, and response block formatting.
- **Backend (`main.py` + `py_modules/deck_assist/`)**: Zero-dependency Python 3.11 standard library modules driven by shared `gemini_config.json` and `provider_config.json`:
  - `gemini_client.py`, `openai_compat_client.py`, `http_pool.py`, `sse_parsers.py`, `live_ws.py`, `prompting.py` & `config_loader.py` — Keep-alive HTTPS REST (`x-goog-api-key` / Bearer headers), OpenAI-compatible SSE client for OpenRouter (`openrouter/free`) with reasoning exclusion, `response_format` retry stripping, and inline error inspection, pure SSE/payload parsers, RFC 6455 Live WebSocket client & hedged model failover.
  - `qa_pipeline.py`, `stt_pipeline.py`, `provider_routing.py`, `voice_assist_runner.py`, `voice_session.py`, `search_grounding.py`, `entity_extraction.py`, `public_http.py`, `live_gaming_apis.py`, `open_web_apis.py` & `native_capture.py` — Two-stage Q&A orchestration with Auto-Peek retry, STT audio preparation, bidirectional **OpenRouter ↔ Gemini** per-turn fallback with warning logs & provider attribution, cold-path turn runners, smart live-intent gating, sequel-aware entity extraction & relevance scoring, thread-safe public HTTP/TTL cache & zero-key Steam/ProtonDB/Wikipedia/Hacker News live JSON enrichment, typed `VoiceState` state machine, and native subprocess PCM capture.
  - `settings_store.py` — Atomic `0600` local multi-provider settings persistence, key masking, and bounded conversation history.
  - `steam_context.py` — Steam library VDF/ACF, non-Steam `shortcuts.vdf`, `/proc` process detection, and `/sys` hardware telemetry.
  - `screen_vision.py` — 4-tier compositor capture (`kmsgrab`, PipeWire GStreamer, Wayland `grim`, X11), black-frame rejection, and visual-intent gating.
  - `audio_dsp.py` — PCM16 WAV framing, silence trimming, speech gate, gain scaling, and PipeWire/Pulse environment resolution.
  - `wifi_key_server.py` & `qr_encoder.py` — Ephemeral PIN-locked LAN key receiver (supporting any configured provider) and pure-Python ISO/IEC 18004 QR generator.
- **Automated Tests (`tests/`)**: Zero-dependency Python `unittest` suite (`test_audio_dsp.py`, `test_entity_extraction.py`, `test_gemini_client.py`, `test_http_pool.py`, `test_live_gaming_apis.py`, `test_live_ws.py`, `test_main.py`, `test_native_capture.py`, `test_openai_compat.py`, `test_open_web_apis.py`, `test_prompting.py`, `test_provider_routing.py`, `test_public_http_and_config.py`, `test_qa_pipeline.py`, `test_qr_encoder.py`, `test_screen_vision.py`, `test_search_grounding.py`, `test_settings_store.py`, `test_sse_parsers.py`, `test_steam_context.py`, `test_stt_pipeline.py`, `test_voice_assist_runner.py`, `test_voice_session.py`, `test_wifi_key_server.py`).

---

## For Developers: Building From Source & Decky Store Checklist

### Local Build & Tests

```bash
# Frontend (requires Node.js >= 18 and pnpm v9)
pnpm install --frozen-lockfile
pnpm run typecheck
pnpm run build

# Backend (Python 3.11+ standard library only)
python -m py_compile main.py py_modules/deck_assist/*.py
python -m unittest discover -s tests -v
```

### `SteamDeckHomebrew/decky-plugin-database` Readiness

- **Reproducible Build & Store Assets**: `pnpm-lock.yaml` (pnpm v9) and `assets/store-banner.png` (referenced by `plugin.json` `publish.image`) are committed on `main`.
- **Licensing & Notices**: Distributed under Apache-2.0 (`LICENSE`) with dependency attributions in `THIRD_PARTY_NOTICES.md`.
- **Production Manifest & Zero Python Deps**: `plugin.json` uses `"flags": []` (non-root execution, debug disabled), `"api_version": 1`, and `"author": "rcdelatorre"`, with pure Python 3.11 stdlib modules under `py_modules/deck_assist/`.
- **Hardware Testing**: Verify voice capture, Auto-Peek screen vision, and QR Wi-Fi key setup on SteamOS **Stable** and **Beta** channels.

---

## Versioning & Changelog

This project follows [Semantic Versioning](https://semver.org/) and documents every enhancement and fix in [CHANGELOG.md](./CHANGELOG.md).
