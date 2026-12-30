# Changelog

All notable changes, improvements, and refinements to **Deck Assist** are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Planned
- Complete SteamOS Stable & Beta hardware sign-off and submit verified PR to `SteamDeckHomebrew/decky-plugin-database` with `pnpm-lock.yaml` committed.

---

## [1.1.2] - 2026-12-30

### Security & Hardening
- Retired legacy dual `gemini_api_key` mirroring in `settings_store.py` (one-time migration on load into `provider_keys["gemini"]` as the single source of truth).
- Added explicit plain-HTTP trusted local Wi-Fi notice to the QR receiver card in `ApiKeySection.tsx` and README.
- Called `clear_public_http_pools()` inside `Plugin._unload()` to close pooled public API sockets on shutdown.
- Tracked and cancelled timed-out worker futures in `public_http.collect_futures_with_deadline()` with `get_timed_out_futures_count()` and debug logging.
- Narrowed remaining silent `except Exception:` handlers in `provider_routing.py`, `wifi_key_server.py`, `settings_store.py`, `gemini_client.py`, `voice_session.py`, `http_pool.py`, `screen_vision.py`, and `steam_context.py`, replaced `except BaseException: pass` in `native_capture.py` with `asyncio.CancelledError`-safe teardown, and replaced all 19 empty TypeScript `catch {}` blocks with explicit error handling or rationale comments.
- Guarded GitHub Actions Python test runs with `env -u GEMINI_API_KEY -u OPENROUTER_API_KEY` to mirror clean CI environments.

### Changed & Refactored
- Stopped auto-switching `active_answer_provider` in `main.py:save_and_verify_provider_key()` when saving an OpenRouter key (removing the unlocked direct `self._store.data` write); users now explicitly click the provider toggle to switch.
- Decomposed `native_capture.py` (`_live_ws_stream`, `live_transcribe_loop`, `spawn_native_recorder`) into `_handle_ws_message`, `_send_pcm_slices`, `_pump_pipe_to_ws`, `_pump_file_to_ws`, `_run_rest_fallback_loop`, `_build_recorder_candidates`, and `_probe_recorder_backend` while keeping the same task structure, locks, and buffer caps.
- Decomposed `http_pool.py` by extracting shared `_read_sse_stream()`, `_is_immediate_drop()`, `_execute_keepalive_post()`, and `_parse_openai_json_body()` helpers across Gemini and OpenAI-compatible requests.
- Decomposed `qr_encoder.py:encode_qr_rows()` into pure codeword, function matrix, bit-placement, and mask-selection helpers.
- Decomposed `screen_vision.py` into `_capture_tier_kmsgrab`, `_capture_tier_pipewire`, `_capture_tier_wayland`, and `_capture_tier_x11` and hoisted phrase/token constants out of `should_capture_vision()`.
- Decomposed remaining ≥80-line Python functions in `gemini_client.py` (`_submit_model_call`, `_finish_race_error`), `steam_context.py` (`_resolve_active_title_sync`), `stt_pipeline.py` (`_run_stt_model_attempt`), `live_gaming_apis.py` (`_fetch_merged_news_items`, `_select_news_items`, `_format_news_block`), `wifi_key_server.py` (`_SETUP_CSS`, `_SETUP_SCRIPT`, `_build_setup_steps`, `_read_save_payload`), `qa_pipeline.py` (`_build_text_pass_request`, `_plan_search_gating`, `_build_multimodal_voice_request`), and `voice_assist_runner.py` (`_format_runner_error`, `_resolve_turn_context_and_shot`, `_complete_from_audio`, `_transcribe_assist_multimodal`).
- Hoisted repeated inline style objects in `ResponseCard.tsx` and `ApiKeySection.tsx` into module-level `STYLES` records with identical rendering.
- Extracted voice-assist and transcription routes from `server/geminiService.ts` into `server/geminiVoiceHandlers.ts`.
- Synced `DeckAssist/1.1.2` User-Agent headers across Python and TypeScript clients and updated README test list parity.

### UI/UX
- Added an inline recovery hint in `VoiceControlSection.tsx` when `responseError` is displayed and `canRetryLastVoice` is false.

### Tests
- Added Python backend suites: `test_live_ws.py`, `test_prompting.py`, `test_http_pool.py`, `test_qa_pipeline.py`, `test_voice_assist_runner.py`, and `test_native_capture.py`.
- Added web/server/plugin suites: `tests/steamClient.test.ts`, `tests/voiceHandlers.test.ts`, `tests/geminiRunner.test.ts`, `tests/serverConfig.test.ts`, `tests/liveWsProxy.test.ts`, `tests/providerRouterEdges.test.ts`, `tests/pluginAudio.test.ts`, `tests/qamScroll.test.ts`, `tests/pluginComponents.test.ts` (including `SteamContextCard` and `PreferencesGuideModal`), `tests/pluginHooks.test.ts`, `tests/webSimulatorHooks.test.ts`, and `tests/qrCode.test.ts`.

