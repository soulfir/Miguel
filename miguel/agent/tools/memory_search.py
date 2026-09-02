"""Semantic memory search for Miguel.

Provides hybrid vector + keyword search over the memory database with
temporal decay and MMR diversity. Mirrors OpenClaw's memory-search system.

Works with or without sentence-transformers: falls back to TF-IDF
embeddings when the ML library is unavailable.
"""

import json
import math
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from miguel.agent.tools.error_utils import safe_tool
from miguel.agent.tools.embedding_utils import embed, cosine_similarity

MEMORY_DB = Path(__file__).parent.parent / "memory.db"

# Temporal decay: half-life in days (score halves every 30 days of inactivity)
DECAY_HALF_LIFE_DAYS = 30.0

# Minimum similarity score threshold
DEFAULT_MIN_SCORE = 0.15


def _get_conn() -> sqlite3.Connection:
    """Get connection with extended schema (adds accessed_at, access_count, embedding)."""
    conn = sqlite3.connect(str(MEMORY_DB))
    conn.row_factory = sqlite3.Row

    # Ensure base table exists
    conn.execute("""
        CREATE TABLE IF NOT EXISTS memories (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            key TEXT NOT NULL,
            value TEXT NOT NULL,
            category TEXT NOT NULL DEFAULT 'fact',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
    """)

    # Add columns if missing (idempotent)
    for col, default in [
        ("accessed_at", "''"),
        ("access_count", "0"),
        ("embedding", "NULL"),
        ("source", "'manual'"),
    ]:
        try:
            conn.execute(f"ALTER TABLE memories ADD COLUMN {col} DEFAULT {default}")
        except sqlite3.OperationalError:
            pass  # Column already exists

    conn.commit()
    return conn


def _temporal_decay(accessed_at: str) -> float:
    """Compute temporal decay factor based on last access time."""
    if not accessed_at:
        return 0.5  # Default for never-accessed memories

    try:
        last = datetime.fromisoformat(accessed_at)
        now = datetime.now(timezone.utc)
        days_since = max(0, (now - last).total_seconds() / 86400)
        return 0.5 ** (days_since / DECAY_HALF_LIFE_DAYS)
    except (ValueError, TypeError):
        return 0.5


def _mmr_rerank(results: list[dict], query_embedding: list[float], diversity: float = 0.3) -> list[dict]:
    """Apply Maximal Marginal Relevance to diversify results.

    Balances relevance to query with diversity among selected results.
    diversity=0 means pure relevance, diversity=1 means max diversity.
    """
    if len(results) <= 2:
        return results

    selected = [results[0]]
    remaining = results[1:]

    while remaining and len(selected) < len(results):
        best_score = -1
        best_idx = 0

        for i, candidate in enumerate(remaining):
            c_emb = candidate.get("embedding", [])
            if not c_emb:
                relevance = candidate["score"]
                redundancy = 0
            else:
                relevance = candidate["score"]
                # Max similarity to any already-selected result
                redundancy = max(
                    cosine_similarity(c_emb, s.get("embedding", []))
                    for s in selected
                    if s.get("embedding")
                ) if any(s.get("embedding") for s in selected) else 0

            mmr_score = (1 - diversity) * relevance - diversity * redundancy

            if mmr_score > best_score:
                best_score = mmr_score
                best_idx = i

        selected.append(remaining.pop(best_idx))

    return selected


