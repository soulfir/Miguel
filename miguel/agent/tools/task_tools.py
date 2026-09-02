"""Background task execution tools for Miguel.

Allows running long-running agent tasks in the background while the
coordinator continues working. Tasks run in separate threads with
their own agent instances and fresh context windows.

Distinct from planning_tools.py (which manages task plans/checklists).
These are runtime execution tasks.
"""

import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from miguel.agent.tools.error_utils import safe_tool

# Task registry
_tasks: dict = {}
_executor = ThreadPoolExecutor(max_workers=4)
_lock = threading.Lock()


class BackgroundTask:
    """Represents a background agent task."""

    def __init__(self, task_id: str, prompt: str, agent_role: str, agent_instructions: str):
        self.task_id = task_id
        self.prompt = prompt
        self.agent_role = agent_role
        self.agent_instructions = agent_instructions
        self.status = "pending"  # pending, running, completed, failed, stopped
        self.output = ""
        self.error = ""
        self.created_at = datetime.now(timezone.utc).isoformat()
        self.completed_at = None
        self.future = None

    def to_dict(self) -> dict:
        return {
            "task_id": self.task_id,
            "prompt": self.prompt[:200],
            "status": self.status,
            "output_length": len(self.output),
            "error": self.error[:200] if self.error else "",
            "created_at": self.created_at,
            "completed_at": self.completed_at,
        }


def _run_task(task: BackgroundTask):
    """Execute a background task using a fresh agent."""
    from agno.agent import Agent
    from agno.tools.python import PythonTools
    from agno.tools.shell import ShellTools
    from agno.tools.local_file_system import LocalFileSystemTools
    from miguel.agent.config import create_model, USER_FILES_DIR
    from miguel.agent.tools.web_tools import web_search, web_read, web_search_detailed
    from miguel.agent.tools.api_tools import http_request, api_get, api_post
    from miguel.agent.tools.file_analysis_tools import analyze_csv, analyze_pdf, csv_query

    try:
        task.status = "running"
        agent_dir = Path(__file__).parent.parent

        agent = Agent(
            name=f"task-{task.task_id}",
            model=create_model("subagent"),
            role=task.agent_role,
            instructions=[task.agent_instructions],
            tools=[
                PythonTools(base_dir=agent_dir),
                ShellTools(base_dir=agent_dir),
                LocalFileSystemTools(target_directory=USER_FILES_DIR),
                web_search, web_read, web_search_detailed,
                http_request, api_get, api_post,
                analyze_csv, analyze_pdf, csv_query,
            ],
            markdown=True,
        )

        response = agent.run(task.prompt)
        task.output = response.content if hasattr(response, "content") else str(response)
        task.status = "completed"
    except Exception as e:
        task.error = str(e)
        task.status = "failed"
    finally:
        task.completed_at = datetime.now(timezone.utc).isoformat()
        # Push event to system queue for next-prompt injection
        try:
            from miguel.agent.tools.event_queue import push_event
            summary = (task.output or task.error or "")[:200]
            push_event(
                session_id="",  # Broadcast — will be picked up by next active session
                event_type=f"task:{task.status}",
                content=f"Background task '{task.task_id}' {task.status}: {summary}",
                context_key=f"task:{task.task_id}",
            )
        except Exception:
            pass
        # Trigger immediate heartbeat so channel users get notified
        try:
            from miguel.agent.tools.heartbeat import request_heartbeat_now
            request_heartbeat_now(reason="task_completed")
        except Exception:
            pass


@safe_tool
def create_background_task(
    prompt: str,
    role: str = "General-purpose assistant",
    instructions: str = "Complete the task thoroughly and return detailed results.",
) -> str:
    """Start a long-running task in the background.

    The task runs in a separate thread with its own agent and context window.
    Use check_background_task to poll for results.

    Args:
        prompt: What the background agent should do.
        role: The agent's role (default: general-purpose).
        instructions: System instructions for the agent.

    Returns:
        Task ID for tracking.
    """
    task_id = f"task-{int(time.time())}-{len(_tasks)}"
    task = BackgroundTask(task_id, prompt, role, instructions)

    with _lock:
        _tasks[task_id] = task

    task.future = _executor.submit(_run_task, task)

    return f"Background task created: **{task_id}**\nUse `check_background_task('{task_id}')` to check status."


@safe_tool
def check_background_task(task_id: str) -> str:
    """Check the status and output of a background task.

    Args:
        task_id: The task ID returned by create_background_task.

    Returns:
        Task status, and output if completed.
    """
    with _lock:
        task = _tasks.get(task_id)

    if not task:
        return f"No task found with ID '{task_id}'."

    lines = [
        f"## Task: {task_id}",
        f"- **Status:** {task.status}",
        f"- **Created:** {task.created_at[:16]}",
    ]

    if task.completed_at:
        lines.append(f"- **Completed:** {task.completed_at[:16]}")

    if task.status == "completed" and task.output:
        output = task.output[:5000]
        lines.append(f"\n**Output:**\n{output}")
    elif task.status == "failed" and task.error:
        lines.append(f"\n**Error:** {task.error}")
    elif task.status == "running":
        lines.append("\nTask is still running. Check again later.")

    return "\n".join(lines)


@safe_tool
def list_background_tasks() -> str:
    """List all background tasks and their statuses.

    Returns:
        Summary of all background tasks.
    """
    with _lock:
        tasks = list(_tasks.values())

    if not tasks:
        return "No background tasks."

    lines = [f"## Background Tasks ({len(tasks)} total)\n"]

    status_order = {"running": 0, "pending": 1, "completed": 2, "failed": 3, "stopped": 4}
    tasks.sort(key=lambda t: (status_order.get(t.status, 9), t.created_at), reverse=True)

    for task in tasks:
        status_icon = {
            "running": "[RUNNING]",
            "pending": "[PENDING]",
            "completed": "[DONE]",
            "failed": "[FAILED]",
            "stopped": "[STOPPED]",
        }.get(task.status, "[?]")

        lines.append(
            f"- {status_icon} **{task.task_id}**: {task.prompt[:100]}..."
            f" (created: {task.created_at[:16]})"
        )

    return "\n".join(lines)


@safe_tool
def stop_background_task(task_id: str) -> str:
    """Stop a running background task.

    Args:
        task_id: The task ID to stop.

    Returns:
        Confirmation of stop.
    """
    with _lock:
        task = _tasks.get(task_id)

    if not task:
        return f"No task found with ID '{task_id}'."

    if task.status not in ("pending", "running"):
        return f"Task '{task_id}' is already {task.status}."

    if task.future:
        task.future.cancel()
    task.status = "stopped"
    task.completed_at = datetime.now(timezone.utc).isoformat()

    return f"Task '{task_id}' stopped."
