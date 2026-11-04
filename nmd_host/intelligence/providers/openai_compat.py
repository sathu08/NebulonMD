"""OpenAI-compatible adapters (OpenAI, Ollama, NVIDIA, Qwen, OpenRouter, other)."""

from __future__ import annotations

import os
import time
from typing import Any

from pydantic import BaseModel

from nmd_host.utils.env_helpers import env_float as _env_float
from .base import (
    BaseLLMProvider,
    LLMProvider,
    LLMProviderError,
    LLMRateLimitError,
    LLMResponse,
    _CONFIG_ERROR,
    _classify_sdk_error,
    _respond,
)

__all__ = [
    "NvidiaProvider",
    "OllamaProvider",
    "OpenAIProvider",
    "OpenRouterProvider",
    "OtherProvider",
    "QwenProvider",
    "RetryingLLMProvider",
]


class RetryingLLMProvider:
    """Bounded, exponential-backoff retry on ``LLMRateLimitError``.

    Wraps any ``LLMProvider`` so the extraction layer and Step 6 agent get
    predictable rate-limit handling without embedding backoff in the agent.
    Only rate limits are retried (transient by nature); timeouts and
    invalid responses surface immediately to the caller.
    """

    def __init__(
        self,
        provider: LLMProvider,
        max_retries: int = 3,
        base_delay: float = 0.5,
    ) -> None:
        self._provider = provider
        self._max_retries = max(0, max_retries)
        self._base_delay = max(0.0, base_delay)

    @property
    def provider(self) -> str:
        return getattr(self._provider, "provider", "")

    @property
    def model(self) -> str | None:
        return getattr(self._provider, "model", None)

    def complete(
        self,
        prompt: str,
        *,
        system: str | None = None,
        temperature: float = 0.0,
    ) -> LLMResponse:
        attempts = self._max_retries + 1
        for attempt in range(attempts):
            try:
                return self._provider.complete(
                    prompt, system=system, temperature=temperature
                )
            except LLMRateLimitError as exc:
                if attempt + 1 < attempts:
                    delay = self._base_delay * (2 ** attempt)
                    time.sleep(delay)
                else:
                    raise exc
        raise LLMRateLimitError("unreachable")

    def structured(self, prompt: str, schema: type[BaseModel]) -> dict:
        return self._provider.structured(prompt, schema)

    def last_usage(self) -> dict[str, Any] | None:
        inner = getattr(self._provider, "last_usage", None)
        try:
            u = inner() if callable(inner) else None
            return dict(u) if isinstance(u, dict) else None
        except Exception:
            return None


class OpenAIProvider(BaseLLMProvider):
    """OpenAI / any OpenAI-compatible endpoint."""

    provider = "openai"

    def __init__(self, model: str | None = None, api_key: str | None = None, base_url: str | None = None) -> None:
        self.model = model or os.environ.get("NMD_LLM_MODEL", "gpt-4o-mini")
        key = api_key or os.environ.get("NMD_LLM_API_KEY") or os.environ.get("OPENAI_API_KEY")
        if not key:
            raise LLMProviderError(_CONFIG_ERROR.format(name="OpenAI", provider="openai"))
        from openai import OpenAI  # optional dependency

        self._client = OpenAI(api_key=key, base_url=base_url)

    def complete(self, prompt: str, *, system: str | None = None, temperature: float = 0.0) -> LLMResponse:
        messages = []
        if system:
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": prompt})
        extra_body = getattr(self, "_extra_body", None)
        try:
            response = self._client.chat.completions.create(
                model=self.model,
                messages=messages,
                temperature=temperature,
                max_tokens=int(_env_float("NMD_LLM_MAX_TOKENS", 16384.0)),
                timeout=_env_float("NMD_LLM_TIMEOUT", 60.0),
                **({"extra_body": extra_body} if extra_body else {}),
            )
        except Exception as exc:
            raise _classify_sdk_error(exc) from exc
        text = response.choices[0].message.content or ""
        return _respond(self.provider, getattr(self, "model", ""), text, response, prompt, system)


