"""Automated code testing and validation tools for Miguel.

Provides pytest integration, linting via ruff, test creation, and
tool registration validation. Implements cap-023.

These tools are usable by both the coordinator (for self-improvement
validation) and the Coder sub-agent (for quality checks).
"""

import subprocess
import ast
from pathlib import Path
from typing import Optional

from miguel.agent.tools.error_utils import safe_tool

AGENT_DIR = Path(__file__).parent.parent
TESTS_DIR = AGENT_DIR / "tests"
TESTS_DIR.mkdir(exist_ok=True)
PROJECT_DIR = AGENT_DIR.parent.parent  # miguel/ project root


@safe_tool
def run_tests(pattern: str = "", verbose: bool = True) -> str:
    """Run pytest tests, optionally filtered by pattern.

    Runs tests from the agent/tests/ directory. Can filter by filename
    pattern or test name pattern.

    Args:
        pattern: Optional filter — filename (e.g. 'test_memory') or
            test name pattern (e.g. '-k test_recall'). Empty runs all tests.
        verbose: Show detailed output (default True).

    Returns:
        Test results with pass/fail counts and any error details.
    """
    cmd = ["python", "-m", "pytest", str(TESTS_DIR)]

    if verbose:
        cmd.append("-v")
    cmd.append("--tb=short")
    cmd.append("--no-header")

    if pattern:
        pattern = pattern.strip()
        if pattern.startswith("-k"):
            # Test name filter
            cmd.extend(pattern.split())
        elif pattern.startswith("test_"):
            # Filename filter
            test_file = TESTS_DIR / f"{pattern}.py" if not pattern.endswith(".py") else TESTS_DIR / pattern
            if test_file.exists():
                cmd = ["python", "-m", "pytest", str(test_file), "-v", "--tb=short", "--no-header"]
            else:
                return f"Test file not found: {test_file.name}. Available: {', '.join(f.name for f in TESTS_DIR.glob('test_*.py'))}"
        else:
            cmd.extend(["-k", pattern])

    try:
        result = subprocess.run(
            cmd, cwd=str(PROJECT_DIR), capture_output=True, text=True, timeout=120,
        )
        output = result.stdout
        if result.stderr and "error" in result.stderr.lower():
            output += f"\nSTDERR:\n{result.stderr[-500:]}"

        # Truncate if too long
        if len(output) > 3000:
            output = output[:1500] + "\n...(truncated)...\n" + output[-1500:]

        status = "PASSED" if result.returncode == 0 else "FAILED"
        return f"## Test Results: {status}\n\n```\n{output}\n```"

    except subprocess.TimeoutExpired:
        return "Tests timed out after 120 seconds."
    except FileNotFoundError:
        return "pytest not found. Install with: pip install pytest"


@safe_tool
def create_test(file_name: str, test_code: str) -> str:
    """Create a test file in agent/tests/.

    The file is syntax-checked before writing. Test files should follow
    pytest conventions (functions starting with test_).

    Args:
        file_name: Test file name (e.g. 'test_memory_tools'). Prefix 'test_'
            is added automatically if missing. Extension '.py' added if missing.
        test_code: The Python test code to write.

    Returns:
        Confirmation with file path, or error if syntax is invalid.
    """
    if not file_name.strip():
        return "Error: file_name cannot be empty."
    if not test_code.strip():
        return "Error: test_code cannot be empty."

    name = file_name.strip()
    if not name.startswith("test_"):
        name = f"test_{name}"
    if not name.endswith(".py"):
        name += ".py"

    # Syntax check
    try:
        ast.parse(test_code)
    except SyntaxError as e:
        return f"Syntax error in test code: {e}"

    path = TESTS_DIR / name
    path.write_text(test_code)

    # Count test functions
    tree = ast.parse(test_code)
    test_fns = [n.name for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name.startswith("test_")]

    return f"Created {path.relative_to(AGENT_DIR)} with {len(test_fns)} test(s): {', '.join(test_fns)}"


@safe_tool
def validate_tool_registration() -> str:
    """Verify all tools in COORDINATOR_TOOLS are properly importable and callable.

    Checks that every tool registered in core.py can be imported and has
    the expected callable interface. Catches broken imports and registration
    errors before they surface at runtime.

    Returns:
        Validation report with pass/fail for each tool.
    """
    try:
        from miguel.agent.core import COORDINATOR_TOOLS
    except Exception as e:
        return f"CRITICAL: Cannot import COORDINATOR_TOOLS: {e}"

    ok = 0
    errors = []

    for i, tool in enumerate(COORDINATOR_TOOLS):
        try:
            if callable(tool) and hasattr(tool, "__name__"):
                name = tool.__name__
            elif hasattr(tool, "__class__"):
                name = f"{tool.__class__.__name__}#{i}"
            else:
                name = f"tool#{i}"

            # Check it's callable or an Agno toolkit instance
            if not (callable(tool) or hasattr(tool, "functions")):
                errors.append(f"- {name}: not callable and no .functions attribute")
                continue

            ok += 1
        except Exception as e:
            errors.append(f"- tool#{i}: {e}")

    total = len(COORDINATOR_TOOLS)
    lines = [f"## Tool Registration: {ok}/{total} OK"]

    if errors:
        lines.append(f"\n**{len(errors)} issue(s):**")
        lines.extend(errors)
    else:
        lines.append("All tools properly registered.")

    return "\n".join(lines)


@safe_tool
def lint_file(file_path: str) -> str:
    """Run ruff linter on a Python file and return issues.

    Args:
        file_path: Path to the Python file to lint.

    Returns:
        Lint results with issue descriptions, or confirmation of clean code.
    """
    path = Path(file_path)
    if not path.exists():
        return f"File not found: {file_path}"
    if not path.suffix == ".py":
        return "Only Python (.py) files can be linted."

    try:
        result = subprocess.run(
            ["python", "-m", "ruff", "check", str(path), "--output-format=text"],
            capture_output=True, text=True, timeout=30,
        )

        if result.returncode == 0:
            return f"Clean: no lint issues in {path.name}"

        output = result.stdout.strip()
        if len(output) > 2000:
            output = output[:2000] + "\n...(truncated)"

        issue_count = output.count("\n") + 1
        return f"## Lint: {issue_count} issue(s) in {path.name}\n\n```\n{output}\n```"

    except FileNotFoundError:
        return "ruff not found. Install with: pip install ruff"
    except subprocess.TimeoutExpired:
        return "Lint timed out after 30 seconds."
