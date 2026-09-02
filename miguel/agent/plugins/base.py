"""Plugin base class and loader for Miguel's plugin system.

Plugins are Python files in agent/plugins/ that subclass MiguelPlugin.
They can provide tools, skills, and hooks. Mirrors Claudius's plugin
system and OpenClaw's plugin SDK.

Miguel can create plugins for itself during self-improvement.
"""

import importlib
import importlib.util
import sys
from pathlib import Path
from typing import Optional


class MiguelPlugin:
    """Base class for Miguel plugins.

    Subclass this and implement the methods you need:
    - get_tools() -> list of callable tool functions
    - get_skills() -> list of skill definition dicts
    - on_load() -> called when plugin is loaded
    - on_message_pre(message) -> called before processing a message
    - on_message_post(message, response) -> called after processing

    Example plugin file (agent/plugins/my_plugin.py):

        from miguel.agent.plugins.base import MiguelPlugin

        class MyPlugin(MiguelPlugin):
            name = "my_plugin"
            description = "Does cool things"

            def get_tools(self):
                return [my_tool_function]

            def on_load(self):
                print("My plugin loaded!")
    """

    name: str = "unnamed_plugin"
    description: str = ""
    version: str = "0.1.0"

    def on_load(self):
        """Called when the plugin is loaded. Override for initialization."""
        pass

    def get_tools(self) -> list:
        """Return a list of tool functions to register. Override to provide tools."""
        return []

    def get_skills(self) -> list[dict]:
        """Return skill definitions. Each dict should have: name, description, trigger, steps."""
        return []

    def on_message_pre(self, message: str) -> Optional[str]:
        """Called before processing a user message. Return modified message or None."""
        return None

    def on_message_post(self, message: str, response: str) -> Optional[str]:
        """Called after generating a response. Return modified response or None."""
        return None


PLUGINS_DIR = Path(__file__).parent


def discover_plugins() -> list[type]:
    """Discover all plugin classes in the plugins directory."""
    plugin_classes = []

    for path in PLUGINS_DIR.glob("*.py"):
        if path.name.startswith("_") or path.name == "base.py":
            continue

        module_name = f"miguel.agent.plugins.{path.stem}"
        try:
            spec = importlib.util.spec_from_file_location(module_name, path)
            if spec and spec.loader:
                module = importlib.util.module_from_spec(spec)
                sys.modules[module_name] = module
                spec.loader.exec_module(module)

                for attr_name in dir(module):
                    attr = getattr(module, attr_name)
                    if (
                        isinstance(attr, type)
                        and issubclass(attr, MiguelPlugin)
                        and attr is not MiguelPlugin
                    ):
                        plugin_classes.append(attr)
        except Exception:
            continue

    return plugin_classes


def load_plugins() -> list[MiguelPlugin]:
    """Load and initialize all discovered plugins."""
    instances = []
    for cls in discover_plugins():
        try:
            instance = cls()
            instance.on_load()
            instances.append(instance)
        except Exception:
            continue
    return instances


def get_plugin_tools(plugins: list[MiguelPlugin]) -> list:
    """Collect all tools from loaded plugins."""
    tools = []
    for plugin in plugins:
        try:
            tools.extend(plugin.get_tools())
        except Exception:
            continue
    return tools
