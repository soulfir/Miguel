"""Proactive heartbeat system for Miguel.

Modeled on OpenClaw's heartbeat-runner: periodically sends a lightweight
prompt to the agent ("anything to report?"). If the agent responds with
HEARTBEAT_OK, the message is suppressed. Otherwise, the response is
delivered proactively to the user's channel (Telegram, Discord, Slack,
or WebSocket).

Key features (matching OpenClaw):
- Time-interval triggers (default: every 30 minutes)
- Active hours scheduling (only runs during configured hours)
- HEARTBEAT_OK token detection — suppress "all clear" messages
- ACK max chars — short responses after HEARTBEAT_OK are suppressed
- Duplicate suppression — same message not sent twice in 24 hours
- Per-channel delivery — sends via the channel the user last messaged from
- Event-driven wakes — cron/task completions trigger immediate heartbeat
"""

import json
import os
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

HEARTBEAT_CONFIG_PATH = Path(__file__).parent.parent / "heartbeat.json"

HEARTBEAT_OK_TOKEN = "HEARTBEAT_OK"

# Default configuration (mirrors OpenClaw's structure)
_DEFAULT_CONFIG = {
    "enabled": False,                        # Disabled by default — user enables during /setup
    "every_seconds": 1800,                   # 30 minutes (OpenClaw default)
    "active_hours": {"start": 9, "end": 22}, # 9 AM to 10 PM
    "ack_max_chars": 300,                    # Suppress responses shorter than this after HEARTBEAT_OK
    "prompt": (
        "This is an automated heartbeat check. "
        "Review any pending tasks, scheduled jobs, or context from memory. "
        "If nothing needs the user's attention, respond with exactly: HEARTBEAT_OK\n"
        "If there IS something worth reporting (completed tasks, reminders, errors), "
        "write a brief, helpful message for the user."
    ),
    "target": "last",                        # "last" = reply via last-used channel, or specific channel name
    "max_reminders_per_session": 3,          # Don't spam per session
    "duplicate_window_seconds": 86400,       # 24 hours — suppress identical messages
}

# Session tracking
_session_activity: dict[str, float] = {}       # session_id -> last_activity_timestamp
_session_channels: dict[str, dict] = {}        # session_id -> reply_info {type, chat_id/channel_id, ...}
_session_reminders: dict[str, int] = {}        # session_id -> reminder_count
_last_heartbeat_text: dict[str, str] = {}      # session_id -> last message sent
_last_heartbeat_time: dict[str, float] = {}    # session_id -> timestamp of last send
_lock = threading.Lock()
_heartbeat_thread: Optional[threading.Thread] = None
_running = False


def _load_config() -> dict:
    """Load heartbeat configuration, merging defaults with user config."""
    config = _DEFAULT_CONFIG.copy()
    if HEARTBEAT_CONFIG_PATH.exists():
        try:
            user_config = json.loads(HEARTBEAT_CONFIG_PATH.read_text())
            config.update(user_config)
        except (json.JSONDecodeError, OSError):
            pass
    return config


def _is_active_hours(config: dict) -> bool:
    """Check if current time is within active hours."""
    hours = config.get("active_hours", {})
    start = hours.get("start", 0)
    end = hours.get("end", 24)
    current_hour = datetime.now().hour
    return start <= current_hour < end


def _strip_heartbeat_token(text: str, ack_max_chars: int = 300) -> tuple[bool, str]:
    """Strip HEARTBEAT_OK token and decide whether to suppress delivery.

    Returns (should_skip, cleaned_text).
    Mirrors OpenClaw's stripHeartbeatToken logic.
    """
    if not text:
        return True, ""

    # Normalize common formatting around the token
    cleaned = text.strip()
    for prefix in ["**", "*", "`", "<b>", "<strong>"]:
        suffix = prefix.replace("<", "</")
        cleaned = cleaned.replace(f"{prefix}{HEARTBEAT_OK_TOKEN}{suffix}", HEARTBEAT_OK_TOKEN)

    # Check if HEARTBEAT_OK is present
    if HEARTBEAT_OK_TOKEN not in cleaned:
        return False, cleaned  # No token — deliver the message

    # Remove the token
    cleaned = cleaned.replace(HEARTBEAT_OK_TOKEN, "").strip()

    # If remaining text is short enough, suppress delivery
    if len(cleaned) <= ack_max_chars:
        return True, cleaned  # Suppress — just an ACK

    return False, cleaned  # Has substantive content — deliver it


