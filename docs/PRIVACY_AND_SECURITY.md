# Privacy & Security Architecture

Deck Assist is designed so Steam Deck owners remain in complete control of their credentials, audio, and screen context.

## 1. Local Credential Storage
- Your Gemini Voice API key and optional **OpenRouter** Answer AI provider key are stored locally on your Steam Deck at `~/homebrew/settings/deck-assist/settings.json` using atomic temporary writes and `0600` owner-only file permissions.
- Keys are never returned in plaintext to the UI (only a masked preview such as `AIza••••wxyz`) and are sent exclusively via TLS headers (`x-goog-api-key` for Gemini, `Authorization: Bearer` for OpenRouter).
- Removing a key deletes it from `settings.json` immediately.

## 2. Direct-to-Provider Communication
- Voice transcription calls go directly from your Steam Deck to `https://generativelanguage.googleapis.com` over TLS.
- Question answering calls go directly from your Steam Deck to whichever Answer AI provider you selected (`generativelanguage.googleapis.com` or `openrouter.ai`), verified against strict host allowlists. If both keys are saved and a transient outage occurs, Deck Assist can automatically fall back over TLS between `openrouter.ai` and `generativelanguage.googleapis.com` (skipping fallback to OpenRouter if Gemini authentication fails) and explicitly labels the answering provider on the response card.
- No intermediate analytics, telemetry, or third-party proxy servers are used.

## 3. Ephemeral Voice, Screen Vision & Web Search Handling
- **Voice Audio**: Captured temporarily during an active recording, trimmed/normalized in memory, sent to Gemini for transcription/answering, and deleted immediately afterward.
- **Screen Vision**: Only triggers when enabled **and** when your question requires visual context (unless disabled in preferences). Captured frames live briefly in memory (max 30 seconds TTL) and are discarded as soon as the response completes.
- **Smart Web Search (Free Public JSON APIs Only)**: Only queries live external sources when **Smart Web Search** is enabled **and** your question requires live or post-cutoff information (patches, server status, prices, ProtonDB compatibility, or real-world/tech facts). Uses only public, credential-free HTTPS endpoints on `store.steampowered.com`, `api.steampowered.com`, `www.protondb.com`, `en.wikipedia.org`, and `hn.algolia.com` with strict timeouts, size caps, and HTML/URL stripping—never paid search trackers or user-identifying queries. Disabling the toggle prevents any external web lookups or prompt hints.

## 4. Ephemeral Wi-Fi Key Setup Server
- Only runs while **Wi-Fi Key Setup (QR)** is active.
- Protected by a cryptographically random 6-digit PIN verified with `hmac.compare_digest`.
- Locks out and shuts down automatically after **8 invalid PIN attempts**, upon saving a verified key, or after a **5-minute** timeout.
- Serves responses with `Cache-Control: no-store`, `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, and a strict `Content-Security-Policy`.
