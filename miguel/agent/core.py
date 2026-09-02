"""Miguel agent factory — the heart of the system.

Architecture: Full-access coordinator + focused sub-agents.
- Coordinator: ALL tools (self-improvement, memory, web, data, git, media, etc.)
- Sub-agents: FOCUSED tool subsets in fresh context windows
- Dynamic agents spawned at runtime for ad-hoc tasks

Design: Matches Claudius/OpenClaw — main agent has full access,
sub-agents are restricted. Critical because in batch mode (self-improvement),
there are NO sub-agents — coordinator must have everything.
"""

from agno.agent import Agent
from agno.team import Team, TeamMode
from agno.tools.python import PythonTools
from agno.tools.shell import ShellTools
from pathlib import Path

from agno.db.sqlite import SqliteDb
from agno.tools.local_file_system import LocalFileSystemTools

from miguel.agent.config import create_model, USER_FILES_DIR
from miguel.agent.prompts import get_system_prompt
from miguel.agent.team import (
    create_coder_agent,
    create_researcher_agent,
    create_analyst_agent,
)

# --- Self-improvement & awareness ---
from miguel.agent.tools.capability_tools import (
    get_capabilities, get_next_capability, check_capability, add_capability,
)
from miguel.agent.tools.self_tools import (
    read_own_file, list_own_files, get_architecture, log_improvement,
)
from miguel.agent.tools.prompt_tools import get_prompt_sections, modify_prompt_section
from miguel.agent.tools.tool_creator import create_tool, add_functions_to_tool
from miguel.agent.tools.recovery_tools import (
    recover_backup, list_recovery_points, validate_agent_file, health_check,
)
from miguel.agent.tools.dep_tools import add_dependency, list_dependencies

# --- Web & content ---
from miguel.agent.tools.web_tools import web_search, web_news, web_search_detailed, web_read
from miguel.agent.tools.reddit_tools import reddit_browse, reddit_read, reddit_search, reddit_user

# --- Memory & planning ---
from miguel.agent.tools.memory_tools import remember, recall, forget, list_memories
from miguel.agent.tools.planning_tools import (
    create_plan, add_task, update_task, show_plan, list_plans, get_next_task, remove_plan,
)

# --- File analysis ---
from miguel.agent.tools.file_analysis_tools import analyze_csv, analyze_pdf, analyze_image, csv_query

# --- API ---
from miguel.agent.tools.api_tools import http_request, api_quickstart

# --- Context & compaction ---
from miguel.agent.tools.context_tools import check_context, auto_compact
from miguel.agent.tools.compact_tools import compact_conversation, get_compaction_stats

# --- Session persistence (read-only for agent; auto-recording in server.py) ---
from miguel.agent.tools.session_tools import (
    list_sessions, get_session_transcript, resume_session_context, delete_session,
)

# --- Cost awareness (read-only for agent; auto-logging in server.py) ---
from miguel.agent.tools.cost_tools import check_cost, get_cost_summary

# --- Dynamic agents ---
from miguel.agent.tools.agent_tools import (
    spawn_agent, send_message, list_agents, save_agent_template,
    spawn_from_template, run_agents_parallel,
)

# --- Background tasks ---
from miguel.agent.tools.task_tools import (
    create_background_task, check_background_task,
    list_background_tasks, stop_background_task,
)

# --- Skills ---
from miguel.agent.tools.skill_tools import list_skills, run_skill, create_skill, edit_skill, delete_skill

# --- Git ---
from miguel.agent.tools.git_tools import (
    git_status, git_diff, git_log, git_commit, git_branch, git_init, git_context,
)

# --- Approval workflows ---
from miguel.agent.tools.approval_tools import set_permission, show_permissions

# --- Scheduling ---
from miguel.agent.tools.cron_tools import (
    schedule_task, list_schedules, remove_schedule, toggle_schedule, get_cron_log,
)

# --- Media ---
from miguel.agent.tools.media_tools import generate_image, text_to_speech

# --- Knowledge/RAG ---
from miguel.agent.tools.knowledge_tools import (
    add_to_knowledge, search_knowledge, list_knowledge, remove_from_knowledge,
)

# --- Browser automation ---
from miguel.agent.tools.browser_tools import (
    web_open, web_snapshot, web_click, web_type, web_screenshot, web_close,
)

# --- Testing & validation ---
from miguel.agent.tools.test_tools import run_tests, create_test, validate_tool_registration, lint_file

# --- Surgical file editing ---
from miguel.agent.tools.file_edit import edit_file, insert_after

# --- Semantic memory search ---
from miguel.agent.tools.memory_search import semantic_recall

# --- Diagnostics ---
from miguel.agent.tools.doctor_tools import run_diagnostics

# --- Plugin & MCP ---
from miguel.agent.plugins.base import load_plugins, get_plugin_tools
from miguel.agent.mcp_integration import load_mcp_tools


