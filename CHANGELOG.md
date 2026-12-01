# Changelog

All notable changes, improvements, and refinements to **Deck Assist** are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Planned
- Submit verified plugin PR to `SteamDeckHomebrew/decky-plugin-database` after locking `pnpm-lock.yaml` (pnpm v9) and setting `publish.image` in `plugin.json`.

---

## [1.0.0] - 2026-12-01

### Added
- **Modular Open-Source Architecture**:
  - Split backend into zero-dependency Python 3.11 stdlib modules under `py_modules/deck_assist/` (`gemini_client.py`, `steam_context.py`, `screen_vision.py`, `audio_dsp.py`, `wifi_key_server.py`, `qr_encoder.py`) with `main.py` acting as a clean Decky `Plugin` facade.
  - Split frontend into modular TypeScript/React files (`src/index.tsx`, `src/api.ts`, `src/types.ts`, `src/components/PreferencesGuideModal.tsx`, `src/components/Icons.tsx`, `src/utils/qamScroll.ts`, `src/utils/steamClient.ts`, `src/utils/audio.ts`).
- **Voice-First Gemini Gaming Assistant**:
  - Native SteamOS audio capture (`parecord`, `pw-record`, `arecord`) with Web Audio fallback, real-time RFC 6455 Live WebSocket transcription, fast keep-alive REST fallback, silence trimming, and adjustable Mic Sensitivity & gate threshold.
  - Hedged failover between `gemini-4-hydrogen` and `gemini-3.1-flash-lite` with transient error cooldown tracking.
- **Smart Screen Vision Context (Auto-Peek)**:
  - On-demand 2-stage intent detection: listens to the player's question first, keeps the Quick Access Menu open for general/non-visual questions, and only briefly tucks the menu away when visual screen context is needed—capturing an unobstructed game or unblurred Steam Library frame before reopening.
  - 4-tier SteamOS capture pipeline (DRM/KMS `ffmpeg kmsgrab`, PipeWire GStreamer, Wayland `grim`, X11/XWayland) with automatic luma checks to reject solid-black frames.
- **Steam & Hardware Context Detection**:
  - Reads active Steam title, AppID, playtime, achievements, DLCs, Deck Verified status, Proton version, Rich Presence, controller layout, and live SteamOS telemetry (hardware model, FPS cap, battery %, power draw, APU temperature, fan RPM, free storage).
- **Controller-First QAM UI & Guide Modal**:
  - Interactive `? Guide` modal explaining **Assistant Style**, **Spoiler Guard**, and **Smart Screen Vision** with full D-Pad/joystick focus highlighting and smooth centering.
  - Ephemeral Wi-Fi QR Code Key Receiver for creating & transferring a Gemini API key from a phone or PC browser without hitting Gaming Mode browser restrictions.
- **Repository & Decky Store Readiness**:
  - Added GitHub Actions CI & tagged release workflow (`.github/workflows/release.yml`), issue/PR templates, `CONTRIBUTING.md`, `docs/PRIVACY_AND_SECURITY.md`, `.gitignore`, and `Apache-2.0` `LICENSE`.

### Changed
- Standardized `plugin.json` to production store flags (`"flags": []`, non-root execution) and removed the heavy `google-genai` PyPI dependency in favor of the built-in zero-dependency Python stdlib client.
- Refined **Detected Steam Context** card spacing, typography, and scroll margin above SteamOS's persistent bottom controller bar.
- Tuned **Assistant Response** D-Pad reading scroll to advance roughly half a viewport per tick while keeping unread lines smoothly in view.

### Fixed
- Resolved focus loss and scroll clamping issues in the Quick Access Menu and Preferences Guide modal under D-Pad and analog stick navigation.
- Prevented black-screen captures on Gamescope and SteamOS Library overlays via compositor tier selection, luma validation, and clean Auto-Peek timing.
- Resolved strict TypeScript JSX prop mismatches with `@decky/ui` type definitions so `tsc --noEmit` and Rollup builds pass with zero errors.

### Security
- Switched Gemini REST API authentication from URL query parameters to the `x-goog-api-key` HTTP header.
- Added brute-force PIN lockout (8 failed attempts), `Cache-Control: no-store`, `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, and `Content-Security-Policy` headers to the ephemeral Wi-Fi key receiver.
- Enforced `0600` permissions and atomic writes for local settings storage.
