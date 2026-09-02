"""Context compression engine for Miguel.

Provides multi-level conversation compaction inspired by Claudius and OpenClaw:
  - snip:  Strip tool call details from old messages (lightweight, ~20% savings)
  - micro: LLM-summarize oldest 30% of conversation (moderate, ~40% savings)
  - full:  LLM-summarize entire conversation into structured state (aggressive, ~70% savings)

Auto-triggered by server.py at 75% context, or manually by the coordinator.
Storage: SQLite database for turn tracking and compaction history.
"""

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from miguel.agent.tools.error_utils import safe_tool
from miguel.agent.tools.token_utils import count_tokens

COMPACT_DB = Path(__file__).parent.parent / "compact.db"


def _get_compact_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(str(COMPACT_DB))
    conn.row_factory = sqlite3.Row
    conn.execute("""
        CREATE TABLE IF NOT EXISTS compaction_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id TEXT NOT NULL,
            level TEXT NOT NULL DEFAULT 'snip',
            original_tokens_est INTEGER,
            compacted_tokens_est INTEGER,
            summary TEXT NOT NULL,
            created_at TEXT NOT NULL
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS session_turns (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id TEXT NOT NULL,
            role TEXT NOT NULL,
            content TEXT NOT NULL,
            tool_calls TEXT,
            token_est INTEGER DEFAULT 0,
            created_at TEXT NOT NULL
        )
    """)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_turns_session ON session_turns(session_id)")
    conn.commit()
    return conn


def _llm_summarize(text: str, instruction: str) -> str:
    """Use a cheap LLM call to summarize text. Falls back to truncation if unavailable."""
    try:
        from agno.agent import Agent
        from miguel.agent.config import create_model

        summarizer = Agent(
            name="Summarizer",
            model=create_model("subagent"),
            instructions=[instruction],
            markdown=True,
        )
        response = summarizer.run(text)
        return response.content if hasattr(response, "content") else str(response)
    except Exception:
        # Fallback: extract key sentences (first + last from each role block)
        lines = text.split("\n")
        if len(lines) <= 10:
            return text
        kept = lines[:3] + ["...(summarized)..."] + lines[-3:]
        return "\n".join(kept)


def _sanitize_secrets(text: str) -> str:
    """Remove sensitive tokens from text before storing compacted summaries.

    Redacts: API keys, Bearer tokens, passwords in URLs, base64 credentials.
    """
    import re

    # Anthropic API keys: sk-ant-...
    text = re.sub(r"sk-ant-[a-zA-Z0-9_-]{20,}", "[REDACTED_API_KEY]", text)
    # OpenAI API keys: sk-...
    text = re.sub(r"sk-[a-zA-Z0-9]{20,}", "[REDACTED_API_KEY]", text)
    # Generic Bearer tokens
    text = re.sub(r"Bearer\s+[a-zA-Z0-9._-]{20,}", "Bearer [REDACTED]", text)
    # Passwords in URLs: https://user:password@host
    text = re.sub(r"(https?://[^:]+:)[^@]+(@)", r"\1[REDACTED]\2", text)
    # AWS keys
    text = re.sub(r"AKIA[A-Z0-9]{16}", "[REDACTED_AWS_KEY]", text)
    # Generic long hex/base64 tokens (40+ chars of hex)
    text = re.sub(r"['\"][a-f0-9]{40,}['\"]", '"[REDACTED_TOKEN]"', text)

    return text