---

## [1.1.1] - 2026-12-30

### Security
- **Strict Settings Allowlist & Permissions (`settings_store.py`)**:
  - Switched `apply_update()` to explicit `WRITABLE_SETTING_KEYS` / `WRITABLE_PROFILE_KEYS` allowlists so `save_settings` can no longer write raw `gemini_api_key`, `provider_keys`, or unknown fields.
  - Guarded `SettingsStore` and `ConversationHistory` operations with locks, replaced `json.loads(json.dumps(...))` copies with `copy.deepcopy`, and enforced `0700` dir / `0600` file permissions on load and save with warning logs on failure.
- **LAN Wi-Fi Key Setup Hardening (`wifi_key_server.py`, `provider_config.json`)**:
  - Moved setup PIN from URL query string (`/?pin=...`) to URL fragment (`/#pin=...`) with `history.replaceState` cleanup and a manual 6-digit PIN input fallback.
  - Added per-response CSP nonces, `Referrer-Policy: no-referrer`, `Host` and `Origin` header validation, JSON-only `POST /save` (`415`), `400` on malformed `Content-Length`, concurrent connection capping (`8`), `asyncio.CancelledError`-safe shutdown, and config-driven `apiEnableUrl` / `apiEnableLabel`.
- **Express & Bundler Hardening (`server.ts`, `server/security.ts`, `server/pluginBundler.ts`)**:
  - Scoped the `15mb` JSON body limit strictly to audio upload routes (`1mb` for `/api/plugin/bundle`, `100kb` default elsewhere).
  - Updated `getClientIp()` to rely on Express's resolved `req.ip` (`trust proxy: 1`) instead of raw `X-Forwarded-For` first hops.
  - Added a bare-import rejection catch-all inside the `decky-vfs` esbuild plugin while preserving `react/jsx-runtime` support.

### Changed
- Added public `get_active_pcm_path()` and `is_recording()` helpers on `VoiceSessionController` for `main.py`.
- Split `wifi_key_server._handle_http()` into cohesive helpers (`_parse_http_head`, `_render_setup_page`, `_handle_get_setup`, `_handle_post_save`) and replaced `inspect.signature` reflection with explicit callable contracts.
- Narrowed broad exception handlers in `audio_dsp.py`, `config_loader.py` (with warning logs), and `live_ws.py` (replacing `except BaseException` with `asyncio.CancelledError`).
- Replaced all `any` casts in `steamClient.ts` with typed Steam global interfaces and documented intentional optional-store catches.
- Extracted pure PCM/WAV audio helpers from `src/hooks/useAudioSensitivity.ts` into `src/utils/pcmAudio.ts`.
- Upgraded `public_http.py` `TtlCache` to LRU eviction (`OrderedDict`), explicitly rejected URL userinfo (`username`/`password`), and synced `DeckAssist/1.1.1` User-Agents across Python and TypeScript clients.

### UI/UX & Accessibility
- Raised Deck QAM micro-copy floor from `9.5px`/`10px`/`10.5px` to `11px` across `ResponseCard.tsx`, `ApiKeySection.tsx`, `SteamContextCard.tsx`, `PreferencesSection.tsx`, `PreferencesGuideModal.tsx`, and `.da-context-card`.
- Added `aria-live="polite"` on live transcript and thinking status regions, `role="alert"` on response error banners, 2-line wrapping on `contextBannerText`, and `prefers-reduced-motion` support.

### Tests
- Added `test_main.py`, `test_stt_pipeline.py`, `test_qr_encoder.py`, `tests/pluginBundler.test.ts`, and `tests/pcmAudio.test.ts`, plus assertions for `SettingsStore` allowlisting, `wifi_key_server.py` CSP/Host/Origin/415/400/503 controls, LRU & userinfo rejection, and `getClientIp()` anti-spoofing.

---

## [1.1.0] - 2026-12-21

