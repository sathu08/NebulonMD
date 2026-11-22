"""Provider contract, typed errors, usage accounting and JSON parsing.

Extracted from ``nmd_host/intelligence/providers.py``. All adapters are
optional-dependency: vendor SDKs are imported only when constructed.
"""

from __future__ import annotations

import json
import logging
import os
import re
from typing import Any, Protocol

from pydantic import BaseModel

from .errors import (
    LLMInvalidResponseError,
    LLMProviderError,
    LLMRateLimitError,
    LLMTimeoutError,
    LLMTokenLimitError,
    LLMUnavailableError,
)
from .json_utils import _extract_json, _parse_json

usage_logger = logging.getLogger("nmd_host.llm.usage")

__all__ = [
    "BaseLLMProvider",
    "LLMInvalidResponseError",
    "LLMProvider",
    "LLMProviderError",
    "LLMRateLimitError",
    "LLMResponse",
    "LLMTimeoutError",
    "LLMTokenLimitError",
    "LLMUnavailableError",
    "_CONFIG_ERROR",
    "_classify_sdk_error",
    "_ensure_llm_env_from_cfg",
    "_extract_json",
    "_log_usage",
    "_parse_json",
    "_respond",
    "_usage_common",
    "estimate_tokens",
    "usage_logger",
]