def _collapse_patterns(content: str) -> str:
    """Collapse specific verbose patterns before compaction.

    Mirrors Claudius's context collapse — compresses known verbose
    patterns (bash outputs, search results, file reads) into compact
    summaries while preserving key information.
    """
    import re

    original_len = len(content)
    collapsed = content

    # Collapse long bash/shell output blocks (```...``` with >10 lines)
    def _collapse_code_block(match):
        block = match.group(0)
        lines = block.split("\n")
        if len(lines) <= 10:
            return block
        first_3 = "\n".join(lines[1:4])
        last_2 = "\n".join(lines[-3:-1])
        return f"```\n{first_3}\n... ({len(lines) - 6} lines collapsed) ...\n{last_2}\n```"

    collapsed = re.sub(r"```[\s\S]{500,}?```", _collapse_code_block, collapsed)

    # Collapse repeated search results (numbered lists with URLs)
    def _collapse_search(match):
        block = match.group(0)
        results = re.findall(r"\d+\.\s+\*\*(.+?)\*\*", block)
        if len(results) <= 3:
            return block
        titles = ", ".join(results[:5])
        return f"[Search: {len(results)} results — {titles}...]"

    collapsed = re.sub(
        r"(?:## Search results.+?\n\n)(?:\d+\.\s+\*\*.+?\n.+?\n.+?\n\n){4,}",
        _collapse_search,
        collapsed,
    )

    # Collapse large file read outputs (>500 chars of continuous text after "Read file" header)
    collapsed = re.sub(
        r"(Read .+?\.\w+ \(\d+ lines\).*?\n)(.{500,})",
        lambda m: m.group(1) + m.group(2)[:200] + f"\n... ({len(m.group(2))} chars collapsed)",
        collapsed,
    )

    return collapsed


def _snip_compact(turns: list[dict]) -> tuple[list[dict], int]:
    """Level 1: Strip tool call details from old messages.

    Keeps tool name and first line of result, removes verbose output.
    Returns (modified_turns, tokens_saved).
    """
    saved = 0
    result = []
    for turn in turns:
        content = turn["content"]
        tool_calls = turn.get("tool_calls", "")

        # Apply pattern collapse first (bash outputs, search results, file reads)
        if len(content) > 300:
            original_len = len(content)
            content = _collapse_patterns(content)
            if len(content) < original_len:
                saved += count_tokens("x" * (original_len - len(content)))

        # Strip verbose tool outputs (keep first 100 chars)
        if turn["role"] == "assistant" and len(content) > 500:
            original_tokens = count_tokens(content)
            # Keep first paragraph and last paragraph
            paragraphs = content.split("\n\n")
            if len(paragraphs) > 3:
                content = paragraphs[0] + "\n\n...(snipped)...\n\n" + paragraphs[-1]
            new_tokens = count_tokens(content)
            saved += original_tokens - new_tokens

        result.append({**turn, "content": content, "tool_calls": ""})
    return result, saved


def _micro_compact(turns: list[dict], keep_recent: int = 6) -> tuple[str, int]:
    """Level 2: LLM-summarize oldest portion, keep recent turns verbatim.

    Returns (summary_text, original_tokens_of_old_portion).
    """
    if len(turns) <= keep_recent:
        return "", 0

    old_turns = turns[:-keep_recent]
    original_tokens = sum(count_tokens(t["content"]) for t in old_turns)

    # Build conversation text for summarization
    conversation_parts = []
    for turn in old_turns:
        role = turn["role"].upper()
        content = turn["content"][:1000]  # Cap per-turn to prevent explosion
        conversation_parts.append(f"[{role}]: {content}")

    conversation_text = "\n\n".join(conversation_parts)

    summary = _llm_summarize(
        conversation_text,
        (
            "Summarize this conversation excerpt into a concise paragraph. "
            "Preserve ALL identifiers exactly as written: file paths, capability IDs (cap-XXX), "
            "function names, URLs, version numbers, variable names. "
            "Focus on: what was discussed, key decisions made, any pending tasks. "
            "Be concise but don't lose important context."
        ),
    )

    return summary, original_tokens


