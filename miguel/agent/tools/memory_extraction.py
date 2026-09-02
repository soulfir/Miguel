"""Automatic memory extraction from conversations.

After every N conversation turns, runs a cheap LLM call to extract
memorable facts from the exchange (user preferences, corrections,
project context, key decisions) and stores them automatically.

Mirrors Claudius's automatic memory extraction service.
"""

import json
from datetime import datetime, timezone
from typing import Optional

# Rate limit: extract every N turns
EXTRACT_EVERY_N_TURNS = 3

# Track turn count per session
_turn_counts: dict[str, int] = {}


def should_extract(session_id: str) -> bool:
    """Check if we should run extraction for this session based on turn count."""
    count = _turn_counts.get(session_id, 0) + 1
    _turn_counts[session_id] = count
    return count % EXTRACT_EVERY_N_TURNS == 0


def extract_memories(user_message: str, assistant_response: str, session_id: str = "") -> list[dict]:
    """Extract memorable facts from a conversation exchange.

    Uses a cheap LLM call to identify things worth remembering.
    Returns list of extracted memories (may be empty).
    """
    if not user_message.strip() or not assistant_response.strip():
        return []

    # Skip very short exchanges (unlikely to contain memorable info)
    if len(user_message) < 20 and len(assistant_response) < 50:
        return []

    try:
        from agno.agent import Agent
        from miguel.agent.config import create_model

        extractor = Agent(
            name="MemoryExtractor",
            model=create_model("subagent"),
            instructions=[
                "You extract memorable facts from conversations. "
                "Return a JSON array of objects, each with: "
                '{"key": "short_label", "value": "the info", "category": "preference|fact|context"}\n'
                "Categories:\n"
                "- preference: User preferences, how they like things done\n"
                "- fact: Factual information learned (names, roles, tech stack)\n"
                "- context: Project context, ongoing work, goals\n\n"
                "Rules:\n"
                "- Only extract genuinely useful, non-obvious information\n"
                "- Skip greetings, confirmations, and ephemeral details\n"
                "- Keep values concise (under 200 chars)\n"
                "- Return [] if nothing worth remembering\n"
                "- Return ONLY the JSON array, no other text"
            ],
            markdown=False,
        )

        # Truncate to avoid spending too many tokens on extraction
        user_excerpt = user_message[:500]
        assistant_excerpt = assistant_response[:500]

        prompt = f"USER: {user_excerpt}\n\nASSISTANT: {assistant_excerpt}"
        response = extractor.run(prompt)
        content = response.content if hasattr(response, "content") else str(response)

        # Parse JSON from response
        # Handle cases where LLM wraps in markdown code blocks
        content = content.strip()
        if content.startswith("```"):
            content = content.split("```")[1]
            if content.startswith("json"):
                content = content[4:]
        content = content.strip()

        memories = json.loads(content)
        if not isinstance(memories, list):
            return []

        # Validate structure
        valid = []
        for m in memories:
            if isinstance(m, dict) and m.get("key") and m.get("value"):
                valid.append({
                    "key": str(m["key"])[:100],
                    "value": str(m["value"])[:500],
                    "category": m.get("category", "fact"),
                })
        return valid

    except (json.JSONDecodeError, Exception):
        return []


def store_extracted_memories(memories: list[dict]):
    """Store extracted memories in the database with source='auto_extract'."""
    if not memories:
        return

    try:
        from miguel.agent.tools.memory_tools import _get_conn
        from miguel.agent.tools.memory_search import embed_and_store

        now = datetime.now(timezone.utc).isoformat()
        conn = _get_conn()

        for mem in memories:
            key = mem["key"]
            value = mem["value"]
            category = mem.get("category", "fact")

            # Dedup: check if similar key+category already exists
            existing = conn.execute(
                "SELECT id, value FROM memories WHERE key = ? AND category = ?",
                (key, category),
            ).fetchone()

            if existing:
                # Update if value is meaningfully different
                if existing["value"] != value:
                    conn.execute(
                        "UPDATE memories SET value = ?, updated_at = ? WHERE id = ?",
                        (value, now, existing["id"]),
                    )
                    # Re-embed
                    embed_and_store(existing["id"], f"{key} {value}")
            else:
                cursor = conn.execute(
                    "INSERT INTO memories (key, value, category, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
                    (key, value, category, now, now),
                )
                # Embed the new memory
                embed_and_store(cursor.lastrowid, f"{key} {value}")

        conn.commit()
        conn.close()
    except Exception:
        pass  # Non-critical — don't break the conversation


def run_extraction(user_message: str, assistant_response: str, session_id: str = ""):
    """Full extraction pipeline: check rate limit, extract, store.

    Call this from server.py after each conversation turn.
    """
    if not should_extract(session_id):
        return

    memories = extract_memories(user_message, assistant_response, session_id)
    store_extracted_memories(memories)
