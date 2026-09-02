"""Context window awareness and auto-compaction tools.

Provides the coordinator with awareness of context consumption and
proactive state-saving when running low. Auto-compaction at 75% is
handled by server.py; these tools let the agent monitor and act earlier.
"""

from miguel.agent.tools.error_utils import safe_tool
from miguel.agent.tools.token_utils import count_tokens, get_effective_limit, get_context_limit

THRESHOLD_WARNING = 0.60
THRESHOLD_HIGH = 0.75
THRESHOLD_CRITICAL = 0.80


def _get_server_context_stats(session_id: str = "") -> dict | None:
    """Query the server's /context_stats endpoint for actual token usage."""
    try:
        import urllib.request
        import json
        url = "http://127.0.0.1:8420/context_stats"
        if session_id:
            url += f"?session_id={session_id}"
        req = urllib.request.Request(url, headers={"Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=3) as resp:
            return json.loads(resp.read())
    except Exception:
        return None


@safe_tool
def check_context(
    conversation_chars: int = 0,
    model_id: str = "",
) -> str:
    """Check context window usage and get recommendations.

    When called with no arguments, auto-detects usage from server-side
    session tracking. When conversation_chars is provided, uses that
    for estimation instead.

    Args:
        conversation_chars: Optional total chars in messages + tool outputs.
            If 0 (default), auto-detects from server-side session data.
        model_id: Model ID to check against. Default: current coordinator model.

    Returns:
        Usage report with status and recommendations.
    """
    effective_limit = get_effective_limit(model_id)

    if conversation_chars > 0:
        estimated_tokens = count_tokens("x" * conversation_chars)  # approximate
    else:
        # Try server-side auto-detection
        stats = _get_server_context_stats()
        if stats and stats.get("estimated_tokens"):
            estimated_tokens = stats["estimated_tokens"]
        else:
            return "Could not auto-detect context usage. Pass conversation_chars for manual estimation."

    usage_pct = estimated_tokens / effective_limit if effective_limit > 0 else 1.0
    remaining = max(0, effective_limit - estimated_tokens)

    status = (
        "COMFORTABLE" if usage_pct < THRESHOLD_WARNING else
        "WARNING" if usage_pct < THRESHOLD_HIGH else
        "HIGH" if usage_pct < THRESHOLD_CRITICAL else
        "CRITICAL"
    )

    lines = [
        f"Context: {usage_pct:.0%} used (~{estimated_tokens:,} / {effective_limit:,} tokens), ~{remaining:,} remaining.",
        f"Status: {status}",
    ]

    if status == "WARNING":
        lines.append("→ Delegate heavy work, be concise, use remember() for intermediate results.")
    elif status == "HIGH":
        lines.append("→ Call compact_conversation() now. Delegate remaining work to sub-agents.")
    elif status == "CRITICAL":
        lines.append("→ Call auto_compact() immediately. Finish primary task only. Skip docs.")

    return "\n".join(lines)


@safe_tool
def auto_compact(
    task_description: str,
    progress_summary: str,
    remaining_work: str,
    key_decisions: str = "",
) -> str:
    """Save current task state to persistent memory for recovery.

    Call when context is running low. Saves structured snapshot so work
    can continue in a new conversation.

    Args:
        task_description: What you're working on.
        progress_summary: What's been completed.
        remaining_work: What still needs doing.
        key_decisions: Important decisions/context to preserve.

    Returns:
        Confirmation with recovery instructions.
    """
    if not task_description.strip() or not progress_summary.strip():
        return "Error: task_description and progress_summary are required."

    from miguel.agent.tools.memory_tools import _get_conn
    from datetime import datetime, timezone

    now = datetime.now(timezone.utc).isoformat()
    parts = [f"TASK: {task_description.strip()}", f"PROGRESS: {progress_summary.strip()}", f"REMAINING: {remaining_work.strip()}"]
    if key_decisions and key_decisions.strip():
        parts.append(f"DECISIONS: {key_decisions.strip()}")
    state = "\n".join(parts)

    conn = _get_conn()
    try:
        existing = conn.execute("SELECT id FROM memories WHERE key = ? AND category = ?", ("compacted_state", "context")).fetchone()
        if existing:
            conn.execute("UPDATE memories SET value = ?, updated_at = ? WHERE id = ?", (state, now, existing["id"]))
        else:
            conn.execute("INSERT INTO memories (key, value, category, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
                         ("compacted_state", state, "context", now, now))
        conn.commit()
    finally:
        conn.close()

    return f"State saved. Recovery: `recall('compacted_state', category='context')`\n```\n{state}\n```"