class OllamaProvider(OpenAIProvider):
    """Local Ollama through its OpenAI-compatible endpoint."""

    provider = "ollama"

    def __init__(self, model: str | None = None, base_url: str = "http://localhost:11434/v1") -> None:
        super().__init__(
            model=model or os.environ.get("NMD_LLM_MODEL", "qwen2.5"),
            api_key="ollama",
            base_url=base_url,
        )


class NvidiaProvider(OpenAIProvider):
    """NVIDIA NIM via the AI Integrate API's OpenAI-compatible endpoint."""

    provider = "nvidia"

    def __init__(self, model: str | None = None, api_key: str | None = None) -> None:
        key = api_key or os.environ.get("NMD_LLM_API_KEY") or os.environ.get("NVIDIA_API_KEY")
        if not key:
            raise LLMProviderError(_CONFIG_ERROR.format(name="NVIDIA", provider="nvidia"))
        super().__init__(
            model=model or os.environ.get("NMD_LLM_MODEL", "nvidia/nemotron-3.5-lightning-30b-a3b"),
            api_key=key,
            base_url="https://integrate.api.nvidia.com/v1",
        )
        thinking_on = os.environ.get("NMD_LLM_THINKING", "").strip().lower() in ("1", "true", "yes")
        if not thinking_on:
            self._extra_body = {"chat_template_kwargs": {"thinking": False}}


class QwenProvider(OpenAIProvider):
    """Alibaba Qwen via DashScope's OpenAI-compatible endpoint."""

    provider = "qwen"

    def __init__(self, model: str | None = None, api_key: str | None = None) -> None:
        key = api_key or os.environ.get("NMD_LLM_API_KEY") or os.environ.get("DASHSCOPE_API_KEY")
        if not key:
            raise LLMProviderError(_CONFIG_ERROR.format(name="Qwen", provider="qwen"))
        super().__init__(
            model=model or os.environ.get("NMD_LLM_MODEL", "qwen-plus"),
            api_key=key,
            base_url="https://dashscope.aliyuncs.com/compatible-mode/v1",
        )


class OpenRouterProvider(OpenAIProvider):
    """OpenRouter - OpenAI-compatible endpoint for routing across multiple LLMs."""

    provider = "openrouter"

    def __init__(self, model: str | None = None, api_key: str | None = None) -> None:
        key = api_key or os.environ.get("NMD_LLM_API_KEY")
        if not key:
            raise LLMProviderError(_CONFIG_ERROR.format(name="OpenRouter", provider="openrouter"))
        super().__init__(
            model=model or os.environ.get("NMD_LLM_MODEL", "deepseek-ai/deepseek-v4-pro-0813"),
            api_key=key,
            base_url="https://openrouter.ai/api/v1",
        )


class OtherProvider(OpenAIProvider):
    """Generic OpenAI-compatible endpoint (custom model / key / base URL).

    Configure via ``NMD_LLM_PROVIDER=other`` plus::

        NMD_LLM_MODEL     e.g. my-org/my-model
        NMD_LLM_API_KEY   (in ``.env``, never in the cfg)
        NMD_LLM_BASE_URL  e.g. https://llm.example.com/v1

    Model and base URL may also come from ``nebulonmd.cfg`` ``[llm]``
    (``nmd_llm_model`` / ``nmd_llm_base_url``); explicit constructor args
    always win over the environment.
    """

    provider = "other"

    def __init__(
        self,
        model: str | None = None,
        api_key: str | None = None,
        base_url: str | None = None,
    ) -> None:
        resolved_model = (model or os.environ.get("NMD_LLM_MODEL", "")).strip()
        if not resolved_model:
            raise LLMProviderError(_CONFIG_ERROR.format(name="Other", provider="other"))
        key = (api_key or os.environ.get("NMD_LLM_API_KEY", "")).strip()
        if not key:
            raise LLMProviderError(_CONFIG_ERROR.format(name="Other", provider="other"))
        resolved_base_url = (base_url or os.environ.get("NMD_LLM_BASE_URL", "")).strip()
        if not resolved_base_url:
            raise LLMProviderError(
                "Other provider: set NMD_LLM_BASE_URL to your OpenAI-compatible "
                "endpoint (e.g. https://llm.example.com/v1)"
            )
        super().__init__(
            model=resolved_model,
            api_key=key,
            base_url=resolved_base_url,
        )
