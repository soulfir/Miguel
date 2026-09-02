"""Dynamic agent spawning and inter-agent communication tools.

Allows Miguel to create arbitrary sub-agents at runtime, send messages
between agents, and run parallel agent tasks. Mirrors Claudius's AgentTool,
SendMessageTool, and TeamCreateTool.
"""

import asyncio
import json
import threading
from pathlib import Path
from typing import Optional

from miguel.agent.tools.error_utils import safe_tool

AGENTS_DIR = Path(__file__).parent.parent / "agents"
AGENTS_DIR.mkdir(exist_ok=True)

# Safety limits
MAX_SPAWN_DEPTH = 4   # Prevent runaway recursive spawning
MAX_ACTIVE_AGENTS = 10 # Prevent resource exhaustion

# Registry of active agents (shared across calls)
_active_agents: dict = {}
_agent_results: dict = {}
_agent_depth: dict = {}  # Track nesting depth per agent
_lock = threading.Lock()


def _load_agent_templates() -> dict:
    """Load agent templates from the agents/ directory."""
    templates = {}
    for path in AGENTS_DIR.glob("*.json"):
        try:
            data = json.loads(path.read_text())
            templates[data.get("name", path.stem)] = data
        except (json.JSONDecodeError, KeyError):
            continue
    return templates


def _resolve_tools(tool_names: list[str]) -> list:
    """Resolve tool names to actual tool objects from coordinator's toolset."""
    from miguel.agent.core import COORDINATOR_TOOLS
    from agno.tools.python import PythonTools
    from agno.tools.shell import ShellTools
    from agno.tools.local_file_system import LocalFileSystemTools

    available = {}
    for tool in COORDINATOR_TOOLS:
        if callable(tool) and hasattr(tool, "__name__"):
            available[tool.__name__] = tool
        elif hasattr(tool, "__class__"):
            cls_name = tool.__class__.__name__
            available[cls_name] = tool

    resolved = []
    for name in tool_names:
        name = name.strip()
        if name in available:
            resolved.append(available[name])
        elif name == "PythonTools":
            resolved.append(PythonTools(base_dir=Path(__file__).parent.parent))
        elif name == "ShellTools":
            resolved.append(ShellTools(base_dir=Path(__file__).parent.parent))
        elif name == "LocalFileSystemTools":
            from miguel.agent.config import USER_FILES_DIR
            resolved.append(LocalFileSystemTools(target_directory=USER_FILES_DIR))

    return resolved


@safe_tool
def spawn_agent(
    name: str,
    role: str,
    instructions: str,
    tool_names: str = "",
    prompt: str = "",
) -> str:
    """Create and run a new sub-agent with custom role, instructions, and tools.

    The agent runs in a fresh context window with its own tool set.
    If a prompt is provided, the agent executes it immediately and returns the result.
    Otherwise, the agent is registered for later message sending.

    Args:
        name: Unique name for this agent instance.
        role: The agent's role description (e.g. "Security reviewer").
        instructions: System instructions for the agent's behavior.
        tool_names: Comma-separated tool names to give the agent. Available:
            PythonTools, ShellTools, LocalFileSystemTools, web_search, web_read,
            http_request, analyze_csv, analyze_pdf, remember, recall, etc.
            If empty, agent gets PythonTools + ShellTools + LocalFileSystemTools.
        prompt: Optional prompt to execute immediately. If provided, agent runs
            and returns its response. If empty, agent is registered for later use.

    Returns:
        Agent response if prompt provided, or confirmation of registration.
    """
    from agno.agent import Agent
    from miguel.agent.config import create_model

    # Safety: enforce spawn limits
    with _lock:
        if len(_active_agents) >= MAX_ACTIVE_AGENTS:
            return f"Error: Maximum active agents ({MAX_ACTIVE_AGENTS}) reached. Use list_agents() and release unused agents."

    # Parse tool names
    if tool_names.strip():
        tools = _resolve_tools(tool_names.split(","))
    else:
        from agno.tools.python import PythonTools
        from agno.tools.shell import ShellTools
        from agno.tools.local_file_system import LocalFileSystemTools
        from miguel.agent.config import USER_FILES_DIR

        tools = [
            PythonTools(base_dir=Path(__file__).parent.parent),
            ShellTools(base_dir=Path(__file__).parent.parent),
            LocalFileSystemTools(target_directory=USER_FILES_DIR),
        ]

    agent = Agent(
        name=name,
        model=create_model("subagent"),
        role=role,
        instructions=[instructions],
        tools=tools,
        markdown=True,
        retries=3,
        delay_between_retries=30,
        exponential_backoff=True,
    )

    with _lock:
        _active_agents[name] = agent

    if prompt:
        # Execute immediately
        response = agent.run(prompt)
        result = response.content if hasattr(response, "content") else str(response)
        with _lock:
            _agent_results[name] = result
        return f"## Agent '{name}' Response:\n{result}"
    else:
        return f"Agent '{name}' registered with role: {role}. Use send_message('{name}', ...) to interact."


@safe_tool
def send_message(agent_name: str, message: str) -> str:
    """Send a message to a registered agent and get its response.

    Args:
        agent_name: The name of the agent to message.
        message: The message to send.

    Returns:
        The agent's response.
    """
    with _lock:
        agent = _active_agents.get(agent_name)

    if not agent:
        available = list(_active_agents.keys()) if _active_agents else ["none"]
        return f"No agent found with name '{agent_name}'. Active agents: {', '.join(available)}"

    response = agent.run(message)
    result = response.content if hasattr(response, "content") else str(response)

    with _lock:
        _agent_results[agent_name] = result

    return f"## Response from '{agent_name}':\n{result}"


