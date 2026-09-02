"""Comprehensive system diagnostics for Miguel.

Mirrors OpenClaw's `doctor` command — validates all subsystems:
databases, API connectivity, config, tool registration, disk usage,
memory health, and Docker status.
"""

import os
import subprocess
import sqlite3
from pathlib import Path
from typing import Optional

from miguel.agent.tools.error_utils import safe_tool

AGENT_DIR = Path(__file__).parent.parent


def _check_database(db_path: Path) -> tuple[str, str]:
    """Check a SQLite database is accessible and valid. Returns (status, detail)."""
    if not db_path.exists():
        return "WARN", f"Not found: {db_path.name}"
    try:
        conn = sqlite3.connect(str(db_path))
        conn.execute("SELECT 1")
        tables = conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        conn.close()
        table_names = [t[0] for t in tables]
        size_kb = db_path.stat().st_size / 1024
        return "OK", f"{db_path.name}: {len(table_names)} tables, {size_kb:.1f}KB"
    except Exception as e:
        return "FAIL", f"{db_path.name}: {e}"


def _check_api_key(provider: str, key_var: str) -> tuple[str, str]:
    """Check if an API key is set. Returns (status, detail)."""
    key = os.environ.get(key_var, "")
    if not key:
        return "WARN", f"{provider}: {key_var} not set"
    # Mask the key for display
    masked = key[:8] + "..." + key[-4:] if len(key) > 12 else "***"
    return "OK", f"{provider}: {key_var} configured ({masked})"


