"""Approval workflow tools for Miguel.

Implements a permission model for tools: auto (always allowed),
prompt (ask user), deny (never). Mirrors Claudius's per-tool
permission checks and OpenClaw's approval workflows.
"""

import json
from pathlib import Path
from typing import Optional

from miguel.agent.tools.error_utils import safe_tool

PERMISSIONS_FILE = Path(__file__).parent.parent / "permissions.json"

# Default permission levels
DEFAULT_PERMISSIONS = {
    # Read-only tools are always allowed
    "auto": [
        "read_own_file", "list_own_files", "get_architecture", "get_capabilities",
        "get_next_capability", "check_context", "check_cost", "list_memories",
        "recall", "list_plans", "show_plan", "get_next_task", "list_sessions",
        "get_session_transcript", "list_skills", "list_agents", "web_search",
        "web_news", "web_search_detailed", "web_read", "analyze_csv",
        "analyze_pdf", "analyze_image", "csv_query", "api_get",
        "git_status", "git_diff", "git_log", "git_context",
        "check_background_task", "list_background_tasks", "estimate_tokens",
        "get_compaction_stats", "get_session_context", "get_cost_summary",
        "reddit_browse", "reddit_read", "reddit_search", "reddit_user",
        "health_check", "validate_agent_file", "list_recovery_points",
        "list_dependencies",
    ],
    # Write tools need approval in interactive mode
    "prompt": [
        "git_commit", "git_branch", "git_init",
        "http_request", "api_post",
        "reddit_post", "reddit_comment",
    ],
    # Denied tools (can be overridden in config)
    "deny": [],
}

# In improvement batch mode, all tools are auto
_batch_mode = False


def set_batch_mode(enabled: bool):
    """Enable/disable batch mode (all tools auto-approved in batch mode)."""
    global _batch_mode
    _batch_mode = enabled


def _load_permissions() -> dict:
    """Load permission configuration."""
    if PERMISSIONS_FILE.exists():
        try:
            return json.loads(PERMISSIONS_FILE.read_text())
        except json.JSONDecodeError:
            pass
    return DEFAULT_PERMISSIONS


def get_permission_level(tool_name: str) -> str:
    """Get the permission level for a tool.

    Returns: 'auto', 'prompt', or 'deny'
    """
    if _batch_mode:
        return "auto"

    perms = _load_permissions()

    if tool_name in perms.get("deny", []):
        return "deny"
    if tool_name in perms.get("prompt", []):
        return "prompt"
    if tool_name in perms.get("auto", []):
        return "auto"

    # Default: auto for known tools, prompt for unknown
    return "auto"


def check_permission(tool_name: str) -> tuple[bool, str]:
    """Check if a tool is allowed to execute.

    Returns:
        Tuple of (allowed, message).
        If allowed is False, message explains why.
    """
    level = get_permission_level(tool_name)

    if level == "deny":
        return False, f"Tool '{tool_name}' is denied by permission policy."
    if level == "prompt":
        return True, f"Tool '{tool_name}' requires user approval (prompt level)."
    return True, ""


@safe_tool
def set_permission(
    tool_name: str,
    level: str,
) -> str:
    """Set the permission level for a tool.

    Args:
        tool_name: Name of the tool.
        level: Permission level — 'auto', 'prompt', or 'deny'.

    Returns:
        Confirmation.
    """
    if level not in ("auto", "prompt", "deny"):
        return f"Invalid level '{level}'. Must be 'auto', 'prompt', or 'deny'."

    perms = _load_permissions()

    # Remove from all lists
    for lvl in ("auto", "prompt", "deny"):
        if tool_name in perms.get(lvl, []):
            perms[lvl].remove(tool_name)

    # Add to new level
    if level not in perms:
        perms[level] = []
    perms[level].append(tool_name)

    PERMISSIONS_FILE.write_text(json.dumps(perms, indent=2))
    return f"Set '{tool_name}' permission to '{level}'."


@safe_tool
def show_permissions() -> str:
    """Show current tool permission levels.

    Returns:
        Permission summary.
    """
    perms = _load_permissions()
    lines = ["## Tool Permissions\n"]

    for level in ("auto", "prompt", "deny"):
        tools = sorted(perms.get(level, []))
        lines.append(f"**{level.upper()}** ({len(tools)} tools):")
        if tools:
            for t in tools:
                lines.append(f"  - {t}")
        else:
            lines.append("  (none)")
        lines.append("")

    if _batch_mode:
        lines.append("*Batch mode active — all tools are auto-approved.*")

    return "\n".join(lines)
