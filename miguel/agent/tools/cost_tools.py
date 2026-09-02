"""Cost tracking tools for Miguel.

Tracks token usage and estimated costs per conversation turn and session.
Mirrors Claudius's cost-tracker for budget awareness.
"""

import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from miguel.agent.tools.error_utils import safe_tool

COST_DB = Path(__file__).parent.parent / "cost.db"

# Pricing per 1M tokens (USD) — updated as of 2026-04
MODEL_PRICING = {
    # Anthropic Claude
    "claude-opus-4-6":              {"input": 15.00, "output": 75.00, "cache_read": 1.50},
    "claude-sonnet-4-6":            {"input": 3.00,  "output": 15.00, "cache_read": 0.30},
    "claude-haiku-4-5-20251001":    {"input": 0.80,  "output": 4.00,  "cache_read": 0.08},
    # DeepSeek
    "deepseek-chat":                {"input": 0.27,  "output": 1.10,  "cache_read": 0.07},
    # Google Gemini
    "gemini-2.5-flash-preview-05-20": {"input": 0.15, "output": 0.60, "cache_read": 0.04},
    # Groq
    "llama-3.3-70b-versatile":      {"input": 0.59,  "output": 0.79,  "cache_read": 0.59},
    # Default fallback
    "default":                      {"input": 3.00,  "output": 15.00, "cache_read": 0.30},
}


def _get_cost_conn() -> sqlite3.Connection:
    """Get connection to the cost tracking database."""
    conn = sqlite3.connect(str(COST_DB))
    conn.row_factory = sqlite3.Row
    conn.execute("""
        CREATE TABLE IF NOT EXISTS usage_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id TEXT NOT NULL,
            model_id TEXT NOT NULL,
            input_tokens INTEGER DEFAULT 0,
            output_tokens INTEGER DEFAULT 0,
            cache_read_tokens INTEGER DEFAULT 0,
            cost_usd REAL DEFAULT 0.0,
            created_at TEXT NOT NULL
        )
    """)
    conn.execute("""
        CREATE INDEX IF NOT EXISTS idx_usage_session ON usage_log(session_id)
    """)
    conn.commit()
    return conn


def _calculate_cost(model_id: str, input_tokens: int, output_tokens: int, cache_read_tokens: int = 0) -> float:
    """Calculate cost in USD for a given token usage."""
    pricing = MODEL_PRICING.get(model_id, MODEL_PRICING["default"])
    cost = (
        (input_tokens / 1_000_000) * pricing["input"]
        + (output_tokens / 1_000_000) * pricing["output"]
        + (cache_read_tokens / 1_000_000) * pricing["cache_read"]
    )
    return round(cost, 6)


@safe_tool
def log_usage(
    session_id: str,
    model_id: str,
    input_tokens: int,
    output_tokens: int,
    cache_read_tokens: int = 0,
) -> str:
    """Log token usage for a conversation turn.

    Call after each LLM response to track costs. Token counts can be
    extracted from Agno's run events.

    Args:
        session_id: The current session identifier.
        model_id: The model used for this turn.
        input_tokens: Number of input tokens consumed.
        output_tokens: Number of output tokens generated.
        cache_read_tokens: Number of tokens served from cache.

    Returns:
        Cost for this turn and running session total.
    """
    cost = _calculate_cost(model_id, input_tokens, output_tokens, cache_read_tokens)
    now = datetime.now(timezone.utc).isoformat()

    conn = _get_cost_conn()
    try:
        conn.execute(
            "INSERT INTO usage_log (session_id, model_id, input_tokens, output_tokens, cache_read_tokens, cost_usd, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (session_id, model_id, input_tokens, output_tokens, cache_read_tokens, cost, now),
        )
        conn.commit()

        # Get session totals
        row = conn.execute(
            "SELECT SUM(input_tokens) as total_in, SUM(output_tokens) as total_out, "
            "SUM(cache_read_tokens) as total_cache, SUM(cost_usd) as total_cost, COUNT(*) as turns "
            "FROM usage_log WHERE session_id = ?",
            (session_id,),
        ).fetchone()

        return (
            f"Turn cost: ${cost:.4f} ({input_tokens:,} in / {output_tokens:,} out)\n"
            f"Session total: ${row['total_cost']:.4f} over {row['turns']} turns "
            f"({row['total_in']:,} in / {row['total_out']:,} out)"
        )
    finally:
        conn.close()


@safe_tool
def check_cost(session_id: Optional[str] = None) -> str:
    """Check current cost and token usage.

    Args:
        session_id: Optional session ID. If omitted, shows all-time stats.

    Returns:
        Cost breakdown with totals and per-model usage.
    """
    conn = _get_cost_conn()
    try:
        if session_id:
            rows = conn.execute(
                "SELECT model_id, SUM(input_tokens) as total_in, SUM(output_tokens) as total_out, "
                "SUM(cache_read_tokens) as total_cache, SUM(cost_usd) as total_cost, COUNT(*) as turns "
                "FROM usage_log WHERE session_id = ? GROUP BY model_id",
                (session_id,),
            ).fetchall()
            header = f"## Cost Report — Session: {session_id}"
        else:
            rows = conn.execute(
                "SELECT model_id, SUM(input_tokens) as total_in, SUM(output_tokens) as total_out, "
                "SUM(cache_read_tokens) as total_cache, SUM(cost_usd) as total_cost, COUNT(*) as turns "
                "FROM usage_log GROUP BY model_id"
            ).fetchall()
            header = "## Cost Report — All Time"

        if not rows:
            return "No usage data recorded yet."

        grand_total = sum(r["total_cost"] for r in rows)
        grand_turns = sum(r["turns"] for r in rows)
        grand_in = sum(r["total_in"] for r in rows)
        grand_out = sum(r["total_out"] for r in rows)

        lines = [
            header,
            f"- **Total cost:** ${grand_total:.4f}",
            f"- **Total turns:** {grand_turns}",
            f"- **Total tokens:** {grand_in:,} input / {grand_out:,} output",
            "",
            "**Per-model breakdown:**",
        ]

        for r in rows:
            lines.append(
                f"- **{r['model_id']}**: ${r['total_cost']:.4f} "
                f"({r['turns']} turns, {r['total_in']:,} in / {r['total_out']:,} out)"
            )

        return "\n".join(lines)
    finally:
        conn.close()


@safe_tool
def get_cost_summary(days: int = 7) -> str:
    """Get a cost summary for a recent time period.

    Args:
        days: Number of days to look back (default 7).

    Returns:
        Daily cost breakdown for the specified period.
    """
    conn = _get_cost_conn()
    try:
        rows = conn.execute(
            "SELECT DATE(created_at) as day, SUM(cost_usd) as cost, "
            "SUM(input_tokens) as inp, SUM(output_tokens) as outp, COUNT(*) as turns "
            "FROM usage_log WHERE created_at >= datetime('now', ?) "
            "GROUP BY DATE(created_at) ORDER BY day DESC",
            (f"-{days} days",),
        ).fetchall()

        if not rows:
            return f"No usage in the last {days} days."

        total = sum(r["cost"] for r in rows)
        lines = [
            f"## Cost Summary — Last {days} Days",
            f"**Total: ${total:.4f}**\n",
        ]

        for r in rows:
            lines.append(f"- **{r['day']}**: ${r['cost']:.4f} ({r['turns']} turns, {r['inp']:,} in / {r['outp']:,} out)")

        return "\n".join(lines)
    finally:
        conn.close()
