"""Google Gemini adapter."""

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

__all__ = ["GeminiProvider"]


class GeminiProvider(BaseLLMProvider):
    """Google Gemini."""

    provider = "gemini"

    def __init__(self, model: str | None = None, api_key: str | None = None) -> None:
        self.model = model or os.environ.get("NMD_LLM_MODEL", "gemini-2.0-flash")
        key = api_key or os.environ.get("NMD_LLM_API_KEY") or os.environ.get("GEMINI_API_KEY")
        if not key:
            raise LLMProviderError(_CONFIG_ERROR.format(name="Gemini", provider="gemini"))
        from google import genai  # optional dependency

        self._client = genai.Client(api_key=key)

    def complete(self, prompt: str, *, system: str | None = None, temperature: float = 0.0) -> LLMResponse:
        from google import genai

        try:
            response = self._client.models.generate_content(
                model=self.model,
                contents=prompt,
                config=genai.types.GenerateContentConfig(
                    system_instruction=system, temperature=temperature
                ),
            )
        except Exception as exc:
            raise _classify_sdk_error(exc) from exc
        text = response.text or ""
        return _respond(self.provider, getattr(self, "model", ""), text, response, prompt, system)
