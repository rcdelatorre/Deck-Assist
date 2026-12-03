# Contributing to Deck Assist

Thank you for helping improve **Deck Assist**! Every change—from UI polish to SteamOS compositor fixes—should keep the plugin **easy to understand**, **zero-dependency on Python**, and **100% ready for Decky Store verification**.

## Code Organization

- **Frontend (`src/`)**:
  - Keep components, API bindings, and utilities separated by responsibility (`src/components/`, `src/utils/`, `src/api.ts`, `src/types.ts`).
  - Test strict TypeScript compilation before committing (`npx tsc --noEmit && pnpm run build`).
- **Backend (`main.py` + `py_modules/deck_assist/`)**:
  - Use **Python 3.11 standard library modules only** so SteamOS users never need external `pip` packages or compiled architecture-specific wheels.
  - Keep `plugin.json` `flags` empty (`[]`)—never request `root` unless strictly unavoidable.

## Documentation & Versioning Workflow (Required for Every Change)

To keep GitHub history clean and accessible to non-technical users:

1. **Update `CHANGELOG.md`**:
   - Add your change under `## [Unreleased]` using `Added`, `Changed`, `Fixed`, or `Security`.
   - Write clear, user-facing descriptions explaining *what improved* and *why* (avoid cryptic one-word commits).
2. **Update `README.md` if User Behavior Changed**:
   - Update setup steps, controls, settings descriptions, or FAQ entries whenever UI options or flows change.
3. **Releasing a New Version**:
   - Bump `"version"` in `package.json` following Semantic Versioning (`MAJOR.MINOR.PATCH`).
   - Move items from `[Unreleased]` in `CHANGELOG.md` into a new dated `## [X.Y.Z] - YYYY-MM-DD` heading.
   - Commit and push a matching git tag:
     ```bash
     git tag v1.0.2
     git push origin main --tags
     ```
   - Pushing a `v*` tag automatically triggers `.github/workflows/release.yml` to validate, build `dist/index.js`, package `deck-assist-v1.0.2.zip`, and publish the GitHub Release.
