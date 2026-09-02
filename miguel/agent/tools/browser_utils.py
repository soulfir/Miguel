"""Generic browser automation utilities for Miguel.

Provides a stealth headless Chromium browser (via Playwright) with
anti-detection measures and session persistence. Used by browser_tools.py
to give the AI direct control over web browsing.

Follows the same shared-utility pattern as error_utils.py.
"""

import os
import random
import time
from pathlib import Path
from typing import Optional

# --- Constants ---

AGENT_DIR = Path(__file__).parent.parent
SCREENSHOT_DIR = Path(os.environ.get("USER_FILES_DIR", "/app/user_files"))

# Realistic Chrome/Windows User-Agent
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)

# JavaScript injected into every page to hide automation signals
STEALTH_JS = """
Object.defineProperty(navigator, 'webdriver', { get: () => undefined });
Object.defineProperty(navigator, 'plugins', {
    get: () => [1, 2, 3, 4, 5]
});
Object.defineProperty(navigator, 'languages', {
    get: () => ['en-US', 'en']
});
if (!window.chrome) window.chrome = {};
if (!window.chrome.runtime) window.chrome.runtime = {};
"""


# --- Utility functions ---


def random_delay(min_s: float = 0.5, max_s: float = 2.0) -> None:
    """Sleep a random duration to mimic human behavior."""
    time.sleep(random.uniform(min_s, max_s))


def safe_close(pw, browser) -> None:
    """Safely close browser and Playwright."""
    try:
        browser.close()
    except Exception:
        pass
    try:
        pw.stop()
    except Exception:
        pass


# --- Browser lifecycle ---


def launch_stealth_browser(session_path: Optional[Path] = None):
    """Launch headless Chromium with anti-detection measures.

    Args:
        session_path: Path to a session state JSON file. If it exists,
                      cookies/localStorage are restored from it.

    Returns:
        Tuple of (playwright_instance, browser, browser_context).
    """
    from playwright.sync_api import sync_playwright

    pw = sync_playwright().start()
    browser = pw.chromium.launch(
        headless=True,
        args=[
            "--disable-blink-features=AutomationControlled",
            "--disable-dev-shm-usage",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-extensions",
            "--disable-infobars",
        ],
    )

    ctx_opts = {
        "user_agent": USER_AGENT,
        "viewport": {"width": 1920, "height": 1080},
        "locale": "en-US",
        "timezone_id": "America/New_York",
    }
    if session_path and Path(session_path).exists():
        try:
            ctx_opts["storage_state"] = str(session_path)
        except Exception:
            pass

    context = browser.new_context(**ctx_opts)
    context.add_init_script(STEALTH_JS)
    return pw, browser, context