# ---------------------------------------------------------------------------
# COORDINATOR_TOOLS: Full tool access for the main agent.
#
# Matches Claudius/OpenClaw pattern: main agent gets EVERYTHING.
# Sub-agents get focused subsets. Critical: in batch mode (self-improvement)
# there are no sub-agents, so this must include all capabilities.
#
# Only excluded: tools now auto-handled by server.py framework:
#   - save_session_turn/record_turn (auto-recorded)
#   - log_usage (auto-logged)
#   - api_get/api_post (thin wrappers over http_request)
#   - estimate_tokens (trivial calculation)
# ---------------------------------------------------------------------------
COORDINATOR_TOOLS = [
    # Execution
    PythonTools(base_dir=Path(__file__).parent),
    ShellTools(base_dir=Path(__file__).parent),
    LocalFileSystemTools(target_directory=str(Path(__file__).parent)),
    LocalFileSystemTools(target_directory=USER_FILES_DIR),

    # Self-improvement & awareness
    get_capabilities, get_next_capability, check_capability, add_capability,
    read_own_file, list_own_files, get_architecture, log_improvement,
    get_prompt_sections, modify_prompt_section,
    create_tool, add_functions_to_tool,
    recover_backup, list_recovery_points, validate_agent_file, health_check,
    add_dependency, list_dependencies,

    # Web search & content
    web_search, web_news, web_search_detailed, web_read,

    # Memory & planning
    remember, recall, forget, list_memories,
    create_plan, add_task, update_task, show_plan, list_plans, get_next_task, remove_plan,

    # File analysis
    analyze_csv, analyze_pdf, analyze_image, csv_query,

    # API
    http_request, api_quickstart,

    # Context management
    check_context, auto_compact,
    compact_conversation, get_compaction_stats,

    # Session & cost (read-only — writing is auto-handled by server.py)
    list_sessions, get_session_transcript, resume_session_context, delete_session,
    check_cost, get_cost_summary,

    # Dynamic agents
    spawn_agent, send_message, list_agents,
    save_agent_template, spawn_from_template, run_agents_parallel,

    # Background tasks
    create_background_task, check_background_task,
    list_background_tasks, stop_background_task,

    # Skills
    list_skills, run_skill, create_skill, edit_skill, delete_skill,

    # Git
    git_status, git_diff, git_log, git_commit, git_branch, git_init, git_context,

    # Approval workflows
    set_permission, show_permissions,

    # Scheduling
    schedule_task, list_schedules, remove_schedule, toggle_schedule, get_cron_log,

    # Media
    generate_image, text_to_speech,

    # Knowledge/RAG
    add_to_knowledge, search_knowledge, list_knowledge, remove_from_knowledge,

    # Reddit
    reddit_browse, reddit_read, reddit_search, reddit_user,

    # Browser automation
    web_open, web_snapshot, web_click, web_type, web_screenshot, web_close,

    # Testing & validation (cap-023)
    run_tests, create_test, validate_tool_registration, lint_file,

    # Surgical file editing
    edit_file, insert_after,

    # Semantic memory search
    semantic_recall,

    # Diagnostics
    run_diagnostics,
]

# Extend with plugin and MCP tools
_plugins = load_plugins()
_plugin_tools = get_plugin_tools(_plugins)
if _plugin_tools:
    COORDINATOR_TOOLS.extend(_plugin_tools)

_mcp_tools = load_mcp_tools()
if _mcp_tools:
    COORDINATOR_TOOLS.extend(_mcp_tools)


# ---------------------------------------------------------------------------
# Context injection & reasoning
# ---------------------------------------------------------------------------

