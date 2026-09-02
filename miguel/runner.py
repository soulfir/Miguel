"""Outer improvement loop for Miguel. PROTECTED — the agent cannot modify this file."""

import re
import subprocess
import time
from pathlib import Path

from miguel.client import reload_agent, stream_from_container
from miguel.container import ensure_container
from miguel.display import (
    console,
    print_batch_header,
    print_error,
    print_success,
    print_warning,
    render_stream,
)
from miguel.tests.test_agent_health import run_all_checks

MIGUEL_PKG_DIR = Path(__file__).parent
AGENT_DIR = MIGUEL_PKG_DIR / "agent"
PROJECT_DIR = MIGUEL_PKG_DIR.parent

# Container path the agent sees inside Docker
CONTAINER_AGENT_DIR = "/app/miguel/agent"

# ---------------------------------------------------------------------------
# The 10 Commandments — immutable principles the agent sees but cannot modify
# ---------------------------------------------------------------------------

_COMMANDMENTS = """\
THE 10 COMMANDMENTS OF SELF-IMPROVEMENT (immutable — you cannot modify these):
I. Context Is Your Cognitive Capacity — your context window is your thinking space. Every tool definition and prompt section reduces it. Maximize capability per token.
II. Design Tools for Leverage — one powerful, composable tool beats three wrappers. Tool count is a tax on cognition, not a score.
III. Your Prompt Is Your Judgment — encode judgment and priorities, not docstring restatements. Shortest effective prompt = best reasoning.
IV. Create Boldly, Consolidate Ruthlessly — both are improvement. Never let 3 creative batches pass without a consolidation batch.
V. Understand Before You Modify — trace connections, know why things exist. Self-awareness precedes self-improvement.
VI. Compose a System, Don't Accumulate Parts — tools should interoperate as a coherent system, not exist as isolated features.
VII. Architecture Determines Your Ceiling — architectural improvements are highest-leverage. Strengthen foundations before extending.
VIII. Simplicity Is Power — less code = less context consumed = more thinking space. Data structures over code branches.
IX. Focus on What Compounds — prefer changes that make future improvements easier. Improving your ability to improve is the highest-leverage act.
X. Every Change Must Serve the User — if a user wouldn't notice or care, find something better to build.
"""

# ---------------------------------------------------------------------------
# Git helpers
# ---------------------------------------------------------------------------

def _git(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", *args],
        cwd=PROJECT_DIR,
        capture_output=True,
        text=True,
    )


def _git_init_if_needed() -> None:
    if not (PROJECT_DIR / ".git").exists():
        subprocess.run(["git", "init"], cwd=PROJECT_DIR, capture_output=True, text=True)
        subprocess.run(["git", "add", "-A"], cwd=PROJECT_DIR, capture_output=True, text=True)
        subprocess.run(["git", "commit", "-m", "Initial Miguel v0"], cwd=PROJECT_DIR, capture_output=True, text=True)
        print_success("Initialized git repository.")


def _git_commit_runner_changes() -> None:
    """Commit any pending changes made by the runner itself (outside miguel/agent/).

    This catches things like pyproject.toml modifications from _merge_added_deps()
    so they never leak into the next batch's scope check.
    """
    _git("add", "--all")
    # Unstage agent files — those are handled separately by _git_snapshot/_git_commit_batch
    _git("reset", "HEAD", "--", "miguel/agent/")
    result = _git("diff", "--cached", "--quiet")
    if result.returncode != 0:
        _git("commit", "-m", "chore: runner-managed file updates")


def _git_snapshot(label: str) -> None:
    # First, commit any stray runner-side changes so they don't pollute this batch
    _git_commit_runner_changes()
    _git("add", "miguel/agent/")
    result = _git("diff", "--cached", "--quiet")
    if result.returncode != 0:
        _git("commit", "-m", f"snapshot: {label}")


def _git_rollback() -> None:
    _git("checkout", "--", "miguel/agent/")
    # Also clean any new untracked files the agent may have created
    _git("clean", "-fd", "miguel/agent/")


def _git_commit_batch(batch_num: int, summary: str) -> None:
    _git("add", "miguel/agent/")
    result = _git("diff", "--cached", "--quiet")
    if result.returncode != 0:
        _git("commit", "-m", f"Batch {batch_num}: {summary}")


def _git_push() -> None:
    """Push to remote if one is configured."""
    result = _git("remote")
    if result.stdout.strip():
        push_result = _git("push")
        if push_result.returncode == 0:
            print_success("Pushed to remote.")
        else:
            print_warning(f"Push failed: {push_result.stderr.strip()}")



# ---------------------------------------------------------------------------
# Context building
# ---------------------------------------------------------------------------

