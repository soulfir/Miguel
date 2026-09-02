"""Hook system for Miguel — pre/post tool execution hooks.

Provides a registry of hooks that run before and after tool calls.
Hooks can be used for permission checking, logging, cost tracking,
result caching, and automation. Mirrors Claudius's hook system.

Integrates with Agno's native tool_hooks parameter.
"""

import json
from pathlib import Path
from typing import Callable, Optional

HOOKS_CONFIG = Path(__file__).parent / "hooks.json"

# Hook registry: {event_type: {hook_name: hook_fn}}
_pre_hooks: dict[str, list[Callable]] = {}
_post_hooks: dict[str, list[Callable]] = {}
_global_pre_hooks: list[Callable] = []
_global_post_hooks: list[Callable] = []


def register_pre_hook(tool_name: str, hook: Callable):
    """Register a hook to run before a specific tool."""
    if tool_name not in _pre_hooks:
        _pre_hooks[tool_name] = []
    _pre_hooks[tool_name].append(hook)


def register_post_hook(tool_name: str, hook: Callable):
    """Register a hook to run after a specific tool."""
    if tool_name not in _post_hooks:
        _post_hooks[tool_name] = []
    _post_hooks[tool_name].append(hook)


def register_global_pre_hook(hook: Callable):
    """Register a hook to run before every tool call."""
    _global_pre_hooks.append(hook)


def register_global_post_hook(hook: Callable):
    """Register a hook to run after every tool call."""
    _global_post_hooks.append(hook)


def run_pre_hooks(tool_name: str, args: dict) -> Optional[str]:
    """Run pre-hooks for a tool. Returns error message to block, or None to allow."""
    for hook in _global_pre_hooks:
        result = hook(tool_name, args)
        if result:
            return result

    for hook in _pre_hooks.get(tool_name, []):
        result = hook(tool_name, args)
        if result:
            return result

    return None


def run_post_hooks(tool_name: str, args: dict, result: str) -> str:
    """Run post-hooks for a tool. Returns potentially modified result."""
    for hook in _global_post_hooks:
        result = hook(tool_name, args, result) or result

    for hook in _post_hooks.get(tool_name, []):
        result = hook(tool_name, args, result) or result

    return result


def load_hooks_config():
    """Load hook configuration from hooks.json if it exists."""
    if not HOOKS_CONFIG.exists():
        return

    try:
        config = json.loads(HOOKS_CONFIG.read_text())
        # Config-based hooks are descriptors, not executable code
        # They're used by the agent to know which tools need approval
        return config
    except (json.JSONDecodeError, KeyError):
        return None


# Built-in hooks

def _logging_hook(tool_name: str, args: dict) -> None:
    """Log tool calls to a file for debugging."""
    import datetime
    log_path = Path(__file__).parent / "tool_calls.log"
    ts = datetime.datetime.now(datetime.timezone.utc).isoformat()[:19]
    with open(log_path, "a") as f:
        f.write(f"[{ts}] {tool_name}({json.dumps(args, default=str)[:200]})\n")
    return None


# Register default hooks
register_global_pre_hook(_logging_hook)