def estimate_tokens(text: str) -> int:
    """Rough token estimate when the provider exposes no native usage.

    ~4 chars per token (OpenAI rule of thumb). No new deps.
    """
    t = str(text or "")
    if not t.strip():
        return 0
    return max(1, len(t) // 4)


def _usage_common(response: Any, prompt: str, text: str, system: str | None = None) -> dict[str, Any]:
    """Native token usage from ANY provider SDK, else chars//4 estimate.

    Shapes tried in order (first int pair wins):
      OpenAI-style:   response.usage.prompt_tokens / completion_tokens
                      (covers openai/ollama/nvidia/qwen/openrouter/other)
      Anthropic-style: response.usage.input_tokens / output_tokens
      Gemini-style:   response.usage_metadata.prompt_token_count /
                      candidates_token_count
      Dict-style:     usage as plain dict with any of the above keys.
    """
    try:
        u = response.get("usage", None) if isinstance(response, dict) else getattr(response, "usage", None)
        if isinstance(u, dict):
            pairs = [
                ("prompt_tokens", "completion_tokens"),
                ("input_tokens", "output_tokens"),
                ("prompt_token_count", "candidates_token_count"),
            ]
            for a, b in pairs:
                if isinstance(u.get(a), int) and isinstance(u.get(b), int):
                    return {"tokens_in": u[a], "tokens_out": u[b], "estimated": False}
        elif u is not None:
            pairs = [
                ("prompt_tokens", "completion_tokens"),
                ("input_tokens", "output_tokens"),
                ("prompt_token_count", "candidates_token_count"),
            ]
            for a, b in pairs:
                pin, pout = getattr(u, a, None), getattr(u, b, None)
                if isinstance(pin, int) and isinstance(pout, int):
                    return {"tokens_in": pin, "tokens_out": pout, "estimated": False}
        meta = (
            response.get("usage_metadata", None)
            if isinstance(response, dict)
            else getattr(response, "usage_metadata", None)
        )
        if meta is not None:
            if isinstance(meta, dict):
                pin, pout = meta.get("prompt_token_count"), meta.get("candidates_token_count")
            else:
                pin, pout = getattr(meta, "prompt_token_count", None), getattr(meta, "candidates_token_count", None)
            if isinstance(pin, int) and isinstance(pout, int):
                return {"tokens_in": pin, "tokens_out": pout, "estimated": False}
    except Exception:
        pass
    full_in = (str(system or "") + "\n" + str(prompt or "")).strip()
    return {"tokens_in": estimate_tokens(full_in), "tokens_out": estimate_tokens(text), "estimated": True}


def _respond(
    provider: str, model: str, text: str, response: Any, prompt: str, system: str | None = None
) -> LLMResponse:
    """One common build: native-or-estimate usage + log + LLMResponse."""
    usage = _usage_common(response, prompt, text, system)
    _log_usage(provider, model, "complete", usage["tokens_in"], usage["tokens_out"], usage["estimated"])
    return LLMResponse(
        text=text,
        provider=provider,
        tokens_in=usage["tokens_in"],
        tokens_out=usage["tokens_out"],
        estimated=usage["estimated"],
    )


def _log_usage(provider: str, model: str, route: str, tokens_in: int, tokens_out: int, estimated: bool) -> None:
    # Lands in LOG_DIR/nebulonmind-*.log via the host stdout redirect.
    usage_logger.info(
        "llm_usage provider=%s model=%s route=%s tokens_in=%d tokens_out=%d tokens_total=%d estimated=%s",
        provider,
        model,
        route,
        tokens_in,
        tokens_out,
        tokens_in + tokens_out,
        str(estimated).lower(),
    )


_CONFIG_ERROR = (
    "{name} provider: set NMD_LLM_PROVIDER={provider} and the required "
    "key/model (see nmd_host/intelligence/providers.py)"
)


# Non-secret LLM settings that may fall back to ``nebulonmd.cfg`` ``[llm]``.
# ``NMD_LLM_API_KEY`` (and vendor keys) are deliberately ABSENT here: the key
# is only ever read from ``.env`` / the process environment, never the cfg.
_LLM_CFG_FALLBACK = {
    "NMD_LLM_PROVIDER": "nmd_llm_provider",
    "NMD_LLM_MODEL": "nmd_llm_model",
    "NMD_LLM_BASE_URL": "nmd_llm_base_url",
    "NMD_LLM_TIMEOUT": "nmd_llm_timeout",
    "NMD_LLM_MAX_TOKENS": "nmd_llm_max_tokens",
    "NMD_LLM_MAX_RETRIES": "nmd_llm_max_retries",
    "NMD_LLM_THINKING": "nmd_llm_thinking",
    "NMD_LLM_EXTRACTOR": "nmd_llm_extractor",
    "NMD_LLM_EXTRACTOR_LENIENT": "nmd_llm_extractor_lenient",
}


def _ensure_llm_env_from_cfg() -> None:
    """Seed missing/empty non-secret ``NMD_LLM_*`` env vars from cfg ``[llm]``.

    Precedence: explicit ``.env`` / process environment always wins; the cfg
    is only a fallback. ``NMD_LLM_API_KEY`` is never copied — it stays
    ``.env``-only (see ``_SECRET_KEYS`` in ``nmd_host.core.config``).
    Failures (no cfg file, no ``[llm]`` section) are silent: env-only
    configuration keeps working.
    """
    try:
        needed = [k for k in _LLM_CFG_FALLBACK if not (os.environ.get(k) or "").strip()]
        if not needed:
            return
        from configparser import ConfigParser
        from nmd_host.core.config import _default_cfg_path

        cfg_file = _default_cfg_path()
        if not cfg_file.exists():
            return
        parser = ConfigParser()
        try:
            parser.read(cfg_file, encoding="utf-8")
        except Exception:
            return
        if not parser.has_section("llm"):
            return
        for env_key in needed:
            cfg_key = _LLM_CFG_FALLBACK[env_key]
            try:
                value = parser.get("llm", cfg_key, fallback="")
            except Exception:
                value = ""
            if value is not None and str(value).strip() != "":
                os.environ[env_key] = str(value).strip()
    except Exception:
        pass


class LLMResponse(BaseModel):
    """Common provider response: text plus provenance of which provider.

    Adapters never leak SDK-specific shapes; they map everything into this
    model, so the extraction layer and Step 6 agent only ever see ``.text``.
    ``tokens_in/out`` come from native ``usage`` when the SDK exposes it,
    else ``estimate_tokens()`` (``estimated=True``).
    """

    text: str = ""
    provider: str = ""
    tokens_in: int = 0
    tokens_out: int = 0
    estimated: bool = True

    @property
    def tokens_total(self) -> int:
        return int(self.tokens_in or 0) + int(self.tokens_out or 0)


def _classify_sdk_error(exc: Exception) -> LLMProviderError:
    """Map an SDK exception to the typed ``LLM*Error`` contract.

    SDKs are optional imports, so classification is by exception type name
    plus message markers rather than importing vendor modules.
    """
    name = type(exc).__name__.lower()
    message = str(exc)
    if "timeout" in name or "deadline" in name:
        return LLMTimeoutError(f"LLM request timed out ({type(exc).__name__}: {message})")
    if "ratelimit" in name or message.startswith("429"):
        return LLMRateLimitError(f"LLM rate limit exceeded ({type(exc).__name__}: {message})")
    if "token" in name or "context" in name or "truncation" in name:
        return LLMTokenLimitError(f"LLM context/token limit reached ({type(exc).__name__}: {message})")
    if "connection" in name or "unavailable" in name or "internalservererror" in name or "connecttimeout" in name:
        return LLMUnavailableError(f"LLM provider unavailable ({type(exc).__name__}: {message})")
    return LLMProviderError(f"LLM provider error: {type(exc).__name__}: {message}")


class LLMProvider(Protocol):
    """Common contract: complete a prompt and parse structured JSON."""

    def complete(self, prompt: str, *, system: str | None = None, temperature: float = 0.0) -> LLMResponse: ...

    def structured(self, prompt: str, schema: type[BaseModel]) -> dict:
        """Return the LLM reply parsed to a plain JSON dict.

        Validation of the *contents* is the extraction layer's job, so a
        partially-invalid reply can be sanitized item by item instead of
        being rejected wholesale.
        """
        ...


class BaseLLMProvider:
    """Shared ``structured()`` for adapters that only implement ``complete``."""

    _last_usage: dict[str, Any] | None = None

    def last_usage(self) -> dict[str, Any] | None:
        u = getattr(self, "_last_usage", None)
        return dict(u) if isinstance(u, dict) else None

    def structured(self, prompt: str, schema: type[BaseModel]) -> dict:
        # Check if lenient mode is enabled
        lenient_mode = os.environ.get("NMD_LLM_EXTRACTOR_LENIENT", "false").lower() in ("1", "true", "yes")

        system = (
            "You are a memory extraction system. Return ONLY valid JSON "
            "matching the requested schema. No markdown, no prose."
        )
        raw = self.complete(prompt, system=system, temperature=0.0)
        try:
            if isinstance(raw, LLMResponse):
                self._last_usage = {
                    "tokens_in": int(raw.tokens_in or 0),
                    "tokens_out": int(raw.tokens_out or 0),
                    "estimated": bool(raw.estimated),
                }
        except Exception:
            pass
        text = raw.text if isinstance(raw, LLMResponse) else raw

        # Use robust JSON extraction with fallback
        try:
            return self._extract_with_fallback(text, schema)
        except Exception:
            # In lenient mode, fallback to empty dict (rules will handle it)
            if lenient_mode:
                return {}
            # In strict mode, raise the exception to make the failure explicit
            raise LLMInvalidResponseError(
                f"Failed to extract structured data from LLM response and lenient mode is disabled. "
                f"Schema: {schema.__name__}, Response: {text[:200]!r}"
            ) from None

    def _clean_json_response(self, text: str) -> str:
        """Clean common JSON issues from model responses."""
        # Remove markdown fences
        if text.startswith("```"):
            text = text.strip("`")
            if text.startswith("json"):
                text = text[4:]
            text = text.strip()

        # Fix common JSON issues
        text = text.replace(",}", "}").replace(",]", "]")
        text = re.sub(r",\s*([}\]])", r"\1", text)
        text = text.replace("'", '"')  # Replace single quotes with double quotes

        # Handle common escape issues
        text = text.replace('\\"', '"')
        text = text.replace("\\'", "'")

        # Fix unescaped newlines in strings
        text = re.sub(r'"([^"]*)\n([^"]*)"', lambda m: f'"{m.group(1)} {m.group(2)}"', text)

        return text

    def _extract_robust_json(self, text: str) -> dict:
        """Extract JSON with multiple fallback strategies for robustness."""
        # Strategy 1: Direct extraction
        try:
            return _extract_json(text)
        except Exception:
            pass

        # Strategy 2: Clean and extract
        try:
            cleaned = self._clean_json_response(text)
            return _extract_json(cleaned)
        except Exception:
            pass

        # Strategy 3: Extract JSON-like structures
        try:
            # Look for object-like patterns
            pattern = r"\{[^{}]*(?:\{[^{}]*\}[^{}]*)*\}"
            matches = re.findall(pattern, text)
            for match in matches:
                try:
                    return json.loads(match)
                except Exception:
                    continue
        except Exception:
            pass

        # Strategy 4: Extract key-value pairs
        try:
            kv_pairs = re.findall(r'"([^"]+)":\s*("[^"]*"|\d+|true|false|null|\{[^}]*\})', text)
            if kv_pairs:
                result = {}
                for key, value in kv_pairs:
                    try:
                        parsed = json.loads(value)
                        result[key] = parsed
                    except Exception:
                        result[key] = value.strip('"')
                return result
        except Exception:
            pass

        # Strategy 5: Return empty dict (fallback to rules)
        return {}

    def _extract_with_fallback(self, text: str, schema: type[BaseModel]) -> dict:
        """Extract JSON with multiple fallback strategies and return partial results."""
        # Try all extraction strategies
        extraction_strategies = [
            lambda: _extract_json(text),
            lambda: _extract_json(self._clean_json_response(text)),
            lambda: self._extract_robust_json(text),
        ]

        for strategy in extraction_strategies:
            try:
                data = strategy()
                if isinstance(data, dict):
                    # Validate to choose the partial-extraction fallback, but
                    # hand back the model's own JSON dict (the
                    # ``LLMProvider.structured`` contract).
                    try:
                        schema.model_validate(data)
                        return data
                    except Exception:
                        # If validation fails, try to extract what we can
                        return self._extract_partial_data(data, schema)
            except Exception:
                continue

        # If all strategies fail, return an empty dict (fallback to rules)
        return {}

    def _extract_partial_data(self, data: dict, schema: type[BaseModel]) -> dict:
        """Extract data that matches the schema fields, ignoring extra fields."""
        if not isinstance(data, dict):
            return {}

        result = {}
        schema_fields = schema.model_fields.keys()

        for field in schema_fields:
            if field in data:
                result[field] = data[field]
            else:
                # Try to find the field in nested structures
                for key, value in data.items():
                    if field.lower() in key.lower() or key.lower() in field.lower():
                        result[field] = value
                        break

        return result
