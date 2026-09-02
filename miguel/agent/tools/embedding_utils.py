"""Embedding utilities for Miguel's semantic search.

Provides text embedding using sentence-transformers (if available) or
a lightweight TF-IDF fallback. Used by memory_search.py for vector
similarity.

Design: Tries sentence-transformers first (best quality), falls back
to a simple TF-IDF approach using only stdlib + math (always available).
"""

import math
import re
from typing import Optional

# Lazy-loaded model
_model = None
_use_transformers = True


def _load_model():
    """Load the sentence-transformers model, or set fallback flag."""
    global _model, _use_transformers
    if _model is not None:
        return _model
    try:
        from sentence_transformers import SentenceTransformer
        _model = SentenceTransformer("all-MiniLM-L6-v2")
    except ImportError:
        _use_transformers = False
        _model = None
    return _model


def embed(text: str) -> list[float]:
    """Generate an embedding vector for the given text.

    Returns a list of floats. Uses sentence-transformers if available,
    otherwise falls back to TF-IDF bag-of-words (lower quality but
    always available).
    """
    if not text.strip():
        return []

    model = _load_model()

    if model and _use_transformers:
        vector = model.encode(text, normalize_embeddings=True)
        return vector.tolist()

    # Fallback: simple TF-IDF-like embedding using word frequencies
    return _tfidf_embed(text)


def chunk_text(text: str, chunk_size: int = 400, overlap: int = 80) -> list[str]:
    """Split text into overlapping chunks for embedding.

    Long documents are split into chunks of ~chunk_size tokens with
    overlap tokens of context preserved between chunks. This gives
    better semantic search over long content.

    Args:
        text: The text to chunk.
        chunk_size: Target tokens per chunk (default 400).
        overlap: Overlap tokens between chunks (default 80).

    Returns:
        List of text chunks. Returns [text] if text fits in one chunk.
    """
    # Approximate: 1 token ≈ 4 chars
    chars_per_token = 4
    chunk_chars = chunk_size * chars_per_token
    overlap_chars = overlap * chars_per_token

    if len(text) <= chunk_chars:
        return [text]

    chunks = []
    start = 0
    while start < len(text):
        end = start + chunk_chars

        # Try to break at a sentence or paragraph boundary
        if end < len(text):
            # Look for paragraph break
            para_break = text.rfind("\n\n", start + chunk_chars // 2, end)
            if para_break > start:
                end = para_break + 2
            else:
                # Look for sentence break
                sentence_break = text.rfind(". ", start + chunk_chars // 2, end)
                if sentence_break > start:
                    end = sentence_break + 2

        chunks.append(text[start:end].strip())
        start = end - overlap_chars  # Overlap with next chunk

        if start >= len(text):
            break

    return [c for c in chunks if c]  # Filter empty chunks


def embed_batch(texts: list[str]) -> list[list[float]]:
    """Embed multiple texts efficiently."""
    model = _load_model()

    if model and _use_transformers:
        vectors = model.encode(texts, normalize_embeddings=True, batch_size=32)
        return [v.tolist() for v in vectors]

    return [_tfidf_embed(t) for t in texts]


def cosine_similarity(a: list[float], b: list[float]) -> float:
    """Compute cosine similarity between two vectors."""
    if not a or not b or len(a) != len(b):
        return 0.0

    dot = sum(x * y for x, y in zip(a, b))
    norm_a = math.sqrt(sum(x * x for x in a))
    norm_b = math.sqrt(sum(x * x for x in b))

    if norm_a == 0 or norm_b == 0:
        return 0.0
    return dot / (norm_a * norm_b)


# --- TF-IDF Fallback ---

# Fixed vocabulary of 256 common English + programming terms for consistent dimensions
_VOCAB: Optional[list[str]] = None


def _get_vocab() -> list[str]:
    global _VOCAB
    if _VOCAB is not None:
        return _VOCAB
    # Common terms that help distinguish different topics
    _VOCAB = (
        "user file code test data memory search error model config tool agent "
        "function class method import return value type list dict set tuple "
        "string number boolean none true false if else for while try except "
        "def async await yield from import as with open read write close "
        "path directory server client request response api http url json "
        "database table query insert update delete select where create "
        "python javascript html css docker container image build run "
        "git commit push pull branch merge diff status log version "
        "prompt system assistant message context token window limit "
        "plan task step progress complete pending capability improvement "
        "web search result page content link text title description "
        "session history conversation turn compact summary state save "
        "schedule cron job trigger execute background process thread "
        "plugin hook event handler callback register listen emit "
        "permission approve deny block allow safe validate check "
        "cost price token input output cache usage budget track "
        "skill template pattern workflow automate batch loop iterate "
        "spawn agent delegate coordinate team member sub role name "
        "telegram discord slack channel webhook message send reply "
        "browser page click type screenshot navigate open close "
        "image generate audio speech voice media file pdf csv "
        "knowledge document source tag index embed vector score "
        "redis sqlite sql fts5 lancedb lance chromium playwright "
        "anthropic claude openai groq google gemini deepseek ollama "
        "error warning critical debug info trace log monitor health "
        "backup recovery restore rollback snapshot checkpoint undo "
        "network socket port host bind listen connect timeout retry"
    ).split()
    return _VOCAB


def _tokenize(text: str) -> list[str]:
    """Simple word tokenization."""
    return re.findall(r"[a-z_][a-z0-9_]*", text.lower())


def _tfidf_embed(text: str) -> list[float]:
    """Simple TF-IDF-like embedding using a fixed vocabulary."""
    vocab = _get_vocab()
    words = _tokenize(text)
    if not words:
        return [0.0] * len(vocab)

    # Term frequency
    tf = {}
    for w in words:
        tf[w] = tf.get(w, 0) + 1

    total = len(words)
    vector = []
    for term in vocab:
        freq = tf.get(term, 0) / total if total > 0 else 0.0
        # Apply log scaling
        vector.append(math.log1p(freq * 100))

    # L2 normalize
    norm = math.sqrt(sum(x * x for x in vector))
    if norm > 0:
        vector = [x / norm for x in vector]

    return vector
