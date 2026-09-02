"""AI-driven browser automation tools for Miguel.

Generic browser tools that let the AI read a page's accessibility tree
and interact with elements by their semantic meaning — no hardcoded CSS
selectors. This is the approach used by OpenClaw and browser-use:

  1. web_open(url) → navigate and get accessibility snapshot
  2. AI reads snapshot, understands the page structure
  3. web_click("Log In") / web_type("Username", text) → interact by meaning
  4. AI reads updated snapshot → repeat

Works with any website. Session cookies persist per session_name so login
states survive across calls and container restarts.
"""

import os
import random
from pathlib import Path

from miguel.agent.tools.browser_utils import (
    AGENT_DIR,
    SCREENSHOT_DIR,
    launch_stealth_browser,
    random_delay,
    safe_close,
)
from miguel.agent.tools.error_utils import safe_tool

# --- Persistent browser state (survives across tool calls) ---

_state = {
    "pw": None,
    "browser": None,
    "context": None,
    "page": None,
    "session_name": None,
}


def _get_session_path(name: str) -> Path:
    """Return the session file path for a given session name."""
    return AGENT_DIR / f"{name}_session.json"


def _ensure_browser(session_name: str = "default"):
    """Get or create a persistent browser page."""
    # If switching sessions, close the current one first
    if _state["page"] and _state["session_name"] != session_name:
        _close_current()

    # Reuse existing page if still open
    if _state["page"] and not _state["page"].is_closed():
        return _state["page"]

    # Launch fresh browser with saved session cookies
    session_path = _get_session_path(session_name)
    pw, browser, context = launch_stealth_browser(session_path=session_path)
    page = context.new_page()

    _state["pw"] = pw
    _state["browser"] = browser
    _state["context"] = context
    _state["page"] = page
    _state["session_name"] = session_name

    return page


def _close_current(save: bool = True):
    """Close current browser, optionally saving session cookies."""
    if save and _state["context"] and _state["session_name"]:
        try:
            path = _get_session_path(_state["session_name"])
            _state["context"].storage_state(path=str(path))
        except Exception:
            pass

    if _state["pw"] and _state["browser"]:
        safe_close(_state["pw"], _state["browser"])

    for key in _state:
        _state[key] = None


def _get_snapshot(page, max_length: int = 10000) -> str:
    """Get the page's accessibility tree as a YAML snapshot."""
    try:
        snapshot = page.locator("body").aria_snapshot()
        if len(snapshot) > max_length:
            snapshot = snapshot[:max_length] + "\n... (truncated)"
        return snapshot
    except Exception as e:
        return f"(snapshot unavailable: {e})"


def _find_and_click(page, text: str, element_type: str = "") -> bool:
    """Find and click an element by accessible name/text."""
    locators = []

    if element_type:
        locators.append(page.get_by_role(element_type, name=text))

    # Try common interactive roles
    for role in ["button", "link", "tab", "menuitem", "checkbox", "radio"]:
        if role != element_type:
            locators.append(page.get_by_role(role, name=text))

    # Fallback: visible text match
    locators.append(page.get_by_text(text, exact=False))

    for loc in locators:
        try:
            if loc.first.is_visible(timeout=2000):
                random_delay(0.3, 0.8)
                loc.first.click()
                return True
        except Exception:
            continue

    return False


def _find_and_type(page, field: str, text: str) -> bool:
    """Find a form field and type into it by label/placeholder/role."""
    locators = [
        page.get_by_label(field),
        page.get_by_placeholder(field),
        page.get_by_role("textbox", name=field),
        page.get_by_role("searchbox", name=field),
        page.get_by_role("combobox", name=field),
    ]

    for loc in locators:
        try:
            if loc.first.is_visible(timeout=2000):
                random_delay(0.3, 0.7)
                loc.first.click()
                loc.first.fill("")
                random_delay(0.2, 0.5)
                loc.first.type(text, delay=random.randint(30, 80))
                return True
        except Exception:
            continue

    return False


# --- Public tools ---


@safe_tool
def web_open(url: str, session_name: str = "default") -> str:
    """Navigate to a URL in a stealth browser and return the page snapshot.

    Opens a headless Chromium browser with anti-detection measures.
    The snapshot shows the page's accessibility tree — all interactive
    elements (buttons, links, inputs, headings) in a structured format.
    Use it to understand the page and decide what to click or type next.

    Session cookies persist per session_name, so you can maintain separate
    login states for different websites (e.g. 'reddit', 'hackernews').

    Args:
        url: The URL to navigate to.
        session_name: Name for this browser session (e.g. 'reddit'). Cookies
                      are persisted per session name across calls.
    """
    from playwright.sync_api import sync_playwright  # noqa: F401

    page = _ensure_browser(session_name)
    page.goto(url, wait_until="domcontentloaded", timeout=30000)
    random_delay(2, 4)

    return (
        f"**Page:** {page.title()}\n"
        f"**URL:** {page.url}\n\n"
        f"**Accessibility tree:**\n```\n{_get_snapshot(page)}\n```"
    )


