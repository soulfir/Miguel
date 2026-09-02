"""Skill system for Miguel — reusable prompt-based workflows.

Skills are markdown files with YAML frontmatter stored in agent/skills/.
They package common workflows (commit, debug, research, review) as
reusable prompt templates. Mirrors Claudius's bundled skill system.

Miguel can create its own skills during self-improvement batches.
"""

import json
from pathlib import Path
from typing import Optional

from miguel.agent.tools.error_utils import safe_tool

SKILLS_DIR = Path(__file__).parent.parent / "skills"
SKILLS_DIR.mkdir(exist_ok=True)


def _parse_skill(path: Path) -> dict:
    """Parse a skill markdown file with YAML-like frontmatter."""
    content = path.read_text()
    skill = {"name": path.stem, "path": str(path)}

    # Parse frontmatter between --- markers
    if content.startswith("---"):
        parts = content.split("---", 2)
        if len(parts) >= 3:
            frontmatter = parts[1].strip()
            body = parts[2].strip()

            for line in frontmatter.split("\n"):
                if ":" in line:
                    key, val = line.split(":", 1)
                    skill[key.strip()] = val.strip()

            skill["body"] = body
        else:
            skill["body"] = content
    else:
        skill["body"] = content

    return skill


def _load_all_skills() -> dict:
    """Load all skills from the skills directory."""
    skills = {}
    for path in SKILLS_DIR.glob("*.md"):
        try:
            skill = _parse_skill(path)
            skills[skill["name"]] = skill
        except Exception:
            continue
    return skills


@safe_tool
def list_skills() -> str:
    """List all available skills.

    Returns:
        Formatted list of skills with descriptions.
    """
    skills = _load_all_skills()

    if not skills:
        return "No skills available. Use `create_skill()` to create one."

    lines = ["## Available Skills\n"]
    for name, skill in sorted(skills.items()):
        desc = skill.get("description", "No description")
        trigger = skill.get("trigger", "manual")
        lines.append(f"- **{name}** — {desc} (trigger: {trigger})")

    return "\n".join(lines)


@safe_tool
def run_skill(
    skill_name: str,
    context: str = "",
) -> str:
    """Execute a skill by injecting its instructions into the current context.

    The skill's body is returned as instructions to follow. The agent should
    execute these instructions step by step.

    Args:
        skill_name: Name of the skill to run.
        context: Additional context to pass to the skill (e.g., file path, error message).

    Returns:
        The skill's instructions to execute.
    """
    skills = _load_all_skills()
    if skill_name not in skills:
        available = list(skills.keys()) if skills else ["none"]
        return f"Skill '{skill_name}' not found. Available: {', '.join(available)}"

    skill = skills[skill_name]
    body = skill.get("body", "")

    # Replace context placeholder
    if context:
        body = body.replace("{{context}}", context)
        body = body.replace("{{input}}", context)

    return f"## Executing Skill: {skill_name}\n\n{body}"


@safe_tool
def create_skill(
    name: str,
    description: str,
    trigger: str,
    steps: str,
) -> str:
    """Create a new reusable skill.

    Skills are saved as markdown files that can be invoked later with run_skill().
    Miguel can create skills to package common workflows.

    Args:
        name: Skill name (used as filename, no spaces — use hyphens).
        description: One-line description of what the skill does.
        trigger: When to use this skill (e.g., "when user asks to commit",
            "when debugging an error", "manual").
        steps: The skill's instructions as markdown. Use {{context}} or {{input}}
            as placeholders for runtime context.

    Returns:
        Confirmation of skill creation.
    """
    safe_name = "".join(c if c.isalnum() or c in "-_" else "-" for c in name.lower())
    path = SKILLS_DIR / f"{safe_name}.md"

    content = f"""---
name: {safe_name}
description: {description}
trigger: {trigger}
---

{steps}
"""

    path.write_text(content)

    return f"Skill '{safe_name}' created at {path.relative_to(Path(__file__).parent.parent)}"


@safe_tool
def edit_skill(
    skill_name: str,
    new_steps: str = "",
    new_description: str = "",
) -> str:
    """Edit an existing skill's steps or description.

    Args:
        skill_name: Name of the skill to edit.
        new_steps: New step instructions (replaces body). Empty = no change.
        new_description: New description. Empty = no change.

    Returns:
        Confirmation of edit.
    """
    skills = _load_all_skills()
    if skill_name not in skills:
        return f"Skill '{skill_name}' not found."

    skill = skills[skill_name]
    path = Path(skill["path"])

    desc = new_description if new_description else skill.get("description", "")
    trigger = skill.get("trigger", "manual")
    steps = new_steps if new_steps else skill.get("body", "")

    content = f"""---
name: {skill_name}
description: {desc}
trigger: {trigger}
---

{steps}
"""
    path.write_text(content)
    return f"Skill '{skill_name}' updated."


@safe_tool
def delete_skill(skill_name: str) -> str:
    """Delete a skill.

    Args:
        skill_name: Name of the skill to delete.

    Returns:
        Confirmation of deletion.
    """
    skills = _load_all_skills()
    if skill_name not in skills:
        return f"Skill '{skill_name}' not found."

    path = Path(skills[skill_name]["path"])
    path.unlink()
    return f"Skill '{skill_name}' deleted."
