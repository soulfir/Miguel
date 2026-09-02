"""Cron/scheduled task tools for Miguel.

Schedule recurring agent tasks using cron syntax. Persists schedules
to SQLite and runs them via a background scheduler thread.
Mirrors OpenClaw's cron-tool.
"""

import json
import sqlite3
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from miguel.agent.tools.error_utils import safe_tool

CRON_DB = Path(__file__).parent.parent / "cron.db"


def _get_cron_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(str(CRON_DB))
    conn.row_factory = sqlite3.Row
    conn.execute("""
        CREATE TABLE IF NOT EXISTS schedules (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL UNIQUE,
            cron_expr TEXT NOT NULL,
            prompt TEXT NOT NULL,
            agent_role TEXT DEFAULT 'Scheduled task runner',
            enabled INTEGER DEFAULT 1,
            last_run TEXT,
            next_run TEXT,
            run_count INTEGER DEFAULT 0,
            created_at TEXT NOT NULL
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS cron_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            schedule_name TEXT NOT NULL,
            status TEXT NOT NULL,
            output TEXT,
            created_at TEXT NOT NULL
        )
    """)
    conn.commit()
    return conn


def _parse_simple_cron(cron_expr: str) -> dict:
    """Parse a simplified cron expression.

    Supports: 'every Nm' (minutes), 'every Nh' (hours), 'daily HH:MM',
    'hourly', 'weekly DAY HH:MM'
    """
    expr = cron_expr.strip().lower()
    result = {"type": "unknown", "interval_seconds": 0}

    if expr.startswith("every "):
        val = expr[6:].strip()
        if val.endswith("m"):
            minutes = int(val[:-1])
            result = {"type": "interval", "interval_seconds": minutes * 60}
        elif val.endswith("h"):
            hours = int(val[:-1])
            result = {"type": "interval", "interval_seconds": hours * 3600}
        elif val.endswith("s"):
            seconds = int(val[:-1])
            result = {"type": "interval", "interval_seconds": seconds}
    elif expr == "hourly":
        result = {"type": "interval", "interval_seconds": 3600}
    elif expr.startswith("daily"):
        result = {"type": "daily", "time": expr.replace("daily", "").strip() or "09:00"}
    elif expr == "weekly":
        result = {"type": "weekly", "day": "monday", "time": "09:00"}

    return result


@safe_tool
def schedule_task(
    name: str,
    cron_expr: str,
    prompt: str,
    agent_role: str = "Scheduled task runner",
) -> str:
    """Schedule a recurring agent task.

    Args:
        name: Unique name for the schedule.
        cron_expr: Schedule expression. Supported formats:
            - 'every 5m' — every 5 minutes
            - 'every 2h' — every 2 hours
            - 'hourly' — every hour
            - 'daily 09:00' — daily at 9 AM
        prompt: What the agent should do each time.
        agent_role: Role description for the agent.

    Returns:
        Confirmation with schedule details.
    """
    parsed = _parse_simple_cron(cron_expr)
    if parsed["type"] == "unknown":
        return f"Invalid cron expression: '{cron_expr}'. Use 'every Nm', 'every Nh', 'hourly', or 'daily HH:MM'."

    now = datetime.now(timezone.utc).isoformat()
    conn = _get_cron_conn()
    try:
        # Upsert
        existing = conn.execute("SELECT id FROM schedules WHERE name = ?", (name,)).fetchone()
        if existing:
            conn.execute(
                "UPDATE schedules SET cron_expr = ?, prompt = ?, agent_role = ?, enabled = 1 WHERE name = ?",
                (cron_expr, prompt, agent_role, name),
            )
            action = "Updated"
        else:
            conn.execute(
                "INSERT INTO schedules (name, cron_expr, prompt, agent_role, created_at) VALUES (?, ?, ?, ?, ?)",
                (name, cron_expr, prompt, agent_role, now),
            )
            action = "Created"
        conn.commit()

        return f"{action} schedule '{name}': {cron_expr}\nPrompt: {prompt[:200]}"
    finally:
        conn.close()


@safe_tool
def list_schedules() -> str:
    """List all scheduled tasks.

    Returns:
        Formatted list of schedules.
    """
    conn = _get_cron_conn()
    try:
        rows = conn.execute("SELECT * FROM schedules ORDER BY name").fetchall()
        if not rows:
            return "No scheduled tasks."

        lines = [f"## Scheduled Tasks ({len(rows)})\n"]
        for r in rows:
            status = "ENABLED" if r["enabled"] else "DISABLED"
            lines.append(
                f"- **{r['name']}** [{status}] — `{r['cron_expr']}`\n"
                f"  Prompt: {r['prompt'][:100]}...\n"
                f"  Runs: {r['run_count']}, Last: {(r['last_run'] or 'never')[:16]}"
            )
        return "\n".join(lines)
    finally:
        conn.close()


@safe_tool
def remove_schedule(name: str) -> str:
    """Remove a scheduled task.

    Args:
        name: Name of the schedule to remove.

    Returns:
        Confirmation.
    """
    conn = _get_cron_conn()
    try:
        result = conn.execute("DELETE FROM schedules WHERE name = ?", (name,))
        conn.commit()
        if result.rowcount > 0:
            return f"Removed schedule '{name}'."
        return f"No schedule found with name '{name}'."
    finally:
        conn.close()


@safe_tool
def toggle_schedule(name: str) -> str:
    """Enable or disable a scheduled task.

    Args:
        name: Name of the schedule to toggle.

    Returns:
        New status.
    """
    conn = _get_cron_conn()
    try:
        row = conn.execute("SELECT enabled FROM schedules WHERE name = ?", (name,)).fetchone()
        if not row:
            return f"No schedule found with name '{name}'."

        new_state = 0 if row["enabled"] else 1
        conn.execute("UPDATE schedules SET enabled = ? WHERE name = ?", (new_state, name))
        conn.commit()
        return f"Schedule '{name}' is now {'enabled' if new_state else 'disabled'}."
    finally:
        conn.close()


@safe_tool
def get_cron_log(name: str = "", limit: int = 10) -> str:
    """Get execution log for scheduled tasks.

    Args:
        name: Optional schedule name to filter by.
        limit: Maximum entries to show.

    Returns:
        Execution log.
    """
    conn = _get_cron_conn()
    try:
        if name:
            rows = conn.execute(
                "SELECT * FROM cron_log WHERE schedule_name = ? ORDER BY created_at DESC LIMIT ?",
                (name, limit),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM cron_log ORDER BY created_at DESC LIMIT ?",
                (limit,),
            ).fetchall()

        if not rows:
            return "No cron execution history."

        lines = ["## Cron Execution Log\n"]
        for r in rows:
            output = (r["output"] or "")[:200]
            lines.append(f"- [{r['status']}] **{r['schedule_name']}** at {r['created_at'][:16]}")
            if output:
                lines.append(f"  Output: {output}")
        return "\n".join(lines)
    finally:
        conn.close()
