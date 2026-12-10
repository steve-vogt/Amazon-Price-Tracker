# amazon_price_tracker.py - V41 (Right item, right deadline: order-page accuracy pass)
#
# V41 changes (review of V40 against Amazon's item-less emails):
#   - Order numbers are taken from EVERY Amazon email (Ordered/Shipped/Delivered/Arriving), not just the
#     confirmation, so a lost or reworded confirmation no longer loses the order.
#   - The order page now also gives: the item picture, Amazon's real return deadline ("Eligible through"),
#     returned/refunded status (item archived, not tracked), and grocery orders (Fresh/Whole Foods skipped).
#   - Dashboard cards show the picture and the return-by date; "Not tracked" list shows skipped orders.
#   - Default alert rule needs at least a $1 drop; multi-quantity line totals are not mistaken for unit price;
#     order-page titles (your exact variant) are kept over generic product-page titles.
#   - Import runs in the background with live progress; scheduler is sleep/wake safe (wall clock);
#     price checks use full Chromium like the order reader.
#   - Sign-in window: completion is detected from the browser's session cookie, not by reading the page
#     (reading Amazon's heavy, restless Your Orders page could block forever - the "spins after login" bug);
#     "I've signed in - finish now" button; bounded, retried page reads in the order reader.
#   - Verified against live Amazon pages (Oct 2026): recommendation widgets (data-component="personalization",
#     ad slots) are excluded from purchased items; apex price labels are read where the classic price span is empty.
#
# (V40) Windows 11: double-click install, runs in the tray
#
# V40 changes:
#   - Windows installer (Install-Windows.cmd): installs Python if needed, a private environment, Chromium,
#     Start Menu + desktop shortcuts, starts with Windows. No admin rights, no command line.
#   - Logs are UTF-8 (Windows' default code page silently dropped lines with emoji / RTL marks) and go to
#     tracker.log when running windowless (pythonw).
#   - Tray menu: Import Orders Now, Settings, Open Data Folder. Startup launches quietly (--no-browser).
#   - Dashboard "Finish setup" card: Connect Amazon + add Gmail, then nothing else to do.
#
# (V39) Runs 24/7 on a NAS/Docker + agent-friendly emails
#
# V39 changes:
#   - Server mode for Docker/NAS (APT_SERVER=1): data on a volume (APT_DATA_DIR), listens on the LAN,
#     optional dashboard password (APT_PASSWORD), links in emails use APT_PUBLIC_URL, /healthz.
#   - Amazon sign-in is now a portable cookie file: sign in once on your Mac/PC with
#     `--connect-amazon URL KEY` and it is sent to the tracker on the NAS. V38 profiles convert automatically.
#   - Used offers are compared with what YOU PAID, so a cheaper used copy alerts as soon as it appears.
#   - Default alert rule (3%) for items without their own thresholds - no more silent items.
#   - Every email starts with [Price Tracker] and ends with a fixed-format summary; optional daily brief
#     (cheaper-than-paid items + return deadlines) that agents like Meta Muse can turn into agenda items.
#
# V38 changes (order import that survives Amazon's item-less emails):
#   - Amazon's July 2026 order emails dropped item names/links ("1 Kitchen item"). The tracker now
#     keeps every order NUMBER from email and reads that order's page on Amazon in its own signed-in
#     browser to get the exact ASINs, titles, quantities and prices paid.
#   - Optional: reads "Your Orders" (last 30 days) directly, so a missed email doesn't mean a missed item.
#   - "Send to Price Tracker" bookmark as a no-sign-in backup for any order / product page.
#   - Pending-orders panel, Amazon connection status, sign-in-needed email (max once a day).
#   - Used offers now read from Amazon's all-offers panel, labelled by condition (Like New, Very Good...),
#     with a setting for which used conditions count.
#   - Alerts: re-alert only on new lows (default) or on a reminder gap; 40%+ drops re-checked before
#     emailing; emails show days left in the return window and a link to the order.
#   - "Paid $" on manual adds, no-alert-rule warning, Potential Savings stat.
#   - Re-applied V37 reliability: app-folder paths, SQLite WAL + busy timeout, per-scrape hard timeout
#     with guaranteed browser cleanup, guarded scheduler, watchdog restart, 30-point chart cap.
#
# ZERO-SETUP: Just run this file. It auto-installs everything it needs.
#   Windows: Double-click this file (or run: python amazon_price_tracker.py)
#   Mac/Linux: Run: python3 amazon_price_tracker.py

import os, sys, subprocess

# ============================================================
# AUTO-INSTALLER — Runs once on first launch, then skips
# Only runs when launched as a .py script (not as a frozen EXE)
# ============================================================
# AUTO-INSTALLER — Ensures Playwright + Chromium are available
# Works from both .py scripts AND frozen EXEs
# ============================================================
# V38: every data file is anchored to the app's own folder. os.getcwd() is unreliable when the
# EXE is launched from a shortcut, the Startup folder, or a different terminal directory.
APP_DIR = os.path.dirname(os.path.abspath(sys.executable if getattr(sys, 'frozen', False) else __file__))
# V39 server mode (Docker / NAS): APT_DATA_DIR puts the database and sign-in on a volume
DATA_DIR = os.path.abspath(os.environ.get('APT_DATA_DIR') or APP_DIR)
if os.environ.get('APT_SERVER', '').strip() not in ('', '0', 'false', 'no'):
    os.umask(0o077)   # server mode: DB (Gmail app password), keys and sign-in readable by this user only
os.makedirs(DATA_DIR, exist_ok=True)

def write_private_file(path, text):
    """Create/replace a secret file readable only by the current user."""
    tmp = path + '.tmp'
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, 'w', encoding='utf-8') as f:
        f.write(text)
    os.replace(tmp, path)
    try: os.chmod(path, 0o600)
    except OSError: pass
def app_path(*parts):
    return os.path.join(DATA_DIR, *parts)

_SETUP_MARKER = app_path('.playwright_installed')

def _ensure_dependencies():
    """Check for and install all required packages automatically."""
    is_frozen = getattr(sys, 'frozen', False)
    
    # For .py mode: install missing pip packages
    if not is_frozen:
        required = {
            'flask': 'flask',
            'sqlalchemy': 'sqlalchemy',
            'bs4': 'beautifulsoup4',
            'requests': 'requests',
            'pystray': 'pystray',
            'PIL': 'Pillow',
        }
        # Server/Docker mode has no tray - never install desktop-only packages there
        if os.environ.get('APT_SERVER', '').strip() not in ('', '0', 'false', 'no'):
            required.pop('pystray', None)
        missing = []
        for import_name, pip_name in required.items():
            try:
                __import__(import_name)
            except ImportError:
                missing.append(pip_name)
        
        if missing:
            _safe_print(f"[Setup] Installing {', '.join(missing)}...")
            try:
                subprocess.check_call(
                    [sys.executable, '-m', 'pip', 'install', '--quiet'] + missing,
                    stdout=subprocess.DEVNULL if len(missing) < 3 else None
                )
            except subprocess.CalledProcessError:
                try:
                    subprocess.check_call(
                        [sys.executable, '-m', 'pip', 'install', '--user', '--quiet'] + missing
                    )
                except subprocess.CalledProcessError:
                    _safe_print(f"[Setup] ERROR: pip install failed. Run: pip install {' '.join(missing)}")
                    sys.exit(1)
    
    # For BOTH .py and EXE: ensure Playwright + Chromium are installed
    # Skip if we already did this successfully (marker file)
    if os.path.exists(_SETUP_MARKER):
        return
    # Docker/NAS image ships a pinned Playwright + Chromium; installing another copy at runtime would
    # be lost on the next rebuild while the marker (on the data volume) says it's done
    if os.environ.get('APT_SERVER', '').strip() not in ('', '0', 'false', 'no'):
        return
    
    _install_playwright(is_frozen)

def _install_playwright(is_frozen):
    """Install Playwright + Chromium browser. Works from .py or EXE."""
    # Find a working Python executable on the system
    python_cmd = _find_system_python()
    
    if not python_cmd:
        _log_setup("No system Python found - screenshots will use requests fallback")
        return
    
    # Step 1: Ensure playwright pip package is installed
    try:
        subprocess.run(
            [python_cmd, '-c', 'import playwright'],
            capture_output=True, timeout=10
        ).check_returncode()
    except Exception:
        _log_setup("Installing Playwright package...")
        try:
            subprocess.run(
                [python_cmd, '-m', 'pip', 'install', 'playwright'],
                capture_output=True, timeout=120
            ).check_returncode()
            _log_setup("Playwright package installed.")
        except Exception:
            _log_setup("Could not install Playwright - screenshots will use requests fallback")
            return
    
    # Step 2: Ensure Chromium browser is installed
    try:
        subprocess.run(
            [python_cmd, '-c', 
             'from playwright.sync_api import sync_playwright\n'
             'with sync_playwright() as p:\n'
             '  b = p.chromium.launch(headless=True)\n'
             '  b.close()'],
            capture_output=True, timeout=30
        ).check_returncode()
        _log_setup("Playwright + Chromium verified.")
    except Exception:
        _log_setup("Installing Chromium browser (one-time, takes ~1-2 minutes)...")
        try:
            subprocess.run(
                [python_cmd, '-m', 'playwright', 'install', 'chromium'],
                capture_output=True, timeout=300
            ).check_returncode()
            _log_setup("Chromium browser installed!")
        except Exception:
            _log_setup("Chromium install failed - screenshots will use requests fallback")
            return
    
    # Mark as done so we don't re-check every launch
    try:
        with open(_SETUP_MARKER, 'w', encoding='utf-8') as f:
            f.write('ok')
    except Exception:
        pass

def _find_system_python():
    """Find a working Python 3 executable on the system PATH."""
    import shutil
    # Try common names in order of preference
    for name in ['python', 'python3', 'py']:
        path = shutil.which(name)
        if path:
            try:
                result = subprocess.run(
                    [path, '--version'], capture_output=True, timeout=5, text=True
                )
                if result.returncode == 0 and 'Python 3' in result.stdout:
                    return path
            except Exception:
                continue
    # If running as .py, sys.executable is always valid
    if not getattr(sys, 'frozen', False):
        return sys.executable
    return None

def _log_setup(msg):
    """Log setup messages to file (safe for windowless EXE)."""
    try:
        with open(app_path('tracker_setup.log'), 'a', encoding='utf-8') as f:
            f.write(f"[{__import__('datetime').datetime.now():%Y-%m-%d %H:%M:%S}] {msg}\n")
    except Exception:
        pass
    _safe_print(f"[Setup] {msg}")

def _safe_print(msg):
    """Print that won't crash on Windows with encoding issues."""
    try:
        print(msg)
    except (UnicodeEncodeError, OSError):
        try:
            print(msg.encode('ascii', errors='replace').decode('ascii'))
        except Exception:
            pass  # Truly can't print — running as silent EXE, that's fine

if __name__ == "__main__":
    _ensure_dependencies()

# ============================================================
# IMPORTS (all safe now — dependencies guaranteed above)
# ============================================================
import time, random, threading, smtplib, re, signal, logging, json, asyncio, sqlite3, webbrowser, imaplib, requests
import email as email_lib  # Renamed to avoid conflicts
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from email.mime.image import MIMEImage
from email.header import decode_header
from email.utils import parsedate_to_datetime
from datetime import datetime, timedelta
from contextlib import contextmanager
from urllib.parse import unquote, quote
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeout
from flask import Flask, render_template_string, request, redirect, flash, send_from_directory, jsonify
from sqlalchemy import create_engine, Column, Integer, String, Float, DateTime, Boolean, Text
from sqlalchemy.orm import declarative_base, sessionmaker, scoped_session
from bs4 import BeautifulSoup

try:
    from playwright.async_api import async_playwright
    PLAYWRIGHT_AVAILABLE = True
except ImportError:
    PLAYWRIGHT_AVAILABLE = False

try:
    from pystray import Icon, Menu, MenuItem
    from PIL import Image, ImageDraw, ImageFont
    TRAY_AVAILABLE = True
except Exception:   # ImportError, or no display on Linux (Xlib raises its own error)
    TRAY_AVAILABLE = False

DB_NAME = app_path('tracker.db')
APP_VERSION = 45
CHART_POINTS = 30  # V45: the card chart shows the most recent N checks
GITHUB_REPO = 'steve-vogt/amazon-price-tracker'
TITLE_MAX_LENGTH = 77
ALERT_COOLDOWN_HOURS = 12
DEFAULT_EXPIRATION_DAYS = 35
MAX_PRICE_HISTORY = 90
SCRAPE_TIMEOUT = 90
DEFAULT_INTERVAL_MINUTES = 180
INTERVAL_JITTER_MINUTES = 45
DEFAULT_PORT = int(os.environ.get('APT_PORT') or 8088)  # 8088 avoids macOS AirPlay conflict on port 5000
SERVER_MODE = os.environ.get('APT_SERVER', '').strip() not in ('', '0', 'false', 'no')   # Docker/NAS: no tray, no browser pop-up
BIND_HOST = os.environ.get('APT_HOST') or ('0.0.0.0' if SERVER_MODE else '127.0.0.1')
DASHBOARD_PASSWORD = os.environ.get('APT_PASSWORD') or ''        # optional HTTP password for the dashboard
PUBLIC_URL = (os.environ.get('APT_PUBLIC_URL') or '').rstrip('/')  # how links in emails reach the dashboard
PID_FILE = '.tracker.pid'
APP_NAME = 'amazon-tracker'  # Used for friendly URL
ORDER_ID_RE = re.compile(r'\b(\d{3}-\d{7}-\d{7})\b')

# Safe logging setup — writes to file when running as EXE (no console available)
if getattr(sys, 'frozen', False) or sys.stderr is None or os.environ.get('APT_LOG_FILE'):
    # EXE, or pythonw.exe (no console) from the Windows installer: log to tracker.log
    logging.basicConfig(level=logging.INFO, format='%(asctime)s [%(levelname)s] %(message)s', datefmt='%Y-%m-%d %H:%M:%S',
                        filename=app_path('tracker.log'), filemode='a', encoding='utf-8')
else:
    logging.basicConfig(level=logging.INFO, format='%(asctime)s [%(levelname)s] %(message)s', datefmt='%Y-%m-%d %H:%M:%S')
logger = logging.getLogger(__name__)
executor = ThreadPoolExecutor(max_workers=2)

# ============================================================
# UPDATE CHECKER — Checks GitHub for newer versions
# ============================================================
_latest_version_cache = {'version': None, 'url': None, 'checked': None}

def check_for_updates(force_refresh=False):
    """Check GitHub for a newer version. Returns (latest_version, download_url) or (None, None).
    Only returns a version when it is strictly greater than APP_VERSION — a cached result equal to
    the current version must NOT trigger the update banner (this was the v35-stuck-banner bug)."""
    if not GITHUB_REPO:
        return None, None
    # Cache hit: only surface the cached version if it actually beats APP_VERSION.
    if not force_refresh and _latest_version_cache['checked'] and (datetime.now() - _latest_version_cache['checked']).total_seconds() < 86400:
        cached_ver = _latest_version_cache['version']
        if cached_ver and cached_ver > APP_VERSION:
            return cached_ver, _latest_version_cache['url']
        return None, None
    try:
        resp = requests.get(
            f'https://api.github.com/repos/{GITHUB_REPO}/releases/latest',
            timeout=10,
            headers={'Accept': 'application/vnd.github.v3+json'}
        )
        if resp.status_code == 200:
            data = resp.json()
            tag = data.get('tag_name', '').lstrip('vV')
            try:
                remote_ver = int(tag)
            except ValueError:
                remote_ver = 0
            url = data.get('html_url', f'https://github.com/{GITHUB_REPO}/releases/latest')
            _latest_version_cache['version'] = remote_ver
            _latest_version_cache['url'] = url
            _latest_version_cache['checked'] = datetime.now()
            if remote_ver > APP_VERSION:
                logger.info(f"Update available: v{remote_ver} (current: v{APP_VERSION})")
                return remote_ver, url
    except Exception:
        pass  # Silently fail — update checks are optional
    _latest_version_cache['checked'] = datetime.now()
    return None, None

def migrate_database():
    conn = sqlite3.connect(DB_NAME, timeout=30)
    cursor = conn.cursor()
    
    settings_columns = [
        ('email_address', 'TEXT', '""'),
        ('email_password', 'TEXT', '""'),
        ('smtp_server', 'TEXT', '"smtp.gmail.com"'),
        ('smtp_port', 'INTEGER', '587'),
        ('default_expiration_days', 'INTEGER', '35'),
        ('auto_archive', 'BOOLEAN', '1'),
        ('check_interval_minutes', 'INTEGER', str(DEFAULT_INTERVAL_MINUTES)),
        ('auto_import_orders', 'BOOLEAN', '1'),
        ('import_frequency', 'TEXT', '"every_12h"'),
        ('last_email_scan', 'DATETIME', 'NULL'),
        ('global_alerts_enabled', 'BOOLEAN', '0'),
        ('global_new_pct', 'REAL', 'NULL'),
        ('global_used_pct', 'REAL', 'NULL'),
        ('global_new_dollars', 'REAL', 'NULL'),
        ('global_used_dollars', 'REAL', 'NULL'),
        ('batch_email_alerts', 'BOOLEAN', '0'),
        ('recall_scan_enabled', 'BOOLEAN', '1'),
        ('recall_scan_frequency', 'TEXT', '"daily"'),
        ('last_recall_scan', 'DATETIME', 'NULL'),
        ('run_at_startup', 'BOOLEAN', '0'),
        ('dismissed_update_version', 'INTEGER', '0'),
        # V38: Amazon account link + alert controls
        ('amazon_connected', 'BOOLEAN', '0'),
        ('amazon_sync_enabled', 'BOOLEAN', '1'),
        ('amazon_auth_state', 'TEXT', '"unknown"'),
        ('amazon_auth_notified_at', 'DATETIME', 'NULL'),
        ('last_amazon_sync', 'DATETIME', 'NULL'),
        ('used_condition_filter', 'TEXT', '"any"'),
        ('alert_cooldown_hours', 'INTEGER', str(ALERT_COOLDOWN_HOURS)),
        ('realert_mode', 'TEXT', '"lower_only"'),
        # V39
        ('default_drop_pct', 'REAL', '3.0'),
        ('digest_mode', 'TEXT', '"actionable"'),
        ('digest_hour', 'INTEGER', '7'),
        ('last_digest_date', 'TEXT', 'NULL'),
        ('alert_match_mode', 'TEXT', "'all'"),
    ]
    
    products_columns = [
        ('asin', 'TEXT', '""'),
        ('title', 'TEXT', '""'),
        ('url', 'TEXT', '""'),
        ('screenshot_main', 'TEXT', 'NULL'),
        ('screenshot_offers', 'TEXT', 'NULL'),
        ('target_price', 'REAL', 'NULL'),
        ('current_new_price', 'REAL', 'NULL'),
        ('current_used_price', 'REAL', 'NULL'),
        ('prev_new_price', 'REAL', '0.0'),
        ('prev_used_price', 'REAL', '0.0'),
        ('lowest_new_price', 'REAL', 'NULL'),
        ('highest_new_price', 'REAL', 'NULL'),
        ('lowest_used_price', 'REAL', 'NULL'),
        ('highest_used_price', 'REAL', 'NULL'),
        ('price_history_json', 'TEXT', '"[]"'),
        ('created_at', 'DATETIME', 'NULL'),
        ('expires_at', 'DATETIME', 'NULL'),
        ('last_checked', 'DATETIME', 'NULL'),
        ('last_alert_sent', 'DATETIME', 'NULL'),
        ('archived_at', 'DATETIME', 'NULL'),
        ('is_active', 'BOOLEAN', '1'),
        ('is_archived', 'BOOLEAN', '0'),
        ('source', 'TEXT', '""'),
        ('alert_new_pct', 'REAL', 'NULL'),
        ('alert_new_dollars', 'REAL', 'NULL'),
        ('alert_used_pct', 'REAL', 'NULL'),
        ('alert_used_dollars', 'REAL', 'NULL'),
        ('order_date', 'DATETIME', 'NULL'),
        ('order_id', 'TEXT', 'NULL'),
        ('purchase_price', 'REAL', 'NULL'),
        ('recall_status', 'TEXT', '"none"'),
        ('recall_id', 'INTEGER', 'NULL'),
        ('recall_number', 'TEXT', 'NULL'),
        ('recall_title', 'TEXT', 'NULL'),
        ('recall_description', 'TEXT', 'NULL'),
        ('recall_url', 'TEXT', 'NULL'),
        ('recall_hazard', 'TEXT', 'NULL'),
        ('recall_remedy', 'TEXT', 'NULL'),
        ('recall_date', 'TEXT', 'NULL'),
        ('recall_consumer_contact', 'TEXT', 'NULL'),
        ('last_recall_check', 'DATETIME', 'NULL'),
        # V38
        ('current_used_condition', 'TEXT', 'NULL'),
        ('last_alert_new_price', 'REAL', 'NULL'),
        ('last_alert_used_price', 'REAL', 'NULL'),
        ('quantity', 'INTEGER', '1'),
        # V41
        ('image_url', 'TEXT', 'NULL'),
        ('return_by', 'DATETIME', 'NULL'),
        ('item_status', 'TEXT', 'NULL'),
        ('purchase_condition', 'TEXT', 'NULL'),
        # V45: gift cards / balance reloads are never price tracked
        ('is_gift_card', 'BOOLEAN', '0'),
        ('gift_card_override', 'BOOLEAN', '0'),
    ]
    
    def add_missing_columns(table_name, columns):
        cursor.execute(f"PRAGMA table_info({table_name})")
        existing = {row[1] for row in cursor.fetchall()}
        for col_name, col_type, default in columns:
            if col_name not in existing:
                try:
                    cursor.execute(f"ALTER TABLE {table_name} ADD COLUMN {col_name} {col_type} DEFAULT {default}")
                    logger.info(f"Migration: Added {table_name}.{col_name}")
                except: pass
    
    cursor.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='settings'")
    if cursor.fetchone(): add_missing_columns('settings', settings_columns)
    cursor.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='products'")
    if cursor.fetchone(): add_missing_columns('products', products_columns)
    
    # V25 migration: Fix expiration dates for email imports (runs once)
    try:
        cursor.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='_migrations'")
        if not cursor.fetchone():
            cursor.execute("CREATE TABLE _migrations (name TEXT PRIMARY KEY, applied_at TEXT)")
        cursor.execute("SELECT 1 FROM _migrations WHERE name='v25_fix_expiration'")
        if not cursor.fetchone():
            cursor.execute("SELECT default_expiration_days FROM settings LIMIT 1")
            row = cursor.fetchone()
            exp_days = row[0] if row else DEFAULT_EXPIRATION_DAYS
            if exp_days and exp_days > 0:
                cursor.execute("""
                    UPDATE products 
                    SET expires_at = datetime(order_date, '+' || ? || ' days')
                    WHERE source = 'email' AND order_date IS NOT NULL AND is_archived = 0
                """, (exp_days,))
                if cursor.rowcount > 0:
                    logger.info(f"Migration V25: Recalculated expiration for {cursor.rowcount} email-imported products (order_date + {exp_days}d)")
            cursor.execute("INSERT INTO _migrations VALUES ('v25_fix_expiration', ?)", (datetime.now().isoformat(),))
    except Exception as e:
        logger.warning(f"Migration note: {e}")

    # V36 migration: Clear auto-set target prices that were causing $0.01 alert spam.
    # Older versions auto-set target_price = purchase_price - $0.01 on every email import,
    # which fired "🎯 target hit" alerts on any 1-cent price drop. Detect that exact pattern
    # and clear it. Targets the user set themselves (any other value) are left alone.
    try:
        cursor.execute("SELECT 1 FROM _migrations WHERE name='v36_clear_auto_target'")
        if not cursor.fetchone():
            cursor.execute("""
                UPDATE products
                SET target_price = NULL
                WHERE source = 'email'
                  AND purchase_price IS NOT NULL
                  AND target_price IS NOT NULL
                  AND ABS((purchase_price - 0.01) - target_price) < 0.005
            """)
            if cursor.rowcount > 0:
                logger.info(f"Migration V36: Cleared auto-set target_price on {cursor.rowcount} products (was firing penny-drop spam)")
            cursor.execute("INSERT INTO _migrations VALUES ('v36_clear_auto_target', ?)", (datetime.now().isoformat(),))
    except Exception as e:
        logger.warning(f"Migration V36 note: {e}")
    
    # V39: used offers are now measured against the price you paid and items without rules get a
    # default 3% rule. Treat today's prices as already reported so the upgrade doesn't send a burst;
    # only NEW lows from here on email you (the daily brief still lists anything cheaper than you paid).
    try:
        cursor.execute("SELECT 1 FROM _migrations WHERE name='v39_baseline_alerts'")
        if not cursor.fetchone():
            cursor.execute("PRAGMA table_info(products)")
            pcols = {r[1] for r in cursor.fetchall()}
            if {'last_alert_new_price', 'last_alert_used_price'} <= pcols:
                cursor.execute("""
                    UPDATE products SET
                        last_alert_new_price = COALESCE(last_alert_new_price, current_new_price),
                        last_alert_used_price = COALESCE(last_alert_used_price, current_used_price),
                        last_alert_sent = COALESCE(last_alert_sent, ?)
                    WHERE is_archived = 0 AND (current_new_price IS NOT NULL OR current_used_price IS NOT NULL)
                """, (datetime.now().strftime('%Y-%m-%d %H:%M:%S.%f'),))
                if cursor.rowcount:
                    logger.info(f"Migration V39: baselined alerts on {cursor.rowcount} products")
            cursor.execute("INSERT INTO _migrations VALUES ('v39_baseline_alerts', ?)", (datetime.now().isoformat(),))
    except Exception as e:
        logger.warning(f"Migration V39 note: {e}")

    conn.commit()
    conn.close()

LAYOUT_TPL = """
<!DOCTYPE html>
<html lang="en" data-theme="light">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Amazon Price Tracker</title>
    <link rel="icon" type="image/svg+xml" href="data:image/svg+xml,<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 64 64'><rect x='4' y='4' width='56' height='56' rx='16' fill='%23f97316'/><path d='M18 26l14-8 14 8v16l-14 8-14-8z' fill='none' stroke='white' stroke-width='4' stroke-linejoin='round'/><path d='M32 34v14' stroke='white' stroke-width='4'/></svg>">
    <script>
        // Apply saved theme before first paint. V45 starts everyone on the new light theme
        // (new storage key), and the toggle remembers your choice from then on.
        (function(){try{var t=localStorage.getItem('theme_v45');if(t)document.documentElement.setAttribute('data-theme',t);}catch(e){}})();
    </script>
    <link rel="preconnect" href="https://fonts.googleapis.com"><link rel="preconnect" href="https://fonts.gstatic.com" crossorigin><link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700;800&display=swap" rel="stylesheet">
    <style>
        :root{
            --bg:#f5f6fa;--bg-grad:radial-gradient(1200px 400px at 10% -10%,rgba(249,115,22,0.08),transparent 60%),radial-gradient(900px 380px at 100% 0%,rgba(99,102,241,0.07),transparent 60%);
            --text:#0f172a;--text-2:#334155;--muted:#64748b;--faint:#94a3b8;
            --card:#ffffff;--surface:#f1f4f9;--surface-2:#e9edf5;--border:#e5e8ef;--border-strong:#d5dae4;
            --accent:#f97316;--accent-2:#ea580c;--accent-glow:rgba(249,115,22,0.12);--accent-soft:#fff4ec;
            --success:#059669;--success-soft:#e7f8f1;--danger:#dc2626;--danger-soft:#fdecec;--warning:#b45309;--warning-soft:#fdf5e6;
            --info:#4f46e5;--info-soft:#eef0ff;
            --shadow:0 1px 2px rgba(15,23,42,0.04),0 1px 3px rgba(15,23,42,0.06);
            --shadow-lg:0 10px 30px -12px rgba(15,23,42,0.18),0 2px 6px rgba(15,23,42,0.05);
            --radius:16px;--radius-sm:10px;--nav-bg:rgba(255,255,255,0.78)
        }
        [data-theme="dark"]{
            --bg:#0b0f17;--bg-grad:radial-gradient(1200px 400px at 10% -10%,rgba(249,115,22,0.10),transparent 60%),radial-gradient(900px 380px at 100% 0%,rgba(99,102,241,0.10),transparent 60%);
            --text:#e8ecf3;--text-2:#c3cad6;--muted:#8a94a6;--faint:#5d6778;
            --card:#131926;--surface:#1a2130;--surface-2:#222a3b;--border:#232b3b;--border-strong:#2f3a4f;
            --accent:#fb923c;--accent-2:#f97316;--accent-glow:rgba(251,146,60,0.14);--accent-soft:rgba(251,146,60,0.10);
            --success:#34d399;--success-soft:rgba(52,211,153,0.12);--danger:#f87171;--danger-soft:rgba(248,113,113,0.12);--warning:#fbbf24;--warning-soft:rgba(251,191,36,0.12);
            --info:#a5b4fc;--info-soft:rgba(165,180,252,0.12);
            --shadow:0 1px 2px rgba(0,0,0,0.3);--shadow-lg:0 12px 32px -12px rgba(0,0,0,0.6);--nav-bg:rgba(11,15,23,0.78)
        }
        *{box-sizing:border-box;margin:0;padding:0}
        html{-webkit-font-smoothing:antialiased;-moz-osx-font-smoothing:grayscale}
        body{background:var(--bg);background-image:var(--bg-grad);background-attachment:fixed;color:var(--text);font-family:'Inter',system-ui,-apple-system,'Segoe UI',sans-serif;line-height:1.55;min-height:100vh;font-size:15px}
        a{color:inherit}
        .num{font-variant-numeric:tabular-nums;letter-spacing:-0.02em}
        .ico{width:16px;height:16px;flex-shrink:0;stroke:currentColor;fill:none;stroke-width:2;stroke-linecap:round;stroke-linejoin:round;vertical-align:-3px}
        .app-container{max-width:1320px;margin:0 auto;padding:0 28px 48px}
        /* ─── Navigation ─── */
        .nav{display:flex;justify-content:space-between;align-items:center;padding:14px 28px;margin:0 -28px 28px;border-bottom:1px solid var(--border);background:var(--nav-bg);position:sticky;top:0;z-index:50;backdrop-filter:saturate(180%) blur(14px);-webkit-backdrop-filter:saturate(180%) blur(14px)}
        .nav-brand{font-size:1.02em;font-weight:700;color:var(--text);display:flex;align-items:center;gap:10px;letter-spacing:-0.02em;text-decoration:none}
        .nav-brand .brand-icon{width:34px;height:34px;background:linear-gradient(140deg,#fb923c,#ea580c);border-radius:10px;display:flex;align-items:center;justify-content:center;color:#fff;box-shadow:0 4px 12px -2px rgba(234,88,12,0.45)}
        .nav-brand .brand-icon .ico{width:18px;height:18px}
        .nav-brand small{display:block;font-size:0.72em;font-weight:500;color:var(--muted);letter-spacing:0}
        .nav-links{display:flex;align-items:center;gap:2px;background:var(--surface);padding:4px;border-radius:12px;border:1px solid var(--border)}
        .nav-links a{color:var(--muted);text-decoration:none;font-weight:600;font-size:0.86em;padding:7px 14px;border-radius:9px;transition:all 0.15s ease;display:flex;align-items:center;gap:6px}
        .nav-links a:hover{color:var(--text)}
        .nav-links a.active{color:var(--text);background:var(--card);box-shadow:var(--shadow)}
        .nav-links .count{background:var(--danger);color:#fff;border-radius:99px;font-size:0.72em;padding:0 6px;line-height:1.6}
        .nav-right{display:flex;align-items:center;gap:8px}
        .theme-toggle{width:36px;height:36px;border-radius:10px;border:1px solid var(--border);background:var(--card);color:var(--muted);cursor:pointer;display:flex;align-items:center;justify-content:center;transition:all 0.15s ease}
        .theme-toggle:hover{color:var(--accent);border-color:var(--accent)}
        .theme-toggle .moon{display:none}[data-theme="dark"] .theme-toggle .moon{display:block}[data-theme="dark"] .theme-toggle .sun{display:none}
        /* ─── Buttons ─── */
        .btn{padding:9px 16px;cursor:pointer;border-radius:var(--radius-sm);border:1px solid transparent;font-weight:600;font-size:0.86em;transition:all 0.15s ease;display:inline-flex;align-items:center;justify-content:center;gap:7px;font-family:inherit;letter-spacing:-0.01em;text-decoration:none;white-space:nowrap;line-height:1.2}
        .btn:hover{transform:translateY(-1px)}.btn:active{transform:translateY(0)}.btn:disabled{opacity:0.45;cursor:not-allowed;transform:none;box-shadow:none}
        .btn-primary{background:linear-gradient(180deg,#fb923c,#f97316);color:#fff;border-color:#ea580c;box-shadow:0 1px 0 rgba(255,255,255,0.25) inset,0 4px 12px -4px rgba(234,88,12,0.55)}
        .btn-primary:hover{background:linear-gradient(180deg,#f97316,#ea580c)}
        .btn-secondary{background:var(--card);color:var(--text-2);border-color:var(--border-strong);box-shadow:var(--shadow)}.btn-secondary:hover{border-color:var(--accent);color:var(--accent)}
        .btn-ghost{background:transparent;color:var(--muted);border-color:transparent}.btn-ghost:hover{background:var(--surface);color:var(--text)}
        .btn-danger{background:var(--danger);color:#fff}.btn-success{background:var(--success);color:#fff}
        .btn-info{background:var(--info-soft);color:var(--info);border-color:transparent}.btn-info:hover{border-color:var(--info)}
        .btn-soft-danger{background:var(--danger-soft);color:var(--danger)}.btn-soft-danger:hover{border-color:var(--danger)}
        .btn-sm{padding:7px 12px;font-size:0.8em;border-radius:9px}
        .icon-btn{width:32px;height:32px;padding:0;border-radius:9px;display:inline-flex;align-items:center;justify-content:center;background:transparent;border:1px solid transparent;color:var(--muted);cursor:pointer;transition:all 0.15s}
        .icon-btn:hover{background:var(--surface);color:var(--text);border-color:var(--border)}
        .icon-btn.danger:hover{background:var(--danger-soft);color:var(--danger);border-color:transparent}
        /* ─── Forms ─── */
        input,textarea,select{background:var(--card);color:var(--text);border:1px solid var(--border-strong);padding:10px 13px;border-radius:var(--radius-sm);width:100%;font-size:0.9em;font-family:inherit;transition:border-color 0.15s ease,box-shadow 0.15s ease}
        input:focus,textarea:focus,select:focus{outline:none;border-color:var(--accent);box-shadow:0 0 0 4px var(--accent-glow)}
        input::placeholder,textarea::placeholder{color:var(--faint)}
        /* ─── Cards ─── */
        .card{background:var(--card);border:1px solid var(--border);padding:22px;border-radius:var(--radius);margin-bottom:20px;box-shadow:var(--shadow)}
        .grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(360px,1fr));gap:20px}
        /* ─── Page header & stats ─── */
        .page-head{display:flex;justify-content:space-between;align-items:flex-end;gap:16px;flex-wrap:wrap;margin-bottom:22px}
        .page-head h1{font-size:1.65em;font-weight:800;letter-spacing:-0.035em;line-height:1.15}
        .page-head p{color:var(--muted);font-size:0.9em;margin-top:4px}
        .status-line{display:flex;align-items:center;gap:8px;font-size:0.84em;color:var(--muted)}
        .pulse{width:8px;height:8px;border-radius:50%;background:var(--success);box-shadow:0 0 0 0 rgba(5,150,105,0.5);animation:pulse 2.4s infinite}
        @keyframes pulse{0%{box-shadow:0 0 0 0 rgba(5,150,105,0.45)}70%{box-shadow:0 0 0 8px rgba(5,150,105,0)}100%{box-shadow:0 0 0 0 rgba(5,150,105,0)}}
        .toolbar{display:flex;gap:8px;flex-wrap:wrap}
        .stats-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:14px;margin-bottom:22px}
        .stat-card{background:var(--card);border:1px solid var(--border);padding:16px 18px;border-radius:var(--radius);box-shadow:var(--shadow);display:flex;flex-direction:column;gap:6px;position:relative;overflow:hidden}
        .stat-top{display:flex;align-items:center;justify-content:space-between;color:var(--muted);font-size:0.78em;font-weight:600}
        .stat-chip{width:28px;height:28px;border-radius:8px;display:flex;align-items:center;justify-content:center;background:var(--surface);color:var(--muted)}
        .stat-chip.orange{background:var(--accent-soft);color:var(--accent)}.stat-chip.green{background:var(--success-soft);color:var(--success)}.stat-chip.indigo{background:var(--info-soft);color:var(--info)}.stat-chip.red{background:var(--danger-soft);color:var(--danger)}
        .stat-value{font-size:1.7em;font-weight:800;color:var(--text);letter-spacing:-0.035em;font-variant-numeric:tabular-nums;line-height:1.1}
        .stat-value.green{color:var(--success)}.stat-value.red{color:var(--danger)}
        .stat-label{font-size:0.78em;color:var(--muted)}
        /* ─── Add bar ─── */
        .add-bar{display:flex;gap:10px;align-items:flex-start;flex-wrap:wrap}
        .add-bar textarea{flex:1;min-width:260px;resize:vertical;min-height:44px;height:44px;line-height:1.5}
        .add-bar input,.add-bar select{width:auto}
        /* ─── Section header ─── */
        .section-header{display:flex;justify-content:space-between;align-items:center;margin:6px 0 16px;flex-wrap:wrap;gap:10px}
        .section-header h2{margin:0;font-size:1.08em;font-weight:700;letter-spacing:-0.02em;display:flex;align-items:center;gap:8px}
        .section-header h2 .pill{font-size:0.72em;font-weight:700;color:var(--muted);background:var(--surface);border:1px solid var(--border);border-radius:99px;padding:1px 9px}
        .section-header select{width:auto;padding:7px 12px;font-size:0.82em}
        .empty-state{text-align:center;padding:56px 24px;color:var(--muted)}.empty-state-icon{width:56px;height:56px;border-radius:16px;margin:0 auto 14px;background:var(--accent-soft);color:var(--accent);display:flex;align-items:center;justify-content:center}.empty-state-icon .ico{width:26px;height:26px}
        .empty-state h3{color:var(--text);font-size:1.05em}
        /* ─── Product cards ─── */
        .product-card{padding:18px;display:flex;flex-direction:column;transition:box-shadow 0.2s ease,transform 0.2s ease,border-color 0.2s}
        .product-card:hover{box-shadow:var(--shadow-lg);border-color:var(--border-strong)}
        .product-card.has-drop{border-color:rgba(5,150,105,0.35)}
        .product-head{display:flex;gap:14px;align-items:flex-start}
        .thumb{width:68px;height:68px;border-radius:12px;background:#fff;border:1px solid var(--border);flex-shrink:0;display:flex;align-items:center;justify-content:center;overflow:hidden}
        .thumb img{max-width:88%;max-height:88%;object-fit:contain}
        .thumb.placeholder{background:var(--surface);color:var(--faint)}.thumb.placeholder .ico{width:26px;height:26px}
        .product-main{flex:1;min-width:0}
        .chips{display:flex;gap:6px;flex-wrap:wrap;margin-bottom:6px}
        .product-title{font-weight:600;overflow:hidden;line-height:1.38;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;font-size:0.93em;min-height:2.76em}
        .product-title a{color:var(--text);text-decoration:none;transition:color 0.15s}.product-title a:hover{color:var(--accent)}
        .badge{display:inline-flex;align-items:center;gap:4px;padding:2px 9px;border-radius:99px;font-size:0.7em;font-weight:600;letter-spacing:0.01em;line-height:1.7;white-space:nowrap}
        .badge-success{background:var(--success-soft);color:var(--success)}.badge-warning{background:var(--warning-soft);color:var(--warning)}.badge-danger{background:var(--danger-soft);color:var(--danger)}.badge-info{background:var(--info-soft);color:var(--info)}.badge-muted{background:var(--surface);color:var(--muted)}.badge-accent{background:var(--accent-soft);color:var(--accent-2)}
        [data-theme="dark"] .badge-accent{color:var(--accent)}
        .prices-row{display:grid;grid-template-columns:repeat(3,1fr);gap:8px;margin:16px 0 4px;padding:12px;background:var(--surface);border-radius:12px}
        .prices-row.two{grid-template-columns:1fr 1fr}
        .price-col{min-width:0}
        .price-col label{font-size:0.66em;color:var(--muted);text-transform:uppercase;letter-spacing:0.08em;font-weight:700;display:block}
        .price-display{font-size:1.22em;font-weight:800;letter-spacing:-0.03em;font-variant-numeric:tabular-nums;line-height:1.3}
        .price-new{color:var(--text)}.price-used{color:var(--info)}.price-paid{color:var(--text-2);font-weight:700}.price-hit{color:var(--success)!important}
        .price-na{color:var(--faint);font-weight:500;font-size:0.9em}
        .drop-indicator{display:inline-flex;align-items:center;gap:3px;font-size:0.72em;color:var(--success);background:var(--success-soft);font-weight:700;margin-top:4px;padding:1px 7px;border-radius:99px;font-variant-numeric:tabular-nums}
        .up-indicator{display:inline-flex;font-size:0.72em;color:var(--muted);font-weight:600;margin-top:4px;font-variant-numeric:tabular-nums}
        .history-row{display:flex;flex-wrap:wrap;gap:0 8px;font-size:0.68em;padding-top:3px;color:var(--faint);font-variant-numeric:tabular-nums}.history-row span{white-space:nowrap}
        .history-row .low{color:var(--success)}.history-row .high{color:var(--danger)}
        .product-meta{display:flex;justify-content:space-between;align-items:center;gap:8px;font-size:0.76em;color:var(--muted);margin-top:auto;padding-top:12px;flex-wrap:wrap}
        .product-meta span{display:inline-flex;align-items:center;gap:5px}
        .actions-row{display:flex;gap:6px;margin-top:12px;padding-top:12px;border-top:1px solid var(--border);align-items:center}
        .actions-row .grow{flex:1}
        .delete-btn{width:30px;height:30px;padding:0;border-radius:9px;display:inline-flex;align-items:center;justify-content:center;background:transparent;border:1px solid transparent;color:var(--faint);cursor:pointer;transition:all 0.15s}
        .delete-btn:hover{background:var(--danger-soft);color:var(--danger)}
        .product-topbar{display:flex;justify-content:space-between;align-items:center;margin-bottom:10px}
        /* ─── Sparkline ─── */
        .price-chart{margin-top:12px;margin-bottom:4px}
        .chart-header{display:flex;justify-content:space-between;align-items:center;margin-bottom:6px}
        .chart-title{font-size:0.68em;color:var(--muted);text-transform:uppercase;letter-spacing:0.08em;font-weight:700}
        .spark{width:100%;height:56px;display:block;overflow:visible}
        .spark .new{stroke:var(--accent);fill:none;stroke-width:2;stroke-linejoin:round;stroke-linecap:round}
        .spark .used{stroke:var(--info);fill:none;stroke-width:2;stroke-linejoin:round;stroke-linecap:round;stroke-dasharray:4 3}
        .spark .area{fill:var(--accent-glow);stroke:none}
        .spark .paid{stroke:var(--faint);stroke-width:1;stroke-dasharray:2 3}
        .spark .dot{fill:var(--accent)}
        .chart-legend{display:flex;gap:12px;margin-top:4px;font-size:0.68em;color:var(--muted)}
        .chart-legend span{display:flex;align-items:center;gap:5px}.chart-legend .dot{width:10px;height:3px;border-radius:2px}.chart-legend .dot.new{background:var(--accent)}.chart-legend .dot.used{background:var(--info)}.chart-legend .dot.paid{background:var(--faint)}
        .chart-scale{display:flex;justify-content:space-between;font-size:0.64em;color:var(--faint);font-variant-numeric:tabular-nums}
        .no-chart{height:56px;display:flex;align-items:center;justify-content:center;color:var(--faint);font-size:0.78em;border:1px dashed var(--border-strong);border-radius:10px}
        .screenshot-btn{background:transparent;color:var(--muted);border:none;padding:2px 4px;font-size:0.72em;cursor:pointer;display:flex;align-items:center;gap:4px;font-weight:600;font-family:inherit}
        .screenshot-btn:hover{color:var(--info)}
        .check-status{font-size:0.8em;padding:9px 12px;margin-top:10px;background:var(--surface);border-radius:var(--radius-sm);display:none;text-align:center}
        .check-status.show{display:block}.check-status.checking{color:var(--info);background:var(--info-soft)}.check-status.success{color:var(--success);background:var(--success-soft)}.check-status.error{color:var(--danger);background:var(--danger-soft)}
        /* ─── Flash ─── */
        .flash{padding:12px 16px;margin-bottom:16px;border-radius:12px;font-size:0.88em;font-weight:500;animation:slideDown 0.3s ease;display:flex;align-items:center;gap:8px}
        @keyframes slideDown{from{opacity:0;transform:translateY(-8px)}to{opacity:1;transform:translateY(0)}}
        .flash.success{background:var(--success-soft);color:var(--success)}.flash.error{background:var(--danger-soft);color:var(--danger)}
        .loader{border:2px solid rgba(127,127,127,0.25);border-top-color:currentColor;border-radius:50%;width:14px;height:14px;animation:spin 0.8s linear infinite;display:inline-block}
        @keyframes spin{to{transform:rotate(360deg)}}
        .global-override-notice{background:var(--warning-soft);color:var(--warning);padding:10px 12px;border-radius:var(--radius-sm);font-size:0.82em;margin-bottom:12px}
        .global-override-notice a{color:inherit}
        /* ─── Modals ─── */
        .modal{display:none;position:fixed;inset:0;background:rgba(8,12,20,0.82);backdrop-filter:blur(6px);z-index:1000;padding:20px;overflow-y:auto}
        .modal.show{display:flex;align-items:flex-start;justify-content:center}
        .modal-close{position:fixed;top:14px;right:22px;font-size:2.2em;color:#fff;cursor:pointer;z-index:1001;line-height:1;opacity:0.7}.modal-close:hover{opacity:1}
        .modal-content{max-width:1200px;margin:40px auto;padding:20px}
        .modal-content img{max-width:100%;border-radius:12px;margin-bottom:20px;box-shadow:0 20px 60px rgba(0,0,0,0.5)}
        .modal-content h3{color:#fff;margin-bottom:22px;font-size:1.15em}.modal-content h4{color:#fdba74;margin:22px 0 10px;font-size:0.9em;text-transform:uppercase;letter-spacing:0.06em}
        /* ─── Tooltips & per-item settings ─── */
        .info-icon{display:inline-flex;align-items:center;justify-content:center;width:15px;height:15px;border-radius:50%;background:var(--surface-2);color:var(--muted);font-size:0.62em;font-weight:700;cursor:help;margin-left:4px;flex-shrink:0;font-style:normal}
        .tooltip{position:relative;display:inline-block}
        .tooltip .tooltip-text{visibility:hidden;width:280px;background:var(--text);color:var(--bg);text-align:left;border-radius:10px;padding:11px 13px;position:absolute;z-index:100;bottom:130%;left:50%;margin-left:-140px;opacity:0;transition:opacity 0.2s;font-size:0.82em;line-height:1.45;font-weight:400;text-transform:none;letter-spacing:0;box-shadow:var(--shadow-lg)}
        .tooltip:hover .tooltip-text{visibility:visible;opacity:1}
        .product-settings{display:none;margin-top:12px;padding:14px;background:var(--surface);border-radius:12px}
        .product-settings.show{display:block;animation:slideDown 0.2s ease}
        .product-settings h4{margin:0 0 12px;font-size:0.84em;color:var(--text);display:flex;align-items:center;gap:6px;font-weight:700}
        .threshold-grid{display:grid;grid-template-columns:1fr 1fr;gap:12px}
        .threshold-group{margin-bottom:6px}
        .threshold-group label{font-size:0.68em;color:var(--muted);display:flex;align-items:center;gap:4px;margin-bottom:5px;font-weight:700;text-transform:uppercase;letter-spacing:0.05em}
        .threshold-inputs{display:flex;gap:8px}
        .threshold-inputs input{flex:1;min-width:0;padding:8px 10px;font-size:0.85em}
        .settings-note{font-size:0.74em;color:var(--muted);margin-top:10px}
        .settings-toggle{background:transparent;border:none;color:var(--muted);cursor:pointer}
        .auto-save-indicator{font-size:0.75em;color:var(--success);margin-left:8px;opacity:0;transition:opacity 0.3s;font-weight:600}
        .auto-save-indicator.show{opacity:1}
        .source-badge{font-size:0.7em;padding:2px 9px;border-radius:99px;font-weight:600}
        .source-badge.email{background:var(--info-soft);color:var(--info)}
        .source-badge.manual{background:var(--surface);color:var(--muted)}
        /* ─── Recall banners ─── */
        .recall-banner{background:var(--danger-soft);border:1px solid rgba(220,38,38,0.22);color:var(--text);padding:12px 14px;border-radius:12px;margin:12px 0 0;font-size:0.82em;line-height:1.5}
        .recall-banner strong{color:var(--danger)}.recall-banner a{color:var(--info)}
        .recall-banner .recall-details{margin-top:6px;padding-top:6px;border-top:1px solid rgba(220,38,38,0.15)}
        .recall-banner .recall-actions{margin-top:10px;display:flex;gap:8px}
        .recall-btn{padding:5px 11px;border-radius:8px;font-size:0.82em;cursor:pointer;border:1px solid var(--border-strong);font-weight:600;transition:all 0.15s;font-family:inherit;text-decoration:none;background:var(--card);color:var(--text-2)}
        .recall-btn-dismiss{background:transparent;color:var(--muted)}.recall-btn-dismiss:hover{background:var(--card)}
        .recall-btn-link{color:var(--info)}
        .recall-ok{color:var(--success)!important}
        /* ─── Footer ─── */
        footer{margin-top:56px;padding-top:24px;border-top:1px solid var(--border);color:var(--muted);font-size:0.82em}
        .foot-row{display:flex;justify-content:space-between;align-items:center;gap:16px;flex-wrap:wrap}
        .donate-links{display:flex;gap:6px;flex-wrap:wrap}
        .donate-links a,.donate-links button{font-family:inherit;font-size:0.92em;font-weight:600;text-decoration:none;padding:6px 12px;border-radius:99px;border:1px solid var(--border-strong);background:var(--card);color:var(--text-2);cursor:pointer;transition:all 0.15s}
        .donate-links a:hover,.donate-links button:hover{border-color:var(--accent);color:var(--accent)}
        footer details{margin-top:16px;background:var(--card);border:1px solid var(--border);border-radius:12px;padding:12px 16px}
        footer summary{cursor:pointer;font-weight:600;color:var(--text-2)}
        footer details p{margin-top:10px;line-height:1.7}
        /* ─── V45: setup, orders and notices ─── */
        .setup-card{border:1px solid var(--accent);background:linear-gradient(180deg,var(--accent-soft),var(--card) 70%)}
        .setup-card h2{font-size:1.05em;font-weight:700;letter-spacing:-0.02em;margin-bottom:4px}
        .setup-step{display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap;padding:12px 14px;background:var(--card);border:1px solid var(--border);border-radius:12px}
        .setup-step .num-dot{display:inline-flex;width:22px;height:22px;border-radius:50%;align-items:center;justify-content:center;font-size:0.75em;font-weight:700;background:var(--surface-2);color:var(--muted);margin-right:6px}
        .setup-step .num-dot.done{background:var(--success-soft);color:var(--success)}
        .notice{display:flex;justify-content:space-between;align-items:center;gap:10px;flex-wrap:wrap;padding:11px 14px;border-radius:12px;font-size:0.86em;margin-bottom:14px;background:var(--warning-soft);color:var(--warning)}
        .notice a{color:inherit;font-weight:700}
        .notice.muted{background:var(--surface);color:var(--muted)}
        .order-row{display:flex;justify-content:space-between;align-items:center;gap:10px;padding:9px 0;border-top:1px solid var(--border);font-size:0.85em}
        .order-row .oid{font-variant-numeric:tabular-nums;color:var(--text);text-decoration:none;font-weight:600}
        .skipped{margin:-6px 0 16px;font-size:0.8em;color:var(--muted)}
        .skipped summary{cursor:pointer}
        .skipped a{color:var(--muted)}
        .amazon-status{font-size:0.82em;color:var(--muted);display:inline-flex;align-items:center;gap:6px}
        .amazon-status .dot{width:8px;height:8px;border-radius:50%;background:var(--faint)}
        .amazon-status .dot.ok{background:var(--success)}.amazon-status .dot.warn{background:var(--warning)}
        .order-link{text-decoration:none}
        .order-link:hover{filter:brightness(0.95)}
        /* ─── Responsive ─── */
        @media(max-width:860px){.nav{flex-wrap:wrap;gap:10px}.nav-links{order:3;width:100%;justify-content:space-between;overflow-x:auto}}
        @media(max-width:768px){.stats-grid{grid-template-columns:repeat(2,1fr)}.grid{grid-template-columns:1fr}.threshold-grid{grid-template-columns:1fr}.app-container{padding:0 16px 32px}.nav{padding:12px 16px;margin:0 -16px 20px}.prices-row{grid-template-columns:1fr 1fr}}
    </style>
</head>
<body>
    <svg width="0" height="0" style="position:absolute">
        <symbol id="i-box" viewBox="0 0 24 24"><path d="M21 8l-9-5-9 5v8l9 5 9-5z"/><path d="M3 8l9 5 9-5M12 13v8"/></symbol>
        <symbol id="i-sun" viewBox="0 0 24 24"><circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/></symbol>
        <symbol id="i-moon" viewBox="0 0 24 24"><path d="M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8z"/></symbol>
        <symbol id="i-mail" viewBox="0 0 24 24"><rect x="3" y="5" width="18" height="14" rx="2"/><path d="M3 7l9 6 9-6"/></symbol>
        <symbol id="i-shield" viewBox="0 0 24 24"><path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"/></symbol>
        <symbol id="i-bolt" viewBox="0 0 24 24"><path d="M13 2L4 14h7l-1 8 9-12h-7z"/></symbol>
        <symbol id="i-archive" viewBox="0 0 24 24"><rect x="3" y="4" width="18" height="4" rx="1"/><path d="M5 8v11a1 1 0 0 0 1 1h12a1 1 0 0 0 1-1V8M10 12h4"/></symbol>
        <symbol id="i-trash" viewBox="0 0 24 24"><path d="M3 6h18M8 6V4h8v2M6 6l1 14h10l1-14"/></symbol>
        <symbol id="i-bell" viewBox="0 0 24 24"><path d="M6 8a6 6 0 0 1 12 0c0 7 3 9 3 9H3s3-2 3-9M10.3 21a1.9 1.9 0 0 0 3.4 0"/></symbol>
        <symbol id="i-camera" viewBox="0 0 24 24"><path d="M3 8h4l2-3h6l2 3h4v11H3z"/><circle cx="12" cy="13" r="3.5"/></symbol>
        <symbol id="i-clock" viewBox="0 0 24 24"><circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/></symbol>
        <symbol id="i-target" viewBox="0 0 24 24"><circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="5"/><circle cx="12" cy="12" r="1"/></symbol>
        <symbol id="i-down" viewBox="0 0 24 24"><path d="M12 5v14M5 12l7 7 7-7"/></symbol>
        <symbol id="i-plus" viewBox="0 0 24 24"><path d="M12 5v14M5 12h14"/></symbol>
        <symbol id="i-x" viewBox="0 0 24 24"><path d="M18 6L6 18M6 6l12 12"/></symbol>
        <symbol id="i-gear" viewBox="0 0 24 24"><circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.7 1.7 0 0 0 .3 1.8l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.7 1.7 0 0 0-1.8-.3 1.7 1.7 0 0 0-1 1.5V21a2 2 0 1 1-4 0v-.1a1.7 1.7 0 0 0-1.1-1.5 1.7 1.7 0 0 0-1.8.3l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1a1.7 1.7 0 0 0 .3-1.8 1.7 1.7 0 0 0-1.5-1H3a2 2 0 1 1 0-4h.1a1.7 1.7 0 0 0 1.5-1.1 1.7 1.7 0 0 0-.3-1.8l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1a1.7 1.7 0 0 0 1.8.3H9a1.7 1.7 0 0 0 1-1.5V3a2 2 0 1 1 4 0v.1a1.7 1.7 0 0 0 1 1.5 1.7 1.7 0 0 0 1.8-.3l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1a1.7 1.7 0 0 0-.3 1.8V9a1.7 1.7 0 0 0 1.5 1H21a2 2 0 1 1 0 4h-.1a1.7 1.7 0 0 0-1.5 1z"/></symbol>
        <symbol id="i-tag" viewBox="0 0 24 24"><path d="M20.6 13.4l-7.2 7.2a2 2 0 0 1-2.8 0L2 12V2h10l8.6 8.6a2 2 0 0 1 0 2.8z"/><circle cx="7" cy="7" r="1.5"/></symbol>
        <symbol id="i-restore" viewBox="0 0 24 24"><path d="M3 12a9 9 0 1 0 3-6.7L3 8"/><path d="M3 3v5h5"/></symbol>
        <symbol id="i-gift" viewBox="0 0 24 24"><rect x="3" y="8" width="18" height="4" rx="1"/><path d="M12 8v13M19 12v9H5v-9M7.5 8a2.5 2.5 0 0 1 0-5C11 3 12 8 12 8s1-5 4.5-5a2.5 2.5 0 0 1 0 5"/></symbol>
    </svg>
    <div class="app-container">
    <div class="nav">
        <a href="/" class="nav-brand"><div class="brand-icon"><svg class="ico"><use href="#i-box"/></svg></div><div>Price Tracker<small>Amazon orders · price drops · recalls</small></div></a>
        <div class="nav-links">
            <a href="/" class="{{ 'active' if request.path == '/' else '' }}">Dashboard</a>
            <a href="/archive" class="{{ 'active' if request.path == '/archive' else '' }}">Archive</a>
            <a href="/recalls" class="{{ 'active' if request.path == '/recalls' else '' }}">Recalls</a>
            <a href="/settings" class="{{ 'active' if request.path == '/settings' else '' }}">Settings</a>
        </div>
        <div class="nav-right">
            <button class="theme-toggle" onclick="var r=document.documentElement,t=r.getAttribute('data-theme')==='dark'?'light':'dark';r.setAttribute('data-theme',t);try{localStorage.setItem('theme_v45',t)}catch(e){}" title="Light / dark"><svg class="ico sun"><use href="#i-sun"/></svg><svg class="ico moon"><use href="#i-moon"/></svg></button>
        </div>
    </div>
    {% with messages = get_flashed_messages(with_categories=true) %}{% for cat, msg in messages %}<div class="flash {{ cat }}">{{ msg }}</div>{% endfor %}{% endwith %}
    {% block content %}{% endblock %}

    <footer>
        <div class="foot-row">
            <div>Amazon Price Tracker v{{ app_version }} · by <a href="mailto:steve@stevevogt.com">Steve Vogt</a> · Not affiliated with Amazon.com, Inc.</div>
            <div class="donate-links">
                <span style="align-self:center;margin-right:4px;">Saved money? Buy me a coffee</span>
                <a href="https://cash.app/$SteveVogt" target="_blank" rel="noopener">Cash App</a>
                <a href="https://paypal.me/SteveVogt" target="_blank" rel="noopener">PayPal</a>
                <a href="https://venmo.com/u/SteveVogt" target="_blank" rel="noopener">Venmo</a>
                <button onclick="var b=document.getElementById('btc-section');b.style.display=b.style.display==='none'?'flex':'none'">Bitcoin</button>
            </div>
        </div>
        <div id="btc-section" style="display:none;margin-top:12px;gap:8px;align-items:center;flex-wrap:wrap;">
            <code id="btc-addr" style="font-size:0.9em;word-break:break-all;background:var(--card);border:1px solid var(--border);padding:7px 11px;border-radius:9px;">bc1qpdex8jrvyj3lh7q56av2k53nrh7u63s6t65uer</code>
            <button class="btn btn-secondary btn-sm" onclick="navigator.clipboard.writeText(document.getElementById('btc-addr').textContent).then(()=>this.textContent='Copied').catch(()=>{})">Copy</button>
        </div>
        <details>
            <summary>Terms of use &amp; privacy</summary>
            <p><strong>Disclaimer:</strong> This software is provided "AS IS" without warranty of any kind, express or implied. The author shall not be liable for any damages, losses, or consequences arising from the use of this software. Use at your own risk.</p>
            <p><strong>Not affiliated:</strong> This tool is an independent, personal project and is not affiliated with, endorsed by, or connected to Amazon.com, Inc. in any way. Amazon and all related trademarks are the property of Amazon.com, Inc.</p>
            <p><strong>Terms of service:</strong> Automated access to retail websites may violate their terms of service. This tool is provided for personal, educational purposes only. By using this software, you accept full responsibility for compliance with all applicable terms of service, laws, and regulations. The author is not responsible for any account restrictions, legal issues, or other consequences resulting from use.</p>
            <p><strong>Privacy:</strong> All data is stored locally on your computer. No information is collected, shared, or transmitted to external servers by this application. For email alerts, we require a Google App Password (not your regular Gmail password) - this can be revoked anytime from your Google Account without affecting your main password.</p>
            <p><strong>Security:</strong> This application runs only on your local machine (localhost) and is not accessible from the network. No external connections are made except to Amazon.com for price checks, CPSC/FDA for recall data, and your configured email server for alerts.</p>
        </details>
    </footer>
    </div>
    <script>
        document.addEventListener('DOMContentLoaded',()=>{document.querySelectorAll('.flash').forEach(f=>{setTimeout(()=>{f.style.transition='opacity 0.4s';f.style.opacity='0';setTimeout(()=>f.remove(),400)},6000)})});
        async function checkProduct(id,btn){
            const status=document.getElementById('status-'+id),orig=btn.innerHTML;
            btn.disabled=true;btn.innerHTML='<div class="loader"></div>';
            if(status){status.className='check-status show checking';status.innerHTML='🔄 Scraping Amazon (30-60s)...';}
            try{
                const r=await fetch('/api/check/'+id,{method:'POST'});
                const d=await r.json();
                if(d.success){if(status){status.className='check-status show success';status.innerHTML='✅ '+d.message;}setTimeout(()=>location.reload(),1500);}
                else{if(status){status.className='check-status show error';status.innerHTML='❌ '+(d.error||'Failed');}btn.disabled=false;btn.innerHTML=orig;}
            }catch(e){if(status){status.className='check-status show error';status.innerHTML='❌ '+e.message;}btn.disabled=false;btn.innerHTML=orig;}
        }
        async function testEmail(btn){
            const orig=btn.innerHTML;btn.disabled=true;btn.innerHTML='<div class="loader"></div> Sending...';
            try{const r=await fetch('/api/test-email',{method:'POST'});const d=await r.json();alert(d.success?'✅ Test email sent!':'❌ '+d.error);}
            catch(e){alert('❌ '+e.message);}
            btn.disabled=false;btn.innerHTML=orig;
        }
        async function scanOrders(btn){
            const orig=btn.innerHTML;btn.disabled=true;btn.innerHTML='<div class="loader"></div> Starting...';
            try{
                const r=await fetch('/api/scan-orders',{method:'POST'});
                const d=await r.json();
                if(!d.success){alert('❌ '+d.error);btn.disabled=false;btn.innerHTML=orig;return;}
                // Import runs in the background (one Amazon page per order); show live progress, then reload
                const poll=setInterval(async()=>{
                    try{
                        const s=await (await fetch('/api/import/status')).json();
                        if(s.running){btn.innerHTML='<div class="loader"></div> '+(s.stage||'Importing...');return;}
                        clearInterval(poll);
                        alert('✅ '+(s.message||'Import finished.'));
                        location.reload();
                    }catch(e){}
                },1500);
            }catch(e){alert('❌ '+e.message);btn.disabled=false;btn.innerHTML=orig;}
        }
        async function autoSaveEmail(){
            const email=document.getElementById('email-input').value;
            const password=document.getElementById('password-input').value;
            const indicator=document.getElementById('auto-save-indicator');
            const testBtn=document.getElementById('test-email-btn');
            const scanBtn=document.getElementById('scan-orders-btn');
            if(email && password){
                try{
                    const r=await fetch('/api/save-email',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({email,password})});
                    const d=await r.json();
                    if(d.success){indicator.textContent='✓ Saved';indicator.classList.add('show');setTimeout(()=>indicator.classList.remove('show'),2000);testBtn.disabled=false;if(scanBtn)scanBtn.disabled=false;}
                }catch(e){}
            }
        }
        async function saveProductSettings(id){
            const form=document.getElementById('settings-form-'+id);
            const data=new FormData(form);
            const indicator=document.getElementById('save-indicator-'+id);
            try{
                const r=await fetch('/api/product/'+id+'/settings',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(Object.fromEntries(data))});
                const d=await r.json();
                if(d.success){indicator.textContent='✓ Saved';indicator.classList.add('show');setTimeout(()=>indicator.classList.remove('show'),2000);}
            }catch(e){}
        }
        function toggleSettings(id){const el=document.getElementById('settings-'+id);el.classList.toggle('show');}
        function openModal(id){document.getElementById('modal-'+id).classList.add('show');document.body.style.overflow='hidden';}
        function closeModal(id){document.getElementById('modal-'+id).classList.remove('show');document.body.style.overflow='auto';}
        let emailTimeout;
        function debounceEmailSave(){clearTimeout(emailTimeout);emailTimeout=setTimeout(autoSaveEmail,1000);}
        async function scanRecalls(btn){
            const orig=btn.innerHTML;btn.disabled=true;btn.innerHTML='<div class="loader"></div> Scanning CPSC...';
            try{const r=await fetch('/api/scan-recalls',{method:'POST'});const d=await r.json();alert(d.success?'✅ '+d.message:'❌ '+(d.error||'Failed'));if(d.success)location.reload();}
            catch(e){alert('❌ '+e.message);}
            btn.disabled=false;btn.innerHTML=orig;
        }
        async function dismissRecall(pid){
            if(!confirm('Dismiss this recall permanently?\\n\\nYou will NOT be notified about this recall again.\\nTo undo, click Re-check on the product card.'))return;
            try{const r=await fetch('/api/dismiss-recall/'+pid,{method:'POST'});const d=await r.json();if(d.success)location.reload();}
            catch(e){alert('❌ '+e.message);}
        }
        async function amazonConnect(btn){
            const msg=document.getElementById('amazon-login-msg');
            btn.disabled=true;
            try{
                const r=await fetch('/api/amazon/login',{method:'POST'});const d=await r.json();
                msg.textContent=d.message||'';
                if(!d.success){btn.disabled=false;return;}
                let fin=document.getElementById('amazon-finish-btn');
                if(!fin){fin=document.createElement('button');fin.id='amazon-finish-btn';fin.type='button';fin.className='btn btn-secondary btn-sm';fin.style.marginLeft='8px';fin.textContent="I've signed in - finish now";fin.onclick=async()=>{fin.disabled=true;try{await fetch('/api/amazon/login/finish',{method:'POST'});}catch(e){}setTimeout(()=>{fin.disabled=false;},4000);};msg.parentNode.insertBefore(fin,msg.nextSibling);}
                const poll=setInterval(async()=>{
                    try{const s=await (await fetch('/api/amazon/status')).json();
                        msg.textContent=s.message||'';
                        fin.style.display=(s.running&&s.status==='waiting')?'inline-flex':'none';
                        if(!s.running){clearInterval(poll);btn.disabled=false;fin.remove();if(s.status==='connected')setTimeout(()=>location.reload(),2500);}
                    }catch(e){}
                },2000);
            }catch(e){msg.textContent='❌ '+e.message;btn.disabled=false;}
        }
        async function amazonDisconnect(btn){
            if(!confirm('Disconnect Amazon? The tracker will forget its Amazon sign-in. Your tracked items stay.'))return;
            btn.disabled=true;
            try{const d=await (await fetch('/api/amazon/disconnect',{method:'POST'})).json();if(d.success)location.reload();else{alert('⚠ '+d.error);btn.disabled=false;}}catch(e){btn.disabled=false;}
        }
        async function dismissOrder(oid,btn){
            btn.disabled=true;
            try{await fetch('/api/orders/'+encodeURIComponent(oid)+'/dismiss',{method:'POST'});const row=document.getElementById('order-'+oid);if(row)row.remove();}catch(e){btn.disabled=false;}
        }
        async function dismissUpdate(ver){
            try{const r=await fetch('/api/dismiss-update/'+ver,{method:'POST'});const d=await r.json();if(d.success){const b=document.getElementById('update-banner');if(b)b.remove();}}
            catch(e){}
        }
        async function checkForUpdates(btn){
            const orig=btn.innerHTML;btn.disabled=true;btn.innerHTML='<div class="loader"></div> Checking...';
            const status=document.getElementById('update-status');
            if(status)status.innerHTML='';
            try{
                const r=await fetch('/api/check-for-updates',{method:'POST'});
                const d=await r.json();
                if(d.success){
                    if(d.update_available){
                        if(status)status.innerHTML='🆕 v'+d.latest_version+' is available! <a href="'+d.url+'" target="_blank" style="color:var(--info);">Download</a>';
                    }else{
                        if(status)status.innerHTML='<span style="color:var(--success);">✓ You are on the latest version</span>';
                    }
                }else{
                    if(status)status.innerHTML='<span style="color:var(--danger);">⚠ Could not check (offline?)</span>';
                }
            }catch(e){if(status)status.innerHTML='<span style="color:var(--danger);">⚠ '+e.message+'</span>';}
            btn.disabled=false;btn.innerHTML=orig;
        }
    </script>
</body>
</html>
"""

INDEX_TPL = """
{% extends "layout" %}
{% block content %}
{% if update_available %}
<div id="update-banner" class="flash" style="background:var(--info-soft);color:var(--text);justify-content:space-between;">
    <span><strong>Update available:</strong> v{{ update_version }} (you have v{{ current_version }})</span>
    <span style="display:flex;gap:8px;align-items:center;">
        <a href="{{ update_url }}" target="_blank" class="btn btn-info btn-sm">Download update</a>
        <button onclick="dismissUpdate({{update_version}})" class="icon-btn" title="Dismiss this version"><svg class="ico"><use href="#i-x"/></svg></button>
    </span>
</div>
{% endif %}

{% if not (settings.amazon_connected and email_configured) %}
<div class="card setup-card">
    <h2>Finish setup - two steps</h2>
    <p style="font-size:0.86em;color:var(--muted);margin-bottom:14px;">After this the tracker runs by itself: it finds what you buy on Amazon, watches new and used prices for {{ settings.default_expiration_days }} days, and emails you when something is cheaper than you paid.</p>
    <div style="display:flex;flex-direction:column;gap:10px;">
        <div class="setup-step">
            <div><strong><span class="num-dot {{ 'done' if settings.amazon_connected }}">{{ '✓' if settings.amazon_connected else '1' }}</span>Connect your Amazon account</strong>
                <div style="font-size:0.8em;color:var(--muted);margin-top:2px;">A browser window opens - sign in to Amazon and tick "Keep me signed in". The tracker never sees your password.</div></div>
            {% if not settings.amazon_connected %}{% if server_mode %}<a class="btn btn-primary btn-sm" href="/settings#amazon-card">Connect</a>{% else %}<button class="btn btn-primary btn-sm" onclick="amazonConnect(this)">Connect Amazon</button>{% endif %}{% endif %}
        </div>
        <div id="amazon-login-msg" style="font-size:0.82em;color:var(--info);"></div>
        <div class="setup-step">
            <div><strong><span class="num-dot {{ 'done' if email_configured }}">{{ '✓' if email_configured else '2' }}</span>Add your Gmail so alerts can reach you</strong>
                <div style="font-size:0.8em;color:var(--muted);margin-top:2px;">Your Gmail address and a Gmail App Password (not your normal password). Alerts are sent from and to that address.</div></div>
            {% if not email_configured %}<a class="btn btn-primary btn-sm" href="/settings#email-card">Add Gmail</a>{% endif %}
        </div>
    </div>
</div>
{% endif %}

<div class="page-head">
    <div>
        <h1>Your tracked orders</h1>
        <div class="status-line" style="margin-top:6px;flex-wrap:wrap;">
            <span class="pulse"></span>
            <span>Last check <strong style="color:var(--text);">{{ last_run_time }}</strong></span>
            {% if checking_now %}<span>·</span><span style="color:var(--info);font-weight:600;">checking all items now…</span>
            {% elif next_run_time %}<span>·</span><span>next around {{ next_run_time }}</span>{% endif %}
            <span>·</span>
            <span class="amazon-status">{% if settings.amazon_connected and settings.amazon_auth_state != 'signed_out' %}<i class="dot ok"></i>Amazon connected{% elif settings.amazon_connected %}<i class="dot warn"></i><a href="/settings#amazon-card">Amazon sign-in needed</a>{% else %}<i class="dot"></i><a href="/settings#amazon-card">Amazon not connected</a>{% endif %}</span>
        </div>
    </div>
    <div class="toolbar">
        <button class="btn btn-secondary" onclick="scanOrders(this)" {% if not email_configured and not settings.amazon_connected %}disabled title="Set up Gmail or connect Amazon in Settings first"{% endif %}><svg class="ico"><use href="#i-mail"/></svg>Import orders</button>
        <button class="btn btn-secondary" onclick="scanRecalls(this)"><svg class="ico"><use href="#i-shield"/></svg>Scan recalls</button>
        <form action="/check-all" method="POST" style="margin:0;"><button class="btn btn-primary" {% if checking_now %}disabled title="A check is already running"{% endif %}><svg class="ico"><use href="#i-bolt"/></svg>{{ 'Checking…' if checking_now else 'Check all now' }}</button></form>
    </div>
</div>

<div class="stats-grid">
    <div class="stat-card">
        <div class="stat-top">Tracking <span class="stat-chip orange"><svg class="ico"><use href="#i-box"/></svg></span></div>
        <div class="stat-value">{{ stats.active }}</div>
        <div class="stat-label">{{ stats.from_orders }} from your orders</div>
    </div>
    <div class="stat-card">
        <div class="stat-top">Cheaper now <span class="stat-chip green"><svg class="ico"><use href="#i-down"/></svg></span></div>
        <div class="stat-value {{ 'green' if stats.cheaper else '' }}">{{ stats.cheaper }}</div>
        <div class="stat-label">below what you paid</div>
    </div>
    <div class="stat-card">
        <div class="stat-top">Potential savings <span class="stat-chip green"><svg class="ico"><use href="#i-tag"/></svg></span></div>
        <div class="stat-value {{ 'green' if stats.savings > 0 else '' }}">${{ "{:,.2f}".format(stats.savings) }}</div>
        <div class="stat-label">if you rebought at today's best price</div>
    </div>
    <div class="stat-card">
        <div class="stat-top">Alerts today <span class="stat-chip indigo"><svg class="ico"><use href="#i-bell"/></svg></span></div>
        <div class="stat-value">{{ stats.alerts_today }}</div>
        <div class="stat-label">{{ stats.at_target }} at your target price</div>
    </div>
    <div class="stat-card">
        <div class="stat-top">Recalls <span class="stat-chip {{ 'red' if stats.recalls else 'green' }}"><svg class="ico"><use href="#i-shield"/></svg></span></div>
        <div class="stat-value {{ 'red' if stats.recalls else '' }}">{{ stats.recalls }}</div>
        <div class="stat-label">{{ 'need your attention' if stats.recalls else 'none found' }}</div>
    </div>
</div>

{% if settings.amazon_connected and settings.amazon_auth_state == 'signed_out' %}
<div class="notice"><span>Amazon signed the tracker out, so new orders can't be read yet.</span><a href="/settings#amazon-card">Reconnect</a></div>
{% endif %}
{% if stats.no_rule %}
<div class="notice muted"><span>{{ stats.no_rule }} item(s) have no alert rule, so you won't be emailed about them.</span><a href="/settings" style="color:var(--info);">Set global thresholds</a></div>
{% endif %}

{% if pending_orders %}
<div class="card" style="border-color:rgba(180,83,9,0.35);">
    <div class="section-header" style="margin:0 0 6px;"><h2>Orders waiting for their item list <span class="pill">{{ pending_orders|length }}</span></h2>
        <button class="btn btn-info btn-sm" onclick="scanOrders(this)">Read them now</button></div>
    <p style="font-size:0.8em;color:var(--muted);margin:0 0 8px;">Amazon's emails no longer name the items.
    {% if settings.amazon_connected %}The tracker will read these from your Amazon account.{% else %}<a href="/settings#amazon-card" style="color:var(--info);">Connect your Amazon account</a>, or open the order and click the "Send to Price Tracker" bookmark.{% endif %}</p>
    {% for o in pending_orders %}
    <div id="order-{{o.order_id}}" class="order-row">
        <div><a class="oid" href="https://www.amazon.com/gp/your-account/order-details?orderID={{o.order_id}}" target="_blank">{{ o.order_id }}</a>
        <span style="color:var(--muted);"> · {{ o.hint or 'items unknown' }}{% if o.order_date %} · {{ o.order_date.strftime('%b %d') }}{% endif %}{% if o.last_error %} · {{ o.last_error }}{% endif %}</span></div>
        <button class="icon-btn" onclick="dismissOrder('{{o.order_id}}',this)" title="Stop trying this order"><svg class="ico"><use href="#i-x"/></svg></button>
    </div>
    {% endfor %}
</div>
{% endif %}
{% if skipped_orders %}
<details class="skipped"><summary>Not tracked: {{ skipped_orders|length }} order(s) (cancelled, grocery, gift card, or unreadable)</summary>
    {% for o in skipped_orders %}<div style="padding:4px 0 0 12px;"><a href="https://www.amazon.com/gp/your-account/order-details?orderID={{o.order_id}}" target="_blank">{{ o.order_id }}</a> · {{ o.status }}{% if o.last_error %} · {{ o.last_error }}{% endif %}</div>{% endfor %}
</details>
{% endif %}

<div class="card" style="padding:16px 18px;">
    <form action="/add" method="POST" class="add-bar">
        <textarea name="urls" rows="1" placeholder="Add items: paste Amazon links or ASINs, one per line"></textarea>
        <input type="number" name="paid" placeholder="Paid $" step="0.01" min="0" style="width:110px;" title="What you paid - drops are measured from this">
        <input type="number" name="price" placeholder="Target $" step="0.01" min="0" style="width:110px;">
        <select name="expiration" style="width:160px;"><option value="">Track {{ settings.default_expiration_days }} days</option><option value="7">7 days</option><option value="14">14 days</option><option value="30">30 days</option><option value="60">60 days</option><option value="0">Never expire</option></select>
        <button class="btn btn-primary" style="height:44px;"><svg class="ico"><use href="#i-plus"/></svg>Track</button>
    </form>
</div>

{% if products %}
<div class="section-header">
    <h2>Tracked items <span class="pill">{{ products|length }}</span></h2>
    <div style="display:flex;gap:6px;align-items:center;">
        <select onchange="window.location='/?sort='+this.value">
            <option value="newest" {{'selected' if current_sort=='newest' else ''}}>Newest added</option>
            <option value="oldest" {{'selected' if current_sort=='oldest' else ''}}>Oldest added</option>
            <option value="order_date" {{'selected' if current_sort=='order_date' else ''}}>Order date</option>
            <option value="expiring" {{'selected' if current_sort=='expiring' else ''}}>Return window ending</option>
            <option value="savings" {{'selected' if current_sort=='savings' else ''}}>Most you'd save</option>
            <option value="last_checked" {{'selected' if current_sort=='last_checked' else ''}}>Last checked</option>
            <option value="price_low" {{'selected' if current_sort=='price_low' else ''}}>Price: low to high</option>
            <option value="price_high" {{'selected' if current_sort=='price_high' else ''}}>Price: high to low</option>
            <option value="biggest_drop" {{'selected' if current_sort=='biggest_drop' else ''}}>Biggest $ drop</option>
            <option value="pct_drop" {{'selected' if current_sort=='pct_drop' else ''}}>Biggest % drop</option>
            <option value="name" {{'selected' if current_sort=='name' else ''}}>Name A-Z</option>
        </select>
        <form action="/archive-expired" method="POST" style="margin:0;"><button class="btn btn-ghost btn-sm" title="Move items past their return window to the Archive"><svg class="ico"><use href="#i-archive"/></svg>Archive expired</button></form>
        <form action="/clear-all" method="POST" style="margin:0;"><button class="icon-btn danger" title="Delete all tracked items" onclick="return confirm('Delete ALL tracked products?')"><svg class="ico"><use href="#i-trash"/></svg></button></form>
    </div>
</div>
<div class="grid">
{% for p in products %}
{% set best = p.best_price() %}
{% set has_drop = p.purchase_price and best and best < p.purchase_price %}
<div class="card product-card {{ 'has-drop' if has_drop }}">
    <div class="product-head">
        {% if p.image_url %}<a class="thumb" href="{{p.url}}" target="_blank"><img src="{{ p.image_url }}" alt="" loading="lazy" referrerpolicy="no-referrer"></a>
        {% else %}<a class="thumb placeholder" href="{{p.url}}" target="_blank"><svg class="ico"><use href="#i-box"/></svg></a>{% endif %}
        <div class="product-main">
            <div class="chips">
                {% if p.expires_at %}
                    {% set days_left = ((p.expires_at - now).days) %}
                    {% if days_left <= 0 %}<span class="badge badge-danger">Return window closed</span>
                    {% elif days_left <= 3 %}<span class="badge badge-warning">{{ days_left }}d left to return</span>
                    {% elif days_left <= 7 %}<span class="badge badge-accent">{{ days_left }}d left</span>
                    {% else %}<span class="badge badge-muted">{{ days_left }}d left</span>{% endif %}
                {% else %}<span class="badge badge-muted">No expiry</span>{% endif %}
                {% if p.source == 'email' %}{% if p.order_url() %}<a class="badge badge-info order-link" href="{{ p.order_url() }}" target="_blank" title="Open this order on Amazon">{% else %}<span class="badge badge-info">{% endif %}Order{% if p.quantity and p.quantity > 1 %} ×{{ p.quantity }}{% endif %}{% if p.purchase_condition %} · {{ p.purchase_condition }}{% endif %}{% if p.order_url() %}</a>{% else %}</span>{% endif %}{% endif %}
                {% if has_drop %}<span class="badge badge-success">Cheaper now</span>{% endif %}
                {% if not p.has_alert_rule(settings) %}<span class="badge badge-muted" title="No alert rule - set one with Alerts, or turn on global thresholds">No alert rule</span>{% endif %}
            </div>
            <div class="product-title"><a href="{{p.url}}" target="_blank" title="{{ p.title }}">{{ p.title }}</a></div>
        </div>
        <form action="/delete/{{p.id}}" method="POST" style="margin:0;"><button class="delete-btn" onclick="return confirm('Delete this item?')" title="Delete"><svg class="ico"><use href="#i-x"/></svg></button></form>
    </div>

    {% if p.recall_status == 'matched' %}
    <div class="recall-banner">
        <strong>Recall alert</strong>{% if p.recall_date %} <span style="opacity:0.7;">· recalled {{ p.recall_date[:10] }}</span>{% endif %}
        <div class="recall-details">
            {{ p.recall_title or 'Product recall detected' }}
            {% if p.recall_hazard %}<br><strong>Hazard:</strong> {{ p.recall_hazard[:200] }}{% endif %}
            {% if p.recall_remedy %}<br><strong style="color:var(--success);">Remedy:</strong> {{ p.recall_remedy[:200] }}{% endif %}
        </div>
        <div class="recall-actions">
            {% if p.recall_url %}<a href="{{ p.recall_url }}" target="_blank" class="recall-btn recall-btn-link">Full details</a>{% endif %}
            <button class="recall-btn recall-btn-dismiss" onclick="dismissRecall({{p.id}})">Dismiss</button>
        </div>
    </div>
    {% endif %}

    <div class="prices-row {{ '' if p.purchase_price else 'two' }}">
        {% if p.purchase_price %}
        <div class="price-col">
            <label>You paid</label>
            <div class="price-display price-paid">${{ "%.2f"|format(p.purchase_price) }}</div>
        </div>
        {% endif %}
        <div class="price-col">
            <label>New</label>
            <div class="price-display price-new {{ 'price-hit' if p.current_new_price and ((p.target_price and p.current_new_price <= p.target_price) or (p.purchase_price and p.current_new_price < p.purchase_price)) }}">
                {% if p.current_new_price %}${{ "%.2f"|format(p.current_new_price) }}{% else %}<span class="price-na">--</span>{% endif %}
            </div>
            {% if p.current_new_price and p.purchase_price and p.current_new_price < p.purchase_price %}
            <div class="drop-indicator">−{{ "%.0f"|format((p.purchase_price - p.current_new_price) / p.purchase_price * 100) }}% · ${{ "%.2f"|format(p.purchase_price - p.current_new_price) }}</div>
            {% elif p.current_new_price and p.purchase_price and p.current_new_price > p.purchase_price %}
            <div class="up-indicator">+{{ "%.0f"|format((p.current_new_price - p.purchase_price) / p.purchase_price * 100) }}% vs paid</div>
            {% endif %}
            {% if p.lowest_new_price %}<div class="history-row"><span class="low">L ${{ "%.2f"|format(p.lowest_new_price) }}</span>{% if p.highest_new_price %}<span class="high">H ${{ "%.2f"|format(p.highest_new_price) }}</span>{% endif %}</div>{% endif %}
        </div>
        <div class="price-col">
            <label title="{{ p.current_used_condition or '' }}">Used{% if p.current_used_condition and p.current_used_price and p.current_used_condition != 'Used' %} · {{ p.current_used_condition|replace('Used - ', '') }}{% endif %}</label>
            <div class="price-display price-used {{ 'price-hit' if p.current_used_price and ((p.target_price and p.current_used_price <= p.target_price) or (p.purchase_price and p.current_used_price < p.purchase_price)) }}">
                {% if p.current_used_price %}${{ "%.2f"|format(p.current_used_price) }}{% else %}<span class="price-na">--</span>{% endif %}
            </div>
            {% set used_ref = p.purchase_price or p.highest_used_price %}
            {% if p.current_used_price and used_ref and p.current_used_price < used_ref %}
            <div class="drop-indicator">−{{ "%.0f"|format((used_ref - p.current_used_price) / used_ref * 100) }}% · ${{ "%.2f"|format(used_ref - p.current_used_price) }}</div>
            {% endif %}
            {% if p.lowest_used_price %}<div class="history-row"><span class="low">L ${{ "%.2f"|format(p.lowest_used_price) }}</span>{% if p.highest_used_price %}<span class="high">H ${{ "%.2f"|format(p.highest_used_price) }}</span>{% endif %}</div>{% endif %}
        </div>
    </div>

    <div class="price-chart">
        {% set sp = p.sparkline() %}
        <div class="chart-header">
            <span class="chart-title">Price history{% if sp.total > sp.n %} · last {{ sp.n }} of {{ sp.total }}{% elif sp.total %} · {{ sp.total }} checks{% endif %}</span>
            {% if p.screenshot_main or p.screenshot_offers %}<button class="screenshot-btn" onclick="openModal({{p.id}})"><svg class="ico" style="width:14px;height:14px;"><use href="#i-camera"/></svg>Screenshots</button>{% endif %}
        </div>
        {% if sp.n > 1 %}
        <svg class="spark" viewBox="0 0 300 56" preserveAspectRatio="none">
            {% if sp.paid_y is not none %}<line class="paid" x1="0" x2="300" y1="{{ sp.paid_y }}" y2="{{ sp.paid_y }}" vector-effect="non-scaling-stroke"/>{% endif %}
            {% if sp.new_area %}<path class="area" d="{{ sp.new_area }}"/>{% endif %}
            {% if sp.new_path %}<path class="new" d="{{ sp.new_path }}" vector-effect="non-scaling-stroke"/>{% endif %}
            {% if sp.used_path %}<path class="used" d="{{ sp.used_path }}" vector-effect="non-scaling-stroke"/>{% endif %}
        </svg>
        <div class="chart-scale"><span>${{ "%.2f"|format(sp.lo) }} – ${{ "%.2f"|format(sp.hi) }}</span><span>{{ sp.first_date }} → {{ sp.last_date }}</span></div>
        <div class="chart-legend"><span><i class="dot new"></i>New</span>{% if sp.used_path %}<span><i class="dot used"></i>Used</span>{% endif %}{% if sp.paid_y is not none %}<span><i class="dot paid"></i>Paid</span>{% endif %}</div>
        {% elif sp.total > 1 %}<div class="no-chart">Waiting for price data…</div>
        {% else %}<div class="no-chart">Chart appears after 2+ checks</div>{% endif %}
    </div>

    <div id="settings-{{p.id}}" class="product-settings">
        <h4><svg class="ico"><use href="#i-bell"/></svg>Alert rules <span id="save-indicator-{{p.id}}" class="auto-save-indicator"></span></h4>
        {% if settings.global_alerts_enabled %}
        <div class="global-override-notice">Global thresholds are on, so the drop rules below are paused. <a href="/settings">Edit global settings</a></div>
        {% endif %}
        <form id="settings-form-{{p.id}}" onchange="saveProductSettings({{p.id}})">
            <div class="threshold-grid">
                <div class="threshold-group">
                    <label>New price drop
                        <span class="tooltip"><i class="info-icon">i</i><span class="tooltip-text">Alert when the NEW price drops by this % or $ amount from what you paid. Leave blank to turn off.</span></span>
                    </label>
                    <div class="threshold-inputs">
                        <input type="number" name="alert_new_pct" value="{{ p.alert_new_pct if p.alert_new_pct else '' }}" placeholder="% drop" step="0.1" min="0" {{ 'disabled' if settings.global_alerts_enabled }}>
                        <input type="number" name="alert_new_dollars" value="{{ p.alert_new_dollars if p.alert_new_dollars else '' }}" placeholder="$ drop" step="0.01" min="0" {{ 'disabled' if settings.global_alerts_enabled }}>
                    </div>
                </div>
                <div class="threshold-group">
                    <label>Used price drop
                        <span class="tooltip"><i class="info-icon">i</i><span class="tooltip-text">Alert when a USED offer is this % or $ amount below what you paid. Leave blank to turn off.</span></span>
                    </label>
                    <div class="threshold-inputs">
                        <input type="number" name="alert_used_pct" value="{{ p.alert_used_pct if p.alert_used_pct else '' }}" placeholder="% drop" step="0.1" min="0" {{ 'disabled' if settings.global_alerts_enabled }}>
                        <input type="number" name="alert_used_dollars" value="{{ p.alert_used_dollars if p.alert_used_dollars else '' }}" placeholder="$ drop" step="0.01" min="0" {{ 'disabled' if settings.global_alerts_enabled }}>
                    </div>
                </div>
                <div class="threshold-group">
                    <label>Target price</label>
                    <input type="number" name="target_price" value="{{ p.target_price if p.target_price else '' }}" placeholder="Alert when price ≤ this" step="0.01" min="0">
                </div>
                <div class="threshold-group">
                    <label>What you paid <span style="text-transform:none;font-weight:500;">(edit if wrong)</span></label>
                    <input type="number" name="purchase_price" value="{{ p.purchase_price if p.purchase_price else '' }}" placeholder="Purchase price" step="0.01" min="0">
                </div>
            </div>
            <div class="settings-note">All fields optional. Items with no rule of their own use the default rule from Settings. {% if (settings.alert_match_mode or 'all') == 'all' %}With both a % and a $ set, both must be met.{% else %}With both a % and a $ set, either one is enough.{% endif %} <a href="/settings" style="color:var(--info);">Change</a></div>
        </form>
    </div>

    <div class="product-meta">
        <span><svg class="ico" style="width:14px;height:14px;"><use href="#i-target"/></svg>{{ "Target $%.2f"|format(p.target_price) if p.target_price else 'No target' }}</span>
        {% if p.return_by %}<span title="Return deadline read from your Amazon order page"><svg class="ico" style="width:14px;height:14px;"><use href="#i-restore"/></svg>Return by {{ p.return_by.strftime('%b %d') }}</span>
        {% elif p.expires_at %}<span title="Estimated: order date + {{ settings.default_expiration_days }} days"><svg class="ico" style="width:14px;height:14px;"><use href="#i-restore"/></svg>~{{ p.expires_at.strftime('%b %d') }} (est.)</span>{% endif %}
        {% if p.recall_status == 'dismissed' %}<span>Recall dismissed · <a href="#" onclick="dismissRecall({{p.id}});return false;">re-check</a></span>
        {% elif p.last_recall_check and p.recall_status != 'matched' %}<span class="recall-ok" title="Checked {{ p.last_recall_check.strftime('%b %d') }}"><svg class="ico" style="width:13px;height:13px;"><use href="#i-shield"/></svg>No recalls</span>{% endif %}
        <span><svg class="ico" style="width:14px;height:14px;"><use href="#i-clock"/></svg>{{ p.last_checked.strftime('%b %d, %I:%M %p') if p.last_checked else 'Not checked yet' }}</span>
    </div>
    <div id="status-{{p.id}}" class="check-status"></div>
    <div class="actions-row">
        <button class="btn btn-secondary btn-sm" onclick="checkProduct({{p.id}},this)"><svg class="ico"><use href="#i-bolt"/></svg>Check now</button>
        <button class="btn btn-ghost btn-sm" onclick="toggleSettings({{p.id}})"><svg class="ico"><use href="#i-bell"/></svg>Alerts{% if p.has_own_thresholds() or p.target_price %} · on{% endif %}</button>
        <span class="grow"></span>
        <form action="/archive/{{p.id}}" method="POST" style="margin:0;"><button class="btn btn-ghost btn-sm" title="Move to Archive"><svg class="ico"><use href="#i-archive"/></svg>Archive</button></form>
    </div>
</div>
{% if p.screenshot_main or p.screenshot_offers %}
<div id="modal-{{p.id}}" class="modal" onclick="if(event.target===this)closeModal({{p.id}})">
    <span class="modal-close" onclick="closeModal({{p.id}})">&times;</span>
    <div class="modal-content">
        <h3>{{ p.title }}</h3>
        {% if p.screenshot_main %}<h4>Product page</h4><img src="/static/screenshots/{{p.screenshot_main}}" alt="Main page screenshot">{% endif %}
        {% if p.screenshot_offers %}<h4>All offers (new &amp; used)</h4><img src="/static/screenshots/{{p.screenshot_offers}}" alt="Offers page screenshot">{% endif %}
    </div>
</div>
{% endif %}
{% endfor %}
</div>
{% else %}
<div class="card empty-state"><div class="empty-state-icon"><svg class="ico"><use href="#i-box"/></svg></div><h3>Nothing tracked yet</h3><p style="margin-top:8px;">Paste Amazon links or ASINs above to start tracking.<br>Or connect Amazon and Gmail in <a href="/settings" style="color:var(--accent);">Settings</a> to import your orders automatically.</p></div>
{% endif %}
{% endblock %}
"""

ARCHIVE_TPL = """
{% extends "layout" %}
{% block content %}
<div class="page-head">
    <div><h1>Archive</h1><p>Items past their return window, returned, archived by hand, or skipped as gift cards. Recalls are still checked for everything here.</p></div>
    {% if products %}<form action="/delete-all-archived" method="POST" style="margin:0;"><button class="btn btn-soft-danger btn-sm" onclick="return confirm('Delete all archived items?')"><svg class="ico"><use href="#i-trash"/></svg>Delete all</button></form>{% endif %}
</div>
{% if products %}
<div class="grid">
{% for p in products %}
<div class="card product-card" {% if p.is_gift_card %}style="opacity:0.85;"{% endif %}>
    <div class="product-head">
        {% if p.image_url %}<a class="thumb" href="{{p.url}}" target="_blank"><img src="{{ p.image_url }}" alt="" loading="lazy" referrerpolicy="no-referrer"></a>
        {% else %}<a class="thumb placeholder" href="{{p.url}}" target="_blank"><svg class="ico"><use href="#i-{{ 'gift' if p.is_gift_card else 'box' }}"/></svg></a>{% endif %}
        <div class="product-main">
            <div class="chips">
                {% if p.is_gift_card %}<span class="badge badge-accent">Gift card · not price tracked</span>
                {% elif p.item_status %}<span class="badge badge-info">{{ p.item_status }}</span>{% endif %}
                <span class="badge badge-muted">Archived {{ p.archived_at.strftime('%b %d, %Y') if p.archived_at else '' }}</span>
            </div>
            <div class="product-title"><a href="{{p.url}}" target="_blank">{{ p.title }}</a></div>
        </div>
        <form action="/delete/{{p.id}}" method="POST" style="margin:0;"><button class="delete-btn" onclick="return confirm('Delete?')" title="Delete"><svg class="ico"><use href="#i-x"/></svg></button></form>
    </div>
    {% if not p.is_gift_card %}
    <div class="prices-row {{ '' if p.purchase_price else 'two' }}">
        {% if p.purchase_price %}<div class="price-col"><label>You paid</label><div class="price-display price-paid">${{ "%.2f"|format(p.purchase_price) }}</div></div>{% endif %}
        <div class="price-col"><label>Last new</label><div class="price-display price-new">{% if p.current_new_price %}${{ "%.2f"|format(p.current_new_price) }}{% else %}<span class="price-na">--</span>{% endif %}</div></div>
        <div class="price-col"><label>Last used</label><div class="price-display price-used">{% if p.current_used_price %}${{ "%.2f"|format(p.current_used_price) }}{% else %}<span class="price-na">--</span>{% endif %}</div></div>
    </div>
    {% endif %}
    <div class="actions-row">
        <form action="/restore/{{p.id}}" method="POST" style="margin:0;"><button class="btn btn-secondary btn-sm" {% if p.is_gift_card %}onclick="return confirm('This was skipped as a gift card. Restore it and track its price anyway?')"{% endif %}><svg class="ico"><use href="#i-restore"/></svg>Restore</button></form>
        <span class="grow"></span>
        <form action="/delete/{{p.id}}" method="POST" style="margin:0;"><button class="btn btn-ghost btn-sm" onclick="return confirm('Delete?')"><svg class="ico"><use href="#i-trash"/></svg>Delete</button></form>
    </div>
</div>
{% endfor %}
</div>
{% else %}
<div class="card empty-state"><div class="empty-state-icon"><svg class="ico"><use href="#i-archive"/></svg></div><h3>Nothing archived</h3></div>
{% endif %}
{% endblock %}
"""

# V38: "Send to Price Tracker" bookmark. Runs in YOUR browser on an amazon.com page, strips scripts,
# and posts the page to the tracker on this computer (127.0.0.1 is treated as a secure origin).
def _bookmarklet_token():
    """Per-install secret baked into the bookmark. Without it, any website you visit could post a
    hidden form to the tracker on 127.0.0.1 and add fake items or close real pending orders."""
    path = app_path('.bookmarklet_token')
    try:
        with open(path, encoding='utf-8') as f:
            tok = f.read().strip()
            if len(tok) >= 24: return tok
    except OSError:
        pass
    import secrets
    tok = secrets.token_urlsafe(24)
    try:
        write_private_file(path, tok)
    except OSError:
        pass
    return tok

BOOKMARKLET_TOKEN = _bookmarklet_token()

def bookmarklet_js(base_url=None):
    base = (base_url or f'http://127.0.0.1:{DEFAULT_PORT}').rstrip('/')
    return BOOKMARKLET_JS.replace(f'http://127.0.0.1:{DEFAULT_PORT}', base)

BOOKMARKLET_JS = ("javascript:(()=>{try{const d=document.documentElement.cloneNode(true);"
    "d.querySelectorAll('script,style,noscript,svg,iframe,link,template').forEach(e=>e.remove());"
    "const f=document.createElement('form');f.method='POST';f.target='_blank';f.acceptCharset='utf-8';"
    f"f.action='http://127.0.0.1:{DEFAULT_PORT}/import/page';"
    "const h=document.createElement('textarea');h.name='html';h.value=d.outerHTML;"
    "const u=document.createElement('input');u.name='url';u.value=location.href;"
    f"const k=document.createElement('input');k.name='token';k.value='{BOOKMARKLET_TOKEN}';"
    "f.append(h,u,k);f.style.display='none';document.body.append(f);f.submit();setTimeout(()=>f.remove(),2000);"
    "}catch(e){alert('Price Tracker: '+e.message)}})()")

BOOKMARKLET_RESULT_TPL = """<!DOCTYPE html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Price Tracker</title><style>body{font-family:system-ui,-apple-system,sans-serif;background:#0d1117;color:#e6edf3;display:flex;justify-content:center;padding:40px 16px}
.box{max-width:560px;width:100%;background:#161b22;border:1px solid #30363d;border-radius:12px;padding:24px}h2{margin:0 0 8px}ul{padding-left:18px}li{margin:4px 0;font-size:.92em}
.ok{color:#3fb950}.bad{color:#f85149}a{color:#58a6ff}.muted{color:#7d8590;font-size:.88em}</style></head><body><div class="box">
{% if ok %}<h2 class="ok">✓ Sent to Price Tracker</h2>
<p>{% if r.kind == 'order' %}Order {{ r.order_id }}: {{ r['items']|length }} item(s) found{% elif r.kind == 'list' %}{{ r.orders }} order(s) on this page{% else %}Product page{% endif %}
 - added {{ r.added }}, updated {{ r.updated }}.</p>
{% if r['items'] %}<div style="margin:10px 0;">{% for it in r['items'][:25] %}
<div style="display:flex;gap:10px;align-items:flex-start;padding:8px 0;border-top:1px solid #30363d;">
  {% if it.image %}<img src="{{ it.image }}" referrerpolicy="no-referrer" style="width:48px;height:48px;object-fit:contain;background:#fff;border-radius:6px;flex-shrink:0;">{% endif %}
  <div style="font-size:.92em;"><div>{{ it.title or it.asin }}{% if it.returned %} <span class="bad">(returned - not tracked)</span>{% elif it.return_closed %} <span class="muted">(return window closed - not tracked)</span>{% endif %}</div>
  <div class="muted">{{ it.asin }}{% if it.price %} · paid <strong style="color:#e6edf3;">${{ '%.2f'|format(it.price) }}</strong>{% else %} · price not found on this page{% endif %}{% if it.quantity and it.quantity > 1 %} · qty {{ it.quantity }}{% endif %}{% if it.return_by %} · return by {{ it.return_by.strftime('%b %d, %Y') }}{% endif %}</div></div>
</div>{% endfor %}</div>
<p class="muted">Check this against the order: if a title, price or date is wrong, this page was saved in the tracker's debug_pages folder - send that file to get the reader fixed.</p>{% endif %}
{% if r.note %}<p class="muted">{{ r.note }}</p>{% endif %}
{% else %}<h2 class="bad">Couldn't import that page</h2><p>{{ r.error }}</p>{% endif %}
<p><a href="{{ dash }}">Open the dashboard →</a></p></div></body></html>"""

SETTINGS_TPL = """
{% extends "layout" %}
{% block content %}
<div style="max-width:640px;margin:0 auto;">
    <div style="margin-bottom:24px;">
        <h1 style="margin:0;font-size:1.4em;font-weight:700;letter-spacing:-0.02em;">Settings</h1>
        <p style="color:var(--muted);font-size:0.9em;margin-top:4px;">Configure email, tracking, alerts, and recall monitoring.</p>
    </div>
    <form method="POST">
        <!-- Email Configuration -->
        <div class="card" id="email-card">
            <h3 style="margin:0 0 4px;font-size:1em;font-weight:700;display:flex;align-items:center;gap:8px;">Email <span id="auto-save-indicator" class="auto-save-indicator">✓ Saved</span></h3>
            <p style="font-size:0.82em;color:var(--muted);margin:0 0 16px;">Used for price drop alerts and importing your Amazon orders.</p>
            <div style="display:grid;grid-template-columns:1fr 1fr;gap:12px;">
                <div><label style="font-size:0.78em;color:var(--muted);font-weight:600;text-transform:uppercase;letter-spacing:0.04em;display:block;margin-bottom:6px;">Gmail Address</label>
                <input type="email" id="email-input" name="email" value="{{ settings.email_address }}" placeholder="you@gmail.com" oninput="debounceEmailSave()"></div>
                <div><label style="font-size:0.78em;color:var(--muted);font-weight:600;text-transform:uppercase;letter-spacing:0.04em;display:block;margin-bottom:6px;">App Password <span class="tooltip"><span class="info-icon">i</span><span class="tooltip-text"><strong>Gmail App Password</strong><br><br>This is NOT your regular Gmail password. Go to Google Account → Security → 2-Step Verification → App Passwords, then generate one for "Mail". It looks like "xxxx xxxx xxxx xxxx".</span></span> <a href="https://myaccount.google.com/apppasswords" target="_blank" style="font-size:0.9em;color:var(--info);text-decoration:none;">↗ Get one</a></label>
                <input type="password" id="password-input" name="password" value="{{ settings.email_password }}" placeholder="xxxx xxxx xxxx xxxx" oninput="debounceEmailSave()"></div>
            </div>
            <div style="display:flex;gap:8px;margin-top:14px;">
                <button type="button" id="test-email-btn" class="btn btn-secondary btn-sm" onclick="testEmail(this)" {% if not settings.email_address or not settings.email_password %}disabled{% endif %}>Test Email</button>
                <button type="button" id="scan-orders-btn" class="btn btn-info btn-sm" onclick="scanOrders(this)" {% if not settings.email_address or not settings.email_password %}disabled{% endif %}>Import Orders Now</button>
            </div>
            <p style="font-size:0.78em;color:var(--muted);margin:10px 0 0;">Credentials auto-save as you type.</p>
        </div>
        
        <!-- Amazon Account (V38) -->
        <div class="card" id="amazon-card">
            <h3 style="margin:0 0 4px;font-size:1em;font-weight:700;display:flex;align-items:center;gap:8px;">Amazon Account
                <span class="tooltip"><span class="info-icon">i</span>
                    <span class="tooltip-text"><strong>Why this exists</strong><br><br>Since July 2026 Amazon's order emails only say things like "1 Kitchen item". The order number is still in the email, so the tracker opens that order's page on Amazon, in its own signed-in browser, to read the exact product, ASIN and price you paid. You sign in once in a normal browser window; your password is never seen or stored by the tracker.</span>
                </span>
            </h3>
            <p style="font-size:0.82em;color:var(--muted);margin:0 0 14px;">Reads your order pages so new-style Amazon emails still become tracked items. Also picks up orders straight from Your Orders.</p>
            <div id="amazon-status" style="font-size:0.88em;margin-bottom:12px;">
                {% if settings.amazon_connected and settings.amazon_auth_state == 'signed_out' %}<span class="badge badge-warning">Sign-in needed</span> Amazon logged the tracker out. Click Reconnect.
                {% elif settings.amazon_connected %}<span class="badge badge-success">✓ Connected</span> Last read: {{ settings.last_amazon_sync.strftime('%b %d, %I:%M %p') if settings.last_amazon_sync else 'not yet' }}
                {% else %}<span class="badge badge-muted">Not connected</span>{% endif %}
                {% if pending_orders %}<div style="margin-top:6px;color:var(--warning);">{{ pending_orders }} order(s) waiting for their item list.</div>{% endif %}
            </div>
            <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center;">
                {% if not server_mode %}<button type="button" class="btn btn-primary btn-sm" onclick="amazonConnect(this)" {% if not playwright_ok %}disabled title="Browser component still installing - restart the tracker"{% endif %}>{{ 'Reconnect' if settings.amazon_connected else 'Connect Amazon' }}</button>{% endif %}
                {% if settings.amazon_connected or amazon_profile %}<button type="button" class="btn btn-secondary btn-sm" onclick="amazonDisconnect(this)">Disconnect</button>{% endif %}
                <label style="margin:0 0 0 auto;font-size:0.82em;font-weight:600;white-space:nowrap;">Read orders from account</label>
                <select name="amazon_sync_enabled" style="width:80px;"><option value="1" {{ 'selected' if settings.amazon_sync_enabled }}>On</option><option value="0" {{ 'selected' if not settings.amazon_sync_enabled }}>Off</option></select>
            </div>
            <div id="amazon-login-msg" style="font-size:0.82em;color:var(--info);margin-top:10px;"></div>
            <div style="border-top:1px solid var(--border);margin-top:16px;padding-top:14px;">
                <div style="font-size:0.85em;font-weight:600;margin-bottom:6px;">{{ 'Connect' if server_mode else 'Or connect' }} from another computer{% if server_mode %} (this tracker runs on a server){% endif %}</div>
                <p style="font-size:0.8em;color:var(--muted);margin:0 0 8px;">On your Mac or PC, download <code>amazon_price_tracker.py</code>, open Terminal, and paste this. A sign-in window opens there; when you finish, the sign-in is sent here. Do it again whenever Amazon asks you to sign in.</p>
                <div style="display:flex;gap:8px;align-items:center;">
                    <code id="connect-cmd" style="flex:1;font-size:0.74em;word-break:break-all;background:var(--surface);border:1px solid var(--border);padding:8px 10px;border-radius:6px;font-family:'JetBrains Mono',monospace;">python3 ~/Downloads/amazon_price_tracker.py --connect-amazon {{ connect_url }} {{ connect_key }}</code>
                    <button type="button" class="btn btn-secondary btn-sm" onclick="navigator.clipboard.writeText(document.getElementById('connect-cmd').textContent).then(()=>this.textContent='✓ Copied')">Copy</button>
                </div>
                <p style="font-size:0.75em;color:var(--muted);margin:6px 0 0;">The long code is this tracker's private key - don't share it.</p>
            </div>
            <div style="border-top:1px solid var(--border);margin-top:16px;padding-top:14px;">
                <div style="font-size:0.85em;font-weight:600;margin-bottom:6px;">Backup: "Send to Price Tracker" bookmark</div>
                <p style="font-size:0.8em;color:var(--muted);margin:0 0 10px;">Drag this button to your bookmarks bar. On any Amazon order page, Your Orders, or product page, click it and the page's items go straight into the tracker - no sign-in needed here.</p>
                <a href="{{ bookmarklet }}" onclick="alert('Drag this button to your bookmarks bar, then click it while viewing an Amazon order page.');return false;" style="display:inline-block;background:var(--accent);color:#fff;padding:7px 14px;border-radius:8px;font-weight:600;font-size:0.85em;text-decoration:none;cursor:grab;">Send to Price Tracker</a>
            </div>
        </div>

        <!-- Order Import -->
        <div class="card">
            <h3 style="margin:0 0 4px;font-size:1em;font-weight:700;display:flex;align-items:center;gap:8px;">Order Auto-Import
                <span class="tooltip"><span class="info-icon">i</span>
                    <span class="tooltip-text"><strong>Amazon Order Import</strong><br><br>Scans Gmail for Amazon order emails. Older emails still contain the product link (ASIN) and are imported directly. New-style emails only give the order number, which is then read from your Amazon account (see Amazon Account above).</span>
                </span>
            </h3>
            <p style="font-size:0.82em;color:var(--muted);margin:0 0 16px;">Automatically imports new Amazon orders from Gmail and your Amazon account.</p>
            <div style="display:grid;grid-template-columns:1fr 1fr;gap:12px;align-items:end;">
                <div>
                    <label style="font-size:0.78em;color:var(--muted);font-weight:600;text-transform:uppercase;letter-spacing:0.04em;display:block;margin-bottom:6px;">Auto-Import</label>
                    <select name="auto_import">
                        <option value="1" {{ 'selected' if settings.auto_import_orders }}>On</option>
                        <option value="0" {{ 'selected' if not settings.auto_import_orders }}>Off</option>
                    </select>
                </div>
                <div>
                    <label style="font-size:0.78em;color:var(--muted);font-weight:600;text-transform:uppercase;letter-spacing:0.04em;display:block;margin-bottom:6px;">Check Frequency</label>
                    <select name="import_frequency">
                        <option value="every_6h" {{ 'selected' if (settings.import_frequency or '') == 'every_6h' }}>Every 6 hours</option>
                        <option value="every_12h" {{ 'selected' if (settings.import_frequency or 'every_12h') == 'every_12h' }}>Every 12 hours</option>
                        <option value="daily" {{ 'selected' if (settings.import_frequency or '') == 'daily' }}>Once daily</option>
                    </select>
                </div>
            </div>
            <p style="font-size:0.78em;color:var(--muted);margin:10px 0 0;">Last import: {{ settings.last_email_scan.strftime('%b %d, %I:%M %p') if settings.last_email_scan else 'Never' }} · Recommended: every 12 hours catches orders within the same day.</p>
        </div>
        
        <!-- Tracking Duration -->
        <div class="card">
            <h3 style="margin:0 0 4px;font-size:1em;font-weight:700;">Tracking Duration</h3>
            <p style="font-size:0.82em;color:var(--muted);margin:0 0 16px;">How long to monitor prices after purchase.</p>
            <div style="display:grid;grid-template-columns:1fr 1fr;gap:12px;">
                <div>
                    <label style="font-size:0.78em;color:var(--muted);font-weight:600;text-transform:uppercase;letter-spacing:0.04em;display:block;margin-bottom:6px;">Track for (days)</label>
                    <input type="number" name="expiration_days" value="{{ settings.default_expiration_days }}" min="0" max="365">
                </div>
                <div>
                    <label style="font-size:0.78em;color:var(--muted);font-weight:600;text-transform:uppercase;letter-spacing:0.04em;display:block;margin-bottom:6px;">Auto-Archive Expired</label>
                    <select name="auto_archive"><option value="1" {{ 'selected' if settings.auto_archive }}>On</option><option value="0" {{ 'selected' if not settings.auto_archive }}>Off</option></select>
                </div>
            </div>
            <p style="font-size:0.78em;color:var(--muted);margin:10px 0 0;">For email-imported orders: expires X days from <strong>order date</strong> (covers the return window). For manual items: X days from when added. Set 0 for no expiration.</p>
        </div>
        
        <!-- Check Interval -->
        <div class="card">
            <h3 style="margin:0 0 4px;font-size:1em;font-weight:700;display:flex;align-items:center;gap:8px;">Price Check Interval
                <span class="tooltip"><span class="info-icon">i</span>
                    <span class="tooltip-text"><strong>Bot Detection Prevention</strong><br><br>The actual check time is randomized by ±{{ jitter }} minutes around your base interval. This creates a {{ min_hours }}-{{ max_hours }} hour window that looks more human-like to Amazon.</span>
                </span>
            </h3>
            <p style="font-size:0.82em;color:var(--muted);margin:0 0 16px;">How often to scrape Amazon for price changes.</p>
            <div style="display:grid;grid-template-columns:1fr 1fr;gap:12px;align-items:end;">
                <div>
                    <label style="font-size:0.78em;color:var(--muted);font-weight:600;text-transform:uppercase;letter-spacing:0.04em;display:block;margin-bottom:6px;">Base Interval (minutes)</label>
                    <input type="number" name="check_interval" value="{{ settings.check_interval_minutes }}" min="60" max="1440">
                </div>
                <div style="font-size:0.82em;color:var(--muted);padding-bottom:12px;font-family:'JetBrains Mono','DM Sans',monospace;">{{ min_hours }}–{{ max_hours }} hrs<br><span style="font-size:0.9em;">randomized</span></div>
            </div>
        </div>
        
        <!-- Global Alerts -->
        <div class="card">
            <h3 style="margin:0 0 4px;font-size:1em;font-weight:700;display:flex;align-items:center;gap:8px;">Global Alert Thresholds
                <span class="tooltip"><span class="info-icon">i</span>
                    <span class="tooltip-text"><strong>Global Thresholds</strong><br><br>When enabled, these thresholds apply to ALL products, overriding individual settings. Great for "alert me if anything drops 10%".</span>
                </span>
            </h3>
            <p style="font-size:0.82em;color:var(--muted);margin:0 0 16px;">Apply the same alert rules to every tracked product.</p>
            <div style="display:flex;gap:12px;align-items:center;margin-bottom:16px;">
                <label style="margin:0;font-size:0.85em;font-weight:600;white-space:nowrap;">Enable</label>
                <select name="global_alerts_enabled" style="width:80px;"><option value="0" {{ 'selected' if not settings.global_alerts_enabled }}>Off</option><option value="1" {{ 'selected' if settings.global_alerts_enabled }}>On</option></select>
            </div>
            <div style="opacity:{{ '1' if settings.global_alerts_enabled else '0.45' }};transition:opacity 0.2s;">
                <div style="display:grid;grid-template-columns:1fr 1fr;gap:12px;">
                    <div><label style="font-size:0.78em;color:var(--muted);font-weight:600;text-transform:uppercase;letter-spacing:0.04em;display:block;margin-bottom:6px;">New Drop %</label>
                    <input type="number" name="global_new_pct" value="{{ settings.global_new_pct if settings.global_new_pct else '' }}" placeholder="e.g. 10" step="0.1" min="0"></div>
                    <div><label style="font-size:0.78em;color:var(--muted);font-weight:600;text-transform:uppercase;letter-spacing:0.04em;display:block;margin-bottom:6px;">New Drop $</label>
                    <input type="number" name="global_new_dollars" value="{{ settings.global_new_dollars if settings.global_new_dollars else '' }}" placeholder="e.g. 5.00" step="0.01" min="0"></div>
                    <div><label style="font-size:0.78em;color:var(--muted);font-weight:600;text-transform:uppercase;letter-spacing:0.04em;display:block;margin-bottom:6px;">Used Drop %</label>
                    <input type="number" name="global_used_pct" value="{{ settings.global_used_pct if settings.global_used_pct else '' }}" placeholder="e.g. 15" step="0.1" min="0"></div>
                    <div><label style="font-size:0.78em;color:var(--muted);font-weight:600;text-transform:uppercase;letter-spacing:0.04em;display:block;margin-bottom:6px;">Used Drop $</label>
                    <input type="number" name="global_used_dollars" value="{{ settings.global_used_dollars if settings.global_used_dollars else '' }}" placeholder="e.g. 10.00" step="0.01" min="0"></div>
                </div>
            </div>
            {% set mm = settings.alert_match_mode or 'all' %}
            <div style="margin-top:16px;padding:12px 14px;background:var(--surface);border-radius:10px;">
                <label style="font-size:0.78em;color:var(--muted);font-weight:600;text-transform:uppercase;letter-spacing:0.04em;display:block;margin-bottom:6px;">When an item has both a % and a $ rule</label>
                <select name="alert_match_mode" id="alert-match-mode" onchange="document.getElementById('match-example').textContent=this.value==='all'?'Example with 10% and $5: a $20 item dropping $2 (10%) does NOT alert - it saved less than $5. A $60 item dropping $6 (10%) does.':'Example with 10% and $5: a $20 item dropping $2 (10%) alerts, and so does any $5 drop, even on a $500 item (1%).'">
                    <option value="all" {{ 'selected' if mm == 'all' }}>Alert only when BOTH are met (at least 10% AND at least $5)</option>
                    <option value="any" {{ 'selected' if mm == 'any' }}>Alert when EITHER is met (10% OR $5)</option>
                </select>
                <p id="match-example" style="font-size:0.78em;color:var(--muted);margin:8px 0 0;">{% if mm == 'all' %}Example with 10% and $5: a $20 item dropping $2 (10%) does NOT alert - it saved less than $5. A $60 item dropping $6 (10%) does.{% else %}Example with 10% and $5: a $20 item dropping $2 (10%) alerts, and so does any $5 drop, even on a $500 item (1%).{% endif %}</p>
                <p style="font-size:0.78em;color:var(--muted);margin:6px 0 0;">Leave a box blank to use only the other one. Applies to these global rules and to rules you set on a single item. Drops are measured from what you paid (or the highest tracked price if that's unknown). A target price always alerts.</p>
            </div>
        </div>
        
        <!-- Alert Behavior (V38) -->
        <div class="card">
            <h3 style="margin:0 0 4px;font-size:1em;font-weight:700;">Alert Behavior</h3>
            <p style="font-size:0.82em;color:var(--muted);margin:0 0 16px;">Control how often you hear about the same item and which used offers count.</p>
            <div style="display:grid;grid-template-columns:1fr 1fr;gap:12px;">
                <div><label style="font-size:0.78em;color:var(--muted);font-weight:600;text-transform:uppercase;letter-spacing:0.04em;display:block;margin-bottom:6px;">Repeat Alerts</label>
                <select name="realert_mode">
                    <option value="lower_only" {{ 'selected' if (settings.realert_mode or 'lower_only') == 'lower_only' }}>Only when it drops lower</option>
                    <option value="cooldown" {{ 'selected' if settings.realert_mode == 'cooldown' }}>Remind while it stays low</option>
                </select></div>
                <div><label style="font-size:0.78em;color:var(--muted);font-weight:600;text-transform:uppercase;letter-spacing:0.04em;display:block;margin-bottom:6px;">Reminder Gap (hours)</label>
                <input type="number" name="alert_cooldown_hours" value="{{ settings.alert_cooldown_hours or 12 }}" min="1" max="168"></div>
                <div><label style="font-size:0.78em;color:var(--muted);font-weight:600;text-transform:uppercase;letter-spacing:0.04em;display:block;margin-bottom:6px;">Default Alert (%)</label>
                <input type="number" name="default_drop_pct" value="{{ settings.default_drop_pct if settings.default_drop_pct else '' }}" placeholder="off" step="0.5" min="0.5"></div>
                <div><label style="font-size:0.78em;color:var(--muted);font-weight:600;text-transform:uppercase;letter-spacing:0.04em;display:block;margin-bottom:6px;">Daily Brief Email</label>
                <div style="display:flex;gap:6px;"><select name="digest_mode">
                    <option value="actionable" {{ 'selected' if (settings.digest_mode or 'actionable') == 'actionable' }}>When there's something to do</option>
                    <option value="daily" {{ 'selected' if settings.digest_mode == 'daily' }}>Every day</option>
                    <option value="off" {{ 'selected' if settings.digest_mode == 'off' }}>Off</option>
                </select>
                <select name="digest_hour" style="width:96px;">{% for h in range(5, 23) %}<option value="{{h}}" {{ 'selected' if (settings.digest_hour if settings.digest_hour is not none else 7) == h }}>{{ (h-1)%12+1 }}{{ 'am' if h < 12 else 'pm' }}</option>{% endfor %}</select></div></div>
                <div style="grid-column:1/-1;"><label style="font-size:0.78em;color:var(--muted);font-weight:600;text-transform:uppercase;letter-spacing:0.04em;display:block;margin-bottom:6px;">Used Offers That Count</label>
                <select name="used_condition_filter">
                    <option value="any" {{ 'selected' if (settings.used_condition_filter or 'any') == 'any' }}>Any used condition</option>
                    <option value="very_good" {{ 'selected' if settings.used_condition_filter == 'very_good' }}>Very Good or better (incl. Renewed)</option>
                    <option value="like_new" {{ 'selected' if settings.used_condition_filter == 'like_new' }}>Like New only</option>
                </select></div>
            </div>
            <p style="font-size:0.78em;color:var(--muted);margin:10px 0 0;"><strong>Default Alert</strong> applies to items without their own thresholds: you're emailed when the new price, or any used offer that counts, is that % below what you paid. <strong>Daily Brief</strong> lists items cheaper than you paid and return deadlines in the next 5 days, with a fixed-format summary an assistant like Meta Muse can turn into agenda items. All tracker emails start with [Price Tracker].<br>"Only when it drops lower" emails again only if the price falls at least 2% below the last price you were told about. Drops of 40%+ are re-checked once before emailing. Reminder gap applies to "Remind while it stays low".</p>
        </div>

        <!-- Recall Scanner -->
        <div class="card">
            <h3 style="margin:0 0 4px;font-size:1em;font-weight:700;display:flex;align-items:center;gap:8px;">Recall Monitor
                <span class="tooltip"><span class="info-icon">i</span>
                    <span class="tooltip-text"><strong>Multi-Source Recall Monitoring</strong><br><br>Checks two federal databases: CPSC (consumer products) and openFDA (food, drugs, health devices) for recalls matching your tracked products. Checks ALL products including archived — recalls don't expire.</span>
                </span>
            </h3>
            <p style="font-size:0.82em;color:var(--muted);margin:0 0 16px;">Checks CPSC + FDA databases for safety recalls on all your purchases.</p>
            <div style="display:grid;grid-template-columns:1fr 1fr;gap:12px;">
                <div>
                    <label style="font-size:0.78em;color:var(--muted);font-weight:600;text-transform:uppercase;letter-spacing:0.04em;display:block;margin-bottom:6px;">Recall Scanning</label>
                    <select name="recall_scan_enabled"><option value="1" {{ 'selected' if settings.recall_scan_enabled }}>On</option><option value="0" {{ 'selected' if not settings.recall_scan_enabled }}>Off</option></select>
                </div>
                <div>
                    <label style="font-size:0.78em;color:var(--muted);font-weight:600;text-transform:uppercase;letter-spacing:0.04em;display:block;margin-bottom:6px;">Scan Frequency</label>
                    <select name="recall_scan_frequency">
                        <option value="every_check" {{ 'selected' if settings.recall_scan_frequency == 'every_check' }}>Every price check</option>
                        <option value="daily" {{ 'selected' if settings.recall_scan_frequency == 'daily' }}>Daily</option>
                        <option value="weekly" {{ 'selected' if settings.recall_scan_frequency == 'weekly' }}>Weekly</option>
                    </select>
                </div>
            </div>
            <p style="font-size:0.78em;color:var(--muted);margin:10px 0 0;">Last scan: {{ settings.last_recall_scan.strftime('%b %d, %I:%M %p') if settings.last_recall_scan else 'Never' }} · Monitors indefinitely, even archived products.</p>
        </div>
        
        <!-- Email Options -->
        <div class="card">
            <h3 style="margin:0 0 4px;font-size:1em;font-weight:700;">Email Options</h3>
            <div style="display:flex;gap:12px;align-items:center;">
                <label style="margin:0;font-size:0.85em;font-weight:600;white-space:nowrap;">Batch Alerts</label>
                <select name="batch_email_alerts" style="width:80px;"><option value="0" {{ 'selected' if not settings.batch_email_alerts }}>Off</option><option value="1" {{ 'selected' if settings.batch_email_alerts }}>On</option></select>
            </div>
            <p style="font-size:0.78em;color:var(--muted);margin:10px 0 0;">When on, groups multiple price drops into a single email instead of one per product.</p>
        </div>
        
        <!-- Startup -->
        <div class="card">
            <h3 style="margin:0 0 4px;font-size:1em;font-weight:700;">System</h3>
            <div style="display:flex;gap:12px;align-items:center;">
                <label style="margin:0;font-size:0.85em;font-weight:600;white-space:nowrap;">Run at Windows Startup</label>
                <select name="run_at_startup" style="width:80px;"><option value="0" {{ 'selected' if not settings.run_at_startup }}>Off</option><option value="1" {{ 'selected' if settings.run_at_startup }}>On</option></select>
            </div>
            <p style="font-size:0.78em;color:var(--muted);margin:10px 0 16px;">When on, the tracker starts automatically when you log into Windows. Runs silently in the system tray.</p>
            <div style="border-top:1px solid var(--border);padding-top:14px;display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:10px;">
                <div>
                    <div style="font-size:0.85em;font-weight:600;">App Version</div>
                    <div style="font-size:0.78em;color:var(--muted);margin-top:2px;">Currently running v{{ app_version }}</div>
                    <div id="update-status" style="font-size:0.78em;margin-top:4px;"></div>
                </div>
                <button type="button" class="btn btn-secondary btn-sm" onclick="checkForUpdates(this)">Check for Updates</button>
            </div>
        </div>
        
        <button class="btn btn-primary" style="width:100%;padding:12px;font-size:0.95em;">Save All Settings</button>
    </form>
</div>
{% endblock %}
"""

RECALLS_TPL = """
{% extends "layout" %}
{% block content %}
<div class="section-header">
    <h2>Product Recall Monitor</h2>
    <div style="display:flex;gap:8px;align-items:center;">
        <span style="font-size:0.85em;color:var(--muted);">Last scan: {{ settings.last_recall_scan.strftime('%m/%d %I:%M%p') if settings.last_recall_scan else 'Never' }} · {{ total_products }} products monitored</span>
        <button class="btn btn-danger btn-sm" onclick="scanRecalls(this)">Scan Now</button>
    </div>
</div>
<div class="card" style="margin-bottom:20px;">
    <p style="color:var(--muted);margin:0;font-size:0.9em;">
        Checks <strong>two federal databases</strong> for recalls on ALL your Amazon purchases (including archived items):
    </p>
    <div style="display:flex;gap:20px;margin-top:10px;flex-wrap:wrap;">
        <div style="font-size:0.85em;"><strong style="color:var(--accent);">CPSC</strong> — <a href="https://www.cpsc.gov/Recalls" target="_blank" style="color:var(--info);">Consumer Product Safety Commission</a><br><span style="color:var(--muted);">Electronics, furniture, toys, kitchen, clothing, etc.</span></div>
        <div style="font-size:0.85em;"><strong style="color:var(--accent);">FDA</strong> — <a href="https://open.fda.gov" target="_blank" style="color:var(--info);">Food & Drug Administration</a><br><span style="color:var(--muted);">Food, supplements, OTC drugs, health devices, cosmetics</span></div>
    </div>
    <p style="color:var(--muted);margin:10px 0 0;font-size:0.85em;">
        Scans run {{ settings.recall_scan_frequency if settings.recall_scan_enabled else '<strong style="color:var(--danger);">(disabled)</strong>' }} — recalls are checked <strong>indefinitely</strong>, even after price tracking expires.
    </p>
</div>
{% if matched %}
<h3 style="color:var(--danger);">Active Recalls ({{ matched|length }})</h3>
<div class="grid">
{% for p in matched %}
<div class="card" style="border-color:var(--danger);border-width:2px;">
    <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px;">
        <div class="product-title" style="height:auto;"><a href="{{p.url}}" target="_blank">{{ p.title }}</a></div>
        {% if p.is_archived %}<span class="badge badge-muted" style="flex-shrink:0;">Archived</span>{% endif %}
    </div>
    <div class="recall-banner">
        <strong>{{ p.recall_title or 'Product recall detected' }}</strong>
        {% if p.recall_date %}<br><span style="opacity:0.8;">Recall Date: {{ p.recall_date[:10] }}</span>{% endif %}
        {% if p.recall_hazard %}<div style="margin-top:8px;"><strong>Hazard:</strong> {{ p.recall_hazard[:400] }}</div>{% endif %}
        {% if p.recall_remedy %}<div style="margin-top:5px;"><strong>Remedy:</strong> {{ p.recall_remedy[:400] }}</div>{% endif %}
        {% if p.recall_consumer_contact %}<div style="margin-top:5px;"><strong>Contact:</strong> {{ p.recall_consumer_contact[:300] }}</div>{% endif %}
        <div class="recall-actions">
            {% if p.recall_url %}<a href="{{ p.recall_url }}" target="_blank" class="recall-btn recall-btn-link">Full Details</a>{% endif %}
            <button class="recall-btn recall-btn-dismiss" onclick="dismissRecall({{p.id}})">✕ Dismiss</button>
        </div>
    </div>
</div>
{% endfor %}
</div>
{% else %}
<div class="card" style="text-align:center;padding:30px;">
    
    <h3 style="margin:0;color:var(--success);">No Active Recalls</h3>
    <p style="color:var(--muted);margin-top:8px;">None of your {{ total_products }} tracked products have CPSC or FDA recall matches.</p>
</div>
{% endif %}
{% if dismissed %}
<h3 style="color:var(--muted);margin-top:30px;">Dismissed ({{ dismissed|length }})</h3>
<div class="grid">
{% for p in dismissed %}
<div class="card" style="opacity:0.6;">
    <div class="product-title" style="height:auto;"><a href="{{p.url}}" target="_blank">{{ p.title }}</a></div>
    <div style="font-size:0.85em;color:var(--muted);margin-top:8px;">{{ p.recall_title or 'Recall dismissed' }}</div>
    <button class="recall-btn recall-btn-dismiss" style="margin-top:8px;font-size:0.8em;padding:4px 10px;border:1px solid var(--border);border-radius:4px;cursor:pointer;color:var(--muted);background:transparent" onclick="dismissRecall({{p.id}})">Re-check</button>
</div>
{% endfor %}
</div>
{% endif %}
{% endblock %}
"""

Base = declarative_base()

class Settings(Base):
    __tablename__ = 'settings'
    id = Column(Integer, primary_key=True)
    email_address = Column(String, default="")
    email_password = Column(String, default="")
    smtp_server = Column(String, default="smtp.gmail.com")
    smtp_port = Column(Integer, default=587)
    default_expiration_days = Column(Integer, default=DEFAULT_EXPIRATION_DAYS)
    auto_archive = Column(Boolean, default=True)
    check_interval_minutes = Column(Integer, default=DEFAULT_INTERVAL_MINUTES)
    auto_import_orders = Column(Boolean, default=True)
    import_frequency = Column(String, default="every_12h")
    last_email_scan = Column(DateTime, nullable=True)
    global_alerts_enabled = Column(Boolean, default=False)
    global_new_pct = Column(Float, nullable=True)
    global_used_pct = Column(Float, nullable=True)
    global_new_dollars = Column(Float, nullable=True)
    global_used_dollars = Column(Float, nullable=True)
    batch_email_alerts = Column(Boolean, default=False)
    recall_scan_enabled = Column(Boolean, default=True)
    recall_scan_frequency = Column(String, default="daily")
    last_recall_scan = Column(DateTime, nullable=True)
    run_at_startup = Column(Boolean, default=False)
    dismissed_update_version = Column(Integer, default=0)
    # V38: signed-in Amazon session (reads order pages now that emails hide item details)
    amazon_connected = Column(Boolean, default=False)
    amazon_sync_enabled = Column(Boolean, default=True)
    amazon_auth_state = Column(String, default="unknown")   # ok | signed_out | unknown
    amazon_auth_notified_at = Column(DateTime, nullable=True)
    last_amazon_sync = Column(DateTime, nullable=True)
    # V38: alert controls
    used_condition_filter = Column(String, default="any")    # any | very_good | like_new
    alert_cooldown_hours = Column(Integer, default=ALERT_COOLDOWN_HOURS)
    realert_mode = Column(String, default="lower_only")      # lower_only | cooldown
    # V39: rule for items with no thresholds of their own, and the daily brief (great for Muse/agenda agents)
    default_drop_pct = Column(Float, default=3.0)
    digest_mode = Column(String, default="actionable")      # actionable | daily | off
    digest_hour = Column(Integer, default=7)
    last_digest_date = Column(String, nullable=True)
    # V45: when an item has BOTH a % and a $ threshold: 'all' = both must be met (10% AND $5),
    # 'any' = either one is enough (the old behaviour)
    alert_match_mode = Column(String, default="all")

class Product(Base):
    __tablename__ = 'products'
    id = Column(Integer, primary_key=True)
    asin = Column(String, unique=True, nullable=False)
    title = Column(String)
    url = Column(String)
    screenshot_main = Column(String, nullable=True)
    screenshot_offers = Column(String, nullable=True)
    target_price = Column(Float, nullable=True)
    current_new_price = Column(Float)
    current_used_price = Column(Float)
    prev_new_price = Column(Float, default=0.0)
    prev_used_price = Column(Float, default=0.0)
    lowest_new_price = Column(Float, nullable=True)
    highest_new_price = Column(Float, nullable=True)
    lowest_used_price = Column(Float, nullable=True)
    highest_used_price = Column(Float, nullable=True)
    price_history_json = Column(Text, default="[]")
    created_at = Column(DateTime, default=datetime.now)
    expires_at = Column(DateTime, nullable=True)
    last_checked = Column(DateTime)
    last_alert_sent = Column(DateTime, nullable=True)
    archived_at = Column(DateTime, nullable=True)
    is_active = Column(Boolean, default=True)
    is_archived = Column(Boolean, default=False)
    source = Column(String)
    alert_new_pct = Column(Float, nullable=True)
    alert_new_dollars = Column(Float, nullable=True)
    alert_used_pct = Column(Float, nullable=True)
    alert_used_dollars = Column(Float, nullable=True)
    order_date = Column(DateTime, nullable=True)
    order_id = Column(String, nullable=True)
    purchase_price = Column(Float, nullable=True)
    recall_status = Column(String, default="none")  # none, matched, dismissed
    recall_id = Column(Integer, nullable=True)
    recall_number = Column(String, nullable=True)
    recall_title = Column(String, nullable=True)
    recall_description = Column(Text, nullable=True)
    recall_url = Column(String, nullable=True)
    recall_hazard = Column(String, nullable=True)
    recall_remedy = Column(String, nullable=True)
    recall_date = Column(String, nullable=True)
    recall_consumer_contact = Column(String, nullable=True)
    last_recall_check = Column(DateTime, nullable=True)
    current_used_condition = Column(String, nullable=True)
    last_alert_new_price = Column(Float, nullable=True)
    last_alert_used_price = Column(Float, nullable=True)
    quantity = Column(Integer, default=1)
    # V41: read from the order page - the picture of what you bought and Amazon's real return deadline
    image_url = Column(String, nullable=True)
    return_by = Column(DateTime, nullable=True)
    item_status = Column(String, nullable=True)     # e.g. "Returned", "Refund issued" (then archived)
    purchase_condition = Column(String, nullable=True)   # e.g. "Used - Like New" when you bought it used
    # V45: gift cards / balance reloads list denominations ($25, $50...) instead of a price, so a $200
    # card looked like an 87% drop. They are archived and never checked. Restoring one sets the override.
    is_gift_card = Column(Boolean, default=False)
    gift_card_override = Column(Boolean, default=False)

    def best_price(self):
        """V45: lowest of the current new and used prices (None if neither is known)."""
        vals = [v for v in (self.current_new_price, self.current_used_price) if v]
        return min(vals) if vals else None

    def potential_savings(self):
        """V45: what you'd save rebuying at today's best price, times quantity (0 if not cheaper)."""
        best = self.best_price()
        if self.purchase_price and best and best < self.purchase_price:
            return round((self.purchase_price - best) * (self.quantity or 1), 2)
        return 0.0

    def sparkline(self, width=300, height=56, pad=4):
        """V45: SVG path data for the dashboard price chart (last CHART_POINTS checks)."""
        hist = self.get_price_history()
        total = len(hist)
        pts = hist[-CHART_POINTS:]
        n = len(pts)
        out = {'n': n, 'total': total, 'new_path': '', 'used_path': '', 'new_area': '', 'paid_y': None,
               'lo': 0.0, 'hi': 0.0, 'first_date': '', 'last_date': ''}
        if n < 2:
            return out
        vals = [v for h in pts for v in (h.get('new'), h.get('used')) if v]
        if not vals:
            out['n'] = 0
            return out
        lo, hi = min(vals), max(vals)
        if self.purchase_price and lo * 0.5 <= self.purchase_price <= hi * 1.5:
            lo, hi = min(lo, self.purchase_price), max(hi, self.purchase_price)
        rng = (hi - lo) or 1.0
        def xy(i, v):
            return f"{i * width / (n - 1):.1f},{pad + (height - 2 * pad) * (1 - (v - lo) / rng):.1f}"
        def path(key):
            segs = [(i, h.get(key)) for i, h in enumerate(pts) if h.get(key)]
            return ('M' + ' L'.join(xy(i, v) for i, v in segs)) if len(segs) >= 2 else ''
        out['new_path'] = path('new')
        out['used_path'] = path('used')
        if out['new_path']:
            first_i = next(i for i, h in enumerate(pts) if h.get('new'))
            last_i = max(i for i, h in enumerate(pts) if h.get('new'))
            out['new_area'] = out['new_path'] + f" L{last_i * width / (n - 1):.1f},{height} L{first_i * width / (n - 1):.1f},{height} Z"
        if self.purchase_price and lo <= self.purchase_price <= hi:
            out['paid_y'] = round(pad + (height - 2 * pad) * (1 - (self.purchase_price - lo) / rng), 1)
        out['lo'], out['hi'] = min(vals), max(vals)
        out['first_date'] = (pts[0].get('date') or '').split(' ')[0]
        out['last_date'] = (pts[-1].get('date') or '').split(' ')[0]
        return out

    def has_own_thresholds(self):
        return any([self.alert_new_pct, self.alert_new_dollars, self.alert_used_pct, self.alert_used_dollars])

    def has_alert_rule(self, settings):
        """True if ANY rule could ever fire an email for this item."""
        if self.target_price: return True
        if settings and settings.global_alerts_enabled:
            return any([settings.global_new_pct, settings.global_new_dollars, settings.global_used_pct, settings.global_used_dollars])
        return self.has_own_thresholds() or bool(settings and settings.default_drop_pct)

    def return_days_left(self):
        if not self.expires_at: return None
        return (self.expires_at - datetime.now()).days

    def order_url(self):
        if self.order_id and ORDER_ID_RE.fullmatch(self.order_id):
            return f"https://www.amazon.com/gp/your-account/order-details?orderID={self.order_id}"
        return None

    def get_price_history(self):
        try: return json.loads(self.price_history_json or "[]")
        except: return []
    
    def add_price_point(self, new_price=None, used_price=None):
        h = self.get_price_history()
        h.append({'date': datetime.now().strftime('%m/%d %H:%M'), 'new': new_price, 'used': used_price})
        if len(h) > MAX_PRICE_HISTORY: h = h[-MAX_PRICE_HISTORY:]
        self.price_history_json = json.dumps(h)
    
    @staticmethod
    def drop_meets(ref_price, price, pct_threshold, dollars_threshold, match_mode='all'):
        """V45: does a drop from ref_price to price meet the thresholds?
        Only one of % / $ set -> that one decides. Both set -> 'all' needs BOTH (10% AND at least $5),
        'any' needs either. So with 10% + $5 in 'all' mode, a 10% drop that saves $1 does not alert."""
        drop = ref_price - price
        if drop <= 0:
            return False
        checks = []
        if pct_threshold:
            checks.append(drop / ref_price * 100 >= pct_threshold)
        if dollars_threshold:
            checks.append(drop >= dollars_threshold - 0.005)
        if not checks:
            return False
        return all(checks) if (match_mode or 'all') == 'all' else any(checks)

    def should_alert_new(self, new_price, global_pct=None, global_dollars=None, use_global=False, default_pct=None, match_mode='all'):
        """Check if new price drop should trigger alert. Uses purchase_price as reference, falls back to highest_new_price.
        When use_global=True, ONLY the global thresholds apply (per-item is fully ignored — UI promises this).
        When use_global=False, only per-item thresholds apply."""
        if not new_price: return False
        if is_gift_card_product(self): return False   # V45
        if not self.last_checked: return False
        ref_price = self.purchase_price or self.highest_new_price or self.prev_new_price
        if not ref_price or ref_price <= 0: return False

        if use_global:
            pct_threshold = global_pct
            dollars_threshold = global_dollars
        elif self.has_own_thresholds():
            pct_threshold = self.alert_new_pct
            dollars_threshold = self.alert_new_dollars
        else:
            # V39: no rule of its own -> the default rule ("any drop of X% or more")
            pct_threshold, dollars_threshold = default_pct, None
            if pct_threshold and ref_price - new_price < 1.00:
                return False   # a 3% drop on a $9 item is 27 cents - not worth an email

        return self.drop_meets(ref_price, new_price, pct_threshold, dollars_threshold, match_mode)

    def should_alert_used(self, used_price, global_pct=None, global_dollars=None, use_global=False, default_pct=None, match_mode='all'):
        """Check if used price drop should trigger alert. See should_alert_new for use_global semantics."""
        if not used_price: return False
        if is_gift_card_product(self): return False   # V45
        if not self.last_checked: return False
        # V39: measured against what YOU PAID, so a used copy that's cheaper than your purchase alerts
        # the first time it appears (falls back to the used price history when the price paid is unknown)
        ref_price = self.purchase_price or self.highest_used_price or self.prev_used_price
        if not ref_price or ref_price <= 0: return False

        if use_global:
            pct_threshold = global_pct
            dollars_threshold = global_dollars
        elif self.has_own_thresholds():
            pct_threshold = self.alert_used_pct
            dollars_threshold = self.alert_used_dollars
        else:
            pct_threshold, dollars_threshold = default_pct, None
            if pct_threshold and ref_price - used_price < 1.00:
                return False

        return self.drop_meets(ref_price, used_price, pct_threshold, dollars_threshold, match_mode)
    
    def get_drop_info(self, price_type='new'):
        """Get drop info (pct, dollars) for display. Returns (drop_pct, drop_dollars, ref_price) or (None, None, None)"""
        if price_type == 'new':
            current = self.current_new_price
            ref = self.purchase_price or self.highest_new_price
        else:
            current = self.current_used_price
            # For used, reference the used market first (purchase_price was new condition)
            ref = self.purchase_price or self.highest_used_price
        
        if not current or not ref or ref <= 0:
            return None, None, None
        
        drop_dollars = ref - current
        drop_pct = drop_dollars / ref * 100
        return drop_pct, drop_dollars, ref
    
    def update_from_scrape(self, data):
        """Apply scraped price data to this product. Returns True if any data was updated."""
        updated = False
        # V45: a gift card / reload page lists denominations, not a price - archive it, store no prices
        if not self.gift_card_override and (data.get('is_gift_card') or is_gift_card_text(data.get('title'))):
            if data.get('title') and ('Loading' in (self.title or '') or len(self.title or '') < 5):
                self.title = data['title']
            if data.get('image') and not self.image_url: self.image_url = data['image']
            self.is_gift_card = True
            self.last_checked = datetime.now()
            retire_gift_card(self)
            return False
        if data.get('title'):
            current = self.title or ''
            scraped = data['title']
            # Update if: placeholder title, OR Amazon changed the title significantly
            is_placeholder = 'Loading' in current or 'Order Item' in current or len(current) < 5
            is_different = scraped.lower() != current.lower() and len(scraped) >= 10
            # Order-page titles name the exact variant you bought (size/colour) - keep those
            if is_placeholder or (is_different and self.source != 'email'):
                self.title = scraped
                updated = True
        if data.get('image') and not self.image_url: self.image_url = data['image']; updated = True
        if data.get('screenshot_main'): self.screenshot_main = data['screenshot_main']; updated = True
        if data.get('screenshot_offers'): self.screenshot_offers = data['screenshot_offers']; updated = True
        if data.get('new_price'):
            self.prev_new_price = self.current_new_price or data['new_price']
            self.current_new_price = data['new_price']
            if not self.lowest_new_price or data['new_price'] < self.lowest_new_price: self.lowest_new_price = data['new_price']
            if not self.highest_new_price or data['new_price'] > self.highest_new_price: self.highest_new_price = data['new_price']
            updated = True
        if data.get('used_price'):
            self.prev_used_price = self.current_used_price or data['used_price']
            self.current_used_price = data['used_price']
            if not self.lowest_used_price or data['used_price'] < self.lowest_used_price: self.lowest_used_price = data['used_price']
            if not self.highest_used_price or data['used_price'] > self.highest_used_price: self.highest_used_price = data['used_price']
            self.current_used_condition = data.get('used_condition')
            updated = True
        if updated:
            self.add_price_point(data.get('new_price'), data.get('used_price'))
            self.last_checked = datetime.now()
        return updated

class AmazonOrder(Base):
    """V38: one row per Amazon order number we've seen (from email, the account, or the bookmarklet).
    Amazon's order emails no longer list items, so an order is queued here as 'pending' until its
    order-details page is read and its items become tracked Products."""
    __tablename__ = 'amazon_orders'
    order_id = Column(String, primary_key=True)
    order_date = Column(DateTime, nullable=True)
    status = Column(String, default='pending')      # pending | done | cancelled | failed
    source = Column(String, default='email')        # email | amazon | bookmarklet
    hint = Column(String, nullable=True)            # e.g. "1 Kitchen item" from the new-style email
    item_count = Column(Integer, default=0)
    attempts = Column(Integer, default=0)
    last_error = Column(String, nullable=True)
    created_at = Column(DateTime, default=datetime.now)
    resolved_at = Column(DateTime, nullable=True)

engine = create_engine(f'sqlite:///{DB_NAME}', echo=False, connect_args={'timeout': 30, 'check_same_thread': False})

from sqlalchemy import event as _sa_event
@_sa_event.listens_for(engine, "connect")
def _sqlite_pragmas(dbapi_conn, _record):
    # WAL lets the dashboard read while the background loop writes; busy_timeout stops
    # "database is locked" errors when both touch the DB at once.
    try:
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA journal_mode=WAL")
        cur.execute("PRAGMA busy_timeout=30000")
        cur.close()
    except Exception as e:
        logger.warning(f"SQLite pragma note: {e}")

Base.metadata.create_all(engine)  # Create tables first
migrate_database()  # Then add missing columns to existing tables
os.makedirs(app_path('static', 'screenshots'), exist_ok=True)
# Ensure default settings row exists
ScopedSession = scoped_session(sessionmaker(bind=engine))
with ScopedSession() as _init_s:
    if not _init_s.query(Settings).first():
        _init_s.add(Settings())
        _init_s.commit()

@contextmanager
def get_session():
    s = ScopedSession()
    try: yield s; s.commit()
    except: s.rollback(); raise
    finally: ScopedSession.remove()

def init_db():
    """Legacy init — settings row now created at module load. Kept for compatibility."""
    pass

ASIN_RE = re.compile(r'/(?:dp|gp/product|gp/aw/d)/([A-Z0-9]{10})(?:[/?]|$)', re.I)
BARE_ASIN_RE = re.compile(r'^[A-Z0-9]{10}$', re.I)
def extract_asin(url):
    if not url: return None
    url = url.strip()
    # Accept bare ASINs like "B08N5WRWNW"
    if BARE_ASIN_RE.match(url):
        return url.upper()
    m = ASIN_RE.search(url)
    return m.group(1).upper() if m else None

def parse_price(text):
    if not text: return None
    m = re.search(r'\$(\d{1,3}(?:,\d{3})*\.\d{2})', text)
    if m:
        try:
            p = float(m.group(1).replace(',', ''))
            if 1.00 <= p <= 100000: return p
        except: pass
    return None

# ============================================================
# V45: GIFT CARD / BALANCE RELOAD DETECTION
# Gift cards and balance reloads aren't price-trackable: the page lists denominations
# ($25, $50, ...) so a $200 card "drops" to $25 and fired a bogus 87% alert.
# ============================================================
# Physical accessories that merely mention gift cards are still real products.
_GC_ACCESSORY = r'(?:holders?|box(?:es)?|envelopes?|sleeves?|cases?|wallets?|organizers?|tins?|displays?|stands?|mailers?|bags?|carriers?|enclosures?|boards?|racks?|printers?)'
_GIFT_CARD_PATTERNS = [
    re.compile(r'\be-?gift(?:s|\s*cards?)?\b', re.I),                          # eGift / e-Gift
    re.compile(r'\bgift[\s-]*cards?\b(?!\s+' + _GC_ACCESSORY + r'\b)', re.I),  # gift card(s), not "gift card holder"
    re.compile(r'\breload(?:ed|ing)?\s+(?:your\s+)?(?:amazon\s+)?(?:gift\s+card\s+)?balance\b', re.I),
    re.compile(r'\b(?:balance|amazon)\s+reload\b', re.I),
    re.compile(r'\b(?:added|add)\s+\$?[\d,.]*\s*(?:to\s+)?(?:your\s+)?(?:amazon\s+)?(?:gift\s+card\s+)?balance\b', re.I),
    re.compile(r'\bgift\s+card\s+balance\b', re.I),
    re.compile(r'\bamazon\s+cash\b', re.I),
]

def is_gift_card_text(*texts):
    """True if any string (a product title) describes a gift card, eGift or Amazon balance reload.
    Accessories like 'Gift Card Holder' are NOT matched."""
    for t in texts:
        if t and any(p.search(str(t)) for p in _GIFT_CARD_PATTERNS):
            return True
    return False

def is_gift_card_page(soup):
    """True if a scraped Amazon product page is a gift card / reload page. These pages use gc-*
    element ids (denomination and design pickers) and sit under the 'Gift Cards' breadcrumb."""
    if soup is None:
        return False
    try:
        if soup.select_one('#gc-buy-box, #gc-detail-page, #gc-amount-mini-picker, #gc-design-mini-picker, '
                           '[id^="gc-amount"], [id^="gc-buy-box"], [id^="gc-order-form"], #gc-asv-reload-amount'):
            return True
        crumbs = soup.select_one('#wayfinding-breadcrumbs_feature_div')
        if crumbs:
            ct = ' '.join(crumbs.get_text(' ').split()).lower()
            if ct.startswith('gift cards') and 'holder' not in ct:
                return True
        t = soup.select_one('#productTitle')
        if t and is_gift_card_text(t.get_text()):
            return True
    except Exception:
        pass
    return False

def is_gift_card_product(product):
    """True for a gift card Product (flagged by a scrape, or by its title). Never for one the user restored."""
    if getattr(product, 'gift_card_override', False):
        return False
    return bool(getattr(product, 'is_gift_card', False)) or is_gift_card_text(getattr(product, 'title', ''))

GIFT_CARD_STATUS = 'Gift card - not price tracked'

def retire_gift_card(product):
    """Archive a gift card / reload so it is never checked or alerted on. Returns True if it changed."""
    if not is_gift_card_product(product):
        return False
    changed = not product.is_archived or not product.is_gift_card
    product.is_gift_card = True
    if not product.is_archived:
        product.is_archived = True
        product.archived_at = datetime.now()
    product.item_status = GIFT_CARD_STATUS
    return changed

def retire_existing_gift_cards():
    """On startup and every cycle: archive any gift cards / reloads on the dashboard (idempotent)."""
    try:
        with get_session() as s:
            n = sum(1 for p in s.query(Product).filter_by(is_archived=False).all() if retire_gift_card(p))
        if n:
            logger.info(f"Archived {n} gift card / balance reload item(s) - they are not price-trackable")
        return n
    except Exception as e:
        logger.warning(f"Gift card cleanup note: {e}")
        return 0

retire_existing_gift_cards()

MAX_LOG_SIZE = 1_000_000  # 1MB per log file

def _rotate_log(log_file):
    """Rotate log file if it exceeds MAX_LOG_SIZE. Keeps one backup."""
    try:
        if os.path.exists(log_file) and os.path.getsize(log_file) > MAX_LOG_SIZE:
            backup = log_file + '.old'
            if os.path.exists(backup):
                os.remove(backup)
            os.rename(log_file, backup)
    except: pass

# ============================================================
# GMAIL ORDER SCANNER - FIXED
# ============================================================

def _email_text_parts(msg):
    """Return (plain_text, html_text) decoded from every text part (handles base64 / quoted-printable)."""
    plain, html = [], []
    parts = msg.walk() if msg.is_multipart() else [msg]
    for part in parts:
        ctype = part.get_content_type()
        if ctype not in ('text/plain', 'text/html'):
            continue
        try:
            payload = part.get_payload(decode=True)
            if not payload:
                continue
            charset = part.get_content_charset() or 'utf-8'
            text = payload.decode(charset, errors='ignore')
        except Exception:
            continue
        (plain if ctype == 'text/plain' else html).append(text)
    return '\n'.join(plain), '\n'.join(html)

def extract_order_hint(subject, body_text):
    """New-style emails only say things like 'Ordered: 1 Kitchen item'. Keep that as a label."""
    m = re.search(r'(?:Ordered|Shipped|Delivered|Arriving[^:]*):\s*(.+)', subject or '', re.I)
    if m:
        return m.group(1).strip()[:80]
    m = re.search(r'(\d+\s+[A-Za-z&,\' -]{2,40}?\s+items?)\b', body_text or '')
    return m.group(1).strip()[:80] if m else None

def scan_amazon_orders(email_address, email_password, days_back=32):
    """Scan Gmail for Amazon order emails.

    Returns (found_products, debug_info, order_refs):
      found_products - items whose ASIN was still readable from the email (older email format)
      order_refs     - every order number seen. Since July 2026 Amazon emails list only a category
                       ("1 Kitchen item"), so the order number is the reliable key; the order's
                       details page is then read to get the exact items and prices.
    """
    found_products = []
    order_refs = []
    changed_orders = set()      # order numbers from refund/return/cancel mails
    debug_info = []
    seen_order_ids = set()      # dedupe for shipping/delivery notices
    order_mails_done = set()    # dedupe for confirmation mails (the only ones that may name items)
    
    # Create import log
    log_file = app_path('import_log.txt')
    _rotate_log(log_file)
    
    def log(msg):
        timestamp = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        line = f"[{timestamp}] {msg}"
        logger.info(msg)
        try:
            with open(log_file, 'a', encoding='utf-8') as f:
                f.write(line + '\n')
        except:
            pass
    
    log("="*60)
    log("STARTING EMAIL IMPORT")
    log("="*60)
    
    try:
        log("Connecting to Gmail IMAP...")
        mail = imaplib.IMAP4_SSL('imap.gmail.com')
        mail.login(email_address, email_password)
        log("Login successful")
        
        status, count = mail.select('INBOX')
        inbox_count = count[0].decode() if count else '?'
        log(f"INBOX has {inbox_count} messages")
        debug_info.append("Connected")
        
        since_date = (datetime.now() - timedelta(days=days_back)).strftime('%d-%b-%Y')
        log(f"Searching for orders since {since_date}")
        
        # Search for order confirmation emails
        # "Ordered:" = shipment/processing emails (arrive hours/days later)
        # "Your Amazon.com order" = immediate order confirmation (arrives instantly)
        # Every Amazon email can carry an order number (Ordered / Shipped / Delivered / Arriving), so
        # a lost confirmation email no longer means a lost order. Refund/cancel/return mails are skipped below.
        search_queries = [
            f'(FROM "amazon.com" SINCE {since_date})',
            f'(FROM "auto-confirm@amazon.com" SINCE {since_date})',
            f'(FROM "shipment-tracking@amazon.com" SINCE {since_date})',
            f'(FROM "order-update@amazon.com" SINCE {since_date})',
        ]
        
        all_email_ids = set()
        # Gmail-native search as a safety net (matches the new "Thanks for your order" format too)
        try:
            status, data = mail.search(None, 'X-GM-RAW', f'"from:amazon.com newer_than:{max(1, days_back)}d"')
            if status == 'OK' and data[0]:
                ids = data[0].split()
                log(f"Gmail query found {len(ids)} emails")
                all_email_ids.update(ids)
        except Exception as e:
            log(f"Gmail query not supported ({e}) - using standard IMAP search only")
        for query in search_queries:
            try:
                status, data = mail.search(None, query)
                if status == 'OK' and data[0]:
                    ids = data[0].split()
                    log(f"Query found {len(ids)} emails")
                    all_email_ids.update(ids)
            except Exception as e:
                log(f"Query error: {e}")
        
        log(f"Total unique emails to process: {len(all_email_ids)}")
        debug_info.append(f"Emails={len(all_email_ids)}")
        
        orders_found = 0
        no_asin = 0
        duplicates = 0
        
        for msg_id in list(all_email_ids)[:200]:
            try:
                _, msg_data = mail.fetch(msg_id, '(RFC822)')
                raw_email = msg_data[0][1]
                msg = email_lib.message_from_bytes(raw_email)
                
                # Get and decode subject
                subject_raw = msg.get('Subject', '')
                subject = ''
                try:
                    decoded_parts = decode_header(subject_raw)
                    for part, encoding in decoded_parts:
                        if isinstance(part, bytes):
                            subject += part.decode(encoding or 'utf-8', errors='ignore')
                        else:
                            subject += str(part)
                except:
                    subject = str(subject_raw)
                
                subject_lower = subject.lower()
                sender_lower = str(msg.get('From', '')).lower()
                if 'amazon' not in sender_lower:
                    continue
                # Refund / return / cancellation mails: not purchases, but they tell us an order changed
                if re.search(r'\b(refund|return|cancel)', subject_lower):
                    raw_quick = raw_email.decode('utf-8', errors='ignore')
                    for oid in dict.fromkeys(ORDER_ID_RE.findall(raw_quick)):
                        changed_orders.add(oid)
                    continue
                # Only the order-confirmation mail (old format) names items; shipping mails just give the number
                is_order_mail = 'ordered' in subject_lower or 'your amazon.com order' in subject_lower or 'thanks for your order' in subject_lower
                
                log(f"\n--- Processing: {subject[:60]}...")
                
                # Get email date
                date_str = msg.get('Date', '')
                email_date = datetime.now()
                try:
                    email_date = parsedate_to_datetime(date_str).replace(tzinfo=None)
                except:
                    pass
                
                # Get raw email content (legacy ASIN patterns were tuned on the raw MIME text)
                raw_text = raw_email.decode('utf-8', errors='ignore')
                plain_text, html_text = _email_text_parts(msg)
                search_text = raw_text + '\n' + html_text + '\n' + plain_text

                # Order numbers - keep ALL of them (one checkout can create several orders)
                email_order_ids = list(dict.fromkeys(ORDER_ID_RE.findall(search_text)))
                order_id = email_order_ids[0] if email_order_ids else None
                if email_order_ids:
                    log(f"  Order ID(s): {', '.join(email_order_ids)}")
                    done_set = order_mails_done if is_order_mail else seen_order_ids
                    if all(oid in done_set for oid in email_order_ids):
                        log(f"  SKIPPED: Duplicate order ID")
                        duplicates += 1
                        continue
                    done_set.update(email_order_ids)
                    seen_order_ids.update(email_order_ids)
                    hint = extract_order_hint(subject, plain_text or html_text)
                    for oid in email_order_ids:
                        order_refs.append({'order_id': oid, 'order_date': email_date, 'hint': hint, 'source': 'email'})

                if not is_order_mail:
                    log("  Shipping/delivery notice - order number kept, items come from the order page")
                    continue

                # Extract product name from subject (old format only - new format is just a category)
                product_name = None
                match = re.search(r'Ordered:\s*(.+)', subject, re.I)
                if match:
                    raw_name = match.group(1).strip()
                elif 'your amazon.com order' in subject_lower:
                    match = re.search(r'order\s+of\s+(.+)', subject, re.I)
                    raw_name = match.group(1).strip() if match else None
                else:
                    raw_name = None
                # "1 Kitchen item" / "2 Essentials items" is a category, not a product name
                if raw_name and re.fullmatch(r'\d+\s+.{1,40}?\s+items?', raw_name, re.I):
                    raw_name = None

                if raw_name:
                    raw_name = re.sub(r'^\d+\s+', '', raw_name)
                    raw_name = raw_name.strip('"\'""''`')
                    raw_name = re.sub(r'\s*and\s+\d+\s+more\s+items?.*$', '', raw_name, flags=re.I)
                    raw_name = re.sub(r'\.{2,}$', '', raw_name).strip()
                    raw_name = raw_name.strip('"\'""''`')
                    if len(raw_name) >= 3:
                        product_name = raw_name
                        log(f"  Product name: {product_name[:50]}")

                # Extract ASIN from email redirect URLs (older emails). fed_asin = ordered item,
                # recommendations use AGH3Col / dealz_cs patterns.
                found_asins = set()
                for m in re.finditer(r'dp%2F([A-Z0-9]{10})%3F[^&]*fed_asin', search_text, re.I):
                    found_asins.add(m.group(1).upper())
                for m in re.finditer(r'dp%2F([A-Z0-9]{10})%3F[^&]*[it]_fed', search_text, re.I):
                    found_asins.add(m.group(1).upper())
                if not found_asins:
                    order_section = raw_text.split('Continue shopping')[0] if 'Continue shopping' in raw_text else raw_text[:len(raw_text)//2]
                    for m in re.finditer(r'/dp/([A-Z0-9]{10})', order_section, re.I):
                        found_asins.add(m.group(1).upper())
                if not found_asins:
                    decoded = unquote(raw_text)
                    order_section = decoded.split('Continue shopping')[0] if 'Continue shopping' in decoded else decoded[:len(decoded)//2]
                    for m in re.finditer(r'/dp/([A-Z0-9]{10})', order_section, re.I):
                        found_asins.add(m.group(1).upper())

                if not found_asins:
                    if email_order_ids:
                        log(f"  New-style email (no item details) - queued order for lookup on Amazon")
                    else:
                        log(f"  ERROR: No ASIN and no order number in email")
                        no_asin += 1
                    continue
                
                log(f"  ASINs found: {len(found_asins)} — {', '.join(found_asins)}")
                
                # Extract quantity and item price
                quantity = 1
                item_price = None
                
                qty_price_match = re.search(r'Quantity:\s*(\d+)\s+([\d.]+)\s*USD', plain_text)
                if qty_price_match:
                    quantity = int(qty_price_match.group(1))
                    item_price = float(qty_price_match.group(2))
                    log(f"  Quantity: {quantity}, Price: ${item_price}")
                else:
                    qty_match = re.search(r'Quantity:\s*(\d+)', plain_text)
                    if qty_match:
                        quantity = int(qty_match.group(1))
                    
                    # Only use price if single item (multi-item Grand Total is misleading)
                    if len(found_asins) == 1:
                        price_match = re.search(r'([\d.]+)\s*USD\s*Grand\s*Total', plain_text)
                        if price_match:
                            item_price = float(price_match.group(1))
                        else:
                            price_matches = re.findall(r'\$\s*([\d.]+)', plain_text)
                            for p in price_matches:
                                try:
                                    val = float(p)
                                    if val > 0:
                                        item_price = val
                                        break
                                except:
                                    pass
                    if item_price:
                        log(f"  Quantity: {quantity}, Price: ${item_price}")
                
                # Add each ASIN as a separate product
                for asin in found_asins:
                    orders_found += 1
                    found_products.append({
                        'asin': asin,
                        'product_name': product_name or f"Order Item {asin}",
                        'order_date': email_date,
                        'order_id': order_id,
                        'quantity': quantity,
                        # Only assign price if single item (multi-item price is total, not per-item)
                        'item_price': item_price if len(found_asins) == 1 else None
                    })
                    log(f"  SUCCESS: Added ASIN {asin}{'  (price omitted — multi-item order)' if len(found_asins) > 1 else ''}")
                        
            except Exception as e:
                log(f"  EXCEPTION: {str(e)}")
                continue
        
        log(f"\n{'='*60}")
        log(f"IMPORT COMPLETE: {orders_found} items from email, {len(order_refs)} order numbers, {duplicates} duplicates, {no_asin} unreadable")
        log(f"{'='*60}\n")
        
        debug_info.append(f"Found={orders_found}")
        debug_info.append(f"OrderNumbers={len(order_refs)}")
        if duplicates: debug_info.append(f"Dupes={duplicates}")
        if no_asin: debug_info.append(f"NoASIN={no_asin}")
        
        mail.close()
        mail.logout()
        
    except imaplib.IMAP4.error as e:
        error_msg = str(e)
        log(f"IMAP ERROR: {error_msg}")
        if 'AUTHENTICATIONFAILED' in error_msg:
            raise Exception("Login failed - use App Password")
        raise Exception(f"IMAP: {error_msg[:40]}")
    except Exception as e:
        log(f"ERROR: {str(e)}")
        raise Exception(f"Error: {str(e)[:50]}")
    
    return found_products, '; '.join(debug_info), order_refs, sorted(changed_orders)

# ============================================================
# V38: AMAZON ACCOUNT LINK - read order pages directly
# ============================================================
# Since July 2026 Amazon's order emails say "1 Kitchen item" instead of naming the product, and
# there is no account setting to bring the details back. What the email still carries is the order
# number. The tracker keeps its own signed-in browser profile (separate from your everyday browser),
# opens each order's details page, and reads the exact ASINs, titles, quantities and prices paid.
# It can also read "Your Orders" directly, so email becomes a backup trigger, not a requirement.

AMAZON_PROFILE_DIR = app_path('amazon_session')
AMAZON_DEBUG_DIR = app_path('debug_pages')
AMAZON_ORDERS_URLS = [
    'https://www.amazon.com/your-orders/orders?timeFilter=last30',
    'https://www.amazon.com/gp/css/order-history?orderFilter=last30',
]
AMAZON_ORDER_DETAIL_URLS = [
    'https://www.amazon.com/gp/your-account/order-details?orderID={oid}',
    'https://www.amazon.com/your-orders/order-details?orderID={oid}',
]
DEFAULT_BROWSER_UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36'
MAX_ORDERS_PER_RUN = 40          # order-detail pages read per import run (polite pacing; ~5s each)
ORDER_LOOKBACK_DAYS = 45         # orders older than this are not worth resolving for price tracking
AUTH_NOTIFY_HOURS = 24           # "please sign in again" email at most once a day

_amazon_lock = threading.Lock()  # the browser profile can only be opened by one browser at a time
_import_lock = threading.Lock()  # one import run at a time
_login_state = {'running': False, 'status': 'idle', 'message': '', 'cancelled': False}
_login_guard = threading.Lock()

class AmazonAuthRequired(Exception):
    """Amazon showed a sign-in page - the saved session expired or was never set up."""

class AmazonBlocked(Exception):
    """Amazon showed a CAPTCHA / robot check."""

# Tokens found in the id/class of recommendation widgets on order pages. Product links inside these
# are NOT things you bought, so they are removed before items are read.
_RECO_RE = re.compile(r'(rhf|sims[-_]|p13n|a-carousel|carousel|recommend|similarit|shoveler|fbt|personaliz|'
                      r'displayAd|adSlot|bought[-_]?together|frequently|customers?[-_]also|inspired|yourOrdersRecs|bia[-_]widget|sponsored)', re.I)
# Amazon's own markers for things you actually bought (seen on live order pages, Oct 2026)
_ITEM_MARKERS = ('[data-component="purchasedItems"]', '[data-component="itemTitle"]', '[data-component="itemImage"]',
                 '.yohtmlc-item', '.yohtmlc-product-title', '.yohtmlc-item-level-connections')
_PRICE_RE = re.compile(r'\$\s?(\d{1,3}(?:,\d{3})*(?:\.\d{2}))')
_DATE_RE = re.compile(r'(?:Ordered on|Order placed|Order Placed|ORDER PLACED)\s*:?\s*'
                      r'([A-Z][a-z]+\.?\s+\d{1,2},\s+\d{4})', re.I)
_QTY_RE = re.compile(r'(?:Qty|Quantity)\s*:?\s*(\d{1,3})\b', re.I)
_CANCEL_RE = re.compile(r'(this order (has been|was) cancel+ed|order cancel+ed|^\s*cancel+ed\s*$)', re.I | re.M)
_MONTH_DATE = r'([A-Z][a-z]+\.?\s+\d{1,2},?\s+\d{4})'
# "Return or replace items: Eligible through Nov 1, 2026" / "Return window closed on Sep 29, 2026"
_RETURN_BY_RE = re.compile(r'(?:eligible (?:for return )?(?:through|until)|return window (?:closes?|ends)(?: on)?|returnable (?:through|until)|return by)\s*:?\s*' + _MONTH_DATE, re.I)
_RETURN_CLOSED_RE = re.compile(r'return window (?:closed|has closed|ended)(?: on)?\s*:?\s*' + _MONTH_DATE + '?', re.I)
# Item/shipment status meaning the item is no longer yours to price-track
_RETURNED_RE = re.compile(r'\b(return (?:is )?(?:complete|received|started|requested|in progress|in transit|initiated|dropped off|authorized)|'
                          r'refund (?:has been |was )?(?:issued|complete|completed|processed|pending|processing)|refunded|returned|'
                          r'replacement (?:ordered|shipped))\b(?![-\w])', re.I)
_GROCERY_RE = re.compile(r'(amazon fresh|whole foods market)', re.I)

def _parse_money(text):
    if not text: return None
    m = _PRICE_RE.search(text)
    if not m: return None
    try:
        v = float(m.group(1).replace(',', ''))
        return v if 0.01 <= v <= 100000 else None
    except ValueError:
        return None

def _parse_month_date(raw):
    if not raw: return None
    raw = re.sub(r'\s+', ' ', raw.replace('.', '').replace(',', '')).strip()
    raw = re.sub(r'^Sept\b', 'Sep', raw)
    for fmt in ('%B %d %Y', '%b %d %Y'):
        try: return datetime.strptime(raw, fmt)
        except ValueError: continue
    return None

def _parse_order_date(text):
    m = _DATE_RE.search(text or '')
    return _parse_month_date(m.group(1)) if m else None

def _asins_in(node):
    return {a for a, _ in _asin_links(node)}

def _text_outside_items(node, skip_anchors=False):
    """Text of a container that does NOT belong to any single item's block: shipment status lines,
    return-policy lines, dates. Sub-containers holding several items are descended into."""
    parts = []
    for child in node.children:
        if isinstance(child, str):
            parts.append(child.strip()); continue
        if child.name is None:
            continue
        n = len(_asins_in(child))
        if n == 0:
            parts.append(_plain_text(child, skip_anchors))
        elif n > 1:
            parts.append(_text_outside_items(child, skip_anchors))
        # n == 1: one item's own block - its text belongs to that item only
    return ' '.join(x for x in parts if x)

def _plain_text(node, skip_anchors=False):
    if not skip_anchors:
        return node.get_text(' ', strip=True)
    # Status words live in spans; link labels ("Return or replace items") and titles must not count
    return ' '.join(t.strip() for t in node.find_all(string=True) if t.strip() and not t.find_parent('a'))

def _nearest_text_match(anchor, regex, max_up=12, asin=None, skip_anchors=False):
    """Climb from an item's link to the nearest enclosing element whose text matches.
    Inside the item's own block the full text is searched (links excluded when skip_anchors).
    At the first ancestor that also holds OTHER items (the shipment box) only the shared text -
    status / return-policy lines, never another item's block - is searched, then the climb stops.
    Also stops at the order summary / page body."""
    node = anchor
    shipment_mates = None       # the other items that share this item's shipment box
    for _ in range(max_up):
        node = node.parent
        if node is None or node.name in ('body', 'html', '[document]'):
            break
        others = _asins_in(node) - {asin} if asin else set()
        if others:
            if shipment_mates is None:
                shipment_mates = others
            elif others != shipment_mates:
                break               # items from ANOTHER shipment joined: this is the whole-order container
            shared = _text_outside_items(node, skip_anchors)
            m = regex.search(shared)
            if m:
                return m
            if re.search(r'(order summary|grand total|item\(s\) subtotal)', shared, re.I):
                break
            continue
        txt = _plain_text(node, skip_anchors)
        m = regex.search(txt)
        if m:
            return m
        if re.search(r'(order summary|grand total|item\(s\) subtotal)', txt, re.I):
            break
    return None

def _matches(tag, selector):
    """True if this single tag matches a simple CSS selector (attribute or class)."""
    m = re.fullmatch(r'\[data-component="([^"]+)"\]', selector)
    if m:
        return tag.get('data-component') == m.group(1)
    if selector.startswith('.'):
        return selector[1:] in (tag.get('class') or [])
    return False

def _image_in_block(block):
    for img in block.find_all('img'):
        src = img.get('data-a-hires') or img.get('src') or ''
        if 'media-amazon.com/images/I/' in src or 'images-amazon.com/images/I/' in src:
            return src[:400]
    return None

def detect_amazon_page_state(html, url=''):
    """'signin', 'captcha' or 'ok'."""
    u = (url or '').lower()
    low = (html or '')[:400000].lower()
    if '/ap/signin' in u or '/ap/mfa' in u or '/ap/cvf' in u:
        return 'signin'
    if 'id="ap_email"' in low or 'id="ap_password"' in low or 'name="signin"' in low and 'ap_' in low:
        return 'signin'
    if '/errors/validatecaptcha' in u or 'captchacharacters' in low or 'type the characters you see' in low:
        return 'captcha'
    return 'ok'

def _clean_soup(html):
    soup = BeautifulSoup(html or '', 'html.parser')
    for tag in soup(['script', 'style', 'noscript', 'svg', 'iframe', 'link', 'meta', 'header', 'footer']):
        tag.decompose()
    # Site header/footer (#navbar, #nav-main, #navFooter...) can hold deal links - never purchases
    for el in soup.select('[id^="nav"], [id^="skiplink"], #rhf, [data-component="recommendations"]'):
        if not el.decomposed:
            el.decompose()
    for el in soup.find_all(True):
        if getattr(el, 'decomposed', False) or el.attrs is None:
            continue
        ident = ' '.join([el.get('id') or '', el.get('data-component') or ''] + list(el.get('class') or []))
        if ident.strip() and _RECO_RE.search(ident):
            el.decompose()
    return soup

def _asin_links(root):
    out = []
    for a in root.find_all('a', href=True):
        m = ASIN_RE.search(a['href'])
        if m:
            out.append((m.group(1).upper(), a))
    return out

def _item_block(anchor, asin, max_up=9):
    """Walk up from a product link to the largest ancestor that still contains ONLY this product."""
    block = anchor
    node = anchor
    for _ in range(max_up):
        node = node.parent
        if node is None or node.name in ('body', 'html', '[document]'):
            break
        asins_here = {a for a, _ in _asin_links(node)}
        if asins_here - {asin}:
            break
        # don't swallow the order/refund/payment summary (its first $ is a total, not the item price)
        if re.search(r'(order summary|grand total|item\(s\) subtotal|refund total|payment method)', node.get_text(' ', strip=True), re.I):
            break
        block = node
    return block

def _title_for(asin, anchors):
    best = ''
    for a in anchors:
        t = ' '.join(a.get_text(' ', strip=True).split())
        if not t:
            img = a.find('img', alt=True)
            t = (img.get('alt') or '').strip() if img else ''
        # skip button-ish link text
        if t and len(t) > len(best) and not re.fullmatch(r'(buy it again|view your item|write a product review|track package|return.*|get product support|view item)', t, re.I):
            best = t
    return best[:200] if best else None

def _price_in_block(block):
    # Amazon's unit-price component first, then screen-reader price spans, then any $x.xx in the block
    for sel in ['[data-component="unitPrice"] .a-offscreen', '[data-component="unitPrice"]', '.a-offscreen', '[class*="price"]', '.a-color-price']:
        for el in block.select(sel):
            v = _parse_money(el.get_text(' ', strip=True))
            if v: return v
    return _parse_money(block.get_text(' ', strip=True))

def _qty_in_block(block):
    q = block.select_one('[data-component="quantity"]')
    if q:
        m = re.search(r'\b(\d{1,3})\b', q.get_text(' ', strip=True))
        if m and 1 <= int(m.group(1)) <= 999:
            return int(m.group(1))
    text = block.get_text(' ', strip=True)
    m = _QTY_RE.search(text)
    if m: return max(1, int(m.group(1)))
    for el in block.select('[class*="quantity"], [class*="qty"]'):
        t = el.get_text(strip=True)
        if t.isdigit() and 1 <= int(t) <= 999:
            return int(t)
    return 1

def parse_order_details_html(html, order_id=None):
    """Read one order-details page. Returns
    {'order_id', 'order_date', 'cancelled', 'items': [{'asin','title','price','quantity'}]}"""
    soup = _clean_soup(html)
    text = soup.get_text(' ', strip=True)
    if not order_id:
        m = ORDER_ID_RE.search(text)
        order_id = m.group(1) if m else None
    grouped = {}
    for asin, a in _asin_links(soup):
        grouped.setdefault(asin, []).append(a)
    # When Amazon marks purchased items, trust only ASINs that appear inside those markers - a
    # recommendation widget elsewhere on the page can never become "something you bought"
    marked = {asin for asin, a in _asin_links(soup) if a.find_parent(lambda t: t.name and any(
        _matches(t, sel) for sel in _ITEM_MARKERS)) is not None}
    if marked:
        grouped = {k: v for k, v in grouped.items() if k in marked}
    items = []
    # Page-wide return date is only trustworthy when the page mentions exactly one
    page_dates = {_parse_month_date(m) for m in _RETURN_BY_RE.findall(text)} - {None}
    page_date = next(iter(page_dates)) if len(page_dates) == 1 else None
    for asin, anchors in grouped.items():
        block = _item_block(anchors[0], asin)
        title = _title_for(asin, anchors)
        rb = _nearest_text_match(anchors[0], _RETURN_BY_RE, asin=asin)
        closed = _nearest_text_match(anchors[0], _RETURN_CLOSED_RE, asin=asin, skip_anchors=True)
        status = _nearest_text_match(anchors[0], _RETURNED_RE, asin=asin, skip_anchors=True)
        cond_el = block.select_one('[data-component="itemCondition"]')
        cond = re.sub(r'^\s*condition\s*:\s*', '', cond_el.get_text(' ', strip=True), flags=re.I)[:40] if cond_el else ''
        items.append({
            'asin': asin,
            'title': title,
            'price': _price_in_block(block),
            'quantity': _qty_in_block(block),
            'image': _image_in_block(block),
            'condition': cond or None,
            # Page-wide date only for a single-item order; with several shipments each box states its own
            'return_by': (_parse_month_date(rb.group(1)) if rb else None) or (page_date if len(grouped) == 1 else None),
            'return_closed': bool(closed),
            'returned': bool(status),
            'status': status.group(1) if status else None,
        })
    _fix_line_totals(items, text)
    header = text[:3000]
    return {
        'order_id': order_id,
        'order_date': _parse_order_date(text),
        'cancelled': bool(_CANCEL_RE.search(header)) and not re.search(r'(delivered|arriving|shipped)', header, re.I),
        'grocery': _is_grocery_order(soup, text),
        'items': items,
    }

_SUBTOTAL_RE = re.compile(r'Item\(s\)\s*Subtotal\s*:?\s*\$\s?(\d{1,3}(?:,\d{3})*\.\d{2})', re.I)

def _fix_line_totals(items, text):
    """Order pages show unit prices, but if a layout ever shows line totals the page's own
    "Item(s) Subtotal" tells us: when prices add up to it without multiplying by qty, divide."""
    m = _SUBTOTAL_RE.search(text or '')
    priced = [it for it in items if it.get('price')]
    if not m or not priced or len(priced) != len(items) or not any((it.get('quantity') or 1) > 1 for it in items):
        return
    subtotal = float(m.group(1).replace(',', ''))
    unit_sum = sum(it['price'] * (it.get('quantity') or 1) for it in items)
    line_sum = sum(it['price'] for it in items)
    if abs(unit_sum - subtotal) <= 0.02:
        return                                   # unit prices, as expected
    if abs(line_sum - subtotal) <= 0.02:
        for it in items:
            q = it.get('quantity') or 1
            if q > 1:
                it['price'] = round(it['price'] / q, 2)

def _is_grocery_order(soup, text):
    """Amazon Fresh / Whole Foods storefront markers - never product titles (a "365 by Whole Foods
    Market" pantry item is an ordinary order)."""
    if soup.select_one('a[href*="almBrandId"]'):
        return True
    for img in soup.find_all('img', alt=True):
        if _GROCERY_RE.search(img['alt']):
            return True
    return bool(re.search(r'(sold|shipped|delivered|fulfilled) by\s*:?\s*(amazon fresh|whole foods market)', text or '', re.I))

def parse_order_list_html(html):
    """Read a 'Your Orders' page. Returns (orders, next_url) where orders is a list of
    {'order_id', 'order_date', 'items': [{'asin','title'}], 'cancelled'}."""
    soup = _clean_soup(html)
    orders = []
    seen = set()
    for node in soup.find_all(string=ORDER_ID_RE):
        oid = ORDER_ID_RE.search(str(node)).group(1)
        if oid in seen:
            continue
        # climb to the largest element that mentions exactly this one order number
        card = node.parent
        while card is not None and card.parent is not None and card.parent.name not in ('body', 'html', '[document]'):
            ids_up = set(ORDER_ID_RE.findall(card.parent.get_text(' ', strip=True)))
            if ids_up - {oid}:
                break
            card = card.parent
        seen.add(oid)
        card_text = card.get_text(' ', strip=True) if card else ''
        grouped = {}
        for asin, a in _asin_links(card) if card else []:
            grouped.setdefault(asin, []).append(a)
        orders.append({
            'order_id': oid,
            'order_date': _parse_order_date(card_text),
            'items': [{'asin': asin, 'title': _title_for(asin, anchors)} for asin, anchors in grouped.items()],
            'cancelled': bool(re.search(r'\bcancel+ed\b', card_text, re.I)) and not re.search(r'delivered|arriving|shipped', card_text, re.I),
        })
    next_url = None
    for a in soup.find_all('a', href=True):
        label = a.get_text(' ', strip=True).lower()
        if (label.startswith('next') or 'a-last' in ' '.join(a.parent.get('class') or [])) and 'startindex' in a['href'].lower():
            href = a['href']
            next_url = href if href.startswith('http') else 'https://www.amazon.com' + href
            break
    return orders, next_url

def _save_debug_page(name, html):
    """Keep a local copy of a page we couldn't read, so a layout change can be fixed quickly."""
    try:
        os.makedirs(AMAZON_DEBUG_DIR, exist_ok=True)
        safe = re.sub(r'[^A-Za-z0-9_.-]', '_', name)[:80]
        with open(os.path.join(AMAZON_DEBUG_DIR, f"{datetime.now():%Y%m%d_%H%M%S}_{safe}.html"), 'w', encoding='utf-8') as f:
            f.write(html or '')
        files = sorted(os.listdir(AMAZON_DEBUG_DIR))
        for old in files[:-10]:
            os.remove(os.path.join(AMAZON_DEBUG_DIR, old))
    except Exception:
        pass

# ---------- signed-in browser session ----------

AMAZON_STATE_FILE = os.path.join(AMAZON_PROFILE_DIR, 'state.json')
# Only these exist when SIGNED IN (anonymous visitors also get session-token / ubid-main)
AMAZON_SESSION_COOKIES = ('at-main', 'sess-at-main', 'x-main', 'at-acbus', 'sess-at-acbus', 'x-acbus')   # consumer + Business

def _is_session_cookie(name):
    """Amazon's signed-in cookies: at-main / x-main (consumer), at-acbus / x-acbus (Business), sess-at-*."""
    n = str(name or '')
    return n in AMAZON_SESSION_COOKIES or n.startswith(('at-', 'sess-at-'))
AMAZON_COOKIE_URL = 'https://www.amazon.com'      # where the session cookies live (tests point this elsewhere)
AMAZON_COOKIE_DOMAIN = 'amazon.com'

def _legacy_profile_exists():
    return os.path.isdir(os.path.join(AMAZON_PROFILE_DIR, 'Default'))

def amazon_profile_exists():
    """True when the tracker holds an Amazon sign-in (V39: a portable cookie file)."""
    return os.path.isfile(AMAZON_STATE_FILE) or _legacy_profile_exists()

def _saved_user_agent():
    try:
        with open(os.path.join(AMAZON_PROFILE_DIR, 'tracker_ua.txt'), encoding='utf-8') as f:
            ua = f.read().strip()
            return ua.replace('HeadlessChrome', 'Chrome') or DEFAULT_BROWSER_UA
    except OSError:
        return DEFAULT_BROWSER_UA

def validate_amazon_state(state):
    """A sign-in file must be Playwright storage state holding Amazon session cookies."""
    if not isinstance(state, dict) or not isinstance(state.get('cookies'), list):
        return False
    names = {c.get('name') for c in state['cookies'] if isinstance(c, dict) and str(c.get('domain', '')).endswith(AMAZON_COOKIE_DOMAIN)}
    return any(_is_session_cookie(n) for n in names)

def save_amazon_state(state, user_agent=None):
    """Write the sign-in atomically (a half-written file must never replace a good one)."""
    os.makedirs(AMAZON_PROFILE_DIR, exist_ok=True)
    write_private_file(AMAZON_STATE_FILE, json.dumps(state))
    if user_agent:
        write_private_file(os.path.join(AMAZON_PROFILE_DIR, 'tracker_ua.txt'), user_agent)

def _launch_browser(p, headless):
    args = ['--disable-blink-features=AutomationControlled']
    if headless:
        try:
            # Full Chromium in new-headless mode looks like a normal browser to Amazon
            return p.chromium.launch(channel='chromium', headless=True, args=args)
        except Exception:
            pass
    return p.chromium.launch(headless=headless, args=args)

_signin_generation = {'n': 0}      # bumped by every new sign-in; stale runs must not undo it
_import_rerun = threading.Event()   # a sign-in arrived while an import was running

class AccountContext:
    """A browser context carrying the saved Amazon sign-in. close() saves refreshed cookies back,
    unless the run found the sign-in expired (save=False keeps the file for diagnosis)."""
    def __init__(self, browser, ctx):
        self.browser, self.ctx = browser, ctx
        self.generation = _signin_generation['n']
    @property
    def pages(self):
        return self.ctx.pages
    def new_page(self):
        return self.ctx.new_page()
    def close(self, save=True):
        try:
            if save and self.generation == _signin_generation['n']:
                state = self.ctx.storage_state()
                if validate_amazon_state(state):
                    save_amazon_state(state)
        except Exception as e:
            logger.info(f"Could not refresh saved sign-in: {e}")
        for obj in (self.ctx, self.browser):
            try: obj.close()
            except Exception: pass

def _migrate_legacy_profile(p):
    """V38 kept a whole browser profile; V39 keeps a portable cookie file. Convert once."""
    if os.path.isfile(AMAZON_STATE_FILE) or not _legacy_profile_exists():
        return
    try:
        ctx = p.chromium.launch_persistent_context(AMAZON_PROFILE_DIR, headless=True)
        try:
            state = ctx.storage_state()
            if validate_amazon_state(state):
                save_amazon_state(state)
                logger.info("Converted V38 Amazon browser profile to a portable sign-in file")
        finally:
            ctx.close()
    except Exception as e:
        logger.warning(f"Could not convert old Amazon profile: {e}")

def _launch_account_context(p, headless=True):
    _migrate_legacy_profile(p)
    browser = _launch_browser(p, headless)
    kwargs = dict(viewport={'width': 1366, 'height': 900}, locale='en-US')
    if os.path.isfile(AMAZON_STATE_FILE):
        kwargs['storage_state'] = AMAZON_STATE_FILE
    if headless:
        kwargs['user_agent'] = _saved_user_agent()
    return AccountContext(browser, browser.new_context(**kwargs))

_AUTH_STEP_RE = re.compile(r'/ap/(signin|mfa|cvf|challenge|register|forgotpassword)', re.I)

def _signed_in_cookies(ctx):
    """Names of Amazon's signed-in session cookies currently in the context (fast, never touches the page)."""
    try:
        cookies = ctx.cookies([AMAZON_COOKIE_URL])
    except Exception:
        return set()
    return {c.get('name') for c in cookies if _is_session_cookie(c.get('name')) and c.get('value')}

def interactive_amazon_signin(progress=None, timeout_s=600, force_flag=None):
    """Open a VISIBLE browser for a one-time Amazon sign-in. Returns (state, user_agent) or (None, reason).
    Used by the Settings button and by --connect-amazon (sign in on a Mac/PC for a NAS tracker).

    Done = Amazon's signed-in cookie (at-main / x-main) exists and the page is no longer on a sign-in step.
    The check reads cookies from the browser context, NOT the page: reading page HTML while Amazon's
    heavy Your Orders page is still loading could block without a timeout (V41 bug: "spins forever")."""
    progress = progress or (lambda m: None)
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        browser = _launch_browser(p, headless=False)
        try:
            ctx = browser.new_context(viewport={'width': 1280, 'height': 900}, locale='en-US')
            page = ctx.new_page()
            ua = DEFAULT_BROWSER_UA
            try:
                page.goto(AMAZON_ORDERS_URLS[0], timeout=60000, wait_until='commit')
                ua = page.evaluate('navigator.userAgent') or ua   # the headed browser's real UA, read once, early
            except Exception as e:
                logger.info(f"Sign-in window: initial page note: {e}")
            progress('Waiting for you to finish signing in (tick "Keep me signed in")...')
            deadline = time.time() + timeout_s
            last_log = 0
            while time.time() < deadline:
                try:
                    if page.is_closed():
                        return None, 'closed'
                    url = (page.url or '').lower()
                except Exception:
                    return None, 'closed'
                have = _signed_in_cookies(ctx)
                on_auth_step = bool(_AUTH_STEP_RE.search(url))
                forced = bool(force_flag and force_flag.get('force'))
                if time.time() - last_log > 10:
                    logger.info(f"Sign-in window: url={url[:80]} signed_in_cookies={sorted(have)} auth_step={on_auth_step}")
                    last_log = time.time()
                if have and not on_auth_step:
                    progress('Signed in - saving the session...')
                elif have and on_auth_step and not forced:
                    progress('Almost there - finish the step Amazon is showing (code / "Keep me signed in")...')
                elif forced and not have:
                    progress('Not signed in yet - the Amazon session cookie has not appeared. Sign in in the window, then try again.')
                    force_flag['force'] = False
                if have and (not on_auth_step or forced):
                    try:
                        state = ctx.storage_state()
                    except Exception as e:
                        logger.warning(f"Sign-in window: could not read session ({e}); retrying")
                        time.sleep(2); continue
                    if validate_amazon_state(state):
                        return state, ua
                time.sleep(2)
            return None, 'timeout'
        finally:
            try: browser.close()
            except Exception: pass

def accept_amazon_state(state, user_agent=None):
    """Store a sign-in (from this machine or pushed from another) and start reading orders."""
    if not validate_amazon_state(state):
        return False, "That isn't an Amazon sign-in (no Amazon session cookies found)."
    # No browser lock here: the write is atomic, and the generation bump stops any import that is
    # still running on the OLD sign-in from saving its cookies or marking the account signed out.
    _signin_generation['n'] += 1
    save_amazon_state(state, user_agent)
    with get_session() as s:
        st = s.query(Settings).first()
        st.amazon_connected = True
        st.amazon_auth_state = 'ok'
        st.amazon_auth_notified_at = None
    logger.info("Amazon account connected")
    _import_rerun.set()
    threading.Thread(target=lambda: run_order_import(trigger='login'), daemon=True).start()
    return True, 'Connected! Reading your recent orders now...'

def _fetch(page, url, wait_ms=1800):
    """Load one Amazon page and return its HTML. Every wait is bounded, and reading the DOM is retried,
    so a page that keeps reloading can fail cleanly but never hang the import."""
    page.goto(url, timeout=45000, wait_until='commit')
    for state_name, limit in (('domcontentloaded', 20000), ('networkidle', 6000)):
        try:
            page.wait_for_load_state(state_name, timeout=limit)
        except Exception:
            pass
    page.wait_for_timeout(wait_ms)
    html, last_err = None, None
    for _attempt in range(4):
        try:
            html = page.content()
            break
        except Exception as e:          # "Execution context was destroyed": the page navigated mid-read
            last_err = e
            page.wait_for_timeout(1200)
    if html is None:
        raise RuntimeError(f"Page kept reloading, could not read it: {str(last_err)[:120]}")
    state = detect_amazon_page_state(html, page.url)
    if state == 'signin':
        raise AmazonAuthRequired('Amazon asked to sign in again')
    if state == 'captcha':
        raise AmazonBlocked('Amazon showed a robot check')
    return html

def fetch_order_details_with_page(page, order_id):
    last = None
    for tpl in AMAZON_ORDER_DETAIL_URLS:
        html = _fetch(page, tpl.format(oid=order_id))
        parsed = parse_order_details_html(html, order_id)
        if parsed['items'] or parsed['cancelled']:
            return parsed
        last = (parsed, html)
    if last:
        _save_debug_page(f"order_{order_id}", last[1])
        return last[0]
    return {'order_id': order_id, 'order_date': None, 'cancelled': False, 'items': []}

def fetch_recent_order_list_with_page(page, max_pages=7):
    orders = []
    for base in AMAZON_ORDERS_URLS:
        url, pages = base, 0
        while url and pages < max_pages:
            html = _fetch(page, url)
            found, url = parse_order_list_html(html)
            orders.extend(found)
            pages += 1
            if not found and pages == 1:
                _save_debug_page('order_list', html)
                break
            if url:
                time.sleep(random.uniform(1.5, 3))
        if orders:
            break
    uniq = {}
    for o in orders:
        uniq.setdefault(o['order_id'], o)
    return list(uniq.values())

def amazon_login_status():
    st = dict(_login_state)
    st['profile_exists'] = amazon_profile_exists()
    return st

def start_amazon_login():
    """Open a VISIBLE browser window so the user signs in to Amazon once (password, 2FA, 'Keep me
    signed in'). The tracker never sees or stores the password - only the browser's cookies."""
    if not PLAYWRIGHT_AVAILABLE:
        return False, 'Playwright is not installed yet. Restart the tracker once so it can finish setup.'
    if SERVER_MODE:
        return False, ('This tracker runs on a server with no screen. Use "Connect from another computer" below - '
                       'it opens the sign-in window on your Mac/PC and sends the sign-in here.')
    with _login_guard:
        if _login_state['running']:
            return True, 'A sign-in window is already open.'
        _login_state.update(running=True, status='opening', message='Opening a browser window...', cancelled=False, force=False)
    threading.Thread(target=_login_worker, daemon=True).start()
    return True, 'A browser window is opening. Sign in to Amazon there.'

def _login_worker():
    try:
        # Returns (state, user_agent) on success or (None, 'closed' | 'timeout')
        state, detail = interactive_amazon_signin(progress=lambda m: _login_state.update(status='waiting', message=m), force_flag=_login_state)
        ua, reason = (detail, '') if state is not None else (None, detail)
    except Exception as e:
        msg = str(e)
        if 'display' in msg.lower() or 'xserver' in msg.lower() or 'headed' in msg.lower():
            msg = ('This tracker runs on a server with no screen. Sign in from your Mac/PC instead: '
                   'Settings > Amazon Account > "Connect from another computer".')
        _login_state.update(running=False, status='error', message=f'Could not open the browser: {msg[:220]}')
        logger.error(f"Amazon login window error: {e}")
        return
    if state is not None and _login_state.get('cancelled'):
        _login_state.update(running=False, status='cancelled', message='Disconnected before sign-in finished.')
        return
    if state is not None:
        ok, msg = accept_amazon_state(state, ua)
        _login_state.update(running=False, status='connected' if ok else 'error', message=msg)
    else:
        msg = 'Sign-in window closed before finishing. Nothing changed.' if reason == 'closed' else 'Sign-in timed out after 10 minutes. Nothing changed.'
        _login_state.update(running=False, status='cancelled', message=msg)

def disconnect_amazon():
    """Returns (ok, message). Never blocks the web request for long."""
    import shutil
    _login_state['cancelled'] = True
    if not _amazon_lock.acquire(timeout=5):
        return False, 'The tracker is reading Amazon or a sign-in window is open. Close it and try again in a minute.'
    try:
        shutil.rmtree(AMAZON_PROFILE_DIR, ignore_errors=True)
    finally:
        _amazon_lock.release()
    with get_session() as s:
        st = s.query(Settings).first()
        st.amazon_connected = False
        st.amazon_auth_state = 'unknown'
    _login_state.update(running=False, status='idle', message='')
    return True, 'Disconnected'

# ---------- turning orders into tracked products ----------

def _window_end(return_by):
    """Amazon's return deadline is a calendar day - keep tracking until the end of it."""
    return return_by.replace(hour=23, minute=59, second=0, microsecond=0) if return_by else None

def upsert_order_item(s, st, asin, title=None, price=None, quantity=1, order_id=None, order_date=None,
                      image=None, return_by=None, condition=None):
    """Add or refresh one purchased item. Returns 'added', 'updated' or 'unchanged'.
    return_by (from the order page) beats the estimated window of order date + N days."""
    if not asin:
        return 'unchanged'
    if is_gift_card_text(title):
        # V45: gift cards / reloads are never tracked. An existing row is archived - unless you restored it.
        p = s.query(Product).filter_by(asin=asin).first()
        if p is None:
            return 'skipped'
        if not p.gift_card_override:
            p.is_gift_card = True
            retire_gift_card(p)
            return 'skipped'
    exp_days = st.default_expiration_days or 0
    base_date = order_date or datetime.now()
    exp = _window_end(return_by) or (base_date + timedelta(days=exp_days) if exp_days > 0 else None)
    p = s.query(Product).filter_by(asin=asin).first()
    if p is None:
        s.add(Product(
            asin=asin, url=f"https://www.amazon.com/dp/{asin}",
            title=(title or f"Loading... {asin}")[:200], source='email',
            order_id=order_id, order_date=order_date, purchase_price=price,
            quantity=quantity or 1, target_price=None, image_url=image, return_by=return_by,
            purchase_condition=condition, created_at=datetime.now(), expires_at=exp))
        return 'added'
    changed = False
    # A different order number is a re-purchase unless we KNOW it is older than the one we have
    newer_order = bool(order_id) and order_id != p.order_id and (
        not p.order_date or not order_date or order_date > p.order_date)
    if newer_order or (order_id and not p.order_id):
        # You bought it again - the new order starts a new return window and a new price paid
        if p.is_archived:
            p.is_archived = False; p.archived_at = None
        p.order_id = order_id; p.order_date = order_date or datetime.now()
        p.source = 'email'; p.item_status = None
        p.return_by = return_by
        p.expires_at = _window_end(return_by) or ((p.order_date + timedelta(days=exp_days)) if exp_days > 0 else None)
        p.purchase_price = price          # old price belonged to the old order; details page fills it if None
        p.purchase_condition = condition
        if quantity: p.quantity = quantity
        p.last_alert_new_price = None; p.last_alert_used_price = None
        changed = True
    elif order_id == p.order_id:
        # Same order seen again: never un-archive (you archived it, or its window closed)
        if price and price != p.purchase_price:
            p.purchase_price = price; changed = True
        if order_date and not p.order_date:
            p.order_date = order_date; changed = True
            if exp: p.expires_at = exp
        if return_by and return_by != p.return_by:
            p.return_by = return_by; p.expires_at = _window_end(return_by); changed = True
    if image and not p.image_url:
        p.image_url = image; changed = True
    if condition and not p.purchase_condition:
        p.purchase_condition = condition; changed = True
    if title and (not p.title or 'Loading' in p.title or 'Order Item' in p.title or len(p.title) < 5):
        p.title = title[:200]; changed = True
    return 'updated' if changed else 'unchanged'

def queue_order(s, order_id, order_date=None, hint=None, source='email'):
    """Remember an order number. Returns True if it is new."""
    o = s.get(AmazonOrder, order_id)
    if o is None:
        s.add(AmazonOrder(order_id=order_id, order_date=order_date, hint=hint, source=source,
                          status='pending', created_at=datetime.now()))
        return True
    if order_date and not o.order_date:
        o.order_date = order_date
    if hint and not o.hint:
        o.hint = hint
    return False

def apply_order_details(order_id, parsed, source='amazon'):
    """Store the items read from one order-details page. Returns (added, updated)."""
    added = updated = 0
    with get_session() as s:
        st = s.query(Settings).first()
        o = s.get(AmazonOrder, order_id)
        if o is None:
            o = AmazonOrder(order_id=order_id, source=source, created_at=datetime.now())
            s.add(o)
        o.attempts = (o.attempts or 0) + 1
        if parsed.get('order_date'):
            o.order_date = parsed['order_date']
        if parsed.get('cancelled'):
            o.status = 'cancelled'; o.resolved_at = datetime.now()
            return 0, 0
        if parsed.get('grocery'):
            # Amazon Fresh / Whole Foods: dozens of perishables whose prices wiggle daily - not worth alerts
            o.status = 'skipped'; o.last_error = 'Grocery order (not tracked)'; o.resolved_at = datetime.now()
            o.item_count = len(parsed.get('items') or [])
            return 0, 0
        items = parsed.get('items') or []
        if not items:
            o.last_error = "Couldn't find items on the order page (saved a copy in debug_pages)"
            if o.attempts >= 3:
                o.status = 'failed'
            return 0, 0
        gift_cards = 0
        for it in items:
            if it.get('returned') or it.get('return_closed'):
                # Returned/refunded, or the window already closed: nothing to gain from tracking it
                p = s.query(Product).filter_by(asin=it['asin']).first()
                if p and p.order_id in (None, order_id) and not p.is_archived:
                    p.is_archived = True; p.archived_at = datetime.now()
                    p.item_status = it.get('status') or 'Return window closed'
                    updated += 1
                continue
            r = upsert_order_item(s, st, it['asin'], it.get('title'), it.get('price'), it.get('quantity') or 1,
                                  order_id, o.order_date, image=it.get('image'), return_by=it.get('return_by'), condition=it.get('condition'))
            if r == 'added': added += 1
            elif r == 'updated': updated += 1
            elif r == 'skipped': gift_cards += 1
        o.item_count = len(items)
        if gift_cards and gift_cards == len(items):
            # V45: a gift card / balance reload order - nothing to price-track
            o.status = 'skipped'; o.last_error = 'Gift card / balance reload (not tracked)'; o.resolved_at = datetime.now()
            return added, updated
        if parsed.get('fallback') and o.attempts < 3:
            # Items are known from Your Orders but the details page didn't give the price paid - try again later
            o.status = 'pending'; o.last_error = 'Items tracked; still reading the price paid'
        else:
            o.status = 'done'; o.resolved_at = datetime.now(); o.last_error = None
    return added, updated

def _record_order_error(order_id, message):
    with get_session() as s:
        o = s.get(AmazonOrder, order_id)
        if o is None: return
        o.attempts = (o.attempts or 0) + 1
        o.last_error = message
        if o.attempts >= 3:
            o.status = 'failed'

def _notify_signin_needed(pending_count):
    with get_session() as s:
        st = s.query(Settings).first()
        now = datetime.now()
        if st.amazon_auth_notified_at and now - st.amazon_auth_notified_at < timedelta(hours=AUTH_NOTIFY_HOURS):
            return
        body = (f"The Price Tracker needs you to sign in to Amazon again.\n\n"
                f"{pending_count} order(s) are waiting to be read. Amazon's order emails no longer list the items, "
                f"so the tracker reads each order's page using its own signed-in browser.\n\n"
                f"Open Settings > Amazon Account and click Reconnect:\n{get_friendly_url()}/settings\n\n"
                f"Or open any order page on Amazon and click the 'Send to Price Tracker' bookmark.")
        if send_alert_email("🔑 Price Tracker: Amazon sign-in needed", body, st):
            st.amazon_auth_notified_at = now

_import_progress = {'running': False, 'stage': '', 'started': None, 'finished': None, 'message': '', 'result': None}

def _progress(stage):
    _import_progress['stage'] = stage

def summarize_import(r):
    parts = []
    if r.get('order_numbers'): parts.append(f"{r['order_numbers']} order number(s) in email")
    if r.get('new_orders'): parts.append(f"{r['new_orders']} new order(s)")
    if r.get('resolved'): parts.append(f"read {r['resolved']} order page(s) on Amazon")
    parts.append(f"added {r.get('added', 0)} item(s)")
    if r.get('updated'): parts.append(f"updated {r['updated']}")
    if r.get('pending'): parts.append(f"{r['pending']} order(s) still waiting for their item list")
    msg = ', '.join(parts).capitalize() + '.'
    if r.get('notes'): msg += '\n\n' + '\n'.join('• ' + n for n in r['notes'])
    return msg

def run_order_import(days_back=32, trigger='manual'):
    """Single entry point for importing orders (dashboard button, background loop, after login).
    1) Gmail: old-style emails give ASINs directly; every email gives order numbers.
    2) Amazon account (if connected): reads 'Your Orders' for the last 30 days as well.
    3) Reads the details page of each pending order and tracks its items."""
    if not _import_lock.acquire(blocking=False):
        return {'success': False, 'error': 'An import is already running - try again in a minute.'}
    if trigger == 'login':
        _import_rerun.clear()
    run_generation = _signin_generation['n']
    summary = {'success': True, 'email_items': 0, 'order_numbers': 0, 'new_orders': 0, 'resolved': 0,
               'added': 0, 'updated': 0, 'pending': 0, 'auth': None, 'notes': [], 'debug': ''}
    _import_progress.update(running=True, stage='Starting...', started=datetime.now(), finished=None, message='', result=None)
    try:
        with get_session() as s:
            st = s.query(Settings).first()
            email_ok = bool(st.email_address and st.email_password)
            account_ok = bool(st.amazon_connected and st.amazon_sync_enabled and PLAYWRIGHT_AVAILABLE and amazon_profile_exists())
            email_addr, email_pw = st.email_address, st.email_password

        # 1) Gmail
        if email_ok:
            try:
                _progress('Checking Gmail for Amazon order numbers...')
                items, debug, refs, changed = scan_amazon_orders(email_addr, email_pw, days_back=days_back)
                summary['debug'] = debug
                summary['email_items'] = len(items)
                summary['order_numbers'] = len(refs)
                with get_session() as s:
                    st = s.query(Settings).first()
                    for it in items:
                        r = upsert_order_item(s, st, it['asin'], it.get('product_name') if not str(it.get('product_name', '')).startswith('Order Item') else None,
                                              it.get('item_price'), it.get('quantity') or 1, it.get('order_id'), it.get('order_date'))
                        if r == 'added': summary['added'] += 1
                        elif r == 'updated': summary['updated'] += 1
                    for ref in refs:
                        if queue_order(s, ref['order_id'], ref.get('order_date'), ref.get('hint'), 'email'):
                            summary['new_orders'] += 1
                    # A return/refund mail for an order we already read: read it again so the returned
                    # item gets archived (the order page is the only place that says which item)
                    for oid in changed:
                        o = s.get(AmazonOrder, oid)
                        if o is not None and o.status == 'done':
                            o.status = 'pending'; o.attempts = 0; o.last_error = 'Return/refund email - re-checking items'
                            summary['notes'].append(f"Re-checking order {oid} after a return/refund email")
                    st.last_email_scan = datetime.now()
            except Exception as e:
                summary['notes'].append(f"Email: {e}")
                logger.error(f"Email import error: {e}")

        # 2+3) Amazon account
        cutoff = datetime.now() - timedelta(days=ORDER_LOOKBACK_DAYS)
        with get_session() as s:
            pending = [(o.order_id, o.order_date) for o in s.query(AmazonOrder).filter_by(status='pending')
                       .order_by(AmazonOrder.attempts.asc(), AmazonOrder.created_at.asc()).all()
                       if not o.order_date or o.order_date >= cutoff]
            # Old pending orders will never matter for a 30-day window
            for o in s.query(AmazonOrder).filter_by(status='pending').all():
                if o.order_date and o.order_date < cutoff:
                    o.status = 'failed'; o.last_error = 'Too old to track'

        if account_ok:
            if not _amazon_lock.acquire(timeout=30):
                summary['notes'].append('Amazon browser busy (sign-in window open?) - will retry next run')
            else:
                try:
                    from playwright.sync_api import sync_playwright
                    with sync_playwright() as p:
                        ctx = _launch_account_context(p, headless=True)
                        keep_state = True
                        try:
                            page = ctx.pages[0] if ctx.pages else ctx.new_page()
                            # Your Orders list (catches orders whose email never arrived)
                            _progress('Reading Your Orders on Amazon...')
                            listed = fetch_recent_order_list_with_page(page)
                            listed_items = {o['order_id']: o for o in listed}
                            with get_session() as s:
                                for o in listed:
                                    if o.get('cancelled'):
                                        continue
                                    if o.get('order_date') and o['order_date'] < cutoff:
                                        continue
                                    if queue_order(s, o['order_id'], o.get('order_date'), None, 'amazon'):
                                        summary['new_orders'] += 1
                                        pending.append((o['order_id'], o.get('order_date')))
                            pending = list({oid: d for oid, d in pending}.items())
                            todo = pending[:MAX_ORDERS_PER_RUN]
                            for idx, (oid, _) in enumerate(todo, 1):
                                _progress(f'Reading order {idx} of {len(todo)} ({oid})...')
                                time.sleep(random.uniform(1.5, 4))
                                try:
                                    parsed = fetch_order_details_with_page(page, oid)
                                except (AmazonAuthRequired, AmazonBlocked):
                                    raise
                                except Exception as e:
                                    # One page that won't load must not block every order behind it
                                    _record_order_error(oid, str(e)[:160])
                                    continue
                                # Fallback: if the details page layout couldn't be read, use the items
                                # listed on Your Orders (titles only - price can be filled in later)
                                if not parsed.get('items') and not parsed.get('cancelled') and listed_items.get(oid, {}).get('items'):
                                    parsed['items'] = [dict(it, price=None, quantity=1) for it in listed_items[oid]['items']]
                                    parsed['order_date'] = parsed.get('order_date') or listed_items[oid].get('order_date')
                                    parsed['fallback'] = True
                                a, u = apply_order_details(oid, parsed)
                                summary['added'] += a; summary['updated'] += u
                                if parsed.get('items'):
                                    summary['resolved'] += 1
                        except AmazonAuthRequired:
                            keep_state = False
                            raise
                        finally:
                            ctx.close(save=keep_state)
                    summary['auth'] = 'ok'
                except AmazonAuthRequired:
                    summary['auth'] = 'signed_out'
                    summary['notes'].append('Amazon needs you to sign in again (Settings > Amazon Account)')
                except AmazonBlocked:
                    summary['notes'].append('Amazon showed a robot check - will retry later')
                except Exception as e:
                    summary['notes'].append(f"Amazon: {str(e)[:120]}")
                    logger.error(f"Amazon account import error: {e}")
                finally:
                    _amazon_lock.release()
                if run_generation != _signin_generation['n']:
                    summary['auth'] = None   # a new sign-in arrived mid-run; this run's verdict is stale
                with get_session() as s:
                    st = s.query(Settings).first()
                    if summary['auth']:
                        st.amazon_auth_state = summary['auth']
                    if summary['auth'] == 'ok':
                        st.last_amazon_sync = datetime.now()
                        st.amazon_auth_notified_at = None

        with get_session() as s:
            summary['pending'] = s.query(AmazonOrder).filter_by(status='pending').count()
            s.query(Settings).first().last_email_scan = datetime.now()   # "last import" time
        if summary['auth'] == 'signed_out' and summary['pending']:
            _notify_signin_needed(summary['pending'])
        if summary['pending'] and not account_ok:
            summary['notes'].append(f"{summary['pending']} order(s) need their item list. Connect your Amazon account "
                                    f"in Settings, or use the 'Send to Price Tracker' bookmark on the order page.")
        logger.info(f"Order import ({trigger}): {summary}")
        _import_progress.update(message=summarize_import(summary), result=summary)
        return summary
    finally:
        _import_progress.update(running=False, stage='', finished=datetime.now())
        _import_lock.release()
        # A sign-in arrived while we were busy: run again with it (once)
        if _import_rerun.is_set() and trigger != 'login':
            _import_rerun.clear()
            threading.Thread(target=lambda: run_order_import(trigger='login'), daemon=True).start()

def import_from_page(url, html):
    """Handle a page sent by the bookmarklet (order details, Your Orders, or a product page)."""
    state = detect_amazon_page_state(html, url)
    if state != 'ok':
        return {'success': False, 'error': 'That page is an Amazon sign-in or robot-check page.'}
    u = (url or '').lower()
    m = re.search(r'orderid=(\d{3}-\d{7}-\d{7})', u)
    if m or 'order-details' in u:
        oid = m.group(1) if m else None
        parsed = parse_order_details_html(html, oid)
        oid = oid or parsed.get('order_id')
        if not oid:
            return {'success': False, 'error': "Couldn't find an order number on that page."}
        with get_session() as s:
            queue_order(s, oid, parsed.get('order_date'), None, 'bookmarklet')
        if not parsed['items'] or any(not it.get('price') or not it.get('return_by') for it in parsed['items']):
            _save_debug_page(f"bookmarklet_{oid}", html)
        a, up = apply_order_details(oid, parsed, source='bookmarklet')
        return {'success': True, 'kind': 'order', 'order_id': oid, 'items': parsed['items'], 'added': a, 'updated': up}
    if 'your-orders' in u or 'order-history' in u:
        orders, _ = parse_order_list_html(html)
        added = updated = 0
        with get_session() as s:
            st = s.query(Settings).first()
            for o in orders:
                if o.get('cancelled'):
                    continue
                queue_order(s, o['order_id'], o.get('order_date'), None, 'bookmarklet')
                for it in o['items']:
                    r = upsert_order_item(s, st, it['asin'], it.get('title'), None, 1, o['order_id'], o.get('order_date'))
                    if r == 'added': added += 1
                    elif r == 'updated': updated += 1
        items = [it for o in orders for it in o['items']]
        return {'success': True, 'kind': 'list', 'orders': len(orders), 'items': items, 'added': added, 'updated': updated,
                'note': 'Prices paid are on each order page - click the bookmark there too, or connect your account to fill them in automatically.'}
    asin = extract_asin(url)
    if asin:
        with get_session() as s:
            st = s.query(Settings).first()
            if s.query(Product).filter_by(asin=asin).first():
                return {'success': True, 'kind': 'product', 'items': [{'asin': asin}], 'added': 0, 'updated': 0}
            exp = datetime.now() + timedelta(days=st.default_expiration_days) if st.default_expiration_days > 0 else None
            t = BeautifulSoup(html, 'html.parser').select_one('#productTitle')
            s.add(Product(asin=asin, url=f"https://www.amazon.com/dp/{asin}", title=(t.get_text(strip=True)[:200] if t else f"Loading... {asin}"),
                          source='manual', created_at=datetime.now(), expires_at=exp))
        return {'success': True, 'kind': 'product', 'items': [{'asin': asin}], 'added': 1, 'updated': 0}
    return {'success': False, 'error': 'Open an Amazon order page, Your Orders, or a product page, then click the bookmark.'}


# ---------- offers (new + used from every seller) ----------
USED_CONDITION_RANKS = [('like new', 1, 'Like New'), ('very good', 2, 'Very Good'), ('renewed', 2, 'Renewed'),
                        ('refurbished', 2, 'Refurbished'), ('good', 3, 'Good'), ('acceptable', 4, 'Acceptable')]
USED_FILTER_MAX_RANK = {'any': 99, 'very_good': 2, 'like_new': 1}

def classify_condition(heading_text):
    """Return (is_used, label, rank) for an offer heading like 'Used - Like New'."""
    t = (heading_text or '').lower()
    for key, rank, label in USED_CONDITION_RANKS:
        if key in t:
            return True, label, rank
    if 'used' in t:
        return True, 'Used', 3
    return False, 'New', 0

# Buy-box price on the product page (classic + apex markup)
DP_PRICE_SELECTORS = ['#corePrice_feature_div .a-price:not(.a-text-price) .a-offscreen',
                      '#corePrice_feature_div .apex-pricetopay-accessibility-label', '#corePrice_feature_div .aok-offscreen',
                      '.reinventPricePriceToPayMargin .a-offscreen', '#priceblock_ourprice', '#priceblock_dealprice',
                      '#apex_offerDisplay_desktop .a-price:not(.a-text-price) .a-offscreen',
                      '#apex_offerDisplay_desktop .apex-pricetopay-accessibility-label', '#apex_offerDisplay_desktop .aok-offscreen']

def _product_image(soup):
    for sel in ['#landingImage', '#imgTagWrapperId img', '#main-image', '#imgBlkFront', '#ebooksImgBlkFront']:
        img = soup.select_one(sel)
        if img:
            src = img.get('data-old-hires') or img.get('src') or ''
            if src.startswith('http') and 'images/I/' in src:
                return src[:400]
    return None

def aod_url(asin):
    return f"https://www.amazon.com/gp/product/ajax/aodAjaxMain/ref=dp_aod_ALL_mbc?asin={asin}&pc=dp&experienceId=aodAjaxMain"

def offer_listing_url(asin):
    return f"https://www.amazon.com/gp/offer-listing/{asin}/ref=dp_olp_all_mbc?ie=UTF8&condition=all"

# Amazon's price markup (live, Oct 2026): the classic `.a-price .a-offscreen` span is often EMPTY and the
# readable price sits in an "apex" accessibility label ("$8.55 with 68 percent savings"). Strike-through
# list prices use `.a-text-price` and must never be taken as the offer price.
PRICE_SELECTORS = ['.a-price:not(.a-text-price) .a-offscreen', '.apex-pricetopay-accessibility-label',
                   '.aok-offscreen', '.apex-pricetopay-value', '[id^="aod-price"]', '.a-price .a-offscreen']

def offer_price(block):
    """Best-effort price of one offer/buy-box block, ignoring list prices."""
    for sel in PRICE_SELECTORS:
        for e in block.select(sel):
            if e.find_parent(class_='a-text-price') is not None:
                continue
            pr = parse_price(e.get_text(' ', strip=True))
            if pr:
                return pr
    txt = re.sub(r'List(?: Price)?\s*:?\s*\$\s?\d[\d,]*\.\d{2}', ' ', block.get_text(' ', strip=True), flags=re.I)
    return parse_price(txt)

def parse_offers_html(html):
    """Parse Amazon's all-offers panel. Returns (new_prices, used_offers[(price, label, rank)])."""
    soup = BeautifulSoup(html or '', 'html.parser')
    new_prices, used_offers = [], []
    blocks = []
    pinned = soup.select_one('#aod-pinned-offer')
    if pinned: blocks.append(pinned)
    blocks.extend(soup.select('#aod-offer-list #aod-offer, #aod-offer-list .aod-information-block, #aod-offer'))
    seen = set()
    for b in blocks:
        if id(b) in seen: continue
        seen.add(id(b))
        pr = offer_price(b)
        if not pr: continue
        heading = b.select_one('#aod-offer-heading, [id^="aod-offer-heading"]')
        is_used, label, rank = classify_condition(heading.get_text(' ', strip=True) if heading else '')
        (used_offers.append((pr, label, rank)) if is_used else new_prices.append(pr))
    # Text fallback: "Used from $X" (condition unknown)
    text = soup.get_text(' ', strip=True)
    for pattern in [r'Used\s*\([^)]*\)\s*from\s*\$(\d[\d,]*\.\d{2})', r'Used\s+from\s+\$(\d[\d,]*\.\d{2})']:
        for mt in re.findall(pattern, text, re.I):
            try:
                pr = float(mt.replace(',', ''))
                if 1.00 <= pr <= 100000: used_offers.append((pr, 'Used', 3))
            except ValueError: pass
    return new_prices, used_offers

def pick_used_offer(used_offers, used_filter='any'):
    max_rank = USED_FILTER_MAX_RANK.get(used_filter or 'any', 99)
    eligible = [o for o in used_offers if o[2] <= max_rank]
    if not eligible: return None, None
    best = min(eligible, key=lambda o: o[0])
    return best[0], best[1]

def _merge_offers(result, new_prices, used_offers, used_filter):
    if new_prices:
        best_new = min(new_prices)
        if result['new_price'] is None or best_new < result['new_price']:
            result['new_price'] = best_new
    up, ul = pick_used_offer(used_offers, used_filter)
    if up and (result.get('used_price') is None or up < result['used_price']):
        result['used_price'], result['used_condition'] = up, ul

async def scrape_with_playwright(asin, used_filter='any'):
    result = {'new_price': None, 'used_price': None, 'used_condition': None, 'title': None, 'image': None, 'screenshot_main': None, 'screenshot_offers': None, 'error': None}
    ss_dir = app_path('static', 'screenshots')
    os.makedirs(ss_dir, exist_ok=True)
    ts = datetime.now().strftime('%Y%m%d_%H%M%S')

    # Clean up old screenshots for this ASIN (keep only 2 newest of each type)
    try:
        for prefix in [f'{asin}_main_', f'{asin}_offers_']:
            existing = sorted([f for f in os.listdir(ss_dir) if f.startswith(prefix)], reverse=True)
            for old_file in existing[2:]:
                os.remove(os.path.join(ss_dir, old_file))
    except Exception: pass

    async def _work():
        async with async_playwright() as p:
            try:
                # Full Chromium in new-headless mode (same as the order reader); the "headless shell" is easier to flag
                browser = await p.chromium.launch(channel='chromium', headless=True, args=['--disable-blink-features=AutomationControlled'])
            except Exception:
                browser = await p.chromium.launch(headless=True)
            try:
                ctx = await browser.new_context(viewport={'width': 1920, 'height': 1080}, user_agent=DEFAULT_BROWSER_UA, locale='en-US')
                page = await ctx.new_page()
                logger.info(f"[{asin}] Loading main page...")
                await page.goto(f"https://www.amazon.com/dp/{asin}", timeout=40000, wait_until='domcontentloaded')
                await page.wait_for_timeout(2500)
                ss_main = f"{asin}_main_{ts}.png"
                await page.screenshot(path=os.path.join(ss_dir, ss_main), full_page=False)
                result['screenshot_main'] = ss_main
                html = await page.content()
                soup = BeautifulSoup(html, 'html.parser')
                if soup.select_one('#captchacharacters') or ('captcha' in html.lower() and 'are you a human' in html.lower()):
                    result['error'] = 'Amazon CAPTCHA page detected. Try again later.'
                    return
                t = soup.select_one('#productTitle')
                if t: result['title'] = t.get_text().strip()[:TITLE_MAX_LENGTH]
                result['image'] = _product_image(soup)
                if is_gift_card_page(soup):
                    result['is_gift_card'] = True   # V45: denominations, not a price - read nothing more
                    return
                for sel in DP_PRICE_SELECTORS:
                    el = soup.select_one(sel)
                    if el and el.find_parent(class_='a-text-price') is None:
                        pr = parse_price(el.get_text(' ', strip=True))
                        if pr:
                            result['new_price'] = pr
                            break
                # Used/Like-New offers often show in the buy box itself ("Save with Used - Like New")
                nps, uos = parse_offers_html(html)
                _merge_offers(result, [], uos, used_filter)

                # All-offers panel: every seller, new and used
                for url in (aod_url(asin), offer_listing_url(asin)):
                    try:
                        await page.goto(url, timeout=40000, wait_until='domcontentloaded')
                        await page.wait_for_timeout(2500)
                        offers_html = await page.content()
                    except Exception as e:
                        logger.info(f"[{asin}] offers page failed ({e})")
                        continue
                    nps, uos = parse_offers_html(offers_html)
                    if nps or uos:
                        ss_offers = f"{asin}_offers_{ts}.png"
                        try:
                            await page.screenshot(path=os.path.join(ss_dir, ss_offers), full_page=False)
                            result['screenshot_offers'] = ss_offers
                        except Exception: pass
                        _merge_offers(result, nps, uos, used_filter)
                        break
            finally:
                try: await browser.close()   # V37: never leak Chromium processes
                except Exception: pass

    try:
        await asyncio.wait_for(_work(), timeout=max(30, SCRAPE_TIMEOUT - 15))
    except asyncio.TimeoutError:
        result['error'] = result['error'] or f'Scrape took longer than {SCRAPE_TIMEOUT - 15}s'
        logger.warning(f"[{asin}] Playwright scrape timed out")
    except Exception as e:
        result['error'] = str(e)
        logger.error(f"[{asin}] Error: {e}")
    return result

def scrape_with_requests(asin, used_filter='any'):
    """Lightweight scraper using requests + BeautifulSoup. No browser needed.
    Works in the EXE without any external installs. No screenshots."""
    result = {'new_price': None, 'used_price': None, 'used_condition': None, 'title': None, 'image': None, 'screenshot_main': None, 'screenshot_offers': None, 'error': None}
    
    session = requests.Session()
    session.headers.update({
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36',
        'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8',
        'Accept-Language': 'en-US,en;q=0.9',
        'Accept-Encoding': 'gzip, deflate, br',
        'Connection': 'keep-alive',
        'Upgrade-Insecure-Requests': '1',
    })
    
    try:
        # Main product page
        url = f"https://www.amazon.com/dp/{asin}"
        logger.info(f"[{asin}] Fetching main page (requests)...")
        resp = session.get(url, timeout=30, allow_redirects=True)
        resp.raise_for_status()
        html = resp.text
        soup = BeautifulSoup(html, 'html.parser')
        
        # Bot detection check
        page_lower = html.lower()
        if 'captcha' in page_lower or soup.select_one('#captchacharacters'):
            result['error'] = 'Amazon bot detection triggered (CAPTCHA). Try again later.'
            return result
        if len(html) < 5000 and 'robot' in page_lower:
            result['error'] = 'Amazon returned a minimal page (possible block). Try again later.'
            return result
        
        # Title
        t = soup.select_one('#productTitle')
        if t: result['title'] = t.get_text().strip()[:TITLE_MAX_LENGTH]
        result['image'] = _product_image(soup)
        if is_gift_card_page(soup):
            result['is_gift_card'] = True   # V45: denominations, not a price
            return result
        
        # New price - try multiple selectors (Amazon changes these frequently)
        for sel in DP_PRICE_SELECTORS + ['.a-price:not(.a-text-price) .a-offscreen', '#tp_price_block_total_price_ww .a-offscreen', '#price_inside_buybox', '#newBuyBoxPrice']:
            el = soup.select_one(sel)
            if el and el.find_parent(class_='a-text-price') is None:
                pr = parse_price(el.get_text(' ', strip=True))
                if pr:
                    result['new_price'] = pr
                    break
        
        # Regex fallback for new price if selectors missed
        if not result['new_price']:
            for pattern in [r'"priceAmount":\s*(\d+\.?\d*)', r'\$(\d{1,5}\.\d{2})\s*</span>']:
                m = re.search(pattern, html)
                if m:
                    try:
                        pr = float(m.group(1))
                        if 0.50 <= pr <= 100000:
                            result['new_price'] = pr
                            break
                    except: pass
        
        # Used offers shown in the buy box
        _merge_offers(result, [], parse_offers_html(html)[1], used_filter)
        # All-offers panel for every seller, new and used
        for offers_url in (aod_url(asin), offer_listing_url(asin)):
            time.sleep(random.uniform(2, 4))  # Polite delay
            logger.info(f"[{asin}] Fetching offers (requests)...")
            try:
                resp2 = session.get(offers_url, timeout=30, allow_redirects=True)
            except requests.exceptions.RequestException:
                continue
            if resp2.status_code != 200:
                continue
            nps, uos = parse_offers_html(resp2.text)
            if nps or uos:
                _merge_offers(result, nps, uos, used_filter)
                break

    except requests.exceptions.Timeout:
        result['error'] = 'Request timed out. Amazon may be slow or blocking.'
    except requests.exceptions.ConnectionError:
        result['error'] = 'Connection failed. Check your internet.'
    except Exception as e:
        result['error'] = str(e)
        logger.error(f"[{asin}] Requests scraper error: {e}")
    
    return result

def _playwright_available():
    """Check if Playwright + Chromium are actually usable."""
    # Try importing fresh — the EXE may have just installed it at startup
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            browser.close()
        return True
    except Exception:
        return False

# Cache the check so we only do it once per session
_pw_checked = None

def run_scraper(asin, used_filter='any'):
    """Smart scraper: uses Playwright if available (screenshots + prices), 
    falls back to requests (prices only, no screenshots). 
    EXE always works — Playwright is a bonus."""
    global _pw_checked
    
    # Check Playwright availability once per session
    if _pw_checked is None:
        _pw_checked = _playwright_available()
        if _pw_checked:
            logger.info("Scraper mode: Playwright (full screenshots + prices)")
        else:
            logger.info("Scraper mode: Requests-only (prices only, no screenshots). Install Playwright for screenshots.")
    
    if _pw_checked:
        try:
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            try:
                result = loop.run_until_complete(scrape_with_playwright(asin, used_filter))
            finally:
                loop.close()
            # If Playwright succeeded, return its result
            if result.get('error') is None or result.get('new_price') or result.get('used_price') or result.get('is_gift_card'):
                return result
        except Exception as e:
            logger.warning(f"[{asin}] Playwright failed ({e}), falling back to requests")
    
    # Fallback: requests-based scraper (always works)
    return scrape_with_requests(asin, used_filter)

def run_scraper_with_timeout(asin, used_filter='any', timeout=SCRAPE_TIMEOUT):
    """V37: hard cap on one scrape. A hung scrape used to freeze all tracking forever. The worker is a
    daemon thread, so if it truly hangs it is abandoned instead of blocking the loop."""
    box = {}
    def _target():
        try: box['r'] = run_scraper(asin, used_filter)
        except Exception as e: box['r'] = {'error': str(e)}
    t = threading.Thread(target=_target, daemon=True, name=f"scrape-{asin}")
    t.start()
    t.join(timeout)
    if t.is_alive():
        logger.warning(f"[{asin}] Scrape exceeded {timeout}s - skipped this round")
        return {'error': f'Timeout after {timeout}s'}
    return box.get('r') or {'error': 'Scraper returned nothing'}

# ============================================================
# MULTI-SOURCE RECALL SCANNER (CPSC + openFDA)
# ============================================================

CPSC_API_URL = "https://www.saferproducts.gov/RestWebServices/Recall"
FDA_API_URL = "https://api.fda.gov"

def extract_recall_keywords(title):
    """Extract meaningful search keywords from a product title for recall API lookups.
    Returns dict with 'brand', 'product_type', and 'queries' (list of (query_string, weight) tuples)."""
    if not title:
        return {'brand': '', 'product_type': '', 'queries': []}
    
    # Clean up title
    clean = re.sub(r'\b(Loading|Order Item|B[0-9][A-Z0-9]{8})\b', '', title, flags=re.I)
    clean = re.sub(r'[,\-–—|/\\()\[\]{}]', ' ', clean)
    clean = re.sub(r'\s+', ' ', clean).strip()
    
    # Common words to skip (NOT brand names — amazon/basics/essentials removed to support Amazon Basics)
    stop_words = {'the','a','an','and','or','for','with','in','on','of','to','by','from','is','it',
                  'that','this','be','at','as','pack','set','count','piece','inch','inches','ft',
                  'oz','lb','lbs','ml','size','color','new','edition','version','updated','latest',
                  'prime','brand','item','best','seller','great',
                  'value','premium','professional','ultra','super','pro','plus','max','mini','deluxe'}
    
    words = [w for w in clean.split() if w.lower() not in stop_words and len(w) > 1 and re.search(r'[a-zA-Z]', w)]
    
    if not words:
        return {'brand': '', 'product_type': '', 'queries': []}
    
    # Brand = first word (e.g., "Weber", "Instant", "Nature")
    brand = words[0] if words else ''
    
    # Product type = the core noun(s) describing what the product IS
    # Skip brand name, numbers, and short words to find the product type
    type_words = [w for w in words[1:] if len(w) > 3 and not w[0].isdigit() and not re.match(r'^[A-Z0-9]{2,}$', w)]
    product_type = ' '.join(type_words[:3]) if type_words else ''
    
    queries = []
    
    # Strategy 1: Brand + first 2 product type words (most specific)
    if brand and type_words:
        queries.append((f"{brand} {' '.join(type_words[:2])}", 3))
    
    # Strategy 2: Brand alone (broad catch)
    if brand:
        queries.append((brand, 1))
    
    # Strategy 3: Brand + first type word
    if brand and type_words:
        queries.append((f"{brand} {type_words[0]}", 2))
    
    return {'brand': brand.lower(), 'product_type': product_type.lower(), 'queries': queries}


def score_recall_match(product_title, recall_data, source='cpsc'):
    """Score how well a recall matches our tracked product. 
    Returns 0-100. Requires brand match AND product-type overlap to score above threshold.
    This is intentionally strict — false negatives are better than false positives."""
    if not product_title or not recall_data:
        return 0
    
    title_lower = product_title.lower()
    kw = extract_recall_keywords(product_title)
    brand = kw['brand']
    product_type = kw['product_type']
    # Use 4+ letter words as baseline to avoid connector words (and, the, why, etc.)
    # Also include 3-letter words that appear product-specific:
    #   - Contains a digit (D3, G65, etc.) 
    #   - Capitalized in original title (Pot, Gem, Pro, Max — product names, not grammar words)
    base_words = set(re.findall(r'\b[a-z]{4,}\b', title_lower))
    # Add short product-specific words
    for m in re.finditer(r'\b([a-zA-Z0-9]{2,3})\b', product_title):
        word = m.group(1)
        # Include if: contains digit, OR is capitalized (proper noun / product name)
        if any(c.isdigit() for c in word) or (word[0].isupper() and word.lower() not in (
                'the','and','for','but','not','are','was','has','its','you','can','may','all',
                'any','who','why','how','did','get','got','had','him','her','his','our','own',
                'new','old','one','two','big','few','set','use','say','see','try','day','way',
                'end','yet','now','let','put','run','cut','off','ask','add','men','per')):
            base_words.add(word.lower())
    title_words = base_words
    # Product-specific words (excluding very common ones)
    generic_words = {'product','item','model','number','about','units','sold','stores',
                     'between','through','from','were','with','that','this','have','been',
                     'consumers','should','contact','company','free','replacement','refund',
                     'risk','injury','hazard','recall','recalled','due','poses','posing',
                     'also','each','made','make','more','most','much','only','over','some',
                     'such','than','them','then','they','very','when','will','your','used',
                     'like','does','just','into','back','after','could','would','which',
                     'first','other','where','still','every','under','while','these','being',
                     'there','those','might','comes','including','contains','found'}
    # V36: Words that are too generic to be a meaningful match by themselves. They occur in
    # huge numbers of products and recalls; matching on them alone causes false positives
    # (e.g. "case" matching a sweater recall to a phone case product).
    too_generic_for_match = {'case','cover','black','white','blue','green','silver','gold',
                             'small','medium','large','pack','piece','pieces','clear','box',
                             'bag','set','kit','plus','plug','cord','cable','stand','holder',
                             'mount','strap','band','adapter','charger','battery','batteries'}
    product_words = title_words - generic_words
    # Remove brand word from product_words — brand match is scored separately
    # This prevents brand names like "amazon", "basics" from inflating the product type overlap
    if brand:
        product_words.discard(brand)
    # Distinctive (non-generic) product words — used for stricter overlap requirement
    distinctive_words = product_words - too_generic_for_match
    
    score = 0
    brand_found = False
    product_type_match = False
    
    if source == 'cpsc':
        # --- BRAND CHECK (required) ---
        # Check if brand appears in recall product names, title, or manufacturers
        recall_text_parts = []
        for prod in recall_data.get('Products', []):
            recall_text_parts.append((prod.get('Name', '') or '').lower())
            recall_text_parts.append((prod.get('Description', '') or '').lower())
        recall_text_parts.append((recall_data.get('Title', '') or '').lower())
        for mfg in recall_data.get('Manufacturers', []):
            recall_text_parts.append((mfg.get('Name', '') or '').lower())
        recall_text = ' '.join(recall_text_parts)
        
        if brand and len(brand) >= 2 and re.search(r'\b' + re.escape(brand) + r'\b', recall_text):
            brand_found = True
            score += 30
        
        # --- PRODUCT TYPE CHECK (required) ---
        # The actual product type words must overlap with the recall product name
        # Take the BEST single-product match (don't accumulate across Products[])
        best_product_score = 0
        best_distinctive_overlap = 0
        for prod in recall_data.get('Products', []):
            this_product_score = 0
            prod_name = (prod.get('Name', '') or '').lower()
            prod_desc = (prod.get('Description', '') or '').lower()
            prod_combined = prod_name + ' ' + prod_desc
            # Same hybrid extraction as product title
            prod_words = set(re.findall(r'\b[a-z]{4,}\b', prod_combined)) - generic_words
            # Include short capitalized/numeric words from original recall name
            orig_combined = (prod.get('Name', '') or '') + ' ' + (prod.get('Description', '') or '')
            for m2 in re.finditer(r'\b([a-zA-Z0-9]{2,3})\b', orig_combined):
                w = m2.group(1)
                if any(c.isdigit() for c in w) or (w[0].isupper() and w.lower() not in (
                    'the','and','for','but','not','are','was','has','its','you','can','may','all',
                    'any','who','why','how','did','get','got','had','him','her','his','our','own',
                    'new','old','one','two','big','few','set','use','say','see','try','day','way',
                    'end','yet','now','let','put','run','cut','off','ask','add','men','per')):
                    prod_words.add(w.lower())
            prod_words -= generic_words
            
            # Count meaningful word overlap (not just any 3-letter word)
            overlap = product_words & prod_words
            distinctive_overlap = distinctive_words & prod_words
            if len(overlap) >= 2:
                this_product_score += min(len(overlap) * 12, 40)
                # Bonus for distinctive (non-generic-product-word) overlaps
                if len(distinctive_overlap) >= 2:
                    this_product_score += 10
            
            # Model number match (very strong signal)
            model = (prod.get('Model', '') or '').strip()
            if model and len(model) >= 3 and model.lower() in title_lower:
                this_product_score += 25
            
            if this_product_score > best_product_score:
                best_product_score = this_product_score
                best_distinctive_overlap = len(distinctive_overlap)
        
        if best_product_score > 0:
            product_type_match = True
            score += best_product_score
        
        # --- RECALL TITLE OVERLAP ---
        recall_title = (recall_data.get('Title', '') or '').lower()
        recall_title_words = set(re.findall(r'\b[a-z]{4,}\b', recall_title)) - generic_words
        title_overlap = product_words & recall_title_words
        if len(title_overlap) >= 2:
            score += min(len(title_overlap) * 8, 20)
        
        # Amazon retailer bonus
        for retailer in recall_data.get('Retailers', []):
            if 'amazon' in (retailer.get('Name', '') or '').lower():
                score += 5
        
        # UPC match would be definitive (implies brand AND product-type match by definition)
        for upc in recall_data.get('ProductUPCs', []):
            upc_val = (upc.get('UPC', '') or '').strip()
            if upc_val and upc_val in product_title:
                score = 100  # Definitive match
                brand_found = True
                product_type_match = True
        
        # HARD RULE: If brand doesn't match, cap score at 15 (never triggers alert)
        if not brand_found:
            score = min(score, 15)
        
        # HARD RULE: If product type doesn't overlap, cap score at 30 (below threshold)
        if not product_type_match:
            score = min(score, 30)

        # V36 HARD RULE: If the only overlap is generic product words ("case", "pack", "cover"),
        # cap below threshold. Real matches share at least one distinctive product word.
        if best_distinctive_overlap == 0 and score < 100:
            score = min(score, 45)
    
    elif source == 'fda':
        product_desc = (recall_data.get('product_description', '') or '').lower()
        reason = (recall_data.get('reason_for_recall', '') or '').lower()
        recalling_firm = (recall_data.get('recalling_firm', '') or '').lower()
        
        # Brand check — stricter for FDA:
        # 1. Brand in firm name (word boundary match), OR
        # 2. Brand is the FIRST significant word in the product description (actual brand position)
        # This prevents "unicorn" sweater matching "UNICORN BLOOD" supplement
        if brand and len(brand) >= 2:
            brand_in_firm = bool(re.search(r'\b' + re.escape(brand) + r'\b', recalling_firm))
            # Check if brand is leading word in product description (where brands actually appear)
            desc_first_words = product_desc.strip().split()[:3]  # First 3 words
            brand_leads_desc = any(brand == w.strip(',-()') for w in desc_first_words)
            
            if brand_in_firm or brand_leads_desc:
                brand_found = True
                score += 30
        
        # Product type overlap with description — same hybrid extraction
        desc_words = set(re.findall(r'\b[a-z]{4,}\b', product_desc)) - generic_words
        orig_desc = recall_data.get('product_description', '') or ''
        for m3 in re.finditer(r'\b([a-zA-Z0-9]{2,3})\b', orig_desc):
            w3 = m3.group(1)
            if any(c.isdigit() for c in w3) or (w3[0].isupper() and w3.lower() not in (
                'the','and','for','but','not','are','was','has','its','you','can','may','all',
                'any','who','why','how','did','get','got','had','him','her','his','our','own',
                'new','old','one','two','big','few','set','use','say','see','try','day','way',
                'end','yet','now','let','put','run','cut','off','ask','add','men','per')):
                desc_words.add(w3.lower())
        desc_words -= generic_words
        overlap = product_words & desc_words
        distinctive_overlap_fda = distinctive_words & desc_words
        if len(overlap) >= 2:
            product_type_match = True
            score += min(len(overlap) * 12, 40)
            if len(distinctive_overlap_fda) >= 2:
                score += 10
        
        # Reason overlap (weak signal, capped)
        reason_words = set(re.findall(r'\b[a-z]{4,}\b', reason)) - generic_words
        reason_overlap = product_words & reason_words
        if reason_overlap:
            score += min(len(reason_overlap) * 3, 10)
        
        # HARD RULE: Brand must match
        if not brand_found:
            score = min(score, 15)
        
        # HARD RULE: Product type must overlap
        if not product_type_match:
            score = min(score, 30)

        # V36 HARD RULE: Cap if only generic words overlap (same as CPSC)
        if len(distinctive_overlap_fda) == 0:
            score = min(score, 45)
    
    return min(score, 100)


def check_cpsc_recalls_for_product(product_title, min_score=55):
    """Check CPSC API for recalls matching a product. Returns best match or None.
    min_score=55 requires brand match (30) + meaningful product overlap (25+)."""
    kw_data = extract_recall_keywords(product_title)
    keywords = kw_data.get('queries', [])
    if not keywords:
        return None
    
    best_match = None
    best_score = 0
    
    for query, weight in keywords:
        try:
            params = {'format': 'json', 'ProductName': query}
            resp = requests.get(CPSC_API_URL, params=params, timeout=15)
            if resp.status_code != 200:
                continue
            
            recalls = resp.json()
            if not isinstance(recalls, list):
                continue
            
            for recall in recalls[:25]:
                score = score_recall_match(product_title, recall, source='cpsc')
                
                if score > best_score:
                    best_score = score
                    best_match = recall
                
                # Short-circuit: if we found a very strong match, stop searching
                if best_score >= 85:
                    break
            
            time.sleep(0.5)
            
            # If we found a strong match, skip remaining queries
            if best_score >= 85:
                break
            
        except Exception as e:
            logger.warning(f"CPSC API error for '{query}': {e}")
            continue
    
    if best_match and best_score >= min_score:
        return best_match
    return None


def check_fda_recalls_for_product(product_title, min_score=55):
    """Check openFDA enforcement APIs for recalls matching a product.
    Searches food, drug, and device enforcement endpoints.
    min_score=55 requires brand match (30) + product type overlap (25+)."""
    kw_data = extract_recall_keywords(product_title)
    keywords = kw_data.get('queries', [])
    if not keywords:
        return None
    
    # openFDA endpoints relevant to Amazon purchases
    fda_endpoints = [
        f"{FDA_API_URL}/food/enforcement.json",
        f"{FDA_API_URL}/drug/enforcement.json",
        f"{FDA_API_URL}/device/enforcement.json",
    ]
    
    best_match = None
    best_score = 0
    
    for query, weight in keywords[:2]:
        # openFDA uses Elasticsearch syntax: spaces = OR, quotes = exact phrase
        encoded_query = quote(query)
        
        for endpoint in fda_endpoints:
            try:
                url = f"{endpoint}?search=product_description:{encoded_query}&limit=5"
                resp = requests.get(url, timeout=15)
                
                # openFDA returns 404 when no results found — that's normal, not an error
                if resp.status_code == 404:
                    continue
                if resp.status_code != 200:
                    continue
                
                data = resp.json()
                results = data.get('results', [])
                
                for recall in results:
                    score = score_recall_match(product_title, recall, source='fda')
                    
                    if score > best_score:
                        best_score = score
                        best_match = recall
                        best_match['_fda_endpoint'] = endpoint
                
                time.sleep(0.3)
                
            except Exception as e:
                logger.warning(f"openFDA error for '{query}' at {endpoint}: {e}")
                continue
    
    if best_match and best_score >= min_score:
        return best_match
    return None


def normalize_fda_to_recall_data(fda_result):
    """Convert openFDA enforcement report format to our standard recall data format."""
    if not fda_result:
        return None
    
    # Map FDA classification to severity description
    classification = fda_result.get('classification', '')
    severity = ''
    if classification == 'Class I':
        severity = 'SERIOUS: Reasonable probability of serious adverse health consequences or death'
    elif classification == 'Class II':
        severity = 'Moderate: May cause temporary or medically reversible adverse health consequences'
    elif classification == 'Class III':
        severity = 'Low: Not likely to cause adverse health consequences'
    
    hazard = fda_result.get('reason_for_recall', '')
    if severity:
        hazard = f"[{classification} - {severity}] {hazard}"
    
    # Parse the recall_initiation_date (format: YYYYMMDD) into readable format
    raw_date = fda_result.get('recall_initiation_date', '')
    recall_date = ''
    if raw_date and len(raw_date) >= 8:
        try:
            recall_date = f"{raw_date[:4]}-{raw_date[4:6]}-{raw_date[6:8]}"
        except:
            recall_date = raw_date
    
    return {
        'recall_id': hash(fda_result.get('recall_number', '')) % 10**8,
        'recall_number': fda_result.get('recall_number', 'N/A'),
        'recall_title': f"FDA Recall: {fda_result.get('recalling_firm', 'Unknown')} - {fda_result.get('product_description', '')[:100]}",
        'recall_description': fda_result.get('product_description', '')[:1000],
        'recall_url': f"https://www.fda.gov/safety/recalls-market-withdrawals-safety-alerts",
        'recall_hazard': hazard[:500],
        'recall_remedy': f"Status: {fda_result.get('status', 'Unknown')}. {fda_result.get('voluntary_mandated', '')}",
        'recall_date': recall_date,
        'recall_consumer_contact': f"{fda_result.get('recalling_firm', '')} - {fda_result.get('city', '')}, {fda_result.get('state', '')}",
        'recall_source': 'fda',
    }


def run_recall_scan(products_to_check):
    """Scan CPSC + openFDA for recalls on a list of products. Returns dict of {product_id: recall_data}."""
    log_file = app_path('recall_log.txt')
    _rotate_log(log_file)
    def log(msg):
        timestamp = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        line = f"[{timestamp}] {msg}"
        logger.info(msg)
        try:
            with open(log_file, 'a', encoding='utf-8') as f:
                f.write(line + '\n')
        except:
            pass
    
    log("=" * 60)
    log("STARTING MULTI-SOURCE RECALL SCAN (Precision Mode)")
    log(f"Sources: CPSC (saferproducts.gov) + openFDA (api.fda.gov)")
    log(f"Products to check: {len(products_to_check)}")
    log(f"Matching rules: Brand MUST match + Product type MUST overlap")
    log(f"Minimum score: 55 (brand=30 + product overlap=25+)")
    log("=" * 60)
    
    results = {}
    matches_found = 0
    
    for prod_id, prod_title, prod_asin in products_to_check:
        log(f"\nChecking: [{prod_asin}] {prod_title[:60]}")
        kw = extract_recall_keywords(prod_title)
        log(f"  Brand: '{kw['brand']}' | Type: '{kw['product_type']}'")
        
        try:
            # Check CPSC first (most Amazon products)
            match = check_cpsc_recalls_for_product(prod_title)
            
            if match:
                matches_found += 1
                recall_title = match.get('Title', 'Unknown recall')
                recall_num = match.get('RecallNumber', '')
                recall_date = match.get('RecallDate', '')
                log(f"  ⚠️ CPSC MATCH: {recall_title[:60]} (#{recall_num})")
                log(f"     Recall Date: {recall_date[:10] if recall_date else 'N/A'}")
                
                hazard = ''
                for h in match.get('Hazards', []):
                    hazard = h.get('Name', '')[:500]
                    break
                
                remedy = ''
                for r in match.get('Remedies', []):
                    remedy = r.get('Name', '')[:500]
                    break
                
                contact = match.get('ConsumerContact', '')[:500]
                
                results[prod_id] = {
                    'recall_id': match.get('RecallID'),
                    'recall_number': recall_num,
                    'recall_title': recall_title[:500],
                    'recall_description': match.get('Description', '')[:1000],
                    'recall_url': match.get('URL', ''),
                    'recall_hazard': hazard,
                    'recall_remedy': remedy,
                    'recall_date': recall_date,
                    'recall_consumer_contact': contact,
                    'recall_source': 'cpsc',
                }
            else:
                # No CPSC match — try openFDA
                fda_match = check_fda_recalls_for_product(prod_title)
                if fda_match:
                    normalized = normalize_fda_to_recall_data(fda_match)
                    if normalized:
                        matches_found += 1
                        log(f"  ⚠️ FDA MATCH: {normalized['recall_title'][:60]}")
                        log(f"     Recall Date: {normalized.get('recall_date', 'N/A')}")
                        results[prod_id] = normalized
                else:
                    log(f"  ✅ No recalls found (CPSC + FDA)")
        except Exception as e:
            log(f"  ERROR: {e}")
        
        time.sleep(1)  # Rate limiting between products
    
    log(f"\n{'=' * 60}")
    log(f"RECALL SCAN COMPLETE: {matches_found} matches out of {len(products_to_check)} products")
    log(f"{'=' * 60}\n")
    
    return results, matches_found


def apply_recall_to_product(product, recall_data):
    """Apply recall scan results to a product record."""
    product.recall_status = 'matched'
    product.recall_id = recall_data.get('recall_id')
    product.recall_number = recall_data.get('recall_number')
    product.recall_title = recall_data.get('recall_title')
    product.recall_description = recall_data.get('recall_description')
    product.recall_url = recall_data.get('recall_url')
    product.recall_hazard = recall_data.get('recall_hazard')
    product.recall_remedy = recall_data.get('recall_remedy')
    product.recall_date = recall_data.get('recall_date')
    product.recall_consumer_contact = recall_data.get('recall_consumer_contact')
    product.last_recall_check = datetime.now()


# ============================================================
# FLASK APP
# ============================================================

app = Flask(__name__, static_folder=None)   # V45: screenshots are served by our own /static route
# The bookmarklet posts a whole (script-stripped) Amazon page; allow it
app.config['MAX_CONTENT_LENGTH'] = 40 * 1024 * 1024
app.config['MAX_FORM_MEMORY_SIZE'] = 40 * 1024 * 1024
# Generate and persist a secret key for session security
_app_dir = os.path.dirname(sys.executable) if getattr(sys, 'frozen', False) else os.path.dirname(os.path.abspath(__file__))
_secret_key_file = app_path('.flask_secret')
if os.path.exists(_secret_key_file):
    with open(_secret_key_file, 'r', encoding='utf-8') as f: app.secret_key = f.read().strip()
else:
    import secrets
    app.secret_key = secrets.token_hex(32)
    try:
        write_private_file(_secret_key_file, app.secret_key)
    except: pass  # Fall back to ephemeral key if can't write
next_run_time_global = None

@app.route('/static/<path:f>')
def static_files(f):
    return send_from_directory(app_path('static'), f)   # screenshots live with the data

@app.route('/')
def index():
    sort = request.args.get('sort', 'newest')
    with get_session() as s:
        products = s.query(Product).filter_by(is_archived=False).all()
        
        # Sort products based on parameter
        if sort == 'oldest':
            products.sort(key=lambda p: p.created_at or datetime.min)
        elif sort == 'order_date':
            products.sort(key=lambda p: p.order_date or datetime.min, reverse=True)
        elif sort == 'price_low':
            products.sort(key=lambda p: p.current_new_price or 99999)
        elif sort == 'price_high':
            products.sort(key=lambda p: p.current_new_price or 0, reverse=True)
        elif sort == 'last_checked':
            products.sort(key=lambda p: p.last_checked or datetime.min, reverse=True)
        elif sort == 'biggest_drop':
            # Sort by dollar drop from purchase/highest price
            def get_drop(p):
                if not p.current_new_price: return 0
                ref = p.purchase_price or p.highest_new_price or p.current_new_price
                return ref - p.current_new_price
            products.sort(key=get_drop, reverse=True)
        elif sort == 'pct_drop':
            # Sort by percent drop from purchase/highest price
            def get_pct(p):
                if not p.current_new_price: return 0
                ref = p.purchase_price or p.highest_new_price or p.current_new_price
                if ref <= 0: return 0
                return (ref - p.current_new_price) / ref * 100
            products.sort(key=get_pct, reverse=True)
        elif sort == 'name':
            products.sort(key=lambda p: (p.title or '').lower())
        elif sort == 'expiring':
            products.sort(key=lambda p: p.expires_at or datetime.max)
        elif sort == 'savings':
            products.sort(key=lambda p: p.potential_savings(), reverse=True)
        else:  # newest (default)
            products.sort(key=lambda p: p.created_at or datetime.min, reverse=True)
        
        settings = s.query(Settings).first()
        now = datetime.now()
        today = now.replace(hour=0,minute=0,second=0,microsecond=0)
        stats = {
            'active': len(products),
            'alerts_today': sum(1 for p in products if p.last_alert_sent and p.last_alert_sent >= today),
            'at_target': sum(1 for p in products if p.target_price and ((p.current_new_price and p.current_new_price <= p.target_price) or (p.current_used_price and p.current_used_price <= p.target_price))),
            'from_orders': sum(1 for p in products if p.source == 'email'),
            'recalls': sum(1 for p in products if p.recall_status == 'matched'),
            'savings': sum(p.potential_savings() for p in products),
            'cheaper': sum(1 for p in products if p.potential_savings() > 0),
            'no_rule': sum(1 for p in products if not p.has_alert_rule(settings)),
        }
        cutoff = now - timedelta(days=ORDER_LOOKBACK_DAYS)
        pending_orders = [o for o in s.query(AmazonOrder).filter_by(status='pending').order_by(AmazonOrder.created_at.desc()).all()
                          if not o.order_date or o.order_date >= cutoff][:25]
        skipped_orders = [o for o in s.query(AmazonOrder).filter(AmazonOrder.status.in_(['skipped', 'failed', 'cancelled']))
                          .order_by(AmazonOrder.created_at.desc()).all() if o.created_at and o.created_at >= cutoff][:15]
        last_run = max([p.last_checked for p in products if p.last_checked], default=None)
        email_configured = bool(settings.email_address and settings.email_password)
        update_ver, update_url = check_for_updates()
        # Don't show banner if user dismissed this specific version
        if update_ver and settings.dismissed_update_version and update_ver <= settings.dismissed_update_version:
            update_ver = None
        return render_template_string(INDEX_TPL, products=products, settings=settings, stats=stats, 
            last_run_time=last_run.strftime("%m/%d %I:%M%p") if last_run else "Never",
            next_run_time=next_run_time_global.strftime("%I:%M%p") if next_run_time_global else None, 
            now=now, email_configured=email_configured, current_sort=sort, pending_orders=pending_orders, skipped_orders=skipped_orders, server_mode=SERVER_MODE,
            update_available=update_ver is not None, update_version=update_ver, update_url=update_url, current_version=APP_VERSION,
            checking_now=cycle_running.is_set())

@app.route('/archive')
def archive_page():
    with get_session() as s:
        return render_template_string(ARCHIVE_TPL, products=s.query(Product).filter_by(is_archived=True).order_by(Product.archived_at.desc()).all(), now=datetime.now())

@app.route('/api/save-email', methods=['POST'])
def api_save_email():
    try:
        data = request.get_json()
        with get_session() as s:
            st = s.query(Settings).first()
            if data.get('email'): st.email_address = data['email'].strip()
            if data.get('password'): st.email_password = data['password']
        return jsonify({'success': True})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)})

@app.route('/api/scan-orders', methods=['POST'])
def api_scan_orders():
    """Start an import in the background (Gmail + Amazon account). The page polls /api/import/status."""
    try:
        with get_session() as s:
            st = s.query(Settings).first()
            if not (st.email_address and st.email_password) and not st.amazon_connected:
                return jsonify({'success': False, 'error': 'Set up Gmail or connect your Amazon account in Settings first'})
        if _import_progress['running']:
            return jsonify({'success': True, 'started': False, 'running': True})
        threading.Thread(target=lambda: run_order_import(days_back=32, trigger='manual'), daemon=True).start()
        return jsonify({'success': True, 'started': True, 'running': True})
    except Exception as e:
        logger.error(f"Order scan error: {e}")
        return jsonify({'success': False, 'error': str(e)})

@app.route('/api/import/status')
def api_import_status():
    p = dict(_import_progress)
    p['started'] = p['started'].isoformat() if p['started'] else None
    p['finished'] = p['finished'].isoformat() if p['finished'] else None
    return jsonify(p)

@app.route('/api/amazon/login', methods=['POST'])
def api_amazon_login():
    ok, msg = start_amazon_login()
    return jsonify({'success': ok, 'message': msg})

@app.route('/api/amazon/login/finish', methods=['POST'])
def api_amazon_login_finish():
    """Safety valve: the user says they're signed in - take the session from the open window now."""
    if not _login_state.get('running'):
        return jsonify({'success': False, 'error': 'No sign-in window is open'})
    _login_state['force'] = True
    return jsonify({'success': True})

@app.route('/api/amazon/status')
def api_amazon_status():
    st_login = amazon_login_status()
    with get_session() as s:
        st = s.query(Settings).first()
        st_login.update(connected=bool(st.amazon_connected), auth_state=st.amazon_auth_state or 'unknown',
                        last_sync=st.last_amazon_sync.strftime('%b %d, %I:%M %p') if st.last_amazon_sync else None,
                        pending=s.query(AmazonOrder).filter_by(status='pending').count())
    return jsonify(st_login)

@app.route('/api/amazon/session', methods=['POST'])
def api_amazon_session():
    """Receives a sign-in made on another computer (python amazon_price_tracker.py --connect-amazon URL KEY).
    Protected by this install's connection key, so nobody else on the network can swap in an account."""
    import hmac
    if not hmac.compare_digest(request.headers.get('X-Tracker-Key', '').encode('utf-8'), BOOKMARKLET_TOKEN.encode('utf-8')):
        return jsonify({'success': False, 'error': 'Wrong connection key - copy the command again from Settings'}), 403
    data = request.get_json(silent=True) or {}
    ok, msg = accept_amazon_state(data.get('state'), data.get('user_agent'))
    return jsonify({'success': ok, 'message': msg, 'error': None if ok else msg}), (200 if ok else 400)

@app.route('/healthz')
def healthz():
    return jsonify({'ok': True, 'version': APP_VERSION})

_AUTH_EXEMPT = ('/healthz', '/import/page', '/api/amazon/session')

@app.before_request
def _require_dashboard_password():
    """Optional (APT_PASSWORD): ask for a password before showing the dashboard on a shared network."""
    if not DASHBOARD_PASSWORD or request.path in _AUTH_EXEMPT:
        return None
    import hmac
    auth = request.authorization
    if auth and hmac.compare_digest((auth.password or '').encode('utf-8'), DASHBOARD_PASSWORD.encode('utf-8')):
        return None
    from flask import Response
    return Response('Password required', 401, {'WWW-Authenticate': 'Basic realm="Price Tracker"'})

@app.route('/api/amazon/disconnect', methods=['POST'])
def api_amazon_disconnect():
    try:
        ok, msg = disconnect_amazon()
        return jsonify({'success': ok, 'message': msg, 'error': None if ok else msg})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)})

@app.route('/api/orders/<oid>/dismiss', methods=['POST'])
def api_dismiss_order(oid):
    with get_session() as s:
        o = s.get(AmazonOrder, oid)
        if o: o.status = 'failed'; o.last_error = 'Dismissed by you'
    return jsonify({'success': True})

@app.route('/import/page', methods=['POST', 'OPTIONS'])
def import_page_route():
    """Receives a page from the 'Send to Price Tracker' bookmark (runs on amazon.com in your browser)."""
    if request.method == 'OPTIONS':
        return ('', 204)
    import hmac
    if not hmac.compare_digest(request.form.get('token', '').encode('utf-8'), BOOKMARKLET_TOKEN.encode('utf-8')):
        return render_template_string(BOOKMARKLET_RESULT_TPL, ok=False, r={'error': 'This bookmark is out of date. Drag a fresh "Send to Price Tracker" button from Settings to your bookmarks bar.'}, dash=get_friendly_url()), 403
    url = request.form.get('url', '')
    html = request.form.get('html', '')
    from urllib.parse import urlparse
    host = (urlparse(url).hostname or '').lower()
    if not (host == 'amazon.com' or host.endswith('.amazon.com')):
        return render_template_string(BOOKMARKLET_RESULT_TPL, ok=False, r={'error': 'The bookmark only works on amazon.com pages.'}, dash=get_friendly_url())
    try:
        r = import_from_page(url, html)
    except Exception as e:
        logger.error(f"Bookmarklet import error: {e}")
        r = {'success': False, 'error': str(e)}
    return render_template_string(BOOKMARKLET_RESULT_TPL, ok=r.get('success'), r=r, dash=get_friendly_url())

@app.route('/api/product/<int:pid>/settings', methods=['POST'])
def api_product_settings(pid):
    try:
        data = request.get_json()
        with get_session() as s:
            p = s.get(Product, pid)
            if not p: return jsonify({'success': False, 'error': 'Not found'})
            p.alert_new_pct = float(data['alert_new_pct']) if data.get('alert_new_pct') else None
            p.alert_new_dollars = float(data['alert_new_dollars']) if data.get('alert_new_dollars') else None
            p.alert_used_pct = float(data['alert_used_pct']) if data.get('alert_used_pct') else None
            p.alert_used_dollars = float(data['alert_used_dollars']) if data.get('alert_used_dollars') else None
            p.target_price = float(data['target_price']) if data.get('target_price') else None
            p.purchase_price = float(data['purchase_price']) if data.get('purchase_price') else None
        return jsonify({'success': True})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)})

@app.route('/api/check/<int:pid>', methods=['POST'])
def api_check(pid):
    # Log file for check operations
    log_file = app_path('check_log.txt')
    _rotate_log(log_file)
    def log(msg):
        timestamp = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        line = f"[{timestamp}] {msg}"
        logger.info(msg)
        try:
            with open(log_file, 'a', encoding='utf-8') as f:
                f.write(line + '\n')
        except:
            pass
    
    try:
        with get_session() as s:
            p = s.get(Product, pid)
            if not p: 
                log(f"CHECK FAILED: Product {pid} not found")
                return jsonify({'success': False, 'error': 'Not found'})
            asin = p.asin
            title = p.title[:40] if p.title else 'Unknown'
        
        log(f"CHECK START: {asin} - {title}")
        
        with get_session() as s:
            used_filter = s.query(Settings).first().used_condition_filter or 'any'
        data = run_scraper_with_timeout(asin, used_filter)
        
        if data.get('error') and not data.get('new_price') and not data.get('used_price') and not data.get('is_gift_card'):
            log(f"CHECK ERROR: {asin} - {data['error']}")
            return jsonify({'success': False, 'error': data['error']})
        
        log(f"CHECK RESULT: {asin} - New: {data.get('new_price')}, Used: {data.get('used_price')} ({data.get('used_condition')}), Title: {(data.get('title') or 'N/A')[:30]}")
        
        with get_session() as s:
            p = s.get(Product, pid)
            if p:
                p.update_from_scrape(data)
                if p.is_gift_card and p.is_archived:
                    log(f"CHECK GIFT CARD: {asin} - archived, not price tracked")
                    return jsonify({'success': True, 'message': 'This is a gift card / balance reload - moved to the Archive (gift cards are not price tracked)'})
                if data.get('title') and p.title == data['title']:
                    log(f"CHECK UPDATED TITLE: {asin} -> {data['title'][:40]}")
                parts = []
                if data.get('new_price'): parts.append(f"New: ${data['new_price']:.2f}")
                if data.get('used_price'): parts.append(f"Used{(' (' + data['used_condition'] + ')') if data.get('used_condition') else ''}: ${data['used_price']:.2f}")
                result_msg = ' | '.join(parts) if parts else 'No prices found'
                log(f"CHECK COMPLETE: {asin} - {result_msg}")
                return jsonify({'success': True, 'message': result_msg})
        log(f"CHECK DB ERROR: {asin}")
        return jsonify({'success': False, 'error': 'DB error'})
    except Exception as e:
        log(f"CHECK EXCEPTION: {str(e)}")
        return jsonify({'success': False, 'error': str(e)})

@app.route('/api/test-email', methods=['POST'])
def api_test_email():
    try:
        with get_session() as s:
            st = s.query(Settings).first()
            if not st.email_address or not st.email_password:
                return jsonify({'success': False, 'error': 'Email not configured'})
            p = s.query(Product).filter(Product.screenshot_main != None).first()
            msg = MIMEMultipart()
            msg['Subject'] = tag_subject("🧪 Test Email")
            msg['From'] = st.email_address
            msg['To'] = st.email_address
            body = f"Test email from Amazon Price Tracker! ✅\n\nYour email settings work correctly.\n\n--- Sample Alert ---\n📦 Product: {p.title if p else 'Example Product'}\n🔗 Link: {p.url if p else 'https://amazon.com/dp/B08N5WRWNW'}\n\n💰 Price Alert:\n   • NEW: $129.99 → $99.99 (23% drop!)\n   • USED: $79.99 (hit target $85.00)\n\nScreenshot attached (when available).\n---\nSettings: {get_friendly_url()}/settings"
            msg.attach(MIMEText(body, 'plain'))
            if p and p.screenshot_main:
                path = app_path('static', 'screenshots', p.screenshot_main)
                if os.path.exists(path):
                    with open(path, 'rb') as f:
                        img = MIMEImage(f.read())
                        img.add_header('Content-Disposition', 'attachment', filename='screenshot.png')
                        msg.attach(img)
            with smtplib.SMTP(st.smtp_server, st.smtp_port, timeout=30) as srv:
                srv.starttls(); srv.login(st.email_address, st.email_password); srv.send_message(msg)
            return jsonify({'success': True})
    except smtplib.SMTPAuthenticationError: return jsonify({'success': False, 'error': 'Auth failed - check app password'})
    except Exception as e: return jsonify({'success': False, 'error': str(e)})

@app.route('/api/scan-recalls', methods=['POST'])
def api_scan_recalls():
    """Manually trigger a CPSC + FDA recall scan for ALL products (active AND archived)"""
    try:
        with get_session() as s:
            # Check ALL products — recalls apply forever, not just during tracking window
            products = s.query(Product).all()
            to_check = [(p.id, p.title, p.asin) for p in products 
                        if p.title and 'Loading' not in (p.title or '') and p.recall_status not in ('matched', 'dismissed')]
            
            if not to_check:
                return jsonify({'success': True, 'message': 'No products to scan (all loading, already matched, or dismissed)'})
            
            results, matches_found = run_recall_scan(to_check)
            
            # Apply results to database
            for prod_id, recall_data in results.items():
                prod = s.get(Product, prod_id)
                if prod:
                    apply_recall_to_product(prod, recall_data)
            
            # Mark checked products with no match
            for prod_id, _, _ in to_check:
                if prod_id not in results:
                    prod = s.get(Product, prod_id)
                    if prod and prod.recall_status not in ('matched', 'dismissed'):
                        prod.recall_status = 'none'
                        prod.last_recall_check = datetime.now()
            
            # Update last scan time
            st = s.query(Settings).first()
            if st:
                st.last_recall_scan = datetime.now()
            
            # Send email alert for new recalls
            if matches_found > 0 and st and st.email_address:
                send_recall_alert_email(results, s, st)
            
            return jsonify({
                'success': True, 
                'message': f'Scanned {len(to_check)} products, found {matches_found} recall(s). See recall_log.txt for details.'
            })
    except Exception as e:
        logger.error(f"Recall scan error: {e}")
        return jsonify({'success': False, 'error': str(e)})

@app.route('/api/dismiss-recall/<int:pid>', methods=['POST'])
def api_dismiss_recall(pid):
    """Dismiss a recall alert for a product"""
    try:
        with get_session() as s:
            p = s.get(Product, pid)
            if not p:
                return jsonify({'success': False, 'error': 'Not found'})
            if p.recall_status == 'dismissed':
                # Re-check: clear recall data and re-scan
                p.recall_status = 'none'
                p.recall_id = None
                p.recall_number = None
                p.recall_title = None
                p.recall_description = None
                p.recall_url = None
                p.recall_hazard = None
                p.recall_remedy = None
                p.recall_date = None
                p.recall_consumer_contact = None
                p.last_recall_check = None
                return jsonify({'success': True, 'message': 'Recall cleared, will re-check on next scan'})
            else:
                p.recall_status = 'dismissed'
                return jsonify({'success': True, 'message': 'Recall dismissed'})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)})

@app.route('/api/dismiss-update/<int:version>', methods=['POST'])
def api_dismiss_update(version):
    """Dismiss the update banner for a specific version."""
    try:
        with get_session() as s:
            st = s.query(Settings).first()
            if st:
                st.dismissed_update_version = version
        return jsonify({'success': True})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)})

@app.route('/api/check-for-updates', methods=['POST'])
def api_check_for_updates():
    """Force a fresh check (bypassing the 24h cache) and return the result."""
    try:
        ver, url = check_for_updates(force_refresh=True)
        return jsonify({
            'success': True,
            'current_version': APP_VERSION,
            'latest_version': ver,
            'update_available': ver is not None,
            'url': url,
        })
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)})

@app.route('/recalls')
def recalls_page():
    """Dedicated page showing all recall information (includes archived products)"""
    with get_session() as s:
        matched = s.query(Product).filter_by(recall_status='matched').all()
        dismissed = s.query(Product).filter_by(recall_status='dismissed').all()
        st = s.query(Settings).first()
        total_products = s.query(Product).count()
        return render_template_string(RECALLS_TPL, matched=matched, dismissed=dismissed, settings=st, now=datetime.now(), total_products=total_products)

@app.route('/check-all', methods=['POST'])
def check_all():
    """V45: starts a full check in the background (the same run as the scheduled one, so alerts are
    emailed too). It used to scrape every item inside this web request, freezing the page for an hour."""
    if cycle_running.is_set():
        flash('A check is already running - prices update on the cards as it goes.', 'success')
        return redirect('/')
    with get_session() as s:
        n = s.query(Product).filter_by(is_archived=False, is_active=True).count()
    run_now.set()
    flash(f'Checking all {n} items in the background (about {max(1, round(n * 40 / 60))} min). '
          f'Refresh to see new prices; alerts are emailed as usual.', 'success')
    return redirect('/')

@app.route('/settings', methods=['GET', 'POST'])
def settings_page():
    with get_session() as s:
        st = s.query(Settings).first()
        if request.method == 'POST':
            st.email_address = request.form.get('email', '').strip()
            st.email_password = request.form.get('password', '')
            try:
                st.default_expiration_days = int(request.form.get('expiration_days', 32))
                st.auto_archive = request.form.get('auto_archive') == '1'
                st.auto_import_orders = request.form.get('auto_import') == '1'
                st.import_frequency = request.form.get('import_frequency', 'every_12h')
                st.check_interval_minutes = max(60, int(request.form.get('check_interval', DEFAULT_INTERVAL_MINUTES)))
                # Global alert settings
                st.global_alerts_enabled = request.form.get('global_alerts_enabled') == '1'
                st.global_new_pct = float(request.form.get('global_new_pct')) if request.form.get('global_new_pct', '').strip() else None
                st.global_used_pct = float(request.form.get('global_used_pct')) if request.form.get('global_used_pct', '').strip() else None
                st.global_new_dollars = float(request.form.get('global_new_dollars')) if request.form.get('global_new_dollars', '').strip() else None
                st.global_used_dollars = float(request.form.get('global_used_dollars')) if request.form.get('global_used_dollars', '').strip() else None
                mm = request.form.get('alert_match_mode', 'all')
                st.alert_match_mode = mm if mm in ('all', 'any') else 'all'
                st.batch_email_alerts = request.form.get('batch_email_alerts') == '1'
                st.recall_scan_enabled = request.form.get('recall_scan_enabled') == '1'
                st.recall_scan_frequency = request.form.get('recall_scan_frequency', 'daily')
                st.amazon_sync_enabled = request.form.get('amazon_sync_enabled', '1') == '1'
                uf = request.form.get('used_condition_filter', 'any')
                st.used_condition_filter = uf if uf in USED_FILTER_MAX_RANK else 'any'
                rm = request.form.get('realert_mode', 'lower_only')
                st.realert_mode = rm if rm in ('lower_only', 'cooldown') else 'lower_only'
                st.alert_cooldown_hours = min(168, max(1, int(request.form.get('alert_cooldown_hours') or ALERT_COOLDOWN_HOURS)))
                dp = request.form.get('default_drop_pct', '').strip()
                st.default_drop_pct = max(0.5, float(dp)) if dp else None
                dm = request.form.get('digest_mode', 'actionable')
                st.digest_mode = dm if dm in ('actionable', 'daily', 'off') else 'actionable'
                st.digest_hour = min(23, max(0, int(request.form.get('digest_hour') or 7)))
                new_startup = request.form.get('run_at_startup') == '1'
                if new_startup != st.run_at_startup:
                    _manage_startup_shortcut(new_startup)
                    st.run_at_startup = new_startup
            except Exception as e:
                logger.warning(f"Settings save error: {e}"); flash('Invalid values', 'error'); return redirect('/settings')
            flash('Saved!', 'success'); return redirect('/settings')
        min_hours = (st.check_interval_minutes - INTERVAL_JITTER_MINUTES) / 60
        max_hours = (st.check_interval_minutes + INTERVAL_JITTER_MINUTES) / 60
        return render_template_string(SETTINGS_TPL, settings=st, jitter=INTERVAL_JITTER_MINUTES, min_hours=f"{min_hours:.1f}", max_hours=f"{max_hours:.1f}",
            amazon_profile=amazon_profile_exists(), playwright_ok=PLAYWRIGHT_AVAILABLE,
            bookmarklet=bookmarklet_js(request.host_url if SERVER_MODE else None),
            server_mode=SERVER_MODE, connect_url=(PUBLIC_URL or request.host_url.rstrip('/')), connect_key=BOOKMARKLET_TOKEN,
            pending_orders=s.query(AmazonOrder).filter_by(status='pending').count())

@app.route('/add', methods=['POST'])
def add_product():
    urls = request.form.get('urls', '').splitlines()
    try:
        target = float(request.form.get('price')) if request.form.get('price', '').strip() else None
        paid = float(request.form.get('paid')) if request.form.get('paid', '').strip() else None
    except ValueError:
        flash('Prices must be numbers', 'error'); return redirect('/')
    exp_str = request.form.get('expiration', '').strip()
    added = 0
    with get_session() as s:
        st = s.query(Settings).first()
        exp = None if exp_str == '0' else (datetime.now() + timedelta(days=int(exp_str))) if exp_str else (datetime.now() + timedelta(days=st.default_expiration_days)) if st.default_expiration_days > 0 else None
        for url in urls:
            asin = extract_asin(url.strip())
            if not asin: continue
            ex = s.query(Product).filter_by(asin=asin).first()
            if ex:
                if ex.is_archived:
                    ex.is_archived = False; ex.archived_at = None; ex.created_at = datetime.now(); ex.expires_at = exp
                    if target: ex.target_price = target
                    if paid: ex.purchase_price = paid
                    added += 1
                continue
            s.add(Product(asin=asin, url=f"https://www.amazon.com/dp/{asin}", target_price=target, purchase_price=paid, title=f"Loading... {asin}", source='manual', created_at=datetime.now(), expires_at=exp))
            added += 1
    flash(f'Added {added}' if added else 'None added', 'success' if added else 'error')
    return redirect('/')

@app.route('/delete/<int:pid>', methods=['POST'])
def delete_product(pid):
    with get_session() as s:
        p = s.get(Product, pid)
        if p: s.delete(p); flash('Deleted', 'success')
    return redirect(request.referrer or '/')

@app.route('/archive/<int:pid>', methods=['POST'])
def archive_product(pid):
    with get_session() as s:
        p = s.get(Product, pid)
        if p: p.is_archived = True; p.archived_at = datetime.now(); flash('Archived', 'success')
    return redirect('/')

@app.route('/restore/<int:pid>', methods=['POST'])
def restore_product(pid):
    with get_session() as s:
        p = s.get(Product, pid)
        st = s.query(Settings).first()
        if p:
            if p.is_gift_card or is_gift_card_text(p.title):
                # V45: you said it's not a gift card (or want it tracked anyway) - never auto-archive it again
                p.gift_card_override = True; p.is_gift_card = False
            if p.item_status == GIFT_CARD_STATUS: p.item_status = None
            p.is_archived = False; p.archived_at = None; p.created_at = datetime.now()
            if st.default_expiration_days > 0: p.expires_at = datetime.now() + timedelta(days=st.default_expiration_days)
            flash('Restored', 'success')
    return redirect('/archive')

@app.route('/archive-expired', methods=['POST'])
def archive_expired():
    c = 0
    with get_session() as s:
        now = datetime.now()
        for p in s.query(Product).filter(Product.is_archived == False, Product.expires_at != None, Product.expires_at < now).all():
            p.is_archived = True; p.archived_at = now; c += 1
    flash(f'Archived {c}', 'success')
    return redirect('/')

@app.route('/delete-all-archived', methods=['POST'])
def delete_all_archived():
    with get_session() as s:
        c = s.query(Product).filter_by(is_archived=True).delete()
        flash(f'Deleted {c}', 'success')
    return redirect('/archive')

@app.route('/clear-all', methods=['POST'])
def clear_all():
    with get_session() as s:
        c = s.query(Product).filter_by(is_archived=False).delete()
        flash(f'Cleared {c} products', 'success')
    return redirect('/')

EMAIL_TAG = '[Price Tracker]'

def tag_subject(subject):
    """Every tracker email starts with the same tag so you (or an agent like Muse) can filter on it."""
    return subject if subject.startswith(EMAIL_TAG) else f"{EMAIL_TAG} {subject}"

def send_alert_email(subject, body, settings, screenshot_path=None):
    if not settings.email_address or not settings.email_password: return False
    try:
        msg = MIMEMultipart()
        msg['Subject'] = tag_subject(subject)
        msg['From'] = settings.email_address
        msg['To'] = settings.email_address
        msg.attach(MIMEText(body, 'plain'))
        if screenshot_path and os.path.exists(screenshot_path):
            with open(screenshot_path, 'rb') as f:
                img = MIMEImage(f.read())
                img.add_header('Content-Disposition', 'attachment', filename='screenshot.png')
                msg.attach(img)
        with smtplib.SMTP(settings.smtp_server, settings.smtp_port, timeout=30) as srv:
            srv.starttls(); srv.login(settings.email_address, settings.email_password); srv.send_message(msg)
        return True
    except: return False


def send_batched_alert_email(alerts_list, settings):
    """Send a single email containing multiple price drop alerts"""
    if not settings.email_address or not settings.email_password or not alerts_list:
        return False
    try:
        msg = MIMEMultipart()
        msg['Subject'] = tag_subject(f"🔔 {len(alerts_list)} item(s) cheaper than you paid")
        msg['From'] = settings.email_address
        msg['To'] = settings.email_address
        
        # Build email body
        body_parts = [f"📊 Price Drop Summary - {len(alerts_list)} items\n" + "="*50 + "\n"]
        
        for alert in alerts_list:
            product = alert['product']
            alert_msgs = alert['alerts']
            
            body_parts.append(f"\n📦 {product.title}\n")
            if product.purchase_price:
                body_parts.append(f"   💰 Paid: ${product.purchase_price:.2f}\n")
            if product.current_new_price:
                body_parts.append(f"   🆕 New: ${product.current_new_price:.2f}\n")
            if product.current_used_price:
                body_parts.append(f"   ♻️ Used: ${product.current_used_price:.2f}\n")
            for a in alert_msgs:
                body_parts.append(f"   {a}\n")
            body_parts.append(f"   🔗 {product.url}\n")
            rw = _return_window_line(product) if hasattr(product, 'days_left') else ''
            if rw:
                body_parts.append("   " + rw.replace("\n", "\n   ") + "\n")
            if hasattr(product, 'expires_at'):
                body_parts.append(assistant_block(product).replace("\n", "\n   ") + "\n")
            body_parts.append("-"*50 + "\n")
        
        msg.attach(MIMEText(''.join(body_parts), 'plain'))
        
        # Attach screenshots (up to 5 to avoid huge emails)
        screenshot_count = 0
        for alert in alerts_list[:5]:
            product = alert['product']
            if product.screenshot_main:
                ss_path = app_path('static', 'screenshots', product.screenshot_main)
                if os.path.exists(ss_path):
                    with open(ss_path, 'rb') as f:
                        img = MIMEImage(f.read())
                        img.add_header('Content-Disposition', 'attachment', filename=f'{product.asin}_screenshot.png')
                        msg.attach(img)
                        screenshot_count += 1
        
        with smtplib.SMTP(settings.smtp_server, settings.smtp_port, timeout=30) as srv:
            srv.starttls()
            srv.login(settings.email_address, settings.email_password)
            srv.send_message(msg)
        logger.info(f"Sent batched alert email with {len(alerts_list)} items, {screenshot_count} screenshots")
        return True
    except Exception as e:
        logger.error(f"Failed to send batched email: {e}")
        return False


def send_recall_alert_email(recall_results, session, settings):
    """Send a high-priority email alert for product recalls"""
    if not settings.email_address or not settings.email_password or not recall_results:
        return False
    try:
        msg = MIMEMultipart()
        msg['Subject'] = tag_subject(f"🚨 URGENT: {len(recall_results)} Product Recall(s) Detected!")
        msg['From'] = settings.email_address
        msg['To'] = settings.email_address
        msg['X-Priority'] = '1'  # High priority
        
        body_parts = [
            f"🚨 PRODUCT RECALL ALERT\n",
            f"{'='*50}\n",
            f"{len(recall_results)} of your Amazon purchases have been matched\n",
            f"to CPSC and/or FDA recall databases.\n",
            f"{'='*50}\n\n",
        ]
        
        for prod_id, recall_data in recall_results.items():
            prod = session.get(Product, prod_id)
            if not prod:
                continue
            
            body_parts.append(f"⚠️ {prod.title}\n")
            body_parts.append(f"   Amazon: {prod.url}\n")
            if recall_data.get('recall_title'):
                body_parts.append(f"   Recall: {recall_data['recall_title']}\n")
            if recall_data.get('recall_hazard'):
                body_parts.append(f"   🔴 Hazard: {recall_data['recall_hazard'][:300]}\n")
            if recall_data.get('recall_remedy'):
                body_parts.append(f"   ✅ Remedy: {recall_data['recall_remedy'][:300]}\n")
            if recall_data.get('recall_consumer_contact'):
                body_parts.append(f"   📞 Contact: {recall_data['recall_consumer_contact'][:200]}\n")
            if recall_data.get('recall_url'):
                body_parts.append(f"   📋 CPSC Details: {recall_data['recall_url']}\n")
            body_parts.append(f"{'─'*50}\n\n")
        
        body_parts.append("⚠️ STOP USING any recalled products immediately.\n")
        body_parts.append("Visit the CPSC links above for full details and remedies.\n\n")
        body_parts.append("---\nAmazon Price Tracker - Recall Monitor\n")
        body_parts.append(f"{get_friendly_url()}/recalls\n")
        
        msg.attach(MIMEText(''.join(body_parts), 'plain'))
        
        with smtplib.SMTP(settings.smtp_server, settings.smtp_port, timeout=30) as srv:
            srv.starttls()
            srv.login(settings.email_address, settings.email_password)
            srv.send_message(msg)
        logger.info(f"Sent recall alert email for {len(recall_results)} products")
        return True
    except Exception as e:
        logger.error(f"Failed to send recall alert email: {e}")
        return False

shutdown_requested = threading.Event()

def _import_interval(st):
    return {'every_6h': timedelta(hours=6), 'every_12h': timedelta(hours=12), 'daily': timedelta(hours=24)}.get(
        getattr(st, 'import_frequency', None) or 'every_12h', timedelta(hours=12))

def order_import_due(st, now=None):
    now = now or datetime.now()
    email_ok = bool(st.email_address and st.email_password)
    account_ok = bool(st.amazon_connected and st.amazon_sync_enabled)
    if not st.auto_import_orders or not (email_ok or account_ok):
        return False
    if not st.last_email_scan or now - st.last_email_scan > _import_interval(st):
        return True
    return False

def evaluate_alerts(prod, data, st):
    """Return a list of (kind, price, message) for every rule this scrape meets."""
    if is_gift_card_product(prod) or data.get('is_gift_card') and not prod.gift_card_override:
        return []   # V45: gift cards are never alerted on
    use_global = bool(st.global_alerts_enabled)
    out = []
    np, up = data.get('new_price'), data.get('used_price')
    if np:
        if prod.target_price and np <= prod.target_price:
            out.append(('new', np, f"🎯 NEW ${np:.2f} hit your target ${prod.target_price:.2f}"))
        elif prod.should_alert_new(np, st.global_new_pct if use_global else None, st.global_new_dollars if use_global else None, use_global=use_global, default_pct=st.default_drop_pct, match_mode=st.alert_match_mode or 'all'):
            ref = prod.purchase_price or prod.highest_new_price or prod.prev_new_price
            if ref and ref > 0:
                paid = f" (you paid ${prod.purchase_price:.2f})" if prod.purchase_price else ""
                out.append(('new', np, f"📉 NEW dropped {(ref-np)/ref*100:.1f}% (${ref-np:.2f}) to ${np:.2f}{paid}"))
    if up:
        cond = f" [{data.get('used_condition')}]" if data.get('used_condition') else ""
        if prod.target_price and up <= prod.target_price:
            out.append(('used', up, f"🎯 USED{cond} ${up:.2f} hit your target ${prod.target_price:.2f}"))
        elif prod.should_alert_used(up, st.global_used_pct if use_global else None, st.global_used_dollars if use_global else None, use_global=use_global, default_pct=st.default_drop_pct, match_mode=st.alert_match_mode or 'all'):
            ref = prod.purchase_price or prod.highest_used_price or prod.prev_used_price
            if ref and ref > 0:
                if prod.purchase_price:
                    out.append(('used', up, f"♻️ USED{cond} available for ${up:.2f} - ${ref-up:.2f} ({(ref-up)/ref*100:.1f}%) less than the ${ref:.2f} you paid"))
                else:
                    out.append(('used', up, f"📉 USED{cond} dropped {(ref-up)/ref*100:.1f}% (${ref-up:.2f}) to ${up:.2f}"))
    return out

def should_send_alert(prod, triggered, st, now=None):
    """Re-alert policy. 'lower_only' (default): after the first alert, only email again when the price
    goes at least 2% LOWER than the price you were last told about. 'cooldown': re-send while the
    price stays low, at most once per cooldown window."""
    now = now or datetime.now()
    if not triggered: return False
    if not prod.last_alert_sent: return True
    if (st.realert_mode or 'lower_only') == 'cooldown':
        return now - prod.last_alert_sent > timedelta(hours=st.alert_cooldown_hours or ALERT_COOLDOWN_HOURS)
    cooldown = timedelta(hours=st.alert_cooldown_hours or ALERT_COOLDOWN_HOURS)
    for kind, price, _ in triggered:
        last = prod.last_alert_new_price if kind == 'new' else prod.last_alert_used_price
        if last is None:
            # Alerted before but price not recorded (items carried over from V36): respect the cooldown
            if now - prod.last_alert_sent > cooldown:
                return True
        elif price <= last * 0.98:
            return True
    return False

def confirm_big_drops(prod, triggered, used_filter):
    """A 40%+ drop is re-checked once before emailing (guards against a mis-read price, a
    per-unit price, or a one-off glitch on Amazon's page)."""
    def ref_for(kind):
        return (prod.purchase_price or prod.highest_new_price) if kind == 'new' else (prod.purchase_price or prod.highest_used_price)
    big = [t for t in triggered if ref_for(t[0]) and t[1] <= ref_for(t[0]) * 0.60]
    if not big: return triggered
    time.sleep(random.uniform(8, 15))
    again = run_scraper_with_timeout(prod.asin, used_filter)
    keep = []
    for kind, price, msg in triggered:
        if (kind, price, msg) not in big:
            keep.append((kind, price, msg)); continue
        p2 = again.get('new_price') if kind == 'new' else again.get('used_price')
        if p2 and p2 <= price * 1.03:
            keep.append((kind, price, msg + " ✔ confirmed twice"))
        else:
            logger.info(f"[{prod.asin}] {kind} drop to ${price:.2f} NOT confirmed on re-check ({p2}) - no email")
    return keep

def _alert_snapshot(prod):
    from types import SimpleNamespace
    return SimpleNamespace(title=prod.title, asin=prod.asin, url=prod.url, purchase_price=prod.purchase_price,
                           current_new_price=prod.current_new_price, current_used_price=prod.current_used_price,
                           current_used_condition=prod.current_used_condition, quantity=prod.quantity or 1,
                           screenshot_main=prod.screenshot_main, days_left=prod.return_days_left(),
                           expires_at=prod.expires_at, order_url=prod.order_url())

def assistant_block(snap):
    """Plain, fixed-format lines at the end of each alert so an email-reading agent (Meta Muse etc.)
    can turn it into an agenda item without guessing."""
    best = [x for x in [snap.current_new_price, snap.current_used_price] if x]
    best = min(best) if best else None
    lines = ["", "--- Summary for assistants ---", f"ITEM: {snap.title}"]
    if snap.purchase_price and best and best < snap.purchase_price:
        save = (snap.purchase_price - best) * (snap.quantity or 1)
        by = f" by {snap.expires_at:%a %b %d, %Y}" if snap.expires_at else ""
        lines.append(f"ACTION: Return and rebuy{by} to save about ${save:.2f}")
    lines.append(f"PAID: {('$%.2f' % snap.purchase_price) if snap.purchase_price else 'unknown'}"
                 f" | NEW NOW: {('$%.2f' % snap.current_new_price) if snap.current_new_price else 'n/a'}"
                 f" | USED NOW: {('$%.2f' % snap.current_used_price) if snap.current_used_price else 'n/a'}"
                 f"{(' (' + snap.current_used_condition + ')') if snap.current_used_price and snap.current_used_condition else ''}")
    if snap.expires_at:
        lines.append(f"RETURN BY: {snap.expires_at:%a %b %d, %Y}")
    if snap.order_url:
        lines.append(f"ORDER: {snap.order_url}")
    lines.append(f"PRODUCT: {snap.url}")
    return "\n".join(lines)

def _return_window_line(snap):
    parts = []
    if snap.days_left is not None and snap.days_left >= 0:
        parts.append(f"🔁 Return window: about {snap.days_left} day(s) left")
    if snap.order_url:
        parts.append(f"🧾 Your order: {snap.order_url}")
    return "\n".join(parts)

def run_cycle():
    now = datetime.now()
    # 1) Orders: email + Amazon account (runs in its own short DB sessions)
    try:
        with get_session() as s:
            st = s.query(Settings).first()
            due = order_import_due(st, now)
            # Orders waiting on their item list get retried every cycle once the account works
            if not due and st.amazon_connected and st.amazon_sync_enabled and st.amazon_auth_state == 'ok':
                due = s.query(AmazonOrder).filter_by(status='pending').count() > 0
        if due:
            run_order_import(days_back=7, trigger='auto')
    except Exception as e:
        logger.error(f"Auto-import error: {e}")

    retire_existing_gift_cards()   # V45
    # 2) Recalls + auto-archive
    with get_session() as s:
        st = s.query(Settings).first()
        if st.recall_scan_enabled:
            should_scan = False
            if st.recall_scan_frequency == 'every_check':
                should_scan = True
            elif st.recall_scan_frequency == 'daily':
                should_scan = not st.last_recall_scan or datetime.now() - st.last_recall_scan > timedelta(hours=24)
            elif st.recall_scan_frequency == 'weekly':
                should_scan = not st.last_recall_scan or datetime.now() - st.last_recall_scan > timedelta(days=7)
            if should_scan:
                try:
                    all_products = s.query(Product).all()
                    to_check = [(p.id, p.title, p.asin) for p in all_products
                                if p.title and 'Loading' not in (p.title or '') and p.recall_status not in ('matched', 'dismissed')]
                    if to_check:
                        logger.info(f"Auto recall scan: checking {len(to_check)} products")
                        results, matches_found = run_recall_scan(to_check)
                        for prod_id, recall_data in results.items():
                            prod = s.get(Product, prod_id)
                            if prod: apply_recall_to_product(prod, recall_data)
                        for prod_id, _, _ in to_check:
                            if prod_id not in results:
                                prod = s.get(Product, prod_id)
                                if prod and prod.recall_status not in ('matched', 'dismissed'):
                                    prod.recall_status = 'none'
                                    prod.last_recall_check = datetime.now()
                        if matches_found > 0:
                            send_recall_alert_email(results, s, st)
                    st.last_recall_scan = datetime.now()
                    s.commit()
                except Exception as e:
                    logger.error(f"Auto recall scan error: {e}")
        if st.auto_archive:
            for p in s.query(Product).filter(Product.is_archived == False, Product.expires_at != None, Product.expires_at < now).all():
                p.is_archived = True; p.archived_at = now
        product_ids = [p.id for p in s.query(Product).filter_by(is_archived=False, is_active=True).all()]
        batch_emails = bool(st.batch_email_alerts)
        used_filter = st.used_condition_filter or 'any'
        use_global = bool(st.global_alerts_enabled)

    if not product_ids: return
    logger.info(f"Cycle: {len(product_ids)} products (global alerts: {'ON' if use_global else 'OFF'}, used filter: {used_filter})")
    batched_alerts = []

    # 3) Prices - each product in its own short session so the dashboard never waits on the loop
    for pid in product_ids:
        if shutdown_requested.is_set(): break
        try:
            with get_session() as s:
                prod = s.get(Product, pid)
                if not prod or prod.is_archived: continue
                asin = prod.asin
            data = run_scraper_with_timeout(asin, used_filter)
            if data.get('error') and not data.get('new_price') and not data.get('used_price'):
                logger.info(f"[{asin}] no price this round: {data.get('error')}")
            else:
                with get_session() as s:
                    st = s.query(Settings).first()
                    prod = s.get(Product, pid)
                    if prod is None: continue
                    prod.update_from_scrape(data)
                    if prod.is_archived:
                        continue   # V45: turned out to be a gift card - archived, no alert
                    triggered = evaluate_alerts(prod, data, st)
                    if triggered and should_send_alert(prod, triggered, st):
                        triggered = confirm_big_drops(prod, triggered, used_filter)
                    if triggered and should_send_alert(prod, triggered, st):
                        snap = _alert_snapshot(prod)
                        sent = False
                        if batch_emails:
                            batched_alerts.append({'product': snap, 'alerts': [t[2] for t in triggered],
                                                   'pid': pid, 'triggered': [(k, pr) for k, pr, _ in triggered]})
                        else:
                            body = f"📦 {prod.title}\n"
                            if prod.purchase_price:
                                body += f"💰 You paid: ${prod.purchase_price:.2f}\n"
                            body += "\n" + "\n".join(t[2] for t in triggered) + f"\n\n🔗 {prod.url}"
                            rw = _return_window_line(snap)
                            if rw: body += "\n" + rw
                            body += f"\n\n⚙️ Change alert rules: {get_friendly_url()}"
                            body += "\n" + assistant_block(snap)
                            ss_path = app_path('static', 'screenshots', prod.screenshot_main) if prod.screenshot_main else None
                            sent = send_alert_email(f"📉 Cheaper now: {prod.title[:45]}", body, st, ss_path)
                        if sent:
                            prod.last_alert_sent = datetime.now()
                            for kind, price, _ in triggered:
                                if kind == 'new': prod.last_alert_new_price = price
                                else: prod.last_alert_used_price = price
        except Exception as e:
            logger.error(f"Error checking product {pid}: {e}")
        for _ in range(int(random.uniform(5, 10))):
            if shutdown_requested.is_set(): break
            time.sleep(1)

    if batched_alerts and batch_emails:
        with get_session() as s:
            st = s.query(Settings).first()
            if send_batched_alert_email(batched_alerts, st):
                logger.info(f"Sent batched alert for {len(batched_alerts)} products")
                for a in batched_alerts:
                    prod = s.get(Product, a['pid'])
                    if not prod: continue
                    prod.last_alert_sent = datetime.now()
                    for kind, price in a['triggered']:
                        if kind == 'new': prod.last_alert_new_price = price
                        else: prod.last_alert_used_price = price
            else:
                logger.warning("Batched alert email failed - will retry next cycle")

# ---------- V39: daily brief (one email an agenda agent like Meta Muse can act on) ----------
DIGEST_DEADLINE_DAYS = 5

def build_daily_digest(s, st, now=None):
    """Returns (subject, body, actionable). Actionable = something you might want to do today."""
    now = now or datetime.now()
    active = s.query(Product).filter_by(is_archived=False, is_active=True).all()
    cheaper, deadlines = [], []
    for p in active:
        best_kind, best = None, None
        for kind, price in (('new', p.current_new_price), ('used', p.current_used_price)):
            if price and (best is None or price < best):
                best_kind, best = kind, price
        if p.purchase_price and best and best <= p.purchase_price * 0.99:
            cheaper.append((p, best_kind, best, (p.purchase_price - best) * (p.quantity or 1)))
        dl = p.return_days_left()
        if dl is not None and 0 <= dl <= DIGEST_DEADLINE_DAYS:
            deadlines.append((p, dl))
    cheaper.sort(key=lambda x: -x[3])
    deadlines.sort(key=lambda x: x[1])
    pending = s.query(AmazonOrder).filter_by(status='pending').count()
    signin = bool(st.amazon_connected and st.amazon_auth_state == 'signed_out')
    actionable = bool(cheaper or deadlines or signin)

    parts = []
    if cheaper: parts.append(f"{len(cheaper)} cheaper than you paid")
    if deadlines: parts.append(f"{len(deadlines)} return deadline(s) this week")
    if signin: parts.append("Amazon sign-in needed")
    subject = tag_subject("☀️ Daily brief: " + (", ".join(parts) if parts else f"{len(active)} item(s) tracked, nothing to do"))

    L = [f"Price Tracker daily brief - {now:%a %b %d, %Y}", ""]
    if cheaper:
        L.append("CHEAPER THAN YOU PAID (return and rebuy before the deadline to save):")
        for p, kind, best, save in cheaper:
            cond = f" {p.current_used_condition}" if kind == 'used' and p.current_used_condition else ""
            by = f" - return by {p.expires_at:%a %b %d}" if p.expires_at else ""
            L.append(f"  • {p.title[:80]}: paid ${p.purchase_price:.2f}, now ${best:.2f} ({kind}{cond}). Save ~${save:.2f}{by}")
            L.append(f"    {p.url}" + (f" | order: {p.order_url()}" if p.order_url() else ""))
        L.append("")
    if deadlines:
        L.append(f"RETURN WINDOWS CLOSING IN THE NEXT {DIGEST_DEADLINE_DAYS} DAYS:")
        for p, dl in deadlines:
            L.append(f"  • {p.title[:80]} - last day {p.expires_at:%a %b %d} ({'today' if dl == 0 else str(dl) + ' day(s) left'})")
        L.append("")
    if signin:
        L.append(f"ACTION: Amazon signed the tracker out. Reconnect: {get_friendly_url()}/settings")
        L.append("")
    if pending:
        L.append(f"{pending} order(s) waiting for their item list.")
    L.append(f"Tracking {len(active)} item(s). Dashboard: {get_friendly_url()}")
    L.append("")
    L.append("--- Summary for assistants ---")
    for p, kind, best, save in cheaper:
        L.append(f"TODO: Return and rebuy \"{p.title[:60]}\"" + (f" by {p.expires_at:%Y-%m-%d}" if p.expires_at else "") + f" (save ${save:.2f})")
    for p, dl in deadlines:
        L.append(f"DEADLINE: {p.expires_at:%Y-%m-%d} last day to return \"{p.title[:60]}\"")
    if signin:
        L.append("TODO: Reconnect Amazon in Price Tracker settings")
    if not (cheaper or deadlines or signin):
        L.append("NOTHING TO DO")
    return subject, "\n".join(L), actionable

def maybe_send_daily_digest(now=None):
    """Called every minute. Sends at most one brief per day, at or after the chosen hour."""
    now = now or datetime.now()
    with get_session() as s:
        st = s.query(Settings).first()
        mode = st.digest_mode or 'actionable'
        if mode == 'off' or not (st.email_address and st.email_password):
            return False
        today = now.strftime('%Y-%m-%d')
        if st.last_digest_date == today or now.hour < (st.digest_hour if st.digest_hour is not None else 7):
            return False
        subject, body, actionable = build_daily_digest(s, st, now)
        st.last_digest_date = today   # decided for today, sent or not
        if mode == 'actionable' and not actionable:
            return False
        if send_alert_email(subject, body, st):
            logger.info("Sent daily brief")
            return True
        st.last_digest_date = None    # failed to send - try again next minute
        return False

_manager_heartbeat = {'t': None}
run_now = threading.Event()        # V45: "Check all now" wakes the loop instead of blocking the page
cycle_running = threading.Event()

def manager_loop():
    global next_run_time_global
    while not shutdown_requested.is_set():
        _manager_heartbeat['t'] = datetime.now()
        run_now.clear()
        cycle_running.set()
        try: run_cycle()
        except Exception as e: logger.error(f"Cycle error: {e}")
        finally: cycle_running.clear()
        # V37: reading the interval is guarded too - a locked DB here used to kill the thread silently
        try:
            with get_session() as s:
                st = s.query(Settings).first()
                base_interval = (st.check_interval_minutes if st else DEFAULT_INTERVAL_MINUTES) * 60
        except Exception as e:
            logger.warning(f"Could not read interval ({e}); using default")
            base_interval = DEFAULT_INTERVAL_MINUTES * 60
        jitter_seconds = random.uniform(-INTERVAL_JITTER_MINUTES * 60, INTERVAL_JITTER_MINUTES * 60)
        wait = max(300, int(base_interval + jitter_seconds))
        next_run_time_global = datetime.now() + timedelta(seconds=wait)
        logger.info(f"Next check: {next_run_time_global.strftime('%I:%M%p')} ({wait//60}m)")
        # Wall clock, not a tick count: a laptop that sleeps still runs its check soon after waking
        while datetime.now() < next_run_time_global:
            if shutdown_requested.is_set() or run_now.is_set(): break
            _manager_heartbeat['t'] = datetime.now()
            time.sleep(1)

def start_background_workers():
    """Start the tracking loop plus a watchdog that restarts it if it ever dies."""
    state = {'thread': None}
    def _spawn():
        t = threading.Thread(target=manager_loop, daemon=True, name='manager-loop')
        t.start(); state['thread'] = t
    def _watchdog():
        while not shutdown_requested.is_set():
            time.sleep(60)
            t = state['thread']
            if t is not None and not t.is_alive() and not shutdown_requested.is_set():
                logger.error("Watchdog: tracking loop stopped unexpectedly - restarting it")
                _spawn()
            try:
                maybe_send_daily_digest()
            except Exception as e:
                logger.warning(f"Daily brief error: {e}")
    _spawn()
    threading.Thread(target=_watchdog, daemon=True, name='watchdog').start()
    return state

def signal_handler(sig, frame): shutdown_requested.set()

def ensure_single_instance():
    """Prevent multiple instances. If another is running, try to kill it gracefully."""
    import sys, socket
    pid_path = app_path(PID_FILE)
    
    # Check if port is already in use (fastest check)
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.settimeout(1)
        sock.connect(('127.0.0.1', DEFAULT_PORT))
        sock.close()
        # Port is in use — another instance is running
        logger.warning(f"Port {DEFAULT_PORT} already in use — another instance may be running.")
        
        # Try to read old PID and kill it
        if os.path.exists(pid_path):
            try:
                with open(pid_path, 'r') as f:
                    old_pid = int(f.read().strip())
                if old_pid != os.getpid():
                    logger.info(f"Terminating previous instance (PID {old_pid})...")
                    try:
                        os.kill(old_pid, signal.SIGTERM)
                        time.sleep(2)  # Give it time to shut down
                    except ProcessLookupError:
                        pass  # Already dead
                    except PermissionError:
                        logger.warning(f"Cannot kill PID {old_pid} — permission denied. Please close it manually.")
                        sys.exit(1)
            except (ValueError, IOError):
                pass
        
        # Check again after killing
        sock2 = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            sock2.settimeout(1)
            sock2.connect(('127.0.0.1', DEFAULT_PORT))
            sock2.close()
            logger.error(f"Port {DEFAULT_PORT} still in use after kill attempt. Close the other instance first.")
            sys.exit(1)
        except (ConnectionRefusedError, socket.timeout, OSError):
            pass  # Port freed — we're good
    except (ConnectionRefusedError, socket.timeout, OSError):
        pass  # Port is free — no other instance
    finally:
        try: sock.close()
        except: pass
    
    # Write our PID
    with open(pid_path, 'w') as f:
        f.write(str(os.getpid()))
    
    # Cleanup PID file on exit
    import atexit
    def cleanup_pid():
        try: os.remove(pid_path)
        except: pass
    atexit.register(cleanup_pid)

def get_friendly_url():
    """Return the user-friendly URL for the tracker."""
    if PUBLIC_URL:
        return PUBLIC_URL
    return f"http://{APP_NAME}.localhost:{DEFAULT_PORT}"

def get_fallback_url():
    """Return the fallback URL if friendly hostname doesn't work."""
    return f"http://127.0.0.1:{DEFAULT_PORT}"

# ============================================================
# WINDOWS STARTUP MANAGEMENT
# ============================================================

def _startup_command():
    """(target, arguments, working_dir) that start the tracker quietly in the tray."""
    if getattr(sys, 'frozen', False):
        return sys.executable, '--no-browser', os.path.dirname(sys.executable)
    script = os.path.abspath(__file__)
    pythonw = os.path.join(os.path.dirname(sys.executable), 'pythonw.exe')
    if not os.path.exists(pythonw):
        pythonw = sys.executable
    return pythonw, f'"{script}" --no-browser', os.path.dirname(script)

def _create_windows_shortcut(lnk_path, target, arguments, workdir, icon=None):
    """Make a normal Windows .lnk without extra packages: PowerShell drives the built-in WScript.Shell
    COM object. Values travel in environment variables, so spaces/quotes/accents in paths are safe."""
    ps = ("$s=(New-Object -ComObject WScript.Shell).CreateShortcut($env:APT_LNK);"
          "$s.TargetPath=$env:APT_TGT;$s.Arguments=$env:APT_ARGS;$s.WorkingDirectory=$env:APT_WD;"
          "if($env:APT_ICO){$s.IconLocation=$env:APT_ICO};$s.Save()")
    env = dict(os.environ, APT_LNK=lnk_path, APT_TGT=target, APT_ARGS=arguments, APT_WD=workdir, APT_ICO=icon or '')
    subprocess.run(['powershell', '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-Command', ps],
                   env=env, timeout=60, check=True, capture_output=True,
                   creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    if not os.path.exists(lnk_path):
        raise RuntimeError('shortcut was not created')

def _manage_startup_shortcut(enable):
    """Add or remove the app from Windows startup. V40: a regular shortcut (.lnk) in the Startup
    folder - Windows is retiring VBScript. Falls back to a UTF-16 .vbs if a shortcut can't be made."""
    if sys.platform != 'win32':
        return  # Only works on Windows
    try:
        startup_folder = os.path.join(os.environ.get('APPDATA', ''),
                                      'Microsoft', 'Windows', 'Start Menu', 'Programs', 'Startup')
        if not os.path.isdir(startup_folder):
            return
        lnk_path = os.path.join(startup_folder, 'AmazonPriceTracker.lnk')
        vbs_path = os.path.join(startup_folder, 'AmazonPriceTracker.vbs')
        if not enable:
            for pth in (lnk_path, vbs_path):
                if os.path.exists(pth):
                    os.remove(pth)
            logger.info("Startup shortcut removed")
            return
        target, args, workdir = _startup_command()
        icon = os.path.join(APP_DIR, 'app_icon.ico')
        try:
            _create_windows_shortcut(lnk_path, target, args, workdir, icon if os.path.exists(icon) else None)
            if os.path.exists(vbs_path):
                os.remove(vbs_path)   # older versions used a .vbs - never start twice
            logger.info(f"Startup shortcut created: {lnk_path}")
        except Exception as e:
            logger.warning(f"Couldn't make a startup shortcut ({e}); using a startup script instead")
            content = (f'Set WshShell = CreateObject("WScript.Shell")\r\n'
                       f'WshShell.CurrentDirectory = "{workdir}"\r\n'
                       f'WshShell.Run """{target}"" {args.replace(chr(34), chr(34) * 2)}", 0, False\r\n')
            # UTF-16 so usernames with any letters (e.g. Łukasz) survive; Windows Script Host reads it
            with open(vbs_path, 'w', encoding='utf-16', newline='') as f:
                f.write(content)
            logger.info(f"Startup script created: {vbs_path}")
    except Exception as e:
        logger.error(f"Startup shortcut error: {e}")

# ============================================================
# SYSTEM TRAY
# ============================================================

def create_tray_icon():
    """Create the system tray icon — orange package box with $ and green arrow."""
    size = 64
    img = Image.new('RGBA', (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    s = 1.0  # scale factor (64px base)
    
    # Box body
    draw.rounded_rectangle([6, 18, 58, 58], radius=3, fill=(255, 153, 0))
    draw.rounded_rectangle([6, 18, 58, 58], radius=3, outline=(200, 110, 0), width=2)
    # Flap
    draw.rounded_rectangle([4, 10, 60, 22], radius=2, fill=(255, 170, 40))
    draw.rounded_rectangle([4, 10, 60, 22], radius=2, outline=(200, 110, 0), width=2)
    # Center tape
    draw.rectangle([28, 10, 36, 58], fill=(230, 130, 0))
    # Dollar sign
    try:
        font = ImageFont.truetype("arial.ttf", 22)
    except:
        try:
            font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 22)
        except:
            font = ImageFont.load_default()
    bbox = draw.textbbox((0, 0), "$", font=font)
    tw = bbox[2] - bbox[0]
    draw.text(((64 - tw) // 2 + 1, 26), "$", fill=(180, 90, 0), font=font)
    draw.text(((64 - tw) // 2, 25), "$", fill=(255, 255, 255), font=font)
    # Green down arrow
    draw.polygon([(44, 46), (56, 46), (50, 52)], fill=(0, 180, 0))
    
    return img.convert('RGB')

def open_browser():
    """Open the tracker in the default browser with friendly URL.
    *.localhost resolves to 127.0.0.1 in all modern browsers (RFC 6761)."""
    import socket
    # Wait for Flask to be ready (up to 5 seconds)
    for _ in range(10):
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            s.settimeout(0.5)
            s.connect(('127.0.0.1', DEFAULT_PORT))
            s.close()
            break
        except (ConnectionRefusedError, socket.timeout, OSError):
            time.sleep(0.5)
    
    url = get_friendly_url()
    webbrowser.open(url)
    logger.info(f"Opened browser: {url}")

def quit_app(icon):
    shutdown_requested.set()
    icon.stop()

def run_with_tray():
    def _open_settings():
        webbrowser.open(get_friendly_url() + '/settings')
    def _import_now():
        threading.Thread(target=lambda: run_order_import(trigger='tray'), daemon=True).start()
    def _open_folder():
        try:
            if sys.platform == 'win32': os.startfile(DATA_DIR)
            elif sys.platform == 'darwin': subprocess.Popen(['open', DATA_DIR])
            else: subprocess.Popen(['xdg-open', DATA_DIR])
        except Exception as e:
            logger.warning(f"Could not open folder: {e}")
    menu = Menu(
        MenuItem('Open Dashboard', lambda: open_browser(), default=True),
        MenuItem('Import Orders Now', lambda: _import_now()),
        MenuItem('Settings', lambda: _open_settings()),
        MenuItem('Open Data Folder', lambda: _open_folder()),
        Menu.SEPARATOR,
        MenuItem('Quit', quit_app)
    )
    icon = Icon("Price Tracker", create_tray_icon(), "Amazon Price Tracker", menu)
    flask_thread = threading.Thread(target=app.run, kwargs={'host': BIND_HOST, 'port': DEFAULT_PORT, 'use_reloader': False, 'threaded': True}, daemon=True)
    flask_thread.start()
    start_background_workers()
    if '--no-browser' not in sys.argv:
        threading.Timer(1.0, open_browser).start()
    logger.info("Running in system tray mode")
    icon.run()

def run_console():
    threading.Thread(target=app.run, kwargs={'host': BIND_HOST, 'port': DEFAULT_PORT, 'use_reloader': False, 'threaded': True}, daemon=True).start()
    threading.Timer(1.0, open_browser).start()
    start_background_workers()
    try:
        while not shutdown_requested.is_set():
            time.sleep(1)
    except KeyboardInterrupt:
        shutdown_requested.set()

def cli_connect_amazon(argv):
    """python amazon_price_tracker.py --connect-amazon [TRACKER_URL KEY]
    Opens a sign-in window on THIS computer. With a URL + key, sends the sign-in to that tracker
    (e.g. the one on your NAS); without, saves it for the tracker in this folder."""
    args = argv[argv.index('--connect-amazon') + 1:]
    url = args[0].rstrip('/') if args else None
    key = args[1] if len(args) > 1 else None
    _safe_print("Opening an Amazon sign-in window... sign in and tick 'Keep me signed in'.")
    state, detail = interactive_amazon_signin(progress=_safe_print)
    if state is None:
        _safe_print("Sign-in not finished (" + detail + "). Nothing changed.")
        return 1
    if not url:
        save_amazon_state(state, detail)
        with get_session() as s:
            st = s.query(Settings).first(); st.amazon_connected = True; st.amazon_auth_state = 'ok'
        _safe_print("Saved. The tracker in this folder will use this sign-in.")
        return 0
    try:
        r = requests.post(url + '/api/amazon/session', json={'state': state, 'user_agent': detail},
                          headers={'X-Tracker-Key': key or ''}, timeout=60)
        data = r.json() if r.headers.get('content-type', '').startswith('application/json') else {}
    except Exception as e:
        _safe_print(f"Couldn't reach the tracker at {url}: {e}")
        return 1
    if r.status_code == 200 and data.get('success'):
        _safe_print("✓ Connected. The tracker is reading your recent orders now. You can close this window.")
        return 0
    _safe_print("✗ " + (data.get('error') or f"Tracker answered HTTP {r.status_code}"))
    return 1

if __name__ == "__main__":
    if '--connect-amazon' in sys.argv:
        sys.exit(cli_connect_amazon(sys.argv))
    if '--enable-startup' in sys.argv:
        # Windows installer: start with Windows from now on (same as Settings > Run at Windows Startup)
        try:
            with get_session() as _s:
                _st = _s.query(Settings).first()
                _st.run_at_startup = True
            _manage_startup_shortcut(True)
        except Exception as e:
            logger.warning(f"Could not enable startup: {e}")
    # Ensure working directory is the EXE/script location (not system32 or wherever Windows launches from)
    if getattr(sys, 'frozen', False):
        os.chdir(os.path.dirname(sys.executable))
    else:
        os.chdir(os.path.dirname(os.path.abspath(__file__)) or os.getcwd())
    
    signal.signal(signal.SIGINT, signal_handler)
    signal.signal(signal.SIGTERM, signal_handler)
    ensure_single_instance()
    os.makedirs(app_path('static', 'screenshots'), exist_ok=True)
    init_db()
    from jinja2 import DictLoader
    app.jinja_env.loader = DictLoader({'layout': LAYOUT_TPL})
    app.jinja_env.globals['app_version'] = APP_VERSION
    
    logger.info("="*50)
    logger.info(f"AMAZON PRICE TRACKER v{APP_VERSION}")
    logger.info(f"  {get_friendly_url()}")
    logger.info(f"  {get_fallback_url()}  (fallback)")
    logger.info("="*50)
    
    if SERVER_MODE:
        logger.info(f"Server mode: listening on {BIND_HOST}:{DEFAULT_PORT}, data in {DATA_DIR}")
        threading.Thread(target=app.run, kwargs={'host': BIND_HOST, 'port': DEFAULT_PORT, 'use_reloader': False, 'threaded': True}, daemon=True).start()
        start_background_workers()
        try:
            while not shutdown_requested.is_set():
                time.sleep(1)
        except KeyboardInterrupt:
            shutdown_requested.set()
    elif TRAY_AVAILABLE:
        run_with_tray()
    else:
        logger.info("Install pystray+pillow for system tray mode")
        run_console()
