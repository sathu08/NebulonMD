"""Typed LLM failure contract shared by every provider adapter.

Kept separate from :mod:`nmd_host.intelligence.providers.base` so JSON
helpers can raise the same errors without a circular import.
"""

from __future__ import annotations

__all__ = [
    "LLMInvalidResponseError",
    "LLMProviderError",
    "LLMRateLimitError",
    "LLMTimeoutError",
    "LLMTokenLimitError",
    "LLMUnavailableError",
]


class LLMProviderError(RuntimeError):
    """Base class for every LLM failure (predictable for Step 6 callers)."""

    pass


class LLMTimeoutError(LLMProviderError):
    """The provider did not answer within its configured time budget."""

    pass


class LLMUnavailableError(LLMProviderError):
    """The provider endpoint was unreachable or returned a 5xx."""

    pass


class LLMRateLimitError(LLMProviderError):
    """The provider rate-limited the request; retry after backoff."""

    pass


class LLMTokenLimitError(LLMProviderError):
    """Request/context exceeded the provider's token or context window."""

    pass


class LLMInvalidResponseError(LLMProviderError):
    """The provider replied with something unusable (not the requested shape)."""

    pass