@safe_tool
def list_agents() -> str:
    """List all active agents and available templates.

    Returns:
        List of active agents and saved templates.
    """
    lines = ["## Active Agents"]
    with _lock:
        if _active_agents:
            for name, agent in _active_agents.items():
                role = getattr(agent, "role", "unknown")
                lines.append(f"- **{name}**: {role}")
        else:
            lines.append("No active agents.")

    templates = _load_agent_templates()
    if templates:
        lines.append("\n## Saved Templates")
        for name, tmpl in templates.items():
            lines.append(f"- **{name}**: {tmpl.get('role', 'no role')}")

    return "\n".join(lines)


@safe_tool
def save_agent_template(
    name: str,
    role: str,
    instructions: str,
    tool_names: str = "",
) -> str:
    """Save an agent configuration as a reusable template.

    Templates are stored in agent/agents/ as JSON files and can be
    used to quickly spawn agents with pre-configured settings.

    Args:
        name: Template name (used as filename).
        role: The agent's role description.
        instructions: System instructions.
        tool_names: Comma-separated tool names.

    Returns:
        Confirmation of template save.
    """
    template = {
        "name": name,
        "role": role,
        "instructions": instructions,
        "tool_names": [t.strip() for t in tool_names.split(",") if t.strip()],
    }

    path = AGENTS_DIR / f"{name}.json"
    path.write_text(json.dumps(template, indent=2))

    return f"Saved agent template '{name}' to {path.relative_to(Path(__file__).parent.parent)}"


@safe_tool
def spawn_from_template(template_name: str, prompt: str = "") -> str:
    """Spawn an agent from a saved template.

    Args:
        template_name: Name of the template to use.
        prompt: Optional prompt to execute immediately.

    Returns:
        Agent response or registration confirmation.
    """
    templates = _load_agent_templates()
    if template_name not in templates:
        available = list(templates.keys()) if templates else ["none"]
        return f"Template '{template_name}' not found. Available: {', '.join(available)}"

    tmpl = templates[template_name]
    return spawn_agent(
        name=tmpl["name"],
        role=tmpl["role"],
        instructions=tmpl["instructions"],
        tool_names=",".join(tmpl.get("tool_names", [])),
        prompt=prompt,
    )


@safe_tool
def run_agents_parallel(tasks_json: str) -> str:
    """Run multiple agent tasks in parallel and collect results.

    Each task spawns a fresh agent that executes its prompt concurrently.
    Results are collected and returned together.

    Args:
        tasks_json: JSON array of task objects, each with:
            - name: Agent name
            - role: Agent role
            - instructions: Agent instructions
            - prompt: What the agent should do
            - tool_names: (optional) Comma-separated tool names

    Example:
        [
            {"name": "researcher1", "role": "Web researcher", "instructions": "Find info", "prompt": "Search for X"},
            {"name": "researcher2", "role": "Web researcher", "instructions": "Find info", "prompt": "Search for Y"}
        ]

    Returns:
        Combined results from all parallel agents.
    """
    try:
        tasks = json.loads(tasks_json)
    except json.JSONDecodeError as e:
        return f"Error: Invalid JSON — {e}"

    if not isinstance(tasks, list) or not tasks:
        return "Error: tasks_json must be a non-empty JSON array."

    from agno.agent import Agent
    from agno.tools.python import PythonTools
    from agno.tools.shell import ShellTools
    from agno.tools.local_file_system import LocalFileSystemTools
    from miguel.agent.config import create_model, USER_FILES_DIR

    results = {}
    errors = {}
    results_lock = threading.Lock()

    def run_single_task(task):
        name = task.get("name", "unnamed")
        try:
            tool_names_str = task.get("tool_names", "")
            if tool_names_str:
                tools = _resolve_tools(tool_names_str.split(","))
            else:
                tools = [
                    PythonTools(base_dir=Path(__file__).parent.parent),
                    ShellTools(base_dir=Path(__file__).parent.parent),
                    LocalFileSystemTools(target_directory=USER_FILES_DIR),
                ]

            agent = Agent(
                name=name,
                model=create_model("subagent"),
                role=task.get("role", "Assistant"),
                instructions=[task.get("instructions", "Be helpful and thorough.")],
                tools=tools,
                markdown=True,
            )

            response = agent.run(task.get("prompt", ""))
            result = response.content if hasattr(response, "content") else str(response)
            with results_lock:
                results[name] = result
        except Exception as e:
            with results_lock:
                errors[name] = str(e)

    # Run tasks using threads for parallelism (thread-safe with lock)
    threads = []
    for task in tasks:
        t = threading.Thread(target=run_single_task, args=(task,))
        threads.append(t)
        t.start()

    for t in threads:
        t.join(timeout=300)

    completed = len(results) + len(errors)
    lines = [f"## Parallel Agent Results ({completed}/{len(tasks)} completed)\n"]
    for name, result in results.items():
        lines.append(f"### Agent: {name}")
        lines.append(result[:2000])
        lines.append("")

    for name, err in errors.items():
        lines.append(f"### Agent: {name} (FAILED)")
        lines.append(f"Error: {err}")
        lines.append("")

    return "\n".join(lines)
