"""Anthropic Claude adapter."""

from __future__ import annotations

import os

from .base import (
    BaseLLMProvider,
    LLMProviderError,
    LLMResponse,
    _CONFIG_ERROR,
    _classify_sdk_error,
    _respond,
)

__all__ = ["AnthropicProvider"]


class AnthropicProvider(BaseLLMProvider):
    """Anthropic Claude."""

    provider = "anthropic"

    def __init__(self, model: str | None = None, api_key: str | None = None) -> None:
        self.model = model or os.environ.get("NMD_LLM_MODEL", "claude-sonnet-4-20250514")
        key = api_key or os.environ.get("NMD_LLM_API_KEY") or os.environ.get("ANTHROPIC_API_KEY")
        if not key:
            raise LLMProviderError(_CONFIG_ERROR.format(name="Anthropic", provider="anthropic"))
        try:
            import anthropic
        except ImportError as e:
            raise ImportError("Failed to import anthropic") from e

        self._client = anthropic.Anthropic(api_key=key)

    def complete(self, prompt: str, *, system: str | None = None, temperature: float = 0.0) -> LLMResponse:
        try:
            response = self._client.messages.create(
                model=self.model,
                max_tokens=4096,
                temperature=temperature,
                system=system or "",
                messages=[{"role": "user", "content": prompt}],
            )
        except Exception as exc:
            raise _classify_sdk_error(exc) from exc
        text = "".join(block.text for block in response.content if block.type == "text")
        return _respond(self.provider, getattr(self, "model", ""), text, response, prompt, system)