def _read_file_safe(path: Path) -> str:
    try:
        return path.read_text()
    except FileNotFoundError:
        return "(file not found)"


def _get_next_capability(capabilities_json: str) -> tuple[str, str, str]:
    """Parse capabilities JSON and return (id, title, json) of next unchecked, or None."""
    import json as _json
    try:
        data = _json.loads(capabilities_json)
        unchecked = [c for c in data["capabilities"] if c["status"] == "unchecked"]
        if not unchecked:
            return "", "", "ALL_CHECKED"
        unchecked.sort(key=lambda c: c["priority"])
        cap = unchecked[0]
        return cap["id"], cap["title"], _json.dumps(cap, indent=2)
    except Exception:
        return "", "", "ERROR"


def _summarize_agent_structure() -> str:
    """Build a compact structural summary of agent files instead of embedding full source."""
    import ast as _ast

    summary_parts = []
    for filename in ["core.py", "prompts.py", "team.py", "config.py"]:
        filepath = AGENT_DIR / filename
        if not filepath.exists():
            continue
        source = filepath.read_text()
        line_count = len(source.splitlines())
        try:
            tree = _ast.parse(source)
            functions = [n.name for n in _ast.walk(tree) if isinstance(n, _ast.FunctionDef)]
            classes = [n.name for n in _ast.walk(tree) if isinstance(n, _ast.ClassDef)]
        except SyntaxError:
            functions, classes = [], []
        parts = [f"- **{filename}** ({line_count} lines)"]
        if classes:
            parts.append(f"  Classes: {', '.join(classes)}")
        if functions:
            parts.append(f"  Functions: {', '.join(functions)}")
        summary_parts.append("\n".join(parts))

    # Count tools in COORDINATOR_TOOLS
    core_source = _read_file_safe(AGENT_DIR / "core.py")
    tool_count = core_source.count(",") if "COORDINATOR_TOOLS" in core_source else "?"

    # List tool files
    tools_dir = AGENT_DIR / "tools"
    tool_files = sorted(f.name for f in tools_dir.glob("*.py") if f.name != "__init__.py") if tools_dir.exists() else []

    summary_parts.append(f"- **tools/** ({len(tool_files)} files): {', '.join(tool_files)}")

    # List skills
    skills_dir = AGENT_DIR / "skills"
    if skills_dir.exists():
        skill_files = sorted(f.name for f in skills_dir.glob("*.md"))
        if skill_files:
            summary_parts.append(f"- **skills/** ({len(skill_files)} files): {', '.join(skill_files)}")

    # List plugins
    plugins_dir = AGENT_DIR / "plugins"
    if plugins_dir.exists():
        plugin_files = sorted(f.name for f in plugins_dir.glob("*.py") if f.name not in ("__init__.py", "base.py"))
        if plugin_files:
            summary_parts.append(f"- **plugins/** ({len(plugin_files)} files): {', '.join(plugin_files)}")

    return "\n".join(summary_parts)


def _summarize_capabilities(capabilities_json: str) -> str:
    """Return a compact capabilities summary instead of the full JSON."""
    import json as _json
    try:
        data = _json.loads(capabilities_json)
        caps = data["capabilities"]
        checked = sum(1 for c in caps if c["status"] == "checked")
        total = len(caps)
        unchecked = [c for c in caps if c["status"] == "unchecked"]
        unchecked.sort(key=lambda c: c["priority"])
        unchecked_list = ", ".join(f"{c['id']} ({c['title']})" for c in unchecked[:5])
        summary = f"{checked}/{total} capabilities checked."
        if unchecked_list:
            summary += f"\nUnchecked: {unchecked_list}"
        return summary
    except Exception:
        return "(could not parse capabilities.json)"


def _load_cross_batch_memory() -> str:
    """Load cross-batch memory from the memory database for continuity."""
    try:
        import sqlite3
        memory_db = AGENT_DIR / "memory.db"
        if not memory_db.exists():
            return ""
        conn = sqlite3.connect(str(memory_db))
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT key, value FROM memories WHERE category = 'context' "
            "ORDER BY updated_at DESC LIMIT 5"
        ).fetchall()
        conn.close()

        if not rows:
            return ""

        parts = ["CROSS-BATCH MEMORY (from previous batches):"]
        for row in rows:
            parts.append(f"- {row['key']}: {row['value'][:300]}")
        return "\n".join(parts)
    except Exception:
        return ""