### Changed
- **Modular Backend Refactor (`qa_pipeline.py`, `voice_session.py`, `stt_pipeline.py`, `provider_routing.py`, `voice_assist_runner.py`)**:
  - Split `qa_pipeline.py` into dedicated `stt_pipeline.py` (audio preprocessing, REST STT clip retries, and voice-JSON transcript extraction) and `provider_routing.py` (Answer AI selection and bidirectional **OpenRouter ↔ Gemini** fallback routing), while preserving backward-compatible re-exports in `qa_pipeline.py`.
  - Extracted cold-path turn execution runners (`ask_gemini`, `complete_voice_assist`, `transcribe_and_assist`, and multimodal fallback routing) from `voice_session.py` into `voice_assist_runner.py` with explicit callback/dependency injection—keeping `VoiceSessionController`, `VoiceState`, locks, `get_voice_state()`, and all existing `unittest.mock.patch` targets unchanged.
  - Intentionally left `native_capture.py` and all Steam Deck QAM instant voice-to-UI transcription hot paths untouched for zero regression risk.
  - Registered `provider_routing.py`, `stt_pipeline.py`, and `voice_assist_runner.py` in `pythonBackend.ts`, `deck_assist/__init__.py` (also exporting `sse_parsers`), and `README.md`, and bumped plugin/user-agent/template metadata to `1.1.0`.

### Fixed
- **Provider Fallback Observability & Narrowed Error Handling (`provider_routing.py`, `voice_session.py`, `voice_assist_runner.py`)**:
  - Threaded `decky.logger` through Q&A turns and cold-path runners so OpenRouter ↔ Gemini fallbacks emit explicit warning logs (`[provider] <primary> failed (...); falling back to <fallback>`) and key-lookup exceptions log at debug level.
  - Narrowed silent `except Exception:` blocks in `voice_session.py` (`transcribe_live_preview`, `push_web_live_pcm`, screen snapshot prefetch, and active-game cache prewarm) to specific exception types where appropriate with non-spammy debug logging while preserving graceful SteamOS degradation.

### Tests
- Added `tests/test_provider_routing.py` covering `qa_pipeline.py` re-exports, provider key resolution, Gemini auth-error fallback blocking, fallback warning/status callbacks, combined dual-provider errors, and `stt_pipeline.py` audio gate & transcript extraction helpers.
- Expanded `tests/pluginExport.test.ts` assertions to verify `provider_routing.py`, `stt_pipeline.py`, `voice_assist_runner.py`, `test_provider_routing.py`, and `v1.1.0` metadata alignment.

---

## [1.0.9] - 2026-12-20

### Fixed
- **Vision-First Live Grounding Parity (`entity_extraction.py`, `prompting.py`, `qa_pipeline.py`, `voice_session.py`, `server/entityExtraction.ts`, `server/liveSearchPipeline.ts`, `server/geminiHelpers.ts`, `server/geminiService.ts`)**:
  - Added an optional, sanitized `detectedSubject` field to search-enabled response schemas (`gemini_config.json`, `config_loader.py`, `server/config.ts`, and OpenAI-compatible JSON contracts) so the vision model reports the exact visible game/app title when players ask deictic questions (e.g., *"what is the latest patch for this game?"*, *"is this game released?"*).
  - Deferred Stage-A live search whenever a live/temporal question lacks an explicit named subject and either a screen snapshot is attached or a `needsScreen` peek is about to run—eliminating blind pre-vision lookups against `"this game"` or `"SteamOS Home"` while preserving the single-call Stage-A fast path for direct named queries.
  - Routed Stage-B escalation and multimodal voice fallback through live Steam/ProtonDB/Wikipedia/HN APIs using `detectedSubject` (including a deterministic safety net if the model omits `needsWebSearch=true`), clearing `activeAppId` when the on-screen title differs from the running game and surfacing an unverified-lookup notice when public APIs return no match.

### Changed
- **Code Quality & Maintainability Cleanup (Pass A)**:
  - Extracted pure Gemini and OpenAI-compatible SSE/payload parsing helpers out of `http_pool.py` into `py_modules/deck_assist/sse_parsers.py` (registered in `pythonBackend.ts`).
  - Introduced an internal frozen `_TextPassContext` dataclass in `qa_pipeline.py` to eliminate repetitive 15-argument keyword forwarding across Q&A passes while keeping all public signatures unchanged.
  - Deduplicated request-context parsing and transcript validation across Express routes in `server/geminiService.ts` via `parseAssistRequestContext` and `normalizeAndValidateTranscript`.
  - Removed all `any` event handlers in `PreferencesGuideModal.tsx` with a strictly typed `GuideCard` component, renamed `_CLEAN_FALLBACK_STR` to `_clean_fallback_str` in `entity_extraction.py`, and synced `config_loader.py` `_FALLBACK_CONFIG` `detectedSubject` descriptions with `gemini_config.json`.