def _full_compact(turns: list[dict]) -> tuple[str, int]:
    """Level 3: Summarize entire conversation into structured state.

    Returns (structured_summary, original_total_tokens).
    """
    original_tokens = sum(count_tokens(t["content"]) for t in turns)

    # Build full conversation, chunked if too large
    MAX_CHUNK_CHARS = 12000
    chunks = []
    current_chunk = []
    current_size = 0

    for turn in turns:
        content = turn["content"][:1500]
        entry = f"[{turn['role'].upper()}]: {content}"
        entry_size = len(entry)

        if current_size + entry_size > MAX_CHUNK_CHARS and current_chunk:
            chunks.append("\n\n".join(current_chunk))
            current_chunk = [entry]
            current_size = entry_size
        else:
            current_chunk.append(entry)
            current_size += entry_size

    if current_chunk:
        chunks.append("\n\n".join(current_chunk))

    # Summarize each chunk, then merge
    chunk_summaries = []
    for i, chunk in enumerate(chunks):
        summary = _llm_summarize(
            chunk,
            (
                f"Summarize this conversation chunk ({i + 1}/{len(chunks)}) into a structured format:\n"
                "**Task:** What is being worked on\n"
                "**Progress:** What has been completed\n"
                "**Decisions:** Key decisions or approaches chosen\n"
                "**Identifiers:** List all file paths, cap IDs, function names, URLs mentioned\n"
                "Be concise. Preserve all identifiers exactly."
            ),
        )
        chunk_summaries.append(summary)

    if len(chunk_summaries) == 1:
        return chunk_summaries[0], original_tokens

    # Merge summaries
    merged = _llm_summarize(
        "\n\n---\n\n".join(chunk_summaries),
        (
            "Merge these conversation summaries into a single structured state:\n"
            "**Task:** [main objective]\n"
            "**Progress:** [what's done]\n"
            "**Remaining:** [what's left]\n"
            "**Key Decisions:** [important choices]\n"
            "**Identifiers:** [all file paths, IDs, names]\n"
            "Remove duplicates. Preserve all identifiers exactly."
        ),
    )

    return merged, original_tokens


