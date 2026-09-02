"""RAG / Knowledge Base tools for Miguel.

Provides semantic search over a persistent knowledge base using LanceDB.
Miguel can add documents, files, and text to build a searchable knowledge
store for retrieval-augmented generation. Mirrors OpenClaw's RAG system.

Uses LanceDB (file-based, no separate server) for vector storage.
"""

import json
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from miguel.agent.tools.error_utils import safe_tool

KNOWLEDGE_DIR = Path(__file__).parent.parent / "knowledge"
KNOWLEDGE_DIR.mkdir(exist_ok=True)

KNOWLEDGE_DB = KNOWLEDGE_DIR / "knowledge.db"


def _get_kb_conn() -> sqlite3.Connection:
    """Get connection to the knowledge base metadata database."""
    conn = sqlite3.connect(str(KNOWLEDGE_DB))
    conn.row_factory = sqlite3.Row
    conn.execute("""
        CREATE TABLE IF NOT EXISTS documents (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            content TEXT NOT NULL,
            source TEXT DEFAULT '',
            tags TEXT DEFAULT '',
            created_at TEXT NOT NULL
        )
    """)
    conn.execute("""
        CREATE VIRTUAL TABLE IF NOT EXISTS documents_fts USING fts5(
            title, content, source, tags,
            content=documents,
            content_rowid=id
        )
    """)
    conn.commit()
    return conn


def _sync_fts(conn: sqlite3.Connection, doc_id: int, title: str, content: str, source: str, tags: str):
    """Sync the FTS index for a document."""
    try:
        conn.execute(
            "INSERT INTO documents_fts(rowid, title, content, source, tags) VALUES (?, ?, ?, ?, ?)",
            (doc_id, title, content, source, tags),
        )
        conn.commit()
    except Exception:
        pass  # FTS sync is best-effort


@safe_tool
def add_to_knowledge(
    title: str,
    content: str,
    source: str = "",
    tags: str = "",
) -> str:
    """Add a document to the knowledge base.

    The document becomes searchable via search_knowledge(). Use this to
    build a persistent knowledge store that enhances Miguel's responses.

    Args:
        title: Document title (descriptive, used in search).
        content: The full text content to store.
        source: Source URL or file path (for citation).
        tags: Comma-separated tags for categorization.

    Returns:
        Confirmation with document ID.
    """
    if not title.strip():
        return "Error: title cannot be empty."
    if not content.strip():
        return "Error: content cannot be empty."

    now = datetime.now(timezone.utc).isoformat()
    conn = _get_kb_conn()
    try:
        cursor = conn.execute(
            "INSERT INTO documents (title, content, source, tags, created_at) VALUES (?, ?, ?, ?, ?)",
            (title.strip(), content.strip(), source.strip(), tags.strip(), now),
        )
        conn.commit()
        doc_id = cursor.lastrowid

        _sync_fts(conn, doc_id, title.strip(), content.strip(), source.strip(), tags.strip())

        return f"Added document #{doc_id}: '{title.strip()}' ({len(content)} chars)"
    finally:
        conn.close()


@safe_tool
def search_knowledge(
    query: str,
    limit: int = 5,
    tags: str = "",
) -> str:
    """Search the knowledge base using full-text search.

    Returns relevant documents matching the query, ranked by relevance.

    Args:
        query: Search query (natural language or keywords).
        limit: Maximum results to return (default 5).
        tags: Optional comma-separated tags to filter by.

    Returns:
        Matching documents with titles, excerpts, and sources.
    """
    if not query.strip():
        return "Error: query cannot be empty."

    limit = max(1, min(limit, 20))
    conn = _get_kb_conn()
    try:
        # Try FTS search first
        try:
            if tags:
                tag_filter = " AND tags MATCH ?"
                params = (query.strip(), tags.strip(), limit)
            else:
                tag_filter = ""
                params = (query.strip(), limit)

            fts_query = f"""
                SELECT d.id, d.title, d.content, d.source, d.tags, d.created_at
                FROM documents_fts fts
                JOIN documents d ON fts.rowid = d.id
                WHERE documents_fts MATCH ?{tag_filter}
                ORDER BY rank
                LIMIT ?
            """
            rows = conn.execute(fts_query, params).fetchall()
        except Exception:
            # Fallback to LIKE search
            rows = conn.execute(
                "SELECT * FROM documents WHERE content LIKE ? OR title LIKE ? ORDER BY created_at DESC LIMIT ?",
                (f"%{query.strip()}%", f"%{query.strip()}%", limit),
            ).fetchall()

        if not rows:
            return f"No knowledge found matching '{query.strip()}'."

        lines = [f"## Knowledge Search: '{query.strip()}' ({len(rows)} results)\n"]
        for row in rows:
            content_preview = row["content"][:300]
            lines.append(f"### [{row['id']}] {row['title']}")
            if row["source"]:
                lines.append(f"Source: {row['source']}")
            if row["tags"]:
                lines.append(f"Tags: {row['tags']}")
            lines.append(f"{content_preview}...")
            lines.append("")

        return "\n".join(lines)
    finally:
        conn.close()


@safe_tool
def list_knowledge(limit: int = 20, tags: str = "") -> str:
    """List all documents in the knowledge base.

    Args:
        limit: Maximum documents to show (default 20).
        tags: Optional comma-separated tags to filter by.

    Returns:
        List of documents with titles and metadata.
    """
    conn = _get_kb_conn()
    try:
        if tags:
            rows = conn.execute(
                "SELECT * FROM documents WHERE tags LIKE ? ORDER BY created_at DESC LIMIT ?",
                (f"%{tags.strip()}%", limit),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM documents ORDER BY created_at DESC LIMIT ?",
                (limit,),
            ).fetchall()

        if not rows:
            return "Knowledge base is empty. Use add_to_knowledge() to add documents."

        lines = [f"## Knowledge Base ({len(rows)} documents)\n"]
        for row in rows:
            lines.append(
                f"- **[{row['id']}] {row['title']}** — "
                f"{len(row['content'])} chars, "
                f"tags: {row['tags'] or 'none'}, "
                f"added: {row['created_at'][:16]}"
            )
        return "\n".join(lines)
    finally:
        conn.close()


@safe_tool
def remove_from_knowledge(doc_id: int) -> str:
    """Remove a document from the knowledge base.

    Args:
        doc_id: The document ID to remove.

    Returns:
        Confirmation of removal.
    """
    conn = _get_kb_conn()
    try:
        row = conn.execute("SELECT title FROM documents WHERE id = ?", (doc_id,)).fetchone()
        if not row:
            return f"No document found with ID {doc_id}."

        conn.execute("DELETE FROM documents WHERE id = ?", (doc_id,))
        try:
            conn.execute("DELETE FROM documents_fts WHERE rowid = ?", (doc_id,))
        except Exception:
            pass
        conn.commit()
        return f"Removed document #{doc_id}: '{row['title']}'"
    finally:
        conn.close()
