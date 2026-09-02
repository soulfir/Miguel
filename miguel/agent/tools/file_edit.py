"""Surgical file editing tools for Miguel.

Provides find-and-replace and insert-after operations that modify specific
parts of files instead of full overwrites. Safer for self-improvement —
changing one function doesn't risk corrupting the rest of the file.

All edits: create .bak backup, validate Python syntax after edit.
Mirrors Claudius's FileEditTool pattern.
"""

import ast
import shutil
from pathlib import Path

from miguel.agent.tools.error_utils import safe_tool

AGENT_DIR = Path(__file__).parent.parent


def _validate_in_agent_dir(file_path: str) -> tuple[Path, str | None]:
    """Validate the file path is within agent directory. Returns (path, error)."""
    path = Path(file_path).resolve()
    agent_resolved = AGENT_DIR.resolve()
    if not str(path).startswith(str(agent_resolved)):
        return path, f"Error: file must be within {AGENT_DIR}"
    if not path.exists():
        return path, f"Error: file not found: {path}"
    return path, None


def _backup(path: Path) -> Path:
    """Create a .bak backup of a file."""
    bak = path.with_suffix(path.suffix + ".bak")
    shutil.copy2(path, bak)
    return bak


def _validate_python_syntax(path: Path) -> str | None:
    """Validate Python syntax. Returns error message or None if OK."""
    if path.suffix != ".py":
        return None
    try:
        ast.parse(path.read_text())
        return None
    except SyntaxError as e:
        return f"Syntax error at line {e.lineno}: {e.msg}"


@safe_tool
def edit_file(file_path: str, old_text: str, new_text: str) -> str:
    """Replace a specific text fragment in a file.

    Finds old_text in the file and replaces it with new_text.
    Creates a .bak backup before editing. Validates Python syntax after.
    The old_text must be unique in the file (appears exactly once).

    Args:
        file_path: Absolute path to the file to edit.
        old_text: The exact text to find and replace. Must be unique in the file.
        new_text: The replacement text.

    Returns:
        Confirmation of edit, or error if old_text not found/not unique.
    """
    if not old_text:
        return "Error: old_text cannot be empty."
    if old_text == new_text:
        return "Error: old_text and new_text are identical."

    path, error = _validate_in_agent_dir(file_path)
    if error:
        return error

    content = path.read_text()
    count = content.count(old_text)

    if count == 0:
        # Show a hint of what's near the expected location
        snippet = old_text[:60]
        return f"Error: old_text not found in {path.name}. First 60 chars searched: '{snippet}'"
    if count > 1:
        return f"Error: old_text appears {count} times in {path.name}. Provide more context to make it unique."

    # Backup and edit
    _backup(path)
    new_content = content.replace(old_text, new_text, 1)
    path.write_text(new_content)

    # Validate syntax
    syntax_err = _validate_python_syntax(path)
    if syntax_err:
        # Restore from backup
        bak = path.with_suffix(path.suffix + ".bak")
        shutil.copy2(bak, path)
        return f"Edit reverted — syntax error after edit: {syntax_err}"

    lines_changed = abs(new_text.count("\n") - old_text.count("\n"))
    return f"Edited {path.name}: replaced {len(old_text)} chars with {len(new_text)} chars ({lines_changed} line delta). Backup: {path.name}.bak"


@safe_tool
def insert_after(file_path: str, anchor_text: str, new_text: str) -> str:
    """Insert text after a specific anchor line/fragment in a file.

    Finds anchor_text and inserts new_text immediately after it.
    Creates a .bak backup. Validates Python syntax after.

    Args:
        file_path: Absolute path to the file.
        anchor_text: The text to find. new_text is inserted right after this.
        new_text: The text to insert after the anchor.

    Returns:
        Confirmation of insertion, or error if anchor not found.
    """
    if not anchor_text:
        return "Error: anchor_text cannot be empty."
    if not new_text:
        return "Error: new_text cannot be empty."

    path, error = _validate_in_agent_dir(file_path)
    if error:
        return error

    content = path.read_text()
    count = content.count(anchor_text)

    if count == 0:
        return f"Error: anchor_text not found in {path.name}."
    if count > 1:
        return f"Error: anchor_text appears {count} times. Provide more context to make it unique."

    _backup(path)
    idx = content.index(anchor_text) + len(anchor_text)
    new_content = content[:idx] + new_text + content[idx:]
    path.write_text(new_content)

    syntax_err = _validate_python_syntax(path)
    if syntax_err:
        bak = path.with_suffix(path.suffix + ".bak")
        shutil.copy2(bak, path)
        return f"Insert reverted — syntax error after edit: {syntax_err}"

    lines_added = new_text.count("\n")
    return f"Inserted {len(new_text)} chars ({lines_added} lines) after anchor in {path.name}. Backup: {path.name}.bak"