@safe_tool
def compact_conversation(
    session_id: str,
    level: str = "micro",
    keep_recent: int = 6,
    model_context_limit: int = 200000,
) -> str:
    """Compact a conversation to free context space.

    Three compaction levels:
    - snip: Strip tool output details from old messages (~20% savings)
    - micro: LLM-summarize oldest messages, keep recent verbatim (~40% savings)
    - full: LLM-summarize entire conversation into structured state (~70% savings)

    Args:
        session_id: The session to compact.
        level: Compaction level — 'snip', 'micro', or 'full'. Default: 'micro'.
        keep_recent: Number of recent turns to keep verbatim (default 6, used by snip/micro).
        model_context_limit: The model's context window size in tokens.

    Returns:
        Compaction report with level used, before/after token estimates.
    """
    level = level.lower().strip()
    if level not in ("snip", "micro", "full"):
        return "Error: level must be 'snip', 'micro', or 'full'."

    conn = _get_compact_conn()
    try:
        rows = conn.execute(
            "SELECT * FROM session_turns WHERE session_id = ? ORDER BY id ASC",
            (session_id,),
        ).fetchall()

        if len(rows) <= keep_recent:
            return "Nothing to compact — conversation is short enough."

        turns = [dict(row) for row in rows]
        now = datetime.now(timezone.utc).isoformat()

        if level == "snip":
            # Just modify in place — strip details from old turns
            old_turns = turns[:-keep_recent]
            snipped, tokens_saved = _snip_compact(old_turns)

            # Update old turns in DB
            for original, modified in zip(old_turns, snipped):
                if original["content"] != modified["content"]:
                    conn.execute(
                        "UPDATE session_turns SET content = ?, tool_calls = ?, token_est = ? WHERE id = ?",
                        (modified["content"], "", count_tokens(modified["content"]), original["id"]),
                    )

            conn.execute(
                "INSERT INTO compaction_log (session_id, level, original_tokens_est, compacted_tokens_est, summary, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (session_id, "snip", tokens_saved, 0, f"Snipped {len(old_turns)} turns", now),
            )
            conn.commit()
            return f"Snip compaction: {len(old_turns)} turns trimmed, ~{tokens_saved:,} tokens freed."

        elif level == "micro":
            summary, original_tokens = _micro_compact(turns, keep_recent)
            if not summary:
                return "Nothing to compact — conversation is short enough."

            summary = _sanitize_secrets(summary)
            compacted_tokens = count_tokens(summary)

            # Delete old turns, insert summary as system message
            old_ids = [t["id"] for t in turns[:-keep_recent]]
            placeholders = ",".join("?" * len(old_ids))
            conn.execute(f"DELETE FROM session_turns WHERE id IN ({placeholders})", old_ids)
            conn.execute(
                "INSERT INTO session_turns (session_id, role, content, tool_calls, token_est, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (session_id, "system", f"[COMPACTED CONTEXT]\n{summary}", "", compacted_tokens, now),
            )

            conn.execute(
                "INSERT INTO compaction_log (session_id, level, original_tokens_est, compacted_tokens_est, summary, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (session_id, "micro", original_tokens, compacted_tokens, summary[:500], now),
            )
            conn.commit()

            savings_pct = (1 - compacted_tokens / max(original_tokens, 1)) * 100
            return (
                f"Micro compaction: {len(old_ids)} turns → summary, {len(turns) - len(old_ids)} kept.\n"
                f"Tokens: ~{original_tokens:,} → ~{compacted_tokens:,} ({savings_pct:.0f}% saved)"
            )

        else:  # full
            summary, original_tokens = _full_compact(turns)
            summary = _sanitize_secrets(summary)
            compacted_tokens = count_tokens(summary)

            # Delete ALL turns, insert structured summary
            all_ids = [t["id"] for t in turns]
            placeholders = ",".join("?" * len(all_ids))
            conn.execute(f"DELETE FROM session_turns WHERE id IN ({placeholders})", all_ids)
            conn.execute(
                "INSERT INTO session_turns (session_id, role, content, tool_calls, token_est, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (session_id, "system", f"[FULLY COMPACTED STATE]\n{summary}", "", compacted_tokens, now),
            )

            conn.execute(
                "INSERT INTO compaction_log (session_id, level, original_tokens_est, compacted_tokens_est, summary, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (session_id, "full", original_tokens, compacted_tokens, summary[:500], now),
            )
            conn.commit()

            savings_pct = (1 - compacted_tokens / max(original_tokens, 1)) * 100
            return (
                f"Full compaction: {len(all_ids)} turns → structured state.\n"
                f"Tokens: ~{original_tokens:,} → ~{compacted_tokens:,} ({savings_pct:.0f}% saved)"
            )

    finally:
        conn.close()


@safe_tool
def get_compaction_stats(session_id: str = "") -> str:
    """Get compaction statistics.

    Args:
        session_id: Optional session ID to filter by. Omit for all sessions.

    Returns:
        Compaction statistics with level breakdown.
    """
    conn = _get_compact_conn()
    try:
        if session_id:
            rows = conn.execute(
                "SELECT * FROM compaction_log WHERE session_id = ? ORDER BY created_at DESC LIMIT 10",
                (session_id,),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM compaction_log ORDER BY created_at DESC LIMIT 20"
            ).fetchall()

        if not rows:
            return "No compaction history."

        total_saved = sum(r["original_tokens_est"] - r["compacted_tokens_est"] for r in rows)
        total_original = sum(r["original_tokens_est"] for r in rows)

        # Level breakdown
        by_level = {}
        for r in rows:
            lvl = r.get("level", "unknown")
            by_level[lvl] = by_level.get(lvl, 0) + 1

        level_str = ", ".join(f"{k}: {v}" for k, v in sorted(by_level.items()))

        return (
            f"Compactions: {len(rows)} ({level_str})\n"
            f"Total saved: ~{total_saved:,} tokens "
            f"({(total_saved / max(total_original, 1)) * 100:.0f}% average savings)"
        )
    finally:
        conn.close()
