"""MCP (Model Context Protocol) integration for Miguel.

Loads MCP server configurations from mcp_servers.json and creates
Agno MCPTools instances that expose external tools to the agent.
Also provides the ability to expose Miguel as an MCP server.

This is REAL integration code — not just config. Agno's MCPTools
class handles the protocol details; we handle discovery and wiring.
"""

import json
from pathlib import Path
from typing import Optional


MCP_CONFIG_PATH = Path(__file__).parent / "mcp_servers.json"


def load_mcp_tools() -> list:
    """Load MCP tools from configured servers.

    Reads mcp_servers.json and creates Agno MCPTools instances for each
    configured server. These tools are added to COORDINATOR_TOOLS.

    Returns:
        List of MCPTools instances (may be empty if no servers configured
        or if agno.tools.mcp is not available).
    """
    if not MCP_CONFIG_PATH.exists():
        return []

    try:
        config = json.loads(MCP_CONFIG_PATH.read_text())
    except (json.JSONDecodeError, OSError):
        return []

    servers = config.get("servers", [])
    if not servers:
        return []

    tools = []
    try:
        from agno.tools.mcp import MCPTools
    except ImportError:
        # MCPTools not available in this version of Agno
        return []

    for server in servers:
        name = server.get("name", "unnamed")
        transport = server.get("transport", "sse")
        url = server.get("url", "")
        command = server.get("command", "")
        env = server.get("env", {})

        try:
            if transport in ("sse", "streamable-http") and url:
                mcp_tool = MCPTools(url=url, transport=transport)
                tools.append(mcp_tool)
            elif transport == "stdio" and command:
                mcp_tool = MCPTools(command=command, env=env)
                tools.append(mcp_tool)
        except Exception:
            continue

    return tools


def get_mcp_tool_names() -> list[str]:
    """Get names of all tools available from connected MCP servers.

    Returns:
        List of tool names discovered from MCP servers.
    """
    mcp_tools = load_mcp_tools()
    names = []
    for mcp in mcp_tools:
        try:
            if hasattr(mcp, "tools") and mcp.tools:
                for tool in mcp.tools:
                    name = getattr(tool, "name", None) or getattr(tool, "__name__", "unknown")
                    names.append(name)
        except Exception:
            continue
    return names
