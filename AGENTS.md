# AGENTS.md

Notes for AI coding agents and contributors working on Amazon Price Tracker.

## What it is
A single-file Python app, `amazon_price_tracker.py` (about 5,800 lines). It imports Amazon orders from Gmail and the Amazon account, scrapes new and used prices, emails alerts on drops, archives items after the return window, and scans CPSC/FDA recalls. Flask + SQLAlchemy + SQLite (WAL), BeautifulSoup, Playwright with a `requests` fallback.

## Run
- `python amazon_price_tracker.py` - dependencies install on first run; dashboard at http://127.0.0.1:8088
- Server mode (Docker/NAS): `APT_SERVER=1`. Other variables: `APT_DATA_DIR` (database, screenshots, sign-in), `APT_PORT`, `APT_HOST`, `APT_PASSWORD` (optional dashboard password), `APT_PUBLIC_URL` (links in alert emails). Health check: `GET /healthz` returns the version.
- Push an Amazon sign-in from another computer: `python amazon_price_tracker.py --connect-amazon <tracker URL> <key>`.

## Layout (all in the one file)
- `APP_VERSION` near the top. The update banner reads GitHub `releases/latest`; the release tag must parse as an integer (tag `V45` means 45).
- `migrate_database()` - adds new columns on startup. When you add a column to a model, add it here too so existing databases upgrade.
- Jinja templates are Python strings: `LAYOUT_TPL`, `INDEX_TPL`, `ARCHIVE_TPL`, `SETTINGS_TPL`, `RECALLS_TPL`.
- Flask routes use `@app.route`; `Flask(static_folder=None)` because the app serves its own `/static` from the data folder.
- `Product.drop_meets(...)` - the alert threshold rule (mode `all` = both % and $, `any` = either). `evaluate_alerts()` applies it; a target price always alerts.
- `is_gift_card_text()` and related helpers keep gift cards and balance reloads untracked.
- `run_cycle()` is one full check pass; `manager_loop()` schedules it. "Check all" runs in the background via threading events.

## Rules for changes
- Keep it a single file with no required build step.
- Never remove existing features when editing a newer file from an older base. Start from the latest released file.
- Do not log or store the user's Amazon password. Only the saved browser session is kept.
- Be gentle with Amazon: randomized intervals, no aggressive parallel scraping.
- After editing, check that the file compiles (`python -m py_compile amazon_price_tracker.py`) and that `/healthz`, `/`, `/archive` and `/settings` return 200 in server mode.
- Use plain hyphens in docs, not em dashes.