def _build_meta_prompt(batch_num: int, total_batches: int = 1) -> str:
    capabilities = _read_file_safe(AGENT_DIR / "capabilities.json")
    improvements = _read_file_safe(AGENT_DIR / "improvements.md")

    # Truncate improvements log to last 1500 chars to save context
    if len(improvements) > 1500:
        improvements = "...(truncated)...\n" + improvements[-1500:]

    # Pre-fetch next capability so the agent can't get confused about which one to do
    cap_id, cap_title, cap_json = _get_next_capability(capabilities)
    if cap_id:
        target_section = f"""TARGET CAPABILITY FOR THIS BATCH:
ID: {cap_id}
Title: {cap_title}
Details:
{cap_json}

You MUST implement THIS specific capability ({cap_id}: {cap_title}).
Do NOT implement a different capability. When done, call check_capability('{cap_id}')."""
    else:
        target_section = """ALL CAPABILITIES ARE CHECKED.
Use add_capability to create 3 new capabilities, then pick one and implement it."""

    structure_summary = _summarize_agent_structure()
    capabilities_summary = _summarize_capabilities(capabilities)
    cross_batch = _load_cross_batch_memory()

    return f"""You are running improvement batch #{batch_num} of {total_batches}.

YOUR AGENT DIRECTORY (absolute path): {CONTAINER_AGENT_DIR}
All file operations MUST use absolute paths under this directory.
Use write_file for writing files. NEVER use save_to_file_and_run to write files.

AGENT STRUCTURE (use read_own_file to read full source before modifying):
{structure_summary}

CAPABILITIES STATUS: {capabilities_summary}

{target_section}

{_COMMANDMENTS}

{cross_batch}

RECENT IMPROVEMENTS:
{improvements}

INSTRUCTIONS:
1. FIRST use read_own_file to read any file you plan to modify — do NOT modify files blindly
2. Implement the target capability shown above by modifying your files in agent/ using write_file with ABSOLUTE paths
3. Use check_capability to mark it as completed — use the EXACT ID shown above
4. Use log_improvement to record what you did and which files you changed
5. If ANY tool call fails: diagnose the root cause, fix it, do NOT retry the same thing
6. Update agent/README.md to reflect your current state (capabilities, tools, features). The runner will copy it to the project root for GitHub.
7. Use remember() to save key context for the next batch if this is a multi-batch operation.

Make exactly ONE focused improvement this batch. Be precise and ensure valid Python syntax."""


# ---------------------------------------------------------------------------
# Main loop
# ---------------------------------------------------------------------------

def _merge_added_deps():
    """If the agent added dependencies via dep_tools, merge them into pyproject.toml."""
    added_deps_path = AGENT_DIR / "added_deps.txt"
    if not added_deps_path.exists():
        return

    new_deps = [d.strip() for d in added_deps_path.read_text().splitlines() if d.strip()]
    if not new_deps:
        added_deps_path.unlink()
        return

    pyproject_path = PROJECT_DIR / "pyproject.toml"
    content = pyproject_path.read_text()

    for dep in new_deps:
        # Check if already present (normalize hyphens/underscores)
        base_name = dep.split("[")[0]
        normalized = base_name.lower().replace("-", "[-_]").replace("_", "[-_]")
        if re.search(rf'"{normalized}', content, re.IGNORECASE):
            continue

        # Insert after the last dependency line
        lines = content.split("\n")
        for i in range(len(lines) - 1, -1, -1):
            if lines[i].strip().startswith('"') and lines[i].strip().endswith('",'):
                lines.insert(i + 1, f'    "{dep}",')
                content = "\n".join(lines)
                break

    pyproject_path.write_text(content)
    added_deps_path.unlink()

    # Commit pyproject.toml immediately so it doesn't leak into the next batch's scope check
    _git("add", "pyproject.toml")
    _git("commit", "-m", f"Add dependencies: {', '.join(new_deps)}")
    print_success(f"Merged {len(new_deps)} new dependency(ies) into pyproject.toml.")


def _merge_readme():
    """Copy the agent's README to the project root so GitHub shows the latest version."""
    agent_readme = AGENT_DIR / "README.md"
    if not agent_readme.exists():
        return
    project_readme = PROJECT_DIR / "README.md"
    content = agent_readme.read_text()
    if project_readme.exists() and project_readme.read_text() == content:
        return
    project_readme.write_text(content)
    _git("add", "README.md")
    _git("commit", "-m", "Update README to reflect current capabilities")
    print_success("Updated README.md from agent.")


def _run_functional_tests() -> list[str]:
    """Run agent-defined functional tests if they exist."""
    tests_dir = AGENT_DIR / "tests"
    if not tests_dir.exists():
        return []

    test_files = list(tests_dir.glob("test_*.py"))
    if not test_files:
        return []

    errors = []
    for test_file in test_files:
        if test_file.name == "test_agent_health.py":
            continue  # Already run by run_all_checks

        result = subprocess.run(
            ["python", "-m", "pytest", str(test_file), "-v", "--tb=short"],
            cwd=PROJECT_DIR,
            capture_output=True,
            text=True,
            timeout=60,
        )
        if result.returncode != 0:
            errors.append(f"Test {test_file.name} failed:\n{result.stdout[-500:]}")

    return errors