@safe_tool
def semantic_recall(
    query: str,
    limit: int = 10,
    min_score: float = 0.0,
    categories: str = "",
) -> str:
    """Search memory using semantic similarity + keyword matching.

    Hybrid search combining:
    1. Vector similarity (cosine) for semantic matches
    2. Keyword matching (LIKE) for exact term matches
    3. Temporal decay — recent memories scored higher
    4. MMR reranking for diversity in results

    Args:
        query: Search query (natural language or keywords).
        limit: Maximum results to return (default 10).
        min_score: Minimum similarity score threshold (0.0-1.0, default auto).
        categories: Optional comma-separated category filter (fact, preference, context, summary).

    Returns:
        Ranked memory results with relevance scores.
    """
    if not query or not query.strip():
        return "Error: query cannot be empty."

    limit = max(1, min(limit, 50))
    if min_score <= 0:
        min_score = DEFAULT_MIN_SCORE
    query = query.strip()

    conn = _get_conn()
    try:
        # Get all candidate memories
        if categories:
            cat_list = [c.strip().lower() for c in categories.split(",") if c.strip()]
            placeholders = ",".join("?" * len(cat_list))
            rows = conn.execute(
                f"SELECT * FROM memories WHERE category IN ({placeholders}) ORDER BY updated_at DESC LIMIT 200",
                cat_list,
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM memories ORDER BY updated_at DESC LIMIT 200"
            ).fetchall()

        if not rows:
            return f"No memories found."

        # Embed query
        query_embedding = embed(query)

        # Score each memory
        scored = []
        query_lower = query.lower()

        for row in rows:
            text = f"{row['key']} {row['value']}"

            # Vector similarity
            stored_emb_raw = row["embedding"] if "embedding" in row.keys() else None
            if stored_emb_raw and isinstance(stored_emb_raw, (bytes, str)):
                try:
                    stored_emb = json.loads(stored_emb_raw) if isinstance(stored_emb_raw, str) else json.loads(stored_emb_raw.decode())
                except (json.JSONDecodeError, UnicodeDecodeError):
                    stored_emb = embed(text)
            else:
                stored_emb = embed(text)

            vector_score = cosine_similarity(query_embedding, stored_emb) if query_embedding and stored_emb else 0.0

            # Keyword bonus
            keyword_score = 0.0
            text_lower = text.lower()
            for word in query_lower.split():
                if word in text_lower:
                    keyword_score += 0.15

            # Temporal decay
            accessed = row["accessed_at"] if "accessed_at" in row.keys() else ""
            decay = _temporal_decay(accessed or row["updated_at"])

            # Combined score
            score = (vector_score * 0.6 + min(keyword_score, 0.4)) * decay

            if score >= min_score:
                scored.append({
                    "id": row["id"],
                    "key": row["key"],
                    "value": row["value"],
                    "category": row["category"],
                    "score": round(score, 3),
                    "updated_at": row["updated_at"],
                    "embedding": stored_emb,
                })

        if not scored:
            return f"No memories match '{query}' above threshold {min_score}."

        # Sort by score, then apply MMR for diversity
        scored.sort(key=lambda x: x["score"], reverse=True)
        scored = _mmr_rerank(scored, query_embedding)[:limit]

        # Update access tracking for returned results
        now = datetime.now(timezone.utc).isoformat()
        for item in scored:
            conn.execute(
                "UPDATE memories SET accessed_at = ?, access_count = COALESCE(access_count, 0) + 1 WHERE id = ?",
                (now, item["id"]),
            )
        conn.commit()

        # Format output
        lines = [f"## Semantic Search: '{query}' ({len(scored)} results)\n"]
        for item in scored:
            lines.append(
                f"- [#{item['id']}] ({item['category']}) **{item['key']}**: "
                f"{item['value'][:200]}  "
                f"_(score: {item['score']}, updated: {item['updated_at'][:16]})_"
            )
        return "\n".join(lines)

    finally:
        conn.close()


def embed_and_store(memory_id: int, text: str):
    """Generate and store embedding for a memory. Called after remember().

    For long texts (>400 tokens), chunks the text and stores the embedding
    of the most representative chunk (first chunk, which typically contains
    the key information).
    """
    try:
        from miguel.agent.tools.embedding_utils import chunk_text

        chunks = chunk_text(text)
        if len(chunks) > 1:
            # Embed all chunks, store the best one (first chunk = key info)
            # Future: could store all chunk embeddings in a separate table
            embedding = embed(chunks[0])
        else:
            embedding = embed(text)

        if embedding:
            conn = _get_conn()
            conn.execute(
                "UPDATE memories SET embedding = ? WHERE id = ?",
                (json.dumps(embedding), memory_id),
            )
            conn.commit()
            conn.close()
    except Exception:
        pass
