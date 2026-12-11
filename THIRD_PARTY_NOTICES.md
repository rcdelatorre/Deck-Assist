# Third-Party Software Notices

Deck Assist is licensed under the Apache License 2.0 (see `LICENSE`).

## Python Backend (`main.py`, `py_modules/deck_assist/`)
- Uses **Python 3.11 standard library modules only** at runtime. No external third-party Python packages are bundled or installed.

## Frontend Runtime Dependencies (Bundled into `dist/index.js`)
- **@decky/api** — MIT License (SteamDeckHomebrew / Decky Loader)
- **@decky/ui** — MIT License (SteamDeckHomebrew / Decky Loader)
- **react** & **react-dom** — MIT License (Meta Platforms, Inc. and affiliates; externalized via `SP_REACT` / `SP_REACTDOM` on SteamOS)

## Frontend Build-Time Tooling (Not Distributed in Runtime Plugin)
- **@decky/rollup**, **rollup**, **@rollup/plugin-typescript**, **typescript**, **tslib**, and **@types/react** — MIT / Apache-2.0 licenses.

Each bundled open-source package retains its respective copyright and permission notices.
