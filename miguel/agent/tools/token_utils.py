"""Token counting utilities for Miguel.

Provides accurate token estimation using tiktoken (cl100k_base encoding),
replacing the chars/3.5 heuristic. Falls back to heuristic if tiktoken
is unavailable.

Used by: context_tools, compact_tools, server.py, memory_search
"""

from miguel.agent.config import MODEL_CONTEXT_LIMITS, COORDINATOR_MODEL_ID

# Lazy-load tokenizer (expensive init, cache at module level)
_tokenizer = None
_USE_TIKTOKEN = True


def _get_tokenizer():
    """Get or create the cached tokenizer instance."""
    global _tokenizer, _USE_TIKTOKEN
    if _tokenizer is not None:
        return _tokenizer
    try:
        import tiktoken
        _tokenizer = tiktoken.get_encoding("cl100k_base")
    except (ImportError, Exception):
        _USE_TIKTOKEN = False
        _tokenizer = None
    return _tokenizer


def count_tokens(text: str) -> int:
    """Count tokens accurately using tiktoken, with heuristic fallback.

    Uses cl100k_base encoding which slightly overestimates for Claude
    (safe direction — better to think you have less space than more).
    """
    if not text:
        return 0
    tokenizer = _get_tokenizer()
    if tokenizer and _USE_TIKTOKEN:
        return len(tokenizer.encode(text))
    # Fallback: chars/4 for code-heavy content (more conservative than /3.5)
    return int(len(text) / 4)


def estimate_tokens_fast(text: str) -> int:
    """Fast heuristic estimation without tokenizer. Use for non-critical paths."""
    if not text:
        return 0
    return int(len(text) / 4)


def get_context_limit(model_id: str = "") -> int:
    """Get context window token limit for a model."""
    if not model_id:
        model_id = COORDINATOR_MODEL_ID
    return MODEL_CONTEXT_LIMITS.get(model_id, MODEL_CONTEXT_LIMITS["default"])


# Output token reservation — ensures space for the model's response
OUTPUT_TOKEN_RESERVE = 4_096


def get_effective_limit(model_id: str = "", system_overhead: int = 15_000) -> int:
    """Get effective context limit (total - system overhead - output reserve)."""
    return get_context_limit(model_id) - system_overhead - OUTPUT_TOKEN_RESERVE