- **Cold-Path Maintainability & Parity Cleanup (Pass B — Hot Paths Unchanged)**:
  - Split `ResponseCard.tsx` into local stateless `RecordingView`, `ThinkingView`, and `TipContentView` sub-views while preserving exact refs, focus handlers, and inline styles.
  - Extracted QAM Auto-Peek logic from `useVoiceAssistantActions.ts` into `src/hooks/useScreenPeek.ts` (registered in `frontendModules.ts`) and added shared `applyTipSuccess`/`applyVoiceError` state helpers—leaving the `50ms` live-transcription poll loop and `Promise.all` stop pipeline untouched.
  - Unified duplicated cold-path multimodal fallback routing and `detectedSubject`-aware search escalation inside `voice_session.py` (`_finalize_multimodal_fallback`), closing the trigger-gate parity gap in `transcribe_and_assist`, reusing `_record_error`, and narrowing `wait_for` timeout catches to `asyncio.TimeoutError` without altering live capture or `get_voice_state()` hot paths.
  - Narrowed OS, parsing, subprocess, and socket exception catches across `steam_context.py`, `screen_vision.py`, and `native_capture.py` (e.g., `KeyError`, `JSONDecodeError`, `OSError`, `ValueError`, `TypeError`, `struct.error`, `subprocess.SubprocessError`, `asyncio.TimeoutError`, `ProcessLookupError`) and added non-spammy debug logging via Decky's logger while preserving graceful SteamOS degradation.
- **Human Readability Formatting Pass (Whitespace-Only)**:
  - Added blank-line separation between logical phases, CSS selector blocks, and JSX sections across the densest Python backend and plugin frontend files (`native_capture.py`, `wifi_key_server.py`, `prompting.py`, `http_pool.py`, `qa_pipeline.py`, `voice_session.py`, `index.tsx`, `PreferencesGuideModal.tsx`, `ApiKeySection.tsx`, `PreferencesSection.tsx`, `ResponseCard.tsx`, and `useVoiceAssistantActions.ts`) with zero runtime or style changes.
- **Expanded End-to-End & Edge-Case Test Coverage (Python 61 → 81, Node/TS 33 → 46)**:
  - Added unit and edge-case suites for `sse_parsers.py`, `public_http.py`, `config_loader.py`, `qr_encoder.py`, `server/publicHttp.ts`, and plugin frontend `src/utils/audio.ts`.
  - Added end-to-end Express route tests (`tests/geminiServiceE2e.test.ts`) verifying `/api/health`, `/api/providers/verify`, `/api/gemini/assist`, `/api/gemini/voice-assist`, `/api/gemini/transcribe`, `/api/gemini/transcribe-chunk`, silent-WAV handling, Gemini voice-key enforcement, and OpenRouter vision-first `detectedSubject` live Steam News grounding.
  - Added end-to-end Python voice/context/config/HTTP edge tests covering `transcribe_and_assist` `v1.0.9` `detectedSubject` multimodal fallback parity, `stop_native_voice_capture` live-hint fallback rules, corrupt settings recovery, malformed `shortcuts.vdf`/metadata degradation with debug logging, and `wifi_key_server.py` HTTP error paths (also fixing malformed JSON `POST /save` returning HTTP `400` instead of `500`).
- **Template Export Parity Guard**:
  - Extracted `CHANGELOG.md` from `src/plugin/templates/githubRepo.ts` to standalone `src/plugin/source/CHANGELOG.md` (loaded via `sourceLoader.ts`) and added disk-parity, byte-for-byte content, stray-file/extension, duplicate-path, secret/local-path leak, `includeDist`/`includeRepoFiles` flag-matrix, escaped default-settings injection, release/workflow/glob-prefix alignment, and `sourceLoader` unit checks in `tests/pluginExport.test.ts`.
  - Updated `sourceLoader.ts`'s Node disk fallback walk to skip `__pycache__` directories and `.DS_Store` files before reading file contents.
  - Locked `buildAndDownloadGithubRepoZip` to canonical `DEFAULT_PLUGIN_SETTINGS` (guarded by `tests/pluginExport.test.ts`) so live configurator slider tweaks cannot override `mic_sensitivity: 75` or `README.md` defaults in exported repo zips, and cleared `resolver._shortcuts_cache = None` in `test_steam_context.py` so cache-invalidation tests never depend on CI runner uptime (`time.monotonic()`).

---

## [1.0.8] - 2026-12-15

### Added
- **Multi-Provider Free Vision Answer AI Architecture (`provider_config.json`, `openai_compat_client.py`, `server/openAiCompatClient.ts`, `server/providerRouter.ts`)**:
  - Kept **Google Gemini** as the mandatory Voice STT / baseline assistant while letting users optionally add a permanent, non-expiring, zero-card free-tier vision Answer AI key for **OpenRouter** (`openrouter/free`).
  - Consolidated provider selection and key management into a unified **AI Setup** section with a clean **Gemini / OpenRouter** segmented toggle sharing one status card, **Wi-Fi Key Setup (QR)** (`?provider=...`), password field, and live key verification flow.
  - Locked voice capture with clear UI guidance whenever the required Gemini key is missing—even if an OpenRouter key is saved.
