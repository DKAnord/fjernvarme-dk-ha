# Repository Guide (`fjernvarme-dk-ha`)

Danish district heating Home Assistant integration (`domain: kmd_easy_energy`) with 5 backends (`kmd`, `eforsyning`, `wattson`, `verdo`, `webtools`) and 2 bundled Lovelace cards (`custom:kmd-easy-energy-card`, `custom:dansk-forbrug-card`).

## Architecture & Entry Points
- Integration: `custom_components/kmd_easy_energy/` (`capabilities.py`, `api/`, `*_mapping.py`, `coordinator.py`, `sensor.py`, `statistics.py`, `insights.py`, `derived.py`, `tariff.py`, `diagnostics.py`, `util.py`).
- Frontend bundle: `custom_components/kmd_easy_energy/frontend/kmd-easy-energy-card.js` and `dist/kmd-easy-energy-card.js`.
- Tests: `tests/` (pytest) and `tests/js/*.test.js` (Node built-in test runner).

## Hard Invariants
- Keep `custom_components/kmd_easy_energy/frontend/kmd-easy-energy-card.js` and `dist/kmd-easy-energy-card.js` byte-identical.
- Exclude trailing partial days (`IsComplete: false` or `< 10` valid hours) from daily averages and minimums.
- Use `Europe/Copenhagen` for daily/monthly aggregation and UTC for hourly long-term statistics buckets (`kmd_easy_energy:energy_<id>`, strictly lowercase).
- Freeze `copenhagen_today` in unit tests that use fixed calendar-year fixtures so tests stay deterministic across year rollovers.
- Keep `manifest.json` keys ordered with `domain` and `name` first, followed by the remaining keys sorted alphabetically.
- On release bumps, keep `manifest.json`, bundled card version constants, `dist/`, and `CHANGELOG.md` synchronized; never create or push release tags unless explicitly requested.

## Security & Privacy
- Never expose MitID OTP/QR secrets, tokens, cookies, or personal meter/customer identifiers on the HA event bus, recorder, logs, or diagnostics (`TO_REDACT` / `redact_secret`).
- Keep `@websocket_api.require_admin` on admin WebSocket handlers and enforce HTTPS-only outbound requests.
- Never commit private LAN/tailnet IP addresses, local filesystem paths, personal addresses, real meter IDs, or notification webhook URLs.

## Verification & Cloud Setup
- Run the full portable verification gate:
  ```sh
  make check
  ```
  (`js-check`, `cmp -s` bundle parity, `node --test tests/js/*.test.js`, and `TZ=UTC pytest -q` with automatic `ha-pytest` fallback when installed.)
- Syntax check: `python3 -m compileall -q custom_components/kmd_easy_energy`.
- Cloud/CI dependencies (Node 22 + Python 3.14):
  ```sh
  pip install -r requirements-test.txt
  python3 -c 'import json, subprocess, sys; reqs = json.load(open("custom_components/kmd_easy_energy/manifest.json", encoding="utf-8"))["requirements"]; subprocess.check_call([sys.executable, "-m", "pip", "install", *reqs])'
  ```
