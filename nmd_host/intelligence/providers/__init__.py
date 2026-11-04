"""LLM provider interface + swappable adapters.

All adapters are optional-dependency: the library is only imported when the
provider is constructed, so the rule-based pipeline never needs them. Adapters
are selected via ``NMD_LLM_PROVIDER`` (openai | anthropic | gemini | qwen |
nvidia | ollama | openrouter | other) plus the matching API key/model env vars.

``other`` is the generic OpenAI-compatible endpoint: set ``NMD_LLM_MODEL``,
``NMD_LLM_API_KEY`` and ``NMD_LLM_BASE_URL`` (model + base URL may also live
in ``nebulonmd.cfg`` under ``[llm]``; the key always stays in ``.env``).

The extraction system now includes robust JSON parsing with multiple fallback
strategies to handle various model output formats. If ``NMD_LLM_EXTRACTOR_LENIENT``
is enabled, the system will extract partial data even when the full JSON is
malformed, falling back to rule-based extraction only as a last resort.

Every adapter returns a standardized ``LLMResponse`` (no provider-specific
response shape) and raises only the typed ``LLM*Error`` hierarchy below, so
Step 6 callers (agent runtime) never depend on an SDK-specific contract.
``provider_from_env()`` wraps the adapter in bounded, backoff rate-limit
retries (``NMD_LLM_MAX_RETRIES``).

Layout:
    providers/base.py           — contract, errors, usage, JSON parsing
    providers/openai_compat.py  — OpenAI + compatible adapters, retry wrapper
    providers/anthropic.py      — Anthropic adapter
    providers/gemini.py         — Gemini adapter
"""

from __future__ import annotations

import os

from nmd_host.utils.env_helpers import env_int as _env_int
from .anthropic import AnthropicProvider
from .base import (
    BaseLLMProvider,
    LLMInvalidResponseError,
    LLMProvider,
    LLMProviderError,
    LLMRateLimitError,
    LLMResponse,
    LLMTimeoutError,
    LLMTokenLimitError,
    LLMUnavailableError,
    _classify_sdk_error,
    _ensure_llm_env_from_cfg,
    _extract_json,
    _log_usage,
    _parse_json,
    _respond,
    _usage_common,
    estimate_tokens,
    usage_logger,
)
from .gemini import GeminiProvider
from .openai_compat import (
    NvidiaProvider,
    OllamaProvider,
    OpenAIProvider,
    OpenRouterProvider,
    OtherProvider,
    QwenProvider,
    RetryingLLMProvider,
)

_PROVIDERS = {
    "openai": OpenAIProvider,
    "ollama": OllamaProvider,
    "qwen": QwenProvider,
    "nvidia": NvidiaProvider,
    "anthropic": AnthropicProvider,
    "gemini": GeminiProvider,
    "openrouter": OpenRouterProvider,
    "other": OtherProvider,
}


def provider_from_env(max_retries: int | None = None) -> LLMProvider:
    """Build the provider named by ``NMD_LLM_PROVIDER`` from environment config.

    Non-secret settings fall back to ``nebulonmd.cfg`` ``[llm]`` when the env
    is empty; ``NMD_LLM_API_KEY`` is read from ``.env``/environment only.
    The adapter is wrapped in a ``RetryingLLMProvider`` (bounded backoff on
    rate limits, ``NMD_LLM_MAX_RETRIES`` attempts) unless ``max_retries=0``.
    """
    _ensure_llm_env_from_cfg()
    name = os.environ.get("NMD_LLM_PROVIDER", "").strip().lower()
    if name not in _PROVIDERS:
        raise LLMProviderError(
            f"NMD_LLM_PROVIDER={name or '(unset)'!r}; expected one of "
            f"{sorted(_PROVIDERS)}"
        )
    provider = _PROVIDERS[name]()
    if max_retries is None:
        max_retries = _env_int("NMD_LLM_MAX_RETRIES", 3)
    if max_retries > 0:
        return RetryingLLMProvider(provider, max_retries=max_retries)
    return provider


def provider_from_env_with_model(
    model: str | None = None, max_retries: int | None = None
) -> LLMProvider:
    """Build the provider from env, optionally overriding the model.

    If ``model`` is provided, it replaces the default model for that provider.
    ``NMD_LLM_API_KEY`` is read from ``.env``/environment only, never cfg.
    """
    _ensure_llm_env_from_cfg()
    name = os.environ.get("NMD_LLM_PROVIDER", "").strip().lower()
    if name not in _PROVIDERS:
        raise LLMProviderError(
            f"NMD_LLM_PROVIDER={name or '(unset)'!r}; expected one of "
            f"{sorted(_PROVIDERS)}"
        )
    provider_cls = _PROVIDERS[name]
    provider = provider_cls(model=model) if model else provider_cls()
    if max_retries is None:
        max_retries = _env_int("NMD_LLM_MAX_RETRIES", 3)
    if max_retries > 0:
        return RetryingLLMProvider(provider, max_retries=max_retries)
    return provider


__all__ = [
    "AnthropicProvider",
    "BaseLLMProvider",
    "GeminiProvider",
    "LLMInvalidResponseError",
    "LLMProvider",
    "LLMProviderError",
    "LLMRateLimitError",
    "LLMResponse",
    "LLMTimeoutError",
    "LLMTokenLimitError",
    "LLMUnavailableError",
    "NvidiaProvider",
    "OllamaProvider",
    "OpenAIProvider",
    "OpenRouterProvider",
    "OtherProvider",
    "QwenProvider",
    "RetryingLLMProvider",
    "estimate_tokens",
    "provider_from_env",
    "provider_from_env_with_model",
    "_PROVIDERS",
    "_classify_sdk_error",
    "_ensure_llm_env_from_cfg",
    "_extract_json",
    "_log_usage",
    "_parse_json",
    "_respond",
    "_usage_common",
    "usage_logger",
]
