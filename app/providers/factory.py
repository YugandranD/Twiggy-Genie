"""Provider factory resolving Gemini, Groq, and honest fallback availability."""

from __future__ import annotations

from ..config import Settings, get_settings
from .base import LLMProvider
from .gemini import GeminiProvider
from .groq import GroqProvider

# Optional test hook for mocked provider evaluation/unit tests.
_override_providers: list[LLMProvider] | None = None


def set_override_providers(providers: list[LLMProvider] | None) -> None:
    global _override_providers
    _override_providers = providers


def build_provider_chain(settings: Settings | None = None) -> list[LLMProvider]:
    """Return ordered list of configured LLM providers (primary, then optional secondary)."""
    if _override_providers is not None:
        return list(_override_providers)
    cfg = settings or get_settings()
    if cfg.llm_provider == "fallback":
        return []

    chain: list[LLMProvider] = []
    if cfg.llm_provider == "groq":
        if cfg.groq_api_key:
            chain.append(GroqProvider(cfg.groq_api_key, cfg.groq_model))
        if cfg.enable_fallback and cfg.gemini_api_key:
            chain.append(GeminiProvider(cfg.gemini_api_key, cfg.gemini_model))
    else:
        if cfg.gemini_api_key:
            chain.append(GeminiProvider(cfg.gemini_api_key, cfg.gemini_model))
        if cfg.enable_fallback and cfg.groq_api_key:
            chain.append(GroqProvider(cfg.groq_api_key, cfg.groq_model))
    return chain


def get_provider_status(settings: Settings | None = None) -> dict:
    """Expose honest runtime provider status (NEVER expose API keys)."""
    cfg = settings or get_settings()
    chain = build_provider_chain(cfg)
    active = chain[0] if chain else None
    reason = None
    if not active:
        if cfg.llm_provider == "fallback":
            reason = "Configured to use rule-based fallback"
        elif not cfg.gemini_api_key and not cfg.groq_api_key:
            reason = "No GEMINI_API_KEY or GROQ_API_KEY configured"
        else:
            reason = f"{cfg.llm_provider.upper()}_API_KEY not configured"
    return {
        "configured_primary": cfg.llm_provider,
        "active_provider": active.name if active else "fallback",
        "active_model": active.model if active else "deterministic-rule-parser",
        "fallback_enabled": cfg.enable_fallback,
        "is_fallback": active is None,
        "fallback_reason": reason,
        "gemini_configured": bool(cfg.gemini_api_key),
        "groq_configured": bool(cfg.groq_api_key),
        "gemini_model": cfg.gemini_model,
        "groq_model": cfg.groq_model,
    }