def _is_duplicate(session_id: str, text: str, config: dict) -> bool:
    """Check if this heartbeat message is a duplicate of a recent one."""
    with _lock:
        prev_text = _last_heartbeat_text.get(session_id, "")
        prev_time = _last_heartbeat_time.get(session_id, 0)

    if not prev_text:
        return False

    window = config.get("duplicate_window_seconds", 86400)
    if time.time() - prev_time > window:
        return False

    return text.strip() == prev_text.strip()


def record_activity(session_id: str, reply_info: dict = None):
    """Record session activity and channel context.

    Called by server.py on each turn. Stores both the timestamp
    and the reply context (channel type + IDs) so the heartbeat
    knows how to deliver proactive messages.

    Args:
        session_id: The active session ID.
        reply_info: Channel delivery context, e.g.
            {"type": "telegram", "chat_id": "123456"}
            {"type": "discord", "channel_id": "789"}
            {"type": "slack", "channel_id": "C01234"}
    """
    with _lock:
        _session_activity[session_id] = time.time()
        if reply_info and reply_info.get("type") not in (None, "generic"):
            _session_channels[session_id] = reply_info
            # Reset reminder count on new activity
            _session_reminders[session_id] = 0


def get_session_status(session_id: str) -> dict:
    """Get heartbeat status for a session."""
    with _lock:
        last_activity = _session_activity.get(session_id, 0)
        channel = _session_channels.get(session_id, {})
        reminders = _session_reminders.get(session_id, 0)

    config = _load_config()
    now = time.time()
    idle_seconds = now - last_activity if last_activity > 0 else 0

    return {
        "session_id": session_id,
        "idle_seconds": int(idle_seconds),
        "channel": channel.get("type", "none"),
        "reminders_sent": reminders,
        "last_activity": datetime.fromtimestamp(last_activity, tz=timezone.utc).isoformat() if last_activity else None,
    }


def _send_channel_message(reply_info: dict, text: str):
    """Send a message proactively through a channel.

    Uses the same send functions as server.py's webhook handler.
    """
    import requests

    channel_type = reply_info.get("type", "")

    if channel_type == "telegram":
        chat_id = reply_info.get("chat_id", "")
        token = os.environ.get("TELEGRAM_BOT_TOKEN", "")
        if not token or not chat_id:
            return
        if len(text) > 4096:
            text = text[:4090] + "\n..."
        try:
            requests.post(
                f"https://api.telegram.org/bot{token}/sendMessage",
                json={"chat_id": chat_id, "text": text, "parse_mode": "Markdown"},
                timeout=10,
            )
        except Exception:
            try:
                requests.post(
                    f"https://api.telegram.org/bot{token}/sendMessage",
                    json={"chat_id": chat_id, "text": text},
                    timeout=10,
                )
            except Exception:
                pass

    elif channel_type == "discord":
        channel_id = reply_info.get("channel_id", "")
        token = os.environ.get("DISCORD_BOT_TOKEN", "")
        if not token or not channel_id:
            return
        if len(text) > 2000:
            text = text[:1995] + "\n..."
        try:
            requests.post(
                f"https://discord.com/api/v10/channels/{channel_id}/messages",
                headers={"Authorization": f"Bot {token}", "Content-Type": "application/json"},
                json={"content": text},
                timeout=10,
            )
        except Exception:
            pass

    elif channel_type == "slack":
        channel_id = reply_info.get("channel_id", "")
        token = os.environ.get("SLACK_BOT_TOKEN", "")
        if not token or not channel_id:
            return
        try:
            payload = {"channel": channel_id, "text": text}
            # Reply in thread if thread_ts is available
            thread_ts = reply_info.get("thread_ts")
            if thread_ts:
                payload["thread_ts"] = thread_ts
            requests.post(
                "https://slack.com/api/chat.postMessage",
                headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
                json=payload,
                timeout=10,
            )
        except Exception:
            pass