- **Bidirectional OpenRouter ↔ Gemini Fallback & Transparent Attribution (`qa_pipeline.py`, `prompting.py`, `server/providerRouter.ts`, `ResponseCard.tsx`, `QamResponseSection.tsx`)**:
  - Added per-turn bidirectional fallback between **OpenRouter** and **Gemini**: when OpenRouter fails or returns empty after its compatibility retry, Deck Assist falls back automatically to Gemini; when Gemini encounters transient `429`/`503`/timeout failures (excluding Gemini API-key auth errors) and an OpenRouter key is configured, it falls back automatically to OpenRouter.
  - Preserved the user's saved `active_answer_provider` preference on fallback and surfaced both the actual answering provider (`providerLabel`) in the response-card header and a prominent inline amber notice (`fallbackNote`) + live thinking status update whenever fallback occurs. Selecting **OpenRouter** without an OpenRouter key routes cleanly to **Gemini**.

### Changed
- **Steam Deck Identity & Iconography Refresh (`Icons.tsx`, `GeminiGlyph.tsx`, `exportPluginZip.ts`, `VoiceControlSection.tsx`)**:
  - Replaced Gemini-only branding and the 4-point star emblem with a custom Steam Deck handheld + voice waveform mark across QAM UI, store banner, and icon assets.
  - Renamed the primary voice trigger button from **Ask Gemini by Voice** to **Ask Deck Assist by Voice** and updated manifests, simulator copy, and documentation.

### Fixed
- **QAM Segmented Toggle Layout (`ApiKeySection.tsx`, `src/index.tsx`)**:
  - Replaced Valve `.DialogButton` wrappers inside the **AI Setup** provider switcher with `<Focusable noFocusRing={true}>` inside a 50/50 CSS Grid (`.da-provider-track`), eliminating SteamOS `min-width` button clipping, text overlap, and focus ring overflow inside the narrow QAM panel.
- **OpenRouter Empty-Response Hardening (`http_pool.py`, `openai_compat_client.py`, `server/openAiCompatClient.ts`)**:
  - Inspected inline SSE/JSON `choices[0].error`, `message.refusal`, and `content_filter` stop reasons instead of silently ignoring them.
  - Requested `"reasoning": {"effort": "none", "exclude": true}` with `max_tokens: 1400` for `openrouter/free` so reasoning models do not exhaust token budgets on hidden chain-of-thought without emitting final JSON, and automatically stripped `response_format` / `reasoning` on `400`/`422`/empty/refusal compatibility retries.

---

## [1.0.7] - 2026-12-14

### Fixed
- **Plugin vs. Web Preview Grounding Parity & IPv4-First Public API Pooling (`http_pool.py`, `public_http.py`, `live_ws.py`)**:
  - Switched public Steam, ProtonDB, Wikipedia, and Hacker News HTTPS lookups to persistent IPv4-first keep-alive connection pooling sharing the hardened SteamOS CA trust bundle (`get_shared_ssl_context`, `connect_ipv4_first_socket`), eliminating silent TLS/IPv6 failures on Steam Deck Gaming Mode.
  - Added IPv4-first socket dialing to Gemini Live WebSocket STT (`live_ws.py`), reduced transient network failure negative-cache TTL to `6s`, and added secondary REST STT model fallback in `transcribe_audio_clip`.
- **Voice Fallback Search Escalation & Unverified Lookup Disclosure (`qa_pipeline.py`, `voice_session.py`, `prompting.py`, `server/liveSearchPipeline.ts`)**:
  - Escalated multimodal voice fallback answers through live web/gaming API grounding whenever `should_use_web_search` detects a live query (matching the web preview pipeline) with a `16s` search retry budget.
  - Added explicit `searchUnavailable` prompt guardrails and `searchNote` UI disclosure whenever live APIs return empty or are unreachable so Gemini will not present outdated training facts as current.
- **Title Disambiguation, Steam News Recency & Active-Game Isolation (`entity_extraction.py`, `live_gaming_apis.py`, `open_web_apis.py`, `shared/promptGating.ts`)**:
  - Expanded candidate title extraction (`Does ... have`, `Has ... come out`, `price of ...`, `What changed in ...`, `<title> player count`, `deck verified`), blocked Steam spinoff/companion subtitle false positives, and prevented unrelated game queries from falling back to the active Steam AppID or prepending the active title.
  - Penalized >60-day-old `patchnotes` tags in `fetch_steam_news` and added unfiltered `GetNewsForApp` fallback when official announcements are stale, while expanding Stage-A triggers for Deck Verified status, file/install size, and newest heroes/characters.
