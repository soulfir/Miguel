"""Git integration tools for Miguel.

Deep git awareness — status, diff, commit, log, branch management.
Mirrors Claudius's git context injection and worktree isolation.
"""

import subprocess
from pathlib import Path
from typing import Optional

from miguel.agent.tools.error_utils import safe_tool

# Default git working directory — user_files or project root
# Inside Docker, /app is the project root (read-only), /app/user_files is writable
USER_FILES_DIR = Path("/app/user_files")


def _git(*args: str, cwd: str = "") -> tuple[int, str, str]:
    """Run a git command and return (returncode, stdout, stderr)."""
    work_dir = cwd or str(USER_FILES_DIR)
    result = subprocess.run(
        ["git", *args],
        cwd=work_dir,
        capture_output=True,
        text=True,
        timeout=30,
    )
    return result.returncode, result.stdout, result.stderr


@safe_tool
def git_status(cwd: str = "") -> str:
    """Get the current git status of a repository.

    Shows branch, staged changes, unstaged changes, and untracked files.

    Args:
        cwd: Working directory (default: user_files).

    Returns:
        Formatted git status output.
    """
    code, out, err = _git("status", cwd=cwd)
    if code != 0:
        if "not a git repository" in err:
            return f"Not a git repository at {cwd or USER_FILES_DIR}. Use `git_init()` to initialize."
        return f"Git error: {err}"

    # Also get branch info
    _, branch, _ = _git("branch", "--show-current", cwd=cwd)

    return f"**Branch:** {branch.strip() or 'detached HEAD'}\n\n{out}"


@safe_tool
def git_diff(
    staged: bool = False,
    file_path: str = "",
    cwd: str = "",
) -> str:
    """Show git diff (unstaged or staged changes).

    Args:
        staged: If True, show staged changes (--cached). Default: unstaged.
        file_path: Optional specific file to diff.
        cwd: Working directory.

    Returns:
        Diff output.
    """
    args = ["diff"]
    if staged:
        args.append("--cached")
    if file_path:
        args.extend(["--", file_path])

    code, out, err = _git(*args, cwd=cwd)
    if code != 0:
        return f"Git error: {err}"

    return out if out.strip() else "No changes."


@safe_tool
def git_log(
    count: int = 10,
    oneline: bool = True,
    cwd: str = "",
) -> str:
    """Show recent git commit history.

    Args:
        count: Number of commits to show (default 10).
        oneline: If True, show one line per commit. If False, show full details.
        cwd: Working directory.

    Returns:
        Git log output.
    """
    count = min(max(1, count), 50)
    args = ["log", f"-{count}"]
    if oneline:
        args.append("--oneline")
    else:
        args.append("--format=medium")

    code, out, err = _git(*args, cwd=cwd)
    if code != 0:
        return f"Git error: {err}"

    return out if out.strip() else "No commits yet."


@safe_tool
def git_commit(
    message: str,
    files: str = ".",
    cwd: str = "",
) -> str:
    """Stage files and create a git commit.

    Args:
        message: Commit message.
        files: Files to stage (space-separated). Use '.' for all changes.
        cwd: Working directory.

    Returns:
        Commit confirmation with hash.
    """
    # Stage files
    for f in files.split():
        code, _, err = _git("add", f, cwd=cwd)
        if code != 0:
            return f"Failed to stage '{f}': {err}"

    # Commit
    code, out, err = _git("commit", "-m", message, cwd=cwd)
    if code != 0:
        if "nothing to commit" in out + err:
            return "Nothing to commit — working tree clean."
        return f"Commit failed: {err}"

    return f"Committed: {out.strip()}"


@safe_tool
def git_branch(
    name: str = "",
    checkout: bool = False,
    list_all: bool = False,
    cwd: str = "",
) -> str:
    """Manage git branches.

    Args:
        name: Branch name to create or switch to. Empty = show current.
        checkout: If True, switch to the branch (create if needed).
        list_all: If True, list all branches.
        cwd: Working directory.

    Returns:
        Branch info or confirmation.
    """
    if list_all:
        code, out, _ = _git("branch", "-a", cwd=cwd)
        return out if out.strip() else "No branches."

    if not name:
        code, out, _ = _git("branch", "--show-current", cwd=cwd)
        return f"Current branch: {out.strip() or 'detached HEAD'}"

    if checkout:
        code, out, err = _git("checkout", "-B", name, cwd=cwd)
    else:
        code, out, err = _git("branch", name, cwd=cwd)

    if code != 0:
        return f"Branch operation failed: {err}"

    return f"Branch '{name}': {out.strip() or 'created/switched'}"


@safe_tool
def git_init(cwd: str = "") -> str:
    """Initialize a new git repository.

    Args:
        cwd: Directory to initialize (default: user_files).

    Returns:
        Confirmation of initialization.
    """
    code, out, err = _git("init", cwd=cwd)
    if code != 0:
        return f"Git init failed: {err}"
    return f"Initialized git repository: {out.strip()}"


@safe_tool
def git_context(cwd: str = "") -> str:
    """Get a comprehensive git context summary for the current repository.

    Includes branch, recent commits, and status — useful for injecting
    into system prompt context.

    Args:
        cwd: Working directory.

    Returns:
        Structured git context summary.
    """
    lines = ["## Git Context\n"]

    # Branch
    _, branch, _ = _git("branch", "--show-current", cwd=cwd)
    lines.append(f"**Branch:** {branch.strip() or 'N/A'}")

    # Recent commits
    _, log, _ = _git("log", "-5", "--oneline", cwd=cwd)
    if log.strip():
        lines.append(f"\n**Recent commits:**\n```\n{log.strip()}\n```")

    # Status
    _, status, _ = _git("status", "--short", cwd=cwd)
    if status.strip():
        lines.append(f"\n**Changes:**\n```\n{status.strip()}\n```")
    else:
        lines.append("\n**Changes:** Working tree clean")

    return "\n".join(lines)
