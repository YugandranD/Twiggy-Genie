"""Centralized configuration and safe .env loading. Never expose secrets to clients."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

ROOT_DIR = Path(__file__).resolve().parents[1]
load_dotenv(ROOT_DIR / ".env", override=False)

# Approximate USD per 1M tokens for transparent cost estimation in evals.
# Actual billing depends on provider tier/free quota and current pricing.
MODEL_PRICING_USD_PER_1M: dict[str, tuple[float, float]] = {
    "gemini-3.1-flash-lite": (0.10, 0.40),
    "gemini-flash-lite-latest": (0.10, 0.40),
    "gemini-3-flash-preview": (0.30, 2.50),
    "gemini-flash-latest": (0.30, 2.50),
    "gemini-2.5-flash": (0.30, 2.50),
    "gemini-2.5-flash-lite": (0.10, 0.40),
    "gemini-2.5-pro": (1.25, 10.00),
    "gemini-2.0-flash": (0.10, 0.40),
    "openai/gpt-oss-120b": (0.15, 0.60),
    "openai/gpt-oss-20b": (0.08, 0.30),
    "qwen/qwen3.8-27b": (0.20, 0.60),
    "llama-3.3-70b-versatile": (0.59, 0.79),
    "llama-3.1-8b-instant": (0.05, 0.08),
    "meta-llama/llama-4-scout-17b-16e-instruct": (0.11, 0.34),
}


def _bool_env(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


def _int_env(name: str, default: int, minimum: int = 1, maximum: int = 120) -> int:
    try:
        val = int(os.getenv(name, str(default)).strip())
    except ValueError:
        return default
    return max(minimum, min(maximum, val))


def _float_env(name: str, default: float, minimum: float = 0.0, maximum: float = 120.0) -> float:
    try:
        val = float(os.getenv(name, str(default)).strip())
    except ValueError:
        return default
    return max(minimum, min(maximum, val))


@dataclass(frozen=True)
class Settings:
    gemini_api_key: str
    gemini_model: str
    groq_api_key: str
    groq_model: str
    llm_provider: str
    enable_fallback: bool
    llm_timeout_seconds: float
    llm_max_tool_rounds: int
    db_path: str
    stage_seconds: int
    word_delay: float
    allowed_hosts: list[str]
    high_value_threshold: int = 2000


def get_settings() -> Settings:
    """Read current settings from environment (supports runtime overrides in tests/evals)."""
    provider = (os.getenv("LLM_PROVIDER") or "gemini").strip().lower()
    if provider not in ("gemini", "groq", "fallback"):
        provider = "gemini"
    raw_hosts = os.getenv("ALLOWED_HOSTS", "localhost,127.0.0.1,testserver")
    hosts = [h.strip() for h in raw_hosts.split(",") if h.strip()] or [
        "localhost",
        "127.0.0.1",
        "testserver",
    ]
    for env in ("VERCEL_URL","VERCEL_BRANCH_URL","VERCEL_PROJECT_PRODUCTION_URL"):
        hostname=os.getenv(env)
        if hostname and hostname not in hosts:
            hosts.append(hostname)
    return Settings(
        gemini_api_key=(os.getenv("GEMINI_API_KEY") or "").strip(),
        gemini_model=(os.getenv("GEMINI_MODEL") or "gemini-3.1-flash-lite").strip()
        or "gemini-3.1-flash-lite",
        groq_api_key=(os.getenv("GROQ_API_KEY") or "").strip(),
        groq_model=(os.getenv("GROQ_MODEL") or "openai/gpt-oss-120b").strip()
        or "openai/gpt-oss-120b",
        llm_provider=provider,
        enable_fallback=_bool_env("ENABLE_FALLBACK", True),
        llm_timeout_seconds=_float_env("LLM_TIMEOUT_SECONDS", 20.0, 1.0, 90.0),
        llm_max_tool_rounds=_int_env("LLM_MAX_TOOL_ROUNDS", 6, 1, 12),
        db_path=os.getenv("TWIGGY_DB", "twiggy.db"),
        stage_seconds=_int_env("STAGE_SECONDS", 30, 1, 3600),
        word_delay=_float_env("WORD_DELAY", 0.012, 0.0, 0.2),
        allowed_hosts=hosts,
    )


def estimate_cost_usd(model: str, input_tokens: int, output_tokens: int) -> float:
    rates = MODEL_PRICING_USD_PER_1M.get(model)
    if not rates:
        for key, pair in MODEL_PRICING_USD_PER_1M.items():
            if model.startswith(key):
                rates = pair
                break
    if not rates:
        return 0.0
    in_rate, out_rate = rates
    return round((input_tokens * in_rate + output_tokens * out_rate) / 1_000_000, 6)