- **Default Settings & Structured Step Formatting Alignment (`settings_store.py`)**:
  - Aligned plugin default `mic_sensitivity` (`75`) and `spoiler_policy` (`"balanced"`) with the Web Preview simulator presets.

---

## [1.0.6] - 2026-12-13

### Added
- **Four New Assistant Styles (`step_by_step`, `theorycraft`, `beginner`, `deck_tuner`)**:
  - Added **Step-by-Step** (numbered `1 → 2 → 3` quest/puzzle/menu sequences), **Build & Numbers** (stat breakpoints, scaling math, and loadout trade-offs), **Beginner Coach** (plain-language jargon-free guidance), and **Deck & Controls** (Steam Deck button/gyro binds and FPS/TDP/Proton tips) across both backend prompt rules and the QAM/Guide UI.
- **Modular Entity Extraction, Sequel Disambiguation & Cross-Source Scoring (`entity_extraction.py`, `server/entityExtraction.ts`)**:
  - Case-insensitive STT-friendly title extraction preserving sequel digits (`2`, `3`), Roman numerals (`II`–`X`), and title connectors while stripping trailing/leading conversational filler (`"game"`, `"patch"`, `"tell me about"`).
  - Scored Steam Store app disambiguation (`score_steam_store_candidate`) that matches exact sequel numbers and demotes demos, DLCs, soundtracks, and mismatched sequels.
  - Wikipedia title/description/extract relevance verification (`is_wikipedia_title_relevant`) that rejects unrelated fallback articles, anime/TV season pages on video-game queries, and wrong-sequel hits.
  - Automated unit suites (`tests/test_entity_extraction.py`, `tests/entityExtraction.test.ts`).

### Changed
- **Patch-Ranked Steam News & Rich Steam Store Metadata (`live_gaming_apis.py`, `server/liveGamingApis.ts`)**:
  - Upgraded `fetch_steam_news` to inspect `count=12` official `steam_community_announcements`, rank `patchnotes`-tagged and versioned patch announcements ahead of event/lore blogs, strip `{STEAM_CLAN_*}` image macros, retain up to `550` characters on the top patch item (`maxlength=1000`), and return up to 3 chronological items.
  - Expanded Steam `appdetails` retrieval to include `developers`, `publishers`, `genres`, `release_date`, `price_overview`, `metacritic`, and `short_description`.
- **Proactive Patch-Drift Detection, UTC Date Awareness & Cross-Source Escalation (`search_grounding.py`, `prompting.py`, `qa_pipeline.py`, `public_http.py`, `voice_session.py`, `server/liveSearchPipeline.ts`, `server/publicHttp.ts`)**:
  - Added always-on `Current Date (UTC): YYYY-MM-DD` grounding on Pass 1 so Gemini can detect post-cutoff drift proactively on items, crafting recipes, stats, and meta/tier lists while leaving timeless controls and lore lookup-free.
  - Extended Stage-A live search detection for past-tense releases (`"when did ... release"`), general game overviews (`"tell me about ... game"`), developer/publisher credits, official-vs-fan-made checks, and `"tier list"` / `"current meta"` / `"best build right now"` queries.
  - Routed overview queries across **Steam Store + Wikipedia** and Stage-B in-game `needsWebSearch` escalations across **Steam News + Wikipedia** in parallel (skipping active-game Steam News on non-game trivia), and instructed Gemini to disclose honestly when a newer patch exists without specific recipe details.
  - Added query-aware paragraph windowing (`maxlength=4000`) & feed recency headers in Steam News, stale-while-revalidate + negative caching, shared-deadline parallel lookup guards, and speculative active-game cache pre-warming on voice capture start.

---

## [1.0.5] - 2026-12-12

### Added
- **100% Free Zero-Key Public Web & Gaming API Grounding (`live_gaming_apis.py`, `open_web_apis.py`, `search_grounding.py`)**:
  - Replaced paid Google Search Grounding completely with modular, zero-dependency Python 3.11 stdlib lookup modules for **Steam Store Search & App Details** (price, discount, release date, Metacritic), **Steam Official News / Patch Notes**, **Steam Concurrent Player Counts**, **ProtonDB Compatibility Summaries**, **Wikipedia Action Search + REST Summaries** (`en.wikipedia.org`), and conditional **Hacker News Algolia Tech/SteamOS Stories** (`hn.algolia.com`).
  - Enforced strict HTTPS host allowlists, `2.4s` request timeouts, `256KB` response size caps, HTML/BBCode/URL sanitization, and bounded 5-minute TTL caches across both backend and web simulator (`server/liveGamingApis.ts`, `server/openWebApis.ts`, `server/liveSearchPipeline.ts`).
  - Added automated unit tests (`tests/test_live_gaming_apis.py`, `tests/test_open_web_apis.py`) covering routing, sanitization, host allowlists, caching, Stage-A pre-fetch, and Stage-B escalation.

