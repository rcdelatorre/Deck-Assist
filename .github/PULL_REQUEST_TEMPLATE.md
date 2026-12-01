## Summary
<!-- Describe what changed and why. -->

## Checklist
- [ ] Updated `CHANGELOG.md` under `## [Unreleased]`
- [ ] Updated `README.md` if user setup, controls, or settings changed
- [ ] Verified TypeScript build (`npx tsc --noEmit && pnpm run build`)
- [ ] Verified Python compilation (`python3 -m py_compile main.py py_modules/deck_assist/*.py`)
- [ ] Confirmed `plugin.json` keeps `"flags": []` and zero third-party Python dependencies