def _send_ws_message(text: str):
    """Send a heartbeat message to all connected WebSocket clients."""
    try:
        # Import the server's WS connections (runs in same process)
        from miguel.agent.server import _ws_connections
        import asyncio

        for ws_id, ws in list(_ws_connections.items()):
            try:
                # WebSocket send needs to be async — use a new event loop if needed
                loop = asyncio.new_event_loop()
                loop.run_until_complete(
                    ws.send_json({"type": "heartbeat", "content": text})
                )
                loop.close()
            except Exception:
                pass
    except Exception:
        pass


def _run_heartbeat_prompt(config: dict) -> str:
    """Run the heartbeat prompt through the agent and return the response.

    Uses a lightweight agent call (subagent model) to minimize cost.
    """
    try:
        from agno.agent import Agent
        from miguel.agent.config import create_model

        heartbeat_agent = Agent(
            name="HeartbeatChecker",
            model=create_model("subagent"),
            instructions=[
                "You are a heartbeat check agent. Your job is to briefly report "
                "anything that needs the user's attention. Be concise."
            ],
            markdown=True,
        )

        prompt = config.get("prompt", _DEFAULT_CONFIG["prompt"])
        response = heartbeat_agent.run(prompt)
        return response.content if hasattr(response, "content") else str(response)
    except Exception as e:
        return f"HEARTBEAT_OK (check error: {e})"


def _check_and_deliver():
    """Main heartbeat cycle: check sessions, run prompt, deliver if needed."""
    config = _load_config()

    if not config.get("enabled", False):
        return

    if not _is_active_hours(config):
        return

    ack_max_chars = config.get("ack_max_chars", 300)
    max_reminders = config.get("max_reminders_per_session", 3)

    # Get sessions that have channel delivery context
    with _lock:
        channel_sessions = {
            sid: info for sid, info in _session_channels.items()
            if info.get("type") in ("telegram", "discord", "slack")
        }

    if not channel_sessions:
        # Also push to event queue for CLI sessions (passive)
        try:
            from miguel.agent.tools.event_queue import push_event
            push_event("", "heartbeat:check", "Heartbeat ran — no active channel sessions")
        except Exception:
            pass
        return

    # Run the heartbeat prompt once (shared across all sessions)
    response_text = _run_heartbeat_prompt(config)

    # Check if it's just HEARTBEAT_OK
    should_skip, cleaned_text = _strip_heartbeat_token(response_text, ack_max_chars)

    if should_skip:
        # All clear — nothing to deliver
        return

    # Deliver to each session's channel
    for session_id, reply_info in channel_sessions.items():
        reminders = _session_reminders.get(session_id, 0)
        if reminders >= max_reminders:
            continue

        # Duplicate check
        if _is_duplicate(session_id, cleaned_text, config):
            continue

        # Deliver the message
        _send_channel_message(reply_info, cleaned_text)

        # Also push to event queue for context
        try:
            from miguel.agent.tools.event_queue import push_event
            push_event(session_id, "heartbeat:delivered", cleaned_text[:200])
        except Exception:
            pass

        # Track
        with _lock:
            _session_reminders[session_id] = reminders + 1
            _last_heartbeat_text[session_id] = cleaned_text
            _last_heartbeat_time[session_id] = time.time()

    # Also deliver to WebSocket clients
    _send_ws_message(cleaned_text)


def _heartbeat_loop():
    """Background loop that runs heartbeat checks periodically."""
    global _running
    config = _load_config()
    interval = config.get("every_seconds", 1800)

    while _running:
        try:
            _check_and_deliver()
        except Exception:
            pass  # Never crash the heartbeat thread
        time.sleep(interval)


def start_heartbeat():
    """Start the heartbeat background thread."""
    global _heartbeat_thread, _running

    config = _load_config()
    if not config.get("enabled", False):
        return

    if _heartbeat_thread and _heartbeat_thread.is_alive():
        return

    _running = True
    _heartbeat_thread = threading.Thread(target=_heartbeat_loop, daemon=True, name="heartbeat")
    _heartbeat_thread.start()


def stop_heartbeat():
    """Stop the heartbeat background thread."""
    global _running
    _running = False


def request_heartbeat_now(reason: str = "manual", session_id: str = ""):
    """Trigger an immediate heartbeat check (wake handler).

    Called when events occur that might need user attention
    (cron completion, background task done, etc).
    """
    # Run in a separate thread to avoid blocking
    def _run():
        time.sleep(0.25)  # 250ms coalesce window (matches OpenClaw)
        _check_and_deliver()

    threading.Thread(target=_run, daemon=True).start()
