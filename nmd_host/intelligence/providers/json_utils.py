"""Tolerant JSON extraction/parsing for LLM replies.

Extracted from ``providers/base.py``; raises the shared typed errors.
"""

from __future__ import annotations

import json
import re

from pydantic import BaseModel

from .errors import LLMInvalidResponseError

__all__ = ["_extract_json", "_parse_json"]


def _extract_json(raw: str) -> dict:
    """Parse model JSON out of an LLM reply (tolerates fences/prose, malformed JSON, multiple objects)."""
    text = (raw or "").strip()
    if not text:
        raise LLMInvalidResponseError("empty LLM reply")

    # Case 1: Remove markdown fences
    if text.startswith("```"):
        text = text.strip("`")
        if text.startswith("json"):
            text = text[4:]
        text = text.strip()

    # Case 2: Try to find the first { ... } pair (works for prose-wrapped JSON)
    first, last = text.find("{"), text.rfind("}")
    if first < 0 or last <= first:
        raise LLMInvalidResponseError(f"no JSON object found in LLM reply: {raw[:120]!r}")

    json_text = text[first: last + 1]

    # Case 3: Try parsing as-is
    try:
        data = json.loads(json_text)
        if isinstance(data, dict):
            return data
    except json.JSONDecodeError:
        pass

    # Case 4: Try fixing common JSON issues (trailing commas, unescaped quotes)
    try:
        # Remove trailing commas before }
        fixed = json_text.replace(",}", "}").replace(",]", "]")
        # Remove trailing commas after } (if any)
        fixed = re.sub(r',\s*([}\]])', r'\1', fixed)
        data = json.loads(fixed)
        if isinstance(data, dict):
            return data
    except json.JSONDecodeError:
        pass

    # Case 5: Try extracting multiple JSON objects (some models emit arrays of objects)
    try:
        # Look for multiple { ... } patterns
        json_objects = re.findall(r'\{[^{}]*(?:\{[^{}]*\}[^{}]*)*\}', text)
        if json_objects:
            # Try each object until one works
            for obj_str in json_objects:
                try:
                    data = json.loads(obj_str)
                    if isinstance(data, dict):
                        return data
                except json.JSONDecodeError:
                    continue
    except Exception:
        pass

    # Case 6: Last resort - try to extract key-value pairs from prose
    try:
        # Look for "key": value patterns
        kv_pairs = re.findall(r'"([^"]+)":\s*("[^"]*"|\d+|true|false|null|\{[^}]*\})', text)
        if kv_pairs:
            data = {}
            for key, value in kv_pairs:
                try:
                    # Try to parse the value as JSON
                    parsed = json.loads(value)
                    data[key] = parsed
                except json.JSONDecodeError:
                    # If not JSON, treat as string
                    data[key] = value.strip('"')
            if data:
                return data
    except Exception:
        pass

    raise LLMInvalidResponseError(
        f"Could not extract valid JSON from LLM reply. First 200 chars: {raw[:200]!r}"
    )


def _parse_json(raw: str, schema: type[BaseModel]) -> BaseModel:
    """Parse JSON with fallback to partial validation for robustness."""
    try:
        data = _extract_json(raw)
        return schema.model_validate(data)
    except LLMInvalidResponseError:
        # If full validation fails, try to validate as much as possible
        try:
            data = _extract_json(raw)
            # Try to create a partial validation by allowing extra fields
            class PartialSchema(schema):
                class Config:
                    extra = "allow"
            return PartialSchema.model_validate(data)
        except Exception:
            # If even partial validation fails, return a basic dict with the raw data
            # This ensures the extraction layer can still process it
            data = _extract_json(raw)
            return schema.model_construct(**data)
