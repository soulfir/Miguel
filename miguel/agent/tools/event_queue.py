"""Ephemeral system event queue for Miguel.

Provides a per-session in-memory event queue. Events from cron jobs,
background tasks, heartbeats, and async operations are stored here and
auto-injected into the next user prompt by server.py.

Mirrors OpenClaw's system-events.ts pattern:
- Max 20 events per session (oldest dropped on overflow)
- Events are ephemeral (not persisted to disk)
- Drained on next prompt (one-shot injection)
- Deduplication by event context key
"""

import threading
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Optional

MAX_EVENTS_PER_SESSION = 20

_queues: dict[str, deque] = {}
_lock = threading.Lock()


@dataclass
class SystemEvent:
    """A single system event waiting for injection."""
    event_type: str        # e.g. "cron:completion", "task:completed", "heartbeat:stale_session"
    content: str           # Human-readable event description
    context_key: str = ""  # Dedup key — events with same context_key overwrite each other
    timestamp: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    trusted: bool = True   # Whether this event is from a trusted source


def push_event(
    session_id: str,
    event_type: str,
    content: str,
    context_key: str = "",
) -> None:
    """Push an event into a session's queue.

    Args:
        session_id: The session to push to.
        event_type: Event category (e.g. "cron:completion", "task:completed").
        content: Human-readable description.
        context_key: Optional dedup key. If set, replaces any existing event
            with the same context_key in the queue.
    """
    event = SystemEvent(
        event_type=event_type,
        content=content,
        context_key=context_key,
    )

    with _lock:
        if session_id not in _queues:
            _queues[session_id] = deque(maxlen=MAX_EVENTS_PER_SESSION)

        queue = _queues[session_id]

        # Dedup by context_key if provided
        if context_key:
            _queues[session_id] = deque(
                (e for e in queue if e.context_key != context_key),
                maxlen=MAX_EVENTS_PER_SESSION,
            )
            queue = _queues[session_id]

        queue.append(event)


def drain_events(session_id: str) -> list[SystemEvent]:
    """Drain all pending events for a session.

    Returns all events and clears the queue. Called by server.py
    before each /run to inject events into the prompt.
    """
    with _lock:
        if session_id not in _queues:
            return []
        events = list(_queues[session_id])
        _queues[session_id].clear()
    return events


def format_events_for_prompt(events: list[SystemEvent]) -> str:
    """Format drained events as a prompt prefix.

    Returns a string to prepend to the user's prompt, or empty string
    if no events.
    """
    if not events:
        return ""

    lines = ["[SYSTEM EVENTS — the following occurred since your last response:]"]
    for event in events:
        ts = event.timestamp[:16]  # Trim to minute precision
        lines.append(f"- [{ts}] ({event.event_type}) {event.content}")
    lines.append("[END SYSTEM EVENTS]\n")

    return "\n".join(lines)


def peek_events(session_id: str) -> list[SystemEvent]:
    """Peek at pending events without draining them."""
    with _lock:
        if session_id not in _queues:
            return []
        return list(_queues[session_id])


def get_queue_stats() -> dict:
    """Get stats about all event queues."""
    with _lock:
        return {
            "total_sessions": len(_queues),
            "total_events": sum(len(q) for q in _queues.values()),
            "sessions": {
                sid: len(q) for sid, q in _queues.items() if len(q) > 0
            },
        }