### Changed
- **Single-Call Stage-A Pre-Fetch & Strict Schema Enforcement (`qa_pipeline.py`, `gemini_client.py`, `server/geminiRunner.ts`)**:
  - Removed `google_search` tool declarations and search quota/fallback workarounds so every Gemini call runs cleanly on free-tier API keys with strict `responseSchema` JSON enforcement and zero wasted retries.
  - Stage A now pre-fetches verified Steam/ProtonDB/Wikipedia/Hacker News context before calling Gemini once, while Stage B (`needsWebSearch`) escalates smoothly for subtle real-world or non-obvious queries.

---

## [1.0.4] - 2026-12-12

### Added
- **Smart Web Search (Two-Stage Google Search Grounding)**:
  - Added **Smart Web Search** preference toggle and interactive `? Guide` card explaining when web search runs vs. instant offline answers.
  - Added Stage-A deterministic freshness/live-service gating (excluding local hardware telemetry and Screen Vision queries unless paired with explicit live/patch terms) plus minimal-overhead Stage-B model escalation, balanced JSON extraction when `google_search` replaces `responseSchema`, and compact `· Web` + `Sources:` response attribution.

### Changed
- **Graceful Search Quota Fallback & Cooldown Isolation**:
  - When Google Search Grounding hits a quota limit (`HTTP 429 RESOURCE_EXHAUSTED`) or an unsupported tool response, Deck Assist skips extra Search retries, prevents standard ungrounded models from entering quota cooldown, and falls back seamlessly to an ungrounded response with a clear inline notice (`searchNote`).

---

## [1.0.3] - 2026-12-11

### Changed
- **Modular Open-Source Architecture & Shared Config (`py_modules/deck_assist/`, `src/`)**:
  - Split monolithic `main.py` and `voice_session.py` into single-responsibility stdlib modules (`config_loader.py`, `prompting.py`, `http_pool.py`, `live_ws.py`, `gemini_client.py`, `settings_store.py`, `native_capture.py`, `qa_pipeline.py`, `voice_session.py`) driven directly by `gemini_config.json`.
  - Modularized plugin React frontend (`src/state/qamStore.ts`, `src/hooks/useWebAudioCapture.ts`, `src/hooks/useQamFocusNavigation.ts`, `src/hooks/useVoiceAssistantActions.ts`, `src/components/*`) and enabled strict `"noImplicitAny": true` in `tsconfig.json`.
- **Lifecycle, Security & Store Metadata Hardening**:
  - Tracked and deterministically cancelled background asyncio tasks in `_unload()` and `WifiKeyReceiver.stop()`.
  - Aligned `plugin.json` and `package.json` maintainer metadata (`"author": "rcdelatorre"`), added `"typecheck"` npm script, added `THIRD_PARTY_NOTICES.md`, and added release-tag checks for `assets/store-banner.png`.

### Added
- **Automated Zero-Dependency Backend Test Suite (`tests/`)**:
  - Added Python `unittest` suites covering `audio_dsp`, `gemini_client`, `settings_store`, `voice_session`, `steam_context`, `screen_vision`, and `wifi_key_server`, executed automatically by GitHub Actions CI.

---

## [1.0.2] - 2026-12-03

### Changed
- **SSE Streaming & Timeout Hardening (`py_modules/deck_assist/gemini_client.py`, `main.py`, `server.ts`, `src/App.tsx`)**:
  - Switched Gemini answer generation (`:streamGenerateContent?alt=sse`) and web multimodal voice fallback calls (`generateContentStream`) to incremental SSE streaming with `thought`-part filtering and per-chunk watchdog resets (preventing 10s mid-response read timeouts).
  - Replaced plain HTTPS socket opens with `_FastHTTPSConnection` (IPv4-first dual-stack TCP/TLS connect with `3.5s` connect cap, `TCP_NODELAY`, and `SO_KEEPALIVE`), added non-blocking idle keep-alive socket liveness checks (`18s` pool TTL) with automatic fresh-socket retry on stale pooled drops, and bumped executor concurrency to `12` workers with shared stream cancellation (`abort_event`).
  - Added a `2.6s` post-recording STT polish cap when real-time live transcription already captured words, raised hedged answer budget to `30.0s` (`42.0s` client timeout in web simulator), and improved `format_gemini_error` to separate DNS/Wi-Fi reachability errors from upstream stalls.