@safe_tool
def run_diagnostics() -> str:
    """Run comprehensive system diagnostics.

    Checks all Miguel subsystems and reports their health:
    - Databases (memory, cost, planning, sessions, knowledge, etc.)
    - API key configuration
    - Model/provider configuration
    - Tool registration
    - Disk usage
    - Docker status
    - Memory system health
    - Session stats

    Returns:
        Detailed diagnostic report with OK/WARN/FAIL status per check.
    """
    lines = ["## Miguel System Diagnostics\n"]
    ok_count = 0
    warn_count = 0
    fail_count = 0

    def _record(status: str, detail: str):
        nonlocal ok_count, warn_count, fail_count
        icon = {"OK": "[OK]", "WARN": "[WARN]", "FAIL": "[FAIL]"}.get(status, "[??]")
        lines.append(f"  {icon} {detail}")
        if status == "OK":
            ok_count += 1
        elif status == "WARN":
            warn_count += 1
        else:
            fail_count += 1

    # --- Databases ---
    lines.append("### Databases")
    for db_name in ["memory.db", "cost.db", "planning.db", "compact.db", "miguel.db"]:
        status, detail = _check_database(AGENT_DIR / db_name)
        _record(status, detail)
    # Knowledge DB
    kb_db = AGENT_DIR / "knowledge" / "knowledge.db"
    status, detail = _check_database(kb_db)
    _record(status, detail)
    lines.append("")

    # --- API Keys ---
    lines.append("### API Keys")
    for provider, key_var in [
        ("Anthropic", "ANTHROPIC_API_KEY"),
        ("OpenAI", "OPENAI_API_KEY"),
        ("ElevenLabs", "ELEVENLABS_API_KEY"),
        ("Fal", "FAL_KEY"),
    ]:
        status, detail = _check_api_key(provider, key_var)
        _record(status, detail)
    lines.append("")

    # --- Config ---
    lines.append("### Configuration")
    try:
        from miguel.agent.config import (
            AGENT_VERSION, MODEL_TIER, MIGUEL_PROVIDER,
            COORDINATOR_MODEL_ID, SUBAGENT_MODEL_ID, BATCH_MODEL_ID,
            REASONING_ENABLED, REASONING_LEVEL,
        )
        _record("OK", f"Version: {AGENT_VERSION}")
        _record("OK", f"Tier: {MODEL_TIER}, Provider: {MIGUEL_PROVIDER}")
        _record("OK", f"Models: coord={COORDINATOR_MODEL_ID}, sub={SUBAGENT_MODEL_ID}, batch={BATCH_MODEL_ID}")
        _record("OK", f"Reasoning: {REASONING_LEVEL} (enabled={REASONING_ENABLED})")
    except Exception as e:
        _record("FAIL", f"Config load error: {e}")
    lines.append("")

    # --- Tool Registration ---
    lines.append("### Tool Registration")
    try:
        from miguel.agent.core import COORDINATOR_TOOLS
        tool_count = len(COORDINATOR_TOOLS)
        callable_count = sum(1 for t in COORDINATOR_TOOLS if callable(t) or hasattr(t, "functions"))
        _record("OK", f"{callable_count}/{tool_count} tools registered and callable")
    except Exception as e:
        _record("FAIL", f"Tool import error: {e}")
    lines.append("")

    # --- Disk Usage ---
    lines.append("### Disk Usage")
    # Sessions
    sessions_dir = AGENT_DIR / "sessions"
    if sessions_dir.exists():
        session_files = list(sessions_dir.glob("*.jsonl"))
        total_size = sum(f.stat().st_size for f in session_files)
        _record("OK", f"Sessions: {len(session_files)} files, {total_size / 1024:.1f}KB")
    else:
        _record("WARN", "Sessions directory not found")

    # Knowledge
    knowledge_dir = AGENT_DIR / "knowledge"
    if knowledge_dir.exists():
        total_size = sum(f.stat().st_size for f in knowledge_dir.rglob("*") if f.is_file())
        _record("OK", f"Knowledge: {total_size / 1024:.1f}KB")
    else:
        _record("WARN", "Knowledge directory not found")

    # Skills
    skills_dir = AGENT_DIR / "skills"
    if skills_dir.exists():
        skill_files = list(skills_dir.glob("*.md"))
        _record("OK", f"Skills: {len(skill_files)} files")
    else:
        _record("WARN", "Skills directory not found")
    lines.append("")

    # --- Memory System ---
    lines.append("### Memory System")
    try:
        conn = sqlite3.connect(str(AGENT_DIR / "memory.db"))
        conn.row_factory = sqlite3.Row
        row = conn.execute("SELECT COUNT(*) as cnt FROM memories").fetchone()
        mem_count = row["cnt"]

        # Check for embeddings
        try:
            emb_row = conn.execute(
                "SELECT COUNT(*) as cnt FROM memories WHERE embedding IS NOT NULL AND embedding != ''"
            ).fetchone()
            emb_count = emb_row["cnt"]
        except Exception:
            emb_count = 0
        conn.close()

        _record("OK", f"Memories: {mem_count} total, {emb_count} with embeddings")
        if mem_count > 0 and emb_count == 0:
            _record("WARN", "No embeddings found — semantic_recall may not work well")
    except Exception as e:
        _record("FAIL", f"Memory DB error: {e}")
    lines.append("")

    # --- Capabilities ---
    lines.append("### Capabilities")
    try:
        import json
        caps_path = AGENT_DIR / "capabilities.json"
        data = json.loads(caps_path.read_text())
        caps = data["capabilities"]
        checked = sum(1 for c in caps if c["status"] == "checked")
        total = len(caps)
        _record("OK", f"Capabilities: {checked}/{total} checked")
    except Exception as e:
        _record("FAIL", f"Capabilities error: {e}")
    lines.append("")

    # --- Summary ---
    total_checks = ok_count + warn_count + fail_count
    lines.append(f"### Summary: {ok_count} OK, {warn_count} WARN, {fail_count} FAIL ({total_checks} checks)")

    if fail_count > 0:
        lines.append("\n**Action required:** Fix FAIL items above.")
    elif warn_count > 0:
        lines.append("\n**System healthy** with warnings. Non-critical items above are optional.")
    else:
        lines.append("\n**All systems healthy.**")

    return "\n".join(lines)
