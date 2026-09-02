"""Session persistence and recovery tools for Miguel.

Provides cross-session continuity by recording conversation transcripts
to disk and enabling session resume. Mirrors Claudius's session storage
and /resume functionality.

Sessions are stored as JSONL files in agent/sessions/ for both machine
parsing and human readability.
"""

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from miguel.agent.tools.error_utils import safe_tool

SESSIONS_DIR = Path(__file__).parent.parent / "sessions"
SESSIONS_DIR.mkdir(exist_ok=True)

# Disk budget: max 100MB for all sessions; prune oldest when exceeded
MAX_SESSIONS_BYTES = 100 * 1024 * 1024  # 100MB


def _enforce_disk_budget():
    """Prune oldest sessions if total disk usage exceeds budget."""
    try:
        files = sorted(SESSIONS_DIR.glob("*.jsonl"), key=lambda f: f.stat().st_mtime)
        total = sum(f.stat().st_size for f in files)
        while total > MAX_SESSIONS_BYTES and len(files) > 1:
            oldest = files.pop(0)
            total -= oldest.stat().st_size
            oldest.unlink()
    except Exception:
        pass


def _session_path(session_id: str) -> Path:
    """Get the file path for a session transcript."""
    safe_id = "".join(c if c.isalnum() or c in "-_" else "_" for c in session_id)
    return SESSIONS_DIR / f"{safe_id}.jsonl"


def _write_turn(session_id: str, role: str, content: str, metadata: dict = None):
    """Append a turn to the session transcript file. Enforces disk budget."""
    path = _session_path(session_id)
    entry = {
        "role": role,
        "content": content,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }
    if metadata:
        entry["metadata"] = metadata
    with open(path, "a") as f:
        f.write(json.dumps(entry) + "\n")
    _enforce_disk_budget()


def _read_session(session_id: str) -> list[dict]:
    """Read all turns from a session transcript."""
    path = _session_path(session_id)
    if not path.exists():
        return []
    turns = []
    with open(path) as f:
        for line in f:
            line = line.strip()
            if line:
                try:
                    turns.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
    return turns


@safe_tool
def save_session_turn(
    session_id: str,
    role: str,
    content: str,
    tool_names: str = "",
) -> str:
    """Save a conversation turn to the session transcript.

    Called automatically during conversations to build a persistent transcript.

    Args:
        session_id: The current session identifier.
        role: Message role ('user' or 'assistant').
        content: The message content.
        tool_names: Comma-separated list of tools used in this turn.

    Returns:
        Confirmation with turn count.
    """
    metadata = {}
    if tool_names:
        metadata["tools"] = [t.strip() for t in tool_names.split(",")]

    _write_turn(session_id, role, content, metadata)

    turns = _read_session(session_id)
    return f"Saved turn #{len(turns)} to session '{session_id}'."


@safe_tool
def list_sessions(limit: int = 20) -> str:
    """List all saved conversation sessions.

    Shows session IDs, turn counts, and timestamps for past conversations.

    Args:
        limit: Maximum number of sessions to show (default 20).

    Returns:
        Formatted list of sessions sorted by most recent.
    """
    sessions = []
    for path in SESSIONS_DIR.glob("*.jsonl"):
        turns = []
        with open(path) as f:
            for line in f:
                line = line.strip()
                if line:
                    try:
                        turns.append(json.loads(line))
                    except json.JSONDecodeError:
                        continue

        if not turns:
            continue

        first_ts = turns[0].get("timestamp", "unknown")
        last_ts = turns[-1].get("timestamp", "unknown")
        # Get first user message as preview
        preview = ""
        for t in turns:
            if t.get("role") == "user":
                preview = t.get("content", "")[:100]
                break

        sessions.append({
            "id": path.stem,
            "turns": len(turns),
            "started": first_ts[:16] if first_ts != "unknown" else "unknown",
            "last_active": last_ts[:16] if last_ts != "unknown" else "unknown",
            "preview": preview,
            "size_kb": path.stat().st_size / 1024,
        })

    # Sort by last_active descending
    sessions.sort(key=lambda s: s["last_active"], reverse=True)
    sessions = sessions[:limit]

    if not sessions:
        return "No saved sessions found."

    lines = [f"## Saved Sessions ({len(sessions)} found)\n"]
    for s in sessions:
        lines.append(
            f"- **{s['id']}** — {s['turns']} turns, "
            f"last active: {s['last_active']}, "
            f"size: {s['size_kb']:.1f}KB"
        )
        if s["preview"]:
            lines.append(f"  Preview: {s['preview']}")
    return "\n".join(lines)