- **Consistent Retry Voice & One-Tap Post-Error Recovery (`main.py`, `src/api.ts`, `src/types.ts`, `src/index.tsx`, `src/utils/qamScroll.ts`, `src/hooks/useAudioSensitivity.ts`)**:
  - Made native `reset_native_voice_capture` atomic under `_voice_lock` with `keep_recording_state` (preventing lock gaps and `idle` UI flicker), added `_voice_capture_epoch` isolation across `_live_ws_stream`, `_live_transcribe_loop`, and `_run_rest_preview_snapshot`, and added deterministic `ws_task` cancellation in `_live_transcribe_loop` so discarded live sessions or REST previews cannot bleed into a retried take.
  - Added `retry_last_voice_assist`, `can_retry_last` payload tracking, D-Pad focus tracking (`voice-retry-last`), and the **Retry Last Question** button so failed turns can be retried in one tap without re-speaking.

### Fixed
- **Retry Voice Parity Across Plugin Web Audio & Web Simulator (`src/index.tsx`, `src/hooks/useAudioSensitivity.ts`)**:
  - Fixed the Web Audio `recEpoch` stale-closure bug via `webLiveEpochRef` and serialized `startWebLiveStream()` onto `webLiveChainRef` during `handleResetVoice` (guarded by `resettingVoice`) so post-reset PCM streaming behaves identically to initial voice capture.
  - Aligned the web simulator's **Retry Voice** (`resetRecording`) to tear down and reopen a clean Live WebSocket, SpeechRecognition session, and epoch-guarded `320ms` chunk fallback timer identically to `startRecording`.

---

## [1.0.1] - 2026-12-03

### Changed
- **Real-Time Live Voice Transcription (SteamOS Native & Web Audio)**:
  - Added standby Gemini Live WebSocket session prewarming (`prewarm_live_ws`, 22s TTL) triggered when opening the Quick Access Menu and after finishing a turn, eliminating cold TLS/WebSocket setup delay when tapping **Ask Gemini by Voice**.
  - Switched native pipe capture (`parecord`, unbuffered `stdbuf -o0 pw-cat`, `arecord`) and WebSocket streaming to `20ms` (`640`-byte) frames with explicit `audioStreamEnd` signaling, punctuation-aware transcript joining, and `LivePcmGainSmoother` attack/release envelope scaling.
  - Added `start_web_live_stream` / `push_web_live_pcm` in `main.py` and `encodePcm16Base64` in `src/utils/audio.ts` so even the Web Audio fallback streams `~85ms` 16kHz PCM16 batches over Gemini Live WebSocket.
  - Added non-blocking REST preview assist when Live WebSocket handshake exceeds `1.8s` while preventing duplicate prefix concatenation once Live WS connects.
- **Staggered Model Hedging & Timeout Hardening (`gemini_client.py`, `main.py`, `src/index.tsx`, `server.ts`)**:
  - Added a thread-safe LIFO HTTPS keep-alive connection pool (`_acquire_conn` / `_release_conn`, 45s TTL) plus persistent worker executor and HTTPS prewarming during QAM open, eliminating cold TLS handshakes on voice answers while preserving real-time Live WS transcription untouched.
  - Added adaptive 6-wave `24s` failover across `gemini-4-hydrogen` (`thinkingLevel: LOW`) and `gemini-3.1-flash-lite` (`thinkingLevel: MINIMAL`) with `2.0s` Wave-1 stagger (zero double-billing on healthy `<2s` answers), instant `0ms` switch on `429`/`503`, `10–11.5s` fallback headroom, `180s` quota-model isolation so exhausted models aren't re-polled prematurely, full response-schema descriptions, and markdown fence stripping.
  - Optimized `stopAndSendVoice` to refresh active game telemetry in parallel with Stage 1 and bypass slow STT retries immediately when real-time live transcription already captured the spoken prompt.

### Fixed
- **Critical Plugin Runtime Imports & Live WS Frame Handling (`main.py`, `gemini_client.py`)**:
  - Fixed missing top-level imports (`secrets`, `struct`, `concurrent.futures`, `LivePcmGainSmoother`, `is_transient_error`, `pick_preferred_error`) in `main.py` that raised `NameError` during Live WebSocket handshakes and REST fallback snapshots.
  - Fixed `ws_read_message` to respond immediately to mid-fragment RFC 6455 Ping (`0x9`) frames, handled `turnComplete` interim commits cleanly, and ensured `prepare_web_voice_assist` shuts down active Web Live stream tasks cleanly.
  - Fixed Web Audio capture sample-rate handling, live transcript reconciliation, and `voiceActionEpochRef` race protection in `src/index.tsx`.
- Resolved GitHub Actions `pnpm/action-setup@v4` duplicate version conflict with `package.json` `packageManager`, updated `tsconfig.json` `moduleResolution` to `"bundler"`, and switched CI typechecking to `pnpm exec tsc --noEmit`.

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
