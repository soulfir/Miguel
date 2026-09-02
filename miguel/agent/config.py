"""Configuration for Miguel agent. Central place for all settings."""

import importlib
import os
from pathlib import Path

AGENT_VERSION = "0.3.0"

# ---------------------------------------------------------------------------
# Provider registry — lazy imports so only the needed SDK must be installed
# ---------------------------------------------------------------------------
# provider name → (agno module path, class name, pip package hint)
_PROVIDERS = {
    "anthropic":  ("agno.models.anthropic",  "Claude",      "anthropic"),
    "deepseek":   ("agno.models.deepseek",   "DeepSeek",    "openai"),
    "google":     ("agno.models.google",      "Gemini",      "google-genai"),
    "groq":       ("agno.models.groq",        "Groq",        "groq"),
    "openai":     ("agno.models.openai",      "OpenAIChat",  "openai"),
    "ollama":     ("agno.models.ollama",      "Ollama",      "ollama"),
    "openrouter": ("agno.models.openrouter",  "OpenRouter",  "openai"),
    "together":   ("agno.models.together",    "Together",     "openai"),
}

# ---------------------------------------------------------------------------
# Model tier system — control cost vs quality tradeoff
# ---------------------------------------------------------------------------
# Each preset: (provider, coordinator_model, subagent_model, batch_model)
_TIER_PRESETS = {
    # Claude tiers
    "economy":  ("anthropic", "claude-haiku-4-5-20251001", "claude-haiku-4-5-20251001", "claude-haiku-4-5-20251001"),
    "balanced": ("anthropic", "claude-sonnet-4-6",         "claude-haiku-4-5-20251001", "claude-sonnet-4-6"),
    "premium":  ("anthropic", "claude-opus-4-6",           "claude-sonnet-4-6",         "claude-opus-4-6"),
    "max":      ("anthropic", "claude-opus-4-6",           "claude-opus-4-6",           "claude-opus-4-6"),
    # Non-Claude tiers
    "deepseek":     ("deepseek",    "deepseek-chat",                    "deepseek-chat",                    "deepseek-chat"),
    "gemini":       ("google",      "gemini-2.5-flash-preview-05-20",   "gemini-2.5-flash-preview-05-20",   "gemini-2.5-flash-preview-05-20"),
    "groq":         ("groq",        "llama-3.3-70b-versatile",          "llama-3.3-70b-versatile",          "llama-3.3-70b-versatile"),
    "ollama":       ("ollama",      "qwen2.5-coder:32b",               "qwen2.5-coder:32b",               "qwen2.5-coder:32b"),
    "openrouter":   ("openrouter",  "deepseek/deepseek-chat-v3-0324",  "deepseek/deepseek-chat-v3-0324",  "deepseek/deepseek-chat-v3-0324"),
}

MODEL_TIER = os.environ.get("MIGUEL_MODEL_TIER", "balanced")
_provider, _coord, _sub, _batch = _TIER_PRESETS.get(MODEL_TIER, _TIER_PRESETS["balanced"])

# Allow per-field env overrides (use `or` to treat empty strings as unset)
MIGUEL_PROVIDER = os.environ.get("MIGUEL_PROVIDER", "") or _provider
COORDINATOR_MODEL_ID = os.environ.get("MIGUEL_COORDINATOR_MODEL", "") or _coord
SUBAGENT_MODEL_ID = os.environ.get("MIGUEL_SUBAGENT_MODEL", "") or _sub
BATCH_MODEL_ID = os.environ.get("MIGUEL_BATCH_MODEL", "") or _batch

# Backward-compatible alias
MODEL_ID = COORDINATOR_MODEL_ID

# User files directory — set by Docker env var, or defaults to <project>/user_files
USER_FILES_DIR = os.environ.get(
    "USER_FILES_DIR",
    str(Path(__file__).parent.parent.parent / "user_files"),
)

# Context window limits per model (tokens)
MODEL_CONTEXT_LIMITS = {
    "claude-opus-4-6": 200_000,
    "claude-sonnet-4-20250514": 200_000,
    "claude-sonnet-4-6": 200_000,
    "claude-haiku-4-5-20251001": 200_000,
    "claude-haiku-3-5-20241022": 200_000,
    "deepseek-chat": 64_000,
    "gemini-2.5-flash-preview-05-20": 1_048_576,
    "llama-3.3-70b-versatile": 128_000,
    "qwen2.5-coder:32b": 32_768,
    "deepseek/deepseek-chat-v3-0324": 64_000,
    "default": 128_000,
}

# ---------------------------------------------------------------------------
# Reasoning / Extended Thinking (Phase 6A)
# ---------------------------------------------------------------------------
# Levels: off, low, medium, high, deep
REASONING_LEVEL = os.environ.get("MIGUEL_REASONING_LEVEL", "off")
_REASONING_STEPS = {
    "off": 0,
    "low": 2,
    "medium": 4,
    "high": 8,
    "deep": 16,
}
REASONING_MAX_STEPS = _REASONING_STEPS.get(REASONING_LEVEL, 0)
REASONING_ENABLED = REASONING_LEVEL != "off"

# ---------------------------------------------------------------------------
# Channel configuration (Phase 4A)
# ---------------------------------------------------------------------------
CHANNELS_CONFIG = os.environ.get(
    "MIGUEL_CHANNELS_CONFIG",
    str(Path(__file__).parent / "channels.json"),
)

# ---------------------------------------------------------------------------
# MCP configuration (Phase 3A)
# ---------------------------------------------------------------------------
MCP_CONFIG = os.environ.get(
    "MIGUEL_MCP_CONFIG",
    str(Path(__file__).parent / "mcp_servers.json"),
)

# ---------------------------------------------------------------------------
# Model factory
# ---------------------------------------------------------------------------
def create_model(role: str = "coordinator"):
    """Create an Agno model instance for the given role.

    Args:
        role: "coordinator", "subagent", or "batch"
    """
    model_id = {"coordinator": COORDINATOR_MODEL_ID, "subagent": SUBAGENT_MODEL_ID, "batch": BATCH_MODEL_ID}[role]
    provider = MIGUEL_PROVIDER

    if provider not in _PROVIDERS:
        available = ", ".join(sorted(_PROVIDERS))
        raise ValueError(f"Unknown provider '{provider}'. Available: {available}")

    module_path, class_name, pip_pkg = _PROVIDERS[provider]
    try:
        mod = importlib.import_module(module_path)
        ModelClass = getattr(mod, class_name)
    except ImportError:
        raise ImportError(f"Provider '{provider}' requires: pip install {pip_pkg}")

    kwargs = {"id": model_id}

    # Provider-specific settings
    if provider == "anthropic":
        kwargs["cache_system_prompt"] = True
    elif provider == "ollama":
        kwargs["host"] = os.environ.get("OLLAMA_HOST", "http://host.docker.internal:11434")

    return ModelClass(**kwargs)


def get_provider_display_name() -> str:
    """Return a human-readable name for the active provider + model."""
    names = {
        "anthropic": "Claude", "deepseek": "DeepSeek", "google": "Gemini",
        "groq": "Groq", "openai": "OpenAI", "ollama": "Ollama",
        "openrouter": "OpenRouter", "together": "Together",
    }
    return names.get(MIGUEL_PROVIDER, MIGUEL_PROVIDER)