@safe_tool
def get_session_transcript(
    session_id: str,
    last_n: int = 0,
) -> str:
    """Retrieve the transcript of a saved session.

    Args:
        session_id: The session ID to retrieve.
        last_n: If > 0, only return the last N turns. 0 = all turns.

    Returns:
        The session transcript formatted for reading.
    """
    turns = _read_session(session_id)
    if not turns:
        return f"No transcript found for session '{session_id}'."

    if last_n > 0:
        turns = turns[-last_n:]

    lines = [f"## Session: {session_id} ({len(turns)} turns)\n"]
    for i, turn in enumerate(turns, 1):
        role = turn.get("role", "unknown").upper()
        content = turn.get("content", "")
        ts = turn.get("timestamp", "")[:16]
        tools = turn.get("metadata", {}).get("tools", [])

        content_preview = content[:500] + ("..." if len(content) > 500 else "")
        lines.append(f"**[{i}] {role}** ({ts}):")
        lines.append(content_preview)
        if tools:
            lines.append(f"  Tools: {', '.join(tools)}")
        lines.append("")

    return "\n".join(lines)


@safe_tool
def resume_session_context(session_id: str) -> str:
    """Generate a context summary for resuming a previous session.

    Loads the session transcript and produces a structured summary
    that can be injected as context for a new conversation, enabling
    seamless continuation of past work.

    Args:
        session_id: The session ID to resume from.

    Returns:
        A structured context summary for conversation continuation.
    """
    turns = _read_session(session_id)
    if not turns:
        return f"No session found with ID '{session_id}'."

    user_messages = [t["content"] for t in turns if t.get("role") == "user"]
    assistant_messages = [t["content"] for t in turns if t.get("role") == "assistant"]
    all_tools = set()
    for t in turns:
        for tool in t.get("metadata", {}).get("tools", []):
            all_tools.add(tool)

    first_ts = turns[0].get("timestamp", "unknown")[:16]
    last_ts = turns[-1].get("timestamp", "unknown")[:16]

    lines = [
        f"## Resuming Session: {session_id}",
        f"- **Duration:** {first_ts} to {last_ts}",
        f"- **Turns:** {len(turns)} ({len(user_messages)} user, {len(assistant_messages)} assistant)",
        "",
    ]

    if user_messages:
        lines.append("**User's original request:**")
        lines.append(user_messages[0][:300])
        lines.append("")

    if len(user_messages) > 1:
        lines.append("**Subsequent user messages:**")
        for msg in user_messages[1:5]:
            lines.append(f"- {msg[:150]}")
        lines.append("")

    if all_tools:
        lines.append(f"**Tools used:** {', '.join(sorted(all_tools))}")
        lines.append("")

    # Last assistant message as current state
    if assistant_messages:
        lines.append("**Last assistant response (current state):**")
        lines.append(assistant_messages[-1][:500])
        lines.append("")

    lines.append("---")
    lines.append("Continue from where this session left off.")

    return "\n".join(lines)


@safe_tool
def delete_session(session_id: str) -> str:
    """Delete a saved session transcript.

    Args:
        session_id: The session ID to delete.

    Returns:
        Confirmation of deletion.
    """
    path = _session_path(session_id)
    if not path.exists():
        return f"No session found with ID '{session_id}'."

    turns = _read_session(session_id)
    path.unlink()
    return f"Deleted session '{session_id}' ({len(turns)} turns)."