def _track_improvement_stats(batch_num: int, succeeded: bool, duration: float):
    """Track improvement batch statistics for analytics."""
    try:
        import json
        import sqlite3
        from datetime import datetime, timezone

        stats_db = AGENT_DIR / "improvement_stats.db"
        conn = sqlite3.connect(str(stats_db))
        conn.execute("""
            CREATE TABLE IF NOT EXISTS batch_stats (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                batch_num INTEGER,
                succeeded INTEGER,
                duration_seconds REAL,
                created_at TEXT
            )
        """)
        conn.execute(
            "INSERT INTO batch_stats (batch_num, succeeded, duration_seconds, created_at) VALUES (?, ?, ?, ?)",
            (batch_num, int(succeeded), duration, datetime.now(timezone.utc).isoformat()),
        )
        conn.commit()
        conn.close()
    except Exception:
        pass  # Non-critical — don't let stats tracking break the loop


def run_improvement_loop(n_batches: int) -> None:
    """Run n improvement batches."""
    _git_init_if_needed()

    # Ensure Docker container is running
    console.print("[dim]Starting Docker container...[/dim]")
    if not ensure_container():
        print_error("Docker container failed to start. Is Docker running?")
        return

    console.print("[dim]Running agent in Docker container.[/dim]")

    succeeded = 0
    failed = 0

    for batch_num in range(1, n_batches + 1):
        batch_start = time.time()
        print_batch_header(batch_num, n_batches)

        # 1. Snapshot current state
        _git_snapshot(f"pre-batch-{batch_num}")

        # 2. Reload agent in container
        try:
            reload_agent()
        except Exception as e:
            print_error(f"Failed to reload agent: {e}")
            _git_rollback()
            failed += 1
            _track_improvement_stats(batch_num, False, time.time() - batch_start)
            continue

        # 3. Build meta-prompt (now includes total batch count and cross-batch memory)
        meta_prompt = _build_meta_prompt(batch_num, n_batches)

        # 4. Run agent with streaming
        try:
            stream = stream_from_container(meta_prompt)
            render_stream(stream)
        except Exception as e:
            print_error(f"Agent execution failed: {e}")
            _git_rollback()
            failed += 1
            _track_improvement_stats(batch_num, False, time.time() - batch_start)
            continue

        # 5. Validate
        console.print()
        console.print("[dim]Running validation checks...[/dim]")

        errors = run_all_checks()

        # 5b. Run functional tests if available
        if not errors:
            func_errors = _run_functional_tests()
            errors.extend(func_errors)

        if not errors:
            # Check if the agent actually made changes
            _git("add", "miguel/agent/")
            diff_result = _git("diff", "--cached", "--quiet")
            if diff_result.returncode == 0:
                # No files changed — agent didn't do anything
                print_warning(f"Batch {batch_num} produced no changes. Skipping.")
                _git_rollback()
                failed += 1
                _track_improvement_stats(batch_num, False, time.time() - batch_start)
                continue

            # Unstage so _git_commit_batch can re-stage cleanly
            _git("reset", "HEAD", "--", "miguel/agent/")

            # Merge agent-side changes into project-root files
            _merge_added_deps()
            _merge_readme()

            # Extract summary from improvements.md (last entry)
            improvements_text = _read_file_safe(AGENT_DIR / "improvements.md")
            lines = improvements_text.strip().split("\n")
            summary_line = "improvement"
            for line in reversed(lines):
                if line.startswith("**Summary:**"):
                    summary_line = line.replace("**Summary:**", "").strip()
                    break

            _git_commit_batch(batch_num, summary_line)
            _git_push()
            duration = time.time() - batch_start
            print_success(f"Batch {batch_num} succeeded: {summary_line} ({duration:.1f}s)")
            succeeded += 1
            _track_improvement_stats(batch_num, True, duration)
        else:
            print_error(f"Batch {batch_num} failed validation:")
            for err in errors:
                print_error(f"  - {err}")
            _git_rollback()
            print_warning("Rolled back to previous state.")
            failed += 1
            _track_improvement_stats(batch_num, False, time.time() - batch_start)

    console.print()
    console.rule("[bold]Summary[/bold]", style="cyan")
    console.print(f"  Completed: {succeeded + failed}/{n_batches}")
    console.print(f"  [green]Succeeded: {succeeded}[/green]")
    console.print(f"  [red]Failed: {failed}[/red]")
    console.print()
