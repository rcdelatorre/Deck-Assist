<div align="center">

# Deck Assist

**Your voice-first Gemini AI gaming companion right inside the Steam Deck Quick Access Menu (`•••`).**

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
- [First-Time Setup: Connecting Your Free Gemini API Key](#first-time-setup-connecting-your-free-gemini-api-key)
- [How to Use Deck Assist While Gaming](#how-to-use-deck-assist-while-gaming)
- [Customizing Style, Spoilers, Mic & Screen Vision](#customizing-style-spoilers-mic--screen-vision)
- [Troubleshooting & Frequently Asked Questions](#troubleshooting--frequently-asked-questions)
- [Privacy & Security](#privacy--security)
- [For Developers: Building From Source & Decky Store Checklist](#for-developers-building-from-source--decky-store-checklist)
- [Versioning & Changelog](#versioning--changelog)

---

## Key Features

- **Hands-Free Voice Q&A Inside `•••` Menu**: Tap **Ask Gemini by Voice**, speak naturally, see live transcribed words in real time, and tap **Stop & Send**.
- **Smart Screen Vision (Auto-Peek)**: When you ask *"What is this icon?"* or *"How do I beat this boss?"*, Deck Assist detects that visual context is needed, briefly tucks away the Quick Access Menu so it doesn't cover your game or blur your Steam Library, captures one clean frame, and reopens automatically. General questions skip the peek completely.
- **Smart Web Search (100% Free Public APIs)**: Grounds answers with live **Steam Store, Steam News, Steam Concurrent Players, ProtonDB, Wikipedia, and Hacker News** public JSON APIs **only** when a question needs recent patches, prices, player counts, ProtonDB compatibility, or real-world facts—zero search API keys or paid grounding tiers required.
- **Game & Hardware Context Awareness**: Detects running Steam games, non-Steam shortcuts, Proton runtime, achievements, playtime, FPS cap, battery percentage, and APU temperature.
- **Spoiler Guard**: Choose **Strict (No Spoilers)**, **Balanced**, or **Full Walkthrough** so you never get late-game story or boss spoilers unless you want them.
- **Assistant Styles**: Switch between **Concise HUD** (ultra-short 3-second callouts), **Tactical** (dodge timings, counters, builds), and **Lore & Secrets**.
- **Phone QR-Code Wi-Fi Setup**: Steam Gaming Mode's built-in browser blocks Google AI Studio's API key page. Deck Assist spins up a temporary local Wi-Fi web page with a QR code so you can paste your key from your phone or PC in seconds.
- **100% Controller Friendly**: Smart D-Pad and joystick auto-centering keeps every control—including the bottom `Detected Steam Context` card and long reading responses—comfortably visible above SteamOS's persistent bottom bar.
- **Zero Python Dependencies**: Runs completely on SteamOS's built-in Python 3.11 standard library—no extra `pip` installs or fragile native wheels.

---

## Before You Start: What You Need

1. A **Steam Deck** (LCD or OLED) running SteamOS with **[Decky Loader](https://decky.xyz)** already installed.
2. A **free Google Gemini API key** (starts with `AIza...`) from [Google AI Studio](https://aistudio.google.com/app/apikey).
3. Your Steam Deck and phone/PC connected to the **same home Wi-Fi network** (only needed once during initial key setup).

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
   - You should immediately see the **Ask Gemini by Voice** button and **Gemini API Key** section.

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

## First-Time Setup: Connecting Your Free Gemini API Key

> **Why use a phone or PC?**
> Steam Gaming Mode's built-in browser throws a *"Failed to list API keys: permission denied"* error on Google AI Studio. Deck Assist solves this cleanly with a built-in QR code Wi-Fi setup page.

1. Make sure your Steam Deck and your **phone or PC** are on the **same Wi-Fi network**.
2. On your Steam Deck, open **`•••`** → **Decky** → **Deck Assist**.
3. Scroll down to **Gemini API Key** and press **A** on **Wi-Fi Key Setup (QR)**.
   - A QR code and a local Wi-Fi link (e.g., `http://192.168.1.42:54321/?pin=123456`) will appear.
4. On your **phone**:
   - Point your camera at the QR code on your Steam Deck screen and tap the link (or type the URL into your browser).
   - Tap the link on that page to open **[Google AI Studio API Keys](https://aistudio.google.com/app/apikey)** (or **[Cloud Console Credentials](https://console.cloud.google.com/projectselector2/apis/credentials)** if you already have a Google Cloud key—make sure *Generative Language API* is enabled).
   - Sign in with Google, create/copy your `AIza...` key, return to the Deck Assist tab on your phone, paste the key, and tap **Verify & Save to Steam Deck**.
5. Within 1–2 seconds, your Steam Deck will show **Gemini Key Active**, and the temporary Wi-Fi setup server closes automatically.

*(Prefer typing or pasting directly in Desktop Mode? You can also paste your `AIza...` key into the **Gemini API Key** text box right inside the plugin and press **Save & Verify Key**.)*

---

## How to Use Deck Assist While Gaming

1. While playing a game (or browsing SteamOS Home/Library), press **`•••`** → **Decky** → **Deck Assist**.
2. Press **A** on **Ask Gemini by Voice**.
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
| **Mic Sensitivity** | `0% – 100%` (Default: `68%`) | Adjusts the noise gate threshold and soft-voice boost. Raise if you play in a quiet room and speak softly; lower if fan or room noise triggers false speech detection. |
| **Assistant Style** | **Concise HUD** / **Tactical** / **Step-by-Step** / **Build & Numbers** / **Beginner Coach** / **Deck & Controls** / **Lore & Secrets** | Controls answer structure and focus—from 3-second HUD callouts, numbered checklists, and stat math to beginner-friendly coaching, handheld Deck controls, or world lore. Default: `concise`. |
| **Spoiler Guard** | **Strict** / **Balanced** / **Full Walkthrough** | Controls whether late-game boss names, story twists, and endings can be mentioned. Default: `full`. |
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
<summary><strong>3. "Gemini servers are temporarily busy (HTTP 503)" or rate limit (HTTP 429)</strong></summary>

- Deck Assist automatically retries and fails over between Gemini models (`gemini-4-hydrogen` and `gemini-3.1-flash-lite`). Wait 5–10 seconds and ask again if Google's servers are experiencing a brief traffic spike.
- **Note on Smart Web Search**: Smart Web Search uses **100% free, zero-key public JSON APIs** (**Steam Store, Steam News, Steam Concurrent Players, ProtonDB, Wikipedia, and Hacker News**) instead of paid Google Search grounding—so it works seamlessly with free-tier Gemini API keys without consuming extra search quota.

</details>

<details>
<summary><strong>4. Phone cannot open the Wi-Fi QR setup link</strong></summary>

- Confirm your phone is connected to the **exact same Wi-Fi SSID** as your Steam Deck (and not on cellular data or an isolated guest network with AP client isolation enabled).
- If your router blocks device-to-device traffic on LAN, switch to SteamOS Desktop Mode once and paste your `AIza...` key directly into the plugin's **Gemini API Key** input field.

</details>

<details>
<summary><strong>5. Where is my API key stored?</strong></summary>

- Locally on your Steam Deck inside `~/homebrew/settings/deck-assist/settings.json` with restrictive file permissions (`0600`). You can delete it anytime by tapping **Remove Key** inside the plugin.

</details>

---

## Privacy & Security

- **Direct-to-Gemini Architecture**: Your Steam Deck communicates directly with `generativelanguage.googleapis.com` over HTTPS/TLS. There is **no** intermediate third-party cloud server collecting your voice, screenshots, or API key.
- **No Persistent Audio or Screenshots**: Recorded microphone audio is held only for the current question and deleted immediately after processing. Screen snapshots exist only in memory during visual questions and expire after 30 seconds.
- **Hardened Wi-Fi Setup**: The temporary LAN setup server uses a random 6-digit PIN verified with constant-time comparison, locks out automatically after 8 invalid attempts, and shuts itself down on completion or after 5 minutes.

See [docs/PRIVACY_AND_SECURITY.md](./docs/PRIVACY_AND_SECURITY.md) for full details.

---

## Architecture

- **Frontend (`src/`)**: Modular TypeScript + React UI (`"strict": true`, `"noImplicitAny": true`) using `@decky/api` & `@decky/ui`:
  - `src/index.tsx`, `src/api.ts`, `src/types.ts`, `src/state/qamStore.ts` — QAM entry point, Decky RPC bindings, shared types, and navigation/voice state store.
  - `src/hooks/useQamFocusNavigation.ts`, `src/hooks/useVoiceAssistantActions.ts`, `src/hooks/useWebAudioCapture.ts` — D-Pad focus restoration, voice turn lifecycle, and Web Audio capture fallback.
  - `src/components/` (`VoiceControlSection.tsx`, `ResponseCard.tsx`, `ApiKeySection.tsx`, `PreferencesSection.tsx`, `PreferencesGuideModal.tsx`, `SteamContextCard.tsx`, `Icons.tsx`) — Modular QAM panels and controller-navigable guide modal.
  - `src/utils/` (`audio.ts`, `qamScroll.ts`, `steamClient.ts`) — PCM/WAV encoding, smart QAM scroll clamping, and Steam client context extraction.
- **Backend (`main.py` + `py_modules/deck_assist/`)**: Zero-dependency Python 3.11 standard library modules driven by shared `gemini_config.json`:
  - `gemini_client.py`, `http_pool.py`, `live_ws.py`, `prompting.py` & `config_loader.py` — Keep-alive HTTPS REST (`x-goog-api-key` header), RFC 6455 Live WebSocket client & hedged model failover.
  - `qa_pipeline.py`, `voice_session.py`, `search_grounding.py`, `entity_extraction.py`, `public_http.py`, `live_gaming_apis.py`, `open_web_apis.py` & `native_capture.py` — Two-stage Q&A orchestration with Auto-Peek retry, smart live-intent gating, sequel-aware entity extraction & relevance scoring, thread-safe public HTTP/TTL cache & zero-key Steam/ProtonDB/Wikipedia/Hacker News live JSON enrichment, typed `VoiceState` state machine, and native subprocess PCM capture.
  - `settings_store.py` — Atomic `0600` local settings persistence, key masking, and bounded conversation history.
  - `steam_context.py` — Steam library VDF/ACF, non-Steam `shortcuts.vdf`, `/proc` process detection, and `/sys` hardware telemetry.
  - `screen_vision.py` — 4-tier compositor capture (`kmsgrab`, PipeWire GStreamer, Wayland `grim`, X11), black-frame rejection, and visual-intent gating.
  - `audio_dsp.py` — PCM16 WAV framing, silence trimming, speech gate, gain scaling, and PipeWire/Pulse environment resolution.
  - `wifi_key_server.py` & `qr_encoder.py` — Ephemeral PIN-locked LAN key receiver and pure-Python ISO/IEC 18004 QR generator.
- **Automated Tests (`tests/`)**: Zero-dependency Python `unittest` suite (`test_audio_dsp.py`, `test_entity_extraction.py`, `test_gemini_client.py`, `test_live_gaming_apis.py`, `test_open_web_apis.py`, `test_screen_vision.py`, `test_search_grounding.py`, `test_settings_store.py`, `test_steam_context.py`, `test_voice_session.py`, `test_wifi_key_server.py`).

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