@safe_tool
def web_snapshot() -> str:
    """Return the current page's accessibility tree snapshot.

    Shows all interactive elements (buttons, links, inputs, headings, etc.)
    in a structured YAML format. Use this to understand what's on the page
    before deciding what to click or type.

    Call this after actions to see the updated page state.
    """
    if not _state["page"] or _state["page"].is_closed():
        return "Error: No browser is open. Use web_open(url) first."

    page = _state["page"]
    return (
        f"**Page:** {page.title()}\n"
        f"**URL:** {page.url}\n\n"
        f"**Accessibility tree:**\n```\n{_get_snapshot(page)}\n```"
    )


@safe_tool
def web_click(text: str, element_type: str = "") -> str:
    """Click an element on the current page by its visible text or label.

    Finds the element using its accessible name, text content, or label.
    Works with buttons, links, tabs, checkboxes, menu items, etc.

    After clicking, returns the updated page snapshot so you can see
    what changed (new page, modal, form state, etc.).

    Args:
        text: The visible text or label of the element to click
              (e.g. 'Log In', 'Submit', 'Post', 'Next', 'Sign Up').
        element_type: Optional type hint to disambiguate — 'button', 'link',
                      'tab', 'checkbox', 'menuitem', etc. Use when multiple
                      elements share the same text.
    """
    if not _state["page"] or _state["page"].is_closed():
        return "Error: No browser is open. Use web_open(url) first."

    page = _state["page"]

    if _find_and_click(page, text, element_type):
        random_delay(1, 3)
        return (
            f"Clicked '{text}'.\n\n"
            f"**Page:** {page.title()}\n"
            f"**URL:** {page.url}\n\n"
            f"**Accessibility tree:**\n```\n{_get_snapshot(page)}\n```"
        )
    else:
        return (
            f"Could not find '{text}' on the page.\n\n"
            f"**Current page snapshot:**\n```\n{_get_snapshot(page)}\n```"
        )


@safe_tool
def web_type(field_description: str, text: str = "", from_env: str = "") -> str:
    """Type text into a form field on the current page.

    Finds the field by its label, placeholder, or accessible name.
    For sensitive data like passwords, use from_env to read from an
    environment variable so the value never appears in the conversation.

    Args:
        field_description: How the field is labeled on the page
                          (e.g. 'Username', 'Password', 'Title', 'Search').
        text: The text to type into the field.
        from_env: Environment variable name to read the text from instead
                  (e.g. 'REDDIT_PASSWORD'). When set, text is ignored and
                  the value is never shown in output.
    """
    if not _state["page"] or _state["page"].is_closed():
        return "Error: No browser is open. Use web_open(url) first."

    actual_text = text
    if from_env:
        actual_text = os.environ.get(from_env, "")
        if not actual_text:
            return f"Error: Environment variable '{from_env}' is not set or empty."

    if not actual_text:
        return "Error: No text provided. Set either 'text' or 'from_env'."

    page = _state["page"]

    if _find_and_type(page, field_description, actual_text):
        display = "(from env)" if from_env else repr(actual_text[:50])
        return f"Typed {display} into '{field_description}'."
    else:
        return (
            f"Could not find field '{field_description}' on the page.\n\n"
            f"**Current page snapshot:**\n```\n{_get_snapshot(page)}\n```"
        )


@safe_tool
def web_screenshot(name: str = "page") -> str:
    """Take a screenshot of the current page for visual debugging.

    Saved to user_files/{name}.png. Useful when the accessibility snapshot
    doesn't give enough information about the page layout.

    Args:
        name: Filename for the screenshot (without extension).
    """
    if not _state["page"] or _state["page"].is_closed():
        return "Error: No browser is open. Use web_open(url) first."

    path = SCREENSHOT_DIR / f"{name}.png"
    try:
        _state["page"].screenshot(path=str(path))
        return f"Screenshot saved to user_files/{name}.png"
    except Exception as e:
        return f"Error taking screenshot: {e}"


@safe_tool
def web_close(save_session: bool = True) -> str:
    """Close the current browser and optionally save session cookies.

    Always call this when done with browser automation to free resources.
    Session cookies are saved automatically so future web_open() calls
    with the same session_name will restore the login state.

    Args:
        save_session: Whether to save cookies for reuse. Default: True.
    """
    if not _state["page"]:
        return "No browser is open."

    session_name = _state["session_name"]
    _close_current(save=save_session)

    msg = "saved" if save_session else "discarded"
    return f"Browser closed. Session '{session_name}' {msg}."