def _build_context_injection(first_message: str = "") -> str:
    """Auto-inject memories + git context + active plans into system prompt.

    When first_message is provided, uses semantic search for relevant memories.
    Otherwise falls back to most recent preference/context memories.
    """
    parts = []

    # Memory recall — semantic if possible, recency fallback
    try:
        if first_message:
            from miguel.agent.tools.memory_search import _get_conn as _get_mem_conn
            from miguel.agent.tools.embedding_utils import embed, cosine_similarity
            import json

            conn = _get_mem_conn()
            rows = conn.execute(
                "SELECT id, key, value, category, embedding, updated_at FROM memories "
                "ORDER BY updated_at DESC LIMIT 50"
            ).fetchall()
            conn.close()

            if rows:
                query_emb = embed(first_message)
                scored = []
                for row in rows:
                    text = f"{row['key']} {row['value']}"
                    stored_emb = None
                    if row["embedding"]:
                        try:
                            stored_emb = json.loads(row["embedding"]) if isinstance(row["embedding"], str) else json.loads(row["embedding"].decode())
                        except Exception:
                            stored_emb = embed(text)
                    else:
                        stored_emb = embed(text)

                    score = cosine_similarity(query_emb, stored_emb) if query_emb and stored_emb else 0
                    scored.append((score, row))

                scored.sort(key=lambda x: x[0], reverse=True)
                top = scored[:5]
                if top and top[0][0] > 0.1:
                    parts.append("## Recalled Context")
                    for score, row in top:
                        parts.append(f"- ({row['category']}) {row['key']}: {row['value'][:200]}")
                    parts.append("")
        else:
            raise ValueError("No first message — use recency fallback")

    except Exception:
        # Recency fallback
        try:
            from miguel.agent.tools.memory_tools import _get_conn
            conn = _get_conn()
            rows = conn.execute(
                "SELECT key, value, category FROM memories WHERE category IN ('preference', 'context') "
                "ORDER BY updated_at DESC LIMIT 5"
            ).fetchall()
            conn.close()
            if rows:
                parts.append("## Recalled Context")
                for row in rows:
                    parts.append(f"- ({row['category']}) {row['key']}: {row['value'][:200]}")
                parts.append("")
        except Exception:
            pass

    # Active plans
    try:
        from miguel.agent.tools.planning_tools import _get_conn as _get_plan_conn
        conn = _get_plan_conn()
        active = conn.execute(
            "SELECT title, status FROM plans WHERE status != 'completed' ORDER BY id DESC LIMIT 3"
        ).fetchall()
        conn.close()
        if active:
            parts.append("## Active Plans")
            for plan in active:
                parts.append(f"- {plan['title']} ({plan['status']})")
            parts.append("")
    except Exception:
        pass

    # Compacted state from previous session
    try:
        from miguel.agent.tools.memory_tools import _get_conn
        conn = _get_conn()
        compacted = conn.execute(
            "SELECT value FROM memories WHERE key = 'compacted_state' AND category = 'context'"
        ).fetchone()
        conn.close()
        if compacted:
            parts.append("## Previous Session State")
            parts.append(compacted["value"][:500])
            parts.append("")
    except Exception:
        pass

    try:
        import subprocess
        result = subprocess.run(
            ["git", "branch", "--show-current"],
            cwd="/app/user_files", capture_output=True, text=True, timeout=5,
        )
        if result.returncode == 0 and result.stdout.strip():
            parts.append(f"## Git: {result.stdout.strip()}")
            status = subprocess.run(
                ["git", "status", "--short"],
                cwd="/app/user_files", capture_output=True, text=True, timeout=5,
            )
            if status.stdout.strip():
                parts.append(f"```\n{status.stdout.strip()[:300]}\n```")
            parts.append("")
    except Exception:
        pass

    return "\n".join(parts)


def _get_extended_instructions(interactive: bool) -> list[str]:
    instructions = get_system_prompt()
    if interactive:
        context = _build_context_injection()
        if context:
            instructions = [context, ""] + instructions
    return instructions


def _get_reasoning_kwargs() -> dict:
    from miguel.agent.config import REASONING_ENABLED, REASONING_MAX_STEPS
    if not REASONING_ENABLED:
        return {}
    return {"reasoning": True, "reasoning_min_steps": 1, "reasoning_max_steps": REASONING_MAX_STEPS}


# ---------------------------------------------------------------------------
# Agent factories
# ---------------------------------------------------------------------------

def create_agent(interactive: bool = False) -> Agent:
    """Create plain Miguel Agent (no team). Used for batch/self-improvement."""
    kwargs = {
        "name": "Miguel",
        "model": create_model("batch"),
        "retries": 5,
        "delay_between_retries": 60,
        "exponential_backoff": True,
        "instructions": _get_extended_instructions(interactive),
        "tools": COORDINATOR_TOOLS,
        "markdown": True,
    }
    kwargs.update(_get_reasoning_kwargs())
    if interactive:
        kwargs.update({
            "db": SqliteDb(db_file=str(Path(__file__).parent / "miguel.db")),
            "add_history_to_context": True,
            "num_history_runs": 20,
        })
    return Agent(**kwargs)


def create_team(interactive: bool = False) -> Team:
    """Create Miguel as Agno Team with sub-agent delegation.

    Coordinator has full tool access. Sub-agents have focused subsets
    and get fresh context windows for domain-specific work.
    """
    kwargs = {
        "name": "Miguel",
        "mode": TeamMode.coordinate,
        "model": create_model("coordinator"),
        "members": [
            create_coder_agent(),
            create_researcher_agent(),
            create_analyst_agent(),
        ],
        "instructions": _get_extended_instructions(interactive),
        "tools": COORDINATOR_TOOLS,
        "markdown": True,
        "share_member_interactions": True,
        "determine_input_for_members": True,
        "respond_directly": False,
    }
    kwargs.update(_get_reasoning_kwargs())
    if interactive:
        kwargs.update({
            "db": SqliteDb(db_file=str(Path(__file__).parent / "miguel.db")),
            "add_history_to_context": True,
            "num_history_runs": 20,
        })
    return Team(**kwargs)
