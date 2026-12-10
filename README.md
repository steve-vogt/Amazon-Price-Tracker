# Amazon Price Tracker

A free, self-hosted **Amazon price tracker** that works from the orders you already placed. It reads your Amazon order emails in Gmail, watches the price of everything you bought while you can still return it, and sends you an **email alert when the price drops** - new or used - so you can return and rebuy, or ask for a price adjustment.

Website: https://steve-vogt.github.io/Amazon-Price-Tracker/ - Independent project, not affiliated with or endorsed by Amazon.

**Latest: v45** - gift cards are no longer tracked, a "% AND $" alert rule, a background "Check all", and a redesigned dashboard. See [What's new in v45](#whats-new-in-v45).

![Dashboard](docs/dashboard.png)

## What It Does

- **Finds your orders automatically** - reads your Amazon order emails in Gmail and, once you connect your Amazon account, your Your Orders page (Amazon's emails no longer list the items)
- **Tracks new and used prices** - checks the buy box and every seller's new and used offers, with the used condition (Like New, Very Good...)
- **Knows your return deadline** - reads Amazon's "Return by" date from the order page and archives items when the window closes
- **Email alerts** - when a price drops past your rules, with what you paid, the new price and the return deadline
- **Simple alert rules** - per item or global: % drop, $ drop and target price. Choose whether an item needs **both** the % and the $ (e.g. at least 10% AND at least $5) or **either**
- **Skips gift cards and balance reloads** - their pages list amounts ($25, $50...), not a price, so they're never tracked or alerted on
- **Recall monitoring** - checks CPSC and FDA recall databases for everything you've bought
- **Daily brief (optional)** - one email listing what's cheaper than you paid and which return windows close soon
- **Screenshots** - captures the product and offers pages with each check (Playwright)
- **Runs quietly** - system tray app on Windows, optional start at login; or server mode on a NAS/Docker
- **Update banner** - the dashboard tells you when a newer release is out

## What's new in v45

- **Gift cards and balance reloads are no longer tracked.** A $200 reload used to show as an 87% "drop" because the gift card page lists $25. They're now skipped at import, detected on the page, and any already tracked move to the Archive. Restore one from the Archive if it was flagged by mistake.
- **"% AND $" alert rule.** Under Settings > Global Alert Thresholds, choose "Alert only when BOTH are met" (default) or "Either". With 10% and $5, a $10 item dropping $1 no longer emails you.
- **Check all now runs in the background** and sends alerts, instead of keeping the page loading for every item.
- **New dashboard:** light theme (dark mode still on the toggle), product photos, You paid / New / Used side by side, a price chart, and "Cheaper now" and "Potential savings" totals.
- **Upgrading:** quit the tracker, replace `amazon_price_tracker.py` with the new one (in your install folder - for the Windows installer that's `%LOCALAPPDATA%\AmazonPriceTracker`), and start it again. Your items and settings carry over.

## Quick Start

### Windows (Python script - recommended)

1. Make sure [Python 3](https://www.python.org/downloads/) is installed (check "Add to PATH" during install)
2. Download `amazon_price_tracker.py` from the [latest release](https://github.com/steve-vogt/Amazon-Price-Tracker/releases/latest)
3. Double-click it - all dependencies install automatically on first run
4. The app appears in your **system tray** and your browser opens to the dashboard

First launch takes 1-2 minutes to set up Playwright (screenshot support). After that it starts instantly.

### Windows (EXE)

The latest release ships the Python script. A standalone `AmazonPriceTracker.exe` appears on a release only when one has been built - see [BUILD_GUIDE.md](BUILD_GUIDE.md) to build your own.

### Mac

1. Download `amazon_price_tracker.py` and `run_mac.command`
2. Open Terminal and run: `chmod +x run_mac.command`
3. Double-click `run_mac.command` in Finder

## Setup (First Time)

Once the dashboard opens:

1. Click **Connect Amazon** on the dashboard. A browser window opens - sign in to Amazon and tick "Keep me signed in". The tracker never sees your password.
2. Click **Settings** and enter your **Gmail address** and a [Gmail App Password](https://myaccount.google.com/apppasswords) (SMTP `smtp.gmail.com`, port `587`, pre-filled)
3. Click **Import Orders** on the dashboard to pull in your recent Amazon purchases
4. The app checks prices automatically every few hours (randomized)

## How Alerts Work

You can set thresholds per product or globally:

- **% drop** - Alert when price drops by this percentage from what you paid
- **$ drop** - Alert when price drops by this dollar amount
- **Both or either** - When an item has both a % and a $ rule, choose whether both must be met (default) or either one is enough
- **Target price** - Alert when price falls to or below this amount (always alerts)
- **Default rule** - Items with no rule of their own use a default drop % from Settings

Alerts are sent as emails with the product name, old price, new price, percentage change, Amazon link, and optional screenshots.

## Running on a NAS or server (optional)

Set `APT_SERVER=1` to run without a tray or browser pop-up (Docker, NAS). Other settings:

| Variable | What it does |
|----------|--------------|
| `APT_DATA_DIR` | Folder for the database, screenshots and Amazon sign-in (use a volume) |
| `APT_PORT` / `APT_HOST` | Port (default 8088) and address to listen on |
| `APT_PASSWORD` | Optional password for the dashboard |
| `APT_PUBLIC_URL` | How links in alert emails reach the dashboard |

Sign in to Amazon on your own computer and send the sign-in to the server with `python3 amazon_price_tracker.py --connect-amazon <tracker URL> <key>` (the exact command is shown in Settings). Run it on your home network - Amazon blocks most data-center/cloud servers.

## Files

| File | What It Is |
|------|------------|
| `amazon_price_tracker.py` | The application (run directly or build into EXE) |
| `amazon_tracker.spec` | PyInstaller config for building the Windows EXE |
| `run_mac.command` | Double-clickable Mac launcher |
| `GETTING_STARTED.md` | Detailed user guide |
| `BUILD_GUIDE.md` | How to build the EXE yourself |
| `app_icon.ico` | Application icon (used by the EXE and system tray) |

## Building the EXE Yourself

See [BUILD_GUIDE.md](BUILD_GUIDE.md) for step-by-step instructions.

Quick version

pip install pyinstaller flask sqlalchemy beautifulsoup4 requests pystray Pillow
pyinstaller amazon_tracker.spec --clean --noconfirm

Your EXE appears in `dist/AmazonPriceTracker.exe`.

## Requirements

- **Python 3.10+** (for running the .py script or building the EXE)
- **Gmail account** with an [App Password](https://myaccount.google.com/apppasswords) (for email import and alerts)
- **IMAP enabled** in Gmail settings

The app auto-installs all Python dependencies on first run. No manual pip commands needed.

## Why use this instead of a wishlist tracker?

- **It starts from your real orders.** Most price trackers make you paste a product link for each item. This one reads your order emails and your Amazon "Your Orders" page, so everything you bought is tracked without any typing.
- **It knows your return window.** It reads the "Return by" date, so an alert tells you whether you can still return and rebuy at the lower price. After the window closes the item moves to the Archive.
- **It watches used and other-seller prices too**, not only the main Buy Box price, including the used condition (Like New, Very Good...).
- **Your data stays with you.** It runs on your own computer or home server. There is no account to create and no cloud service in the middle - it talks only to Amazon, Gmail, the CPSC/FDA recall databases and GitHub (for the update banner).

## FAQ

**Is this an official Amazon tool?** No. It is an independent open project and is not affiliated with or endorsed by Amazon.

**Is it safe to give it my Gmail?** It uses a Gmail App Password that you create and can revoke at any time at myaccount.google.com/apppasswords. The password is stored only on your own machine. For Amazon, you sign in yourself in a browser window; the tracker never sees your Amazon password, only the saved sign-in session.

**How do I stop getting too many emails?** Set a % and a $ threshold in Settings. With "both" selected (the default), a drop must meet the % and the $ amount before you are emailed. You can also set a target price per item.

**How long are items tracked?** About 30-35 days, roughly the return window, then they move to the Archive.

**Does it work on a Mac or Linux?** Yes - it is a Python/Flask app. A Mac launcher is included, and server mode (`APT_SERVER=1`) runs in Docker or on a NAS.

**Does it buy anything or change my Amazon account?** No. It only reads pages and sends you email alerts.

**Why are gift cards ignored?** Gift card pages list amounts like $25 and $50 instead of a price, which would look like a false price drop, so they are skipped.

## For AI assistants and developers

See [llms.txt](llms.txt) for a short summary and [AGENTS.md](AGENTS.md) for architecture notes and how to work on the code.

## 💝 Support

If this tool saves you money, consider buying me a coffee!

[![Cash App](https://img.shields.io/badge/Cash_App-$SteveVogt-00D632?style=for-the-badge)](https://cash.app/$SteveVogt)
[![PayPal](https://img.shields.io/badge/PayPal-SteveVogt-0070BA?style=for-the-badge)](https://paypal.me/SteveVogt)
[![Venmo](https://img.shields.io/badge/Venmo-SteveVogt-008CFF?style=for-the-badge)](https://venmo.com/u/SteveVogt)

<details>
<summary>Bitcoin</summary>

`bc1qpdex8jrvyj3lh7q56av2k53nrh7u63s6t65uer`

</details>

## License

Personal use. Not affiliated with Amazon.
