"""Shared helpers for the NebulonMind API routes.

These were previously closures inside ``server.create_app``; moving them here
keeps the route modules small while preserving the exact behaviour (LLM
extractor fallback, health payloads, bundle lookup errors, ...).
"""

from __future__ import annotations

import logging
import os
from typing import Any

from fastapi import HTTPException
from starlette.types import Message, Receive, Scope, Send

from ..core.config import ServiceConfig
from nmd_host.core.registry import UserNotFoundError
from nmd_host.utils.constants import DEFAULT_USERNAME
from .schemas import HealthData, Usage

logger = logging.getLogger("nmd_host.api.helpers")

SERVICE_VERSION = "v0.1"

_KEY_ENV_VARS = (
    "NMD_LLM_API_KEY",
    "OPENAI_API_KEY",
    "ANTHROPIC_API_KEY",
    "GEMINI_API_KEY",
    "DASHSCOPE_API_KEY",
)


def redact_llm_error(message: str) -> str:
    """Sanitize an LLM provider error: never leak API keys in responses."""
    text = (message or "")[:300]
    for var in _KEY_ENV_VARS:
        value = os.environ.get(var)
        if value:
            text = text.replace(value, "<redacted>")
            text = text.replace(value[:8] + "..." + value[-4:], "<redacted>")
    return text


def background_default_user() -> str:
    """User segment the scheduled background jobs run for.

    Configurable via ``NMD_BACKGROUND_USER`` (default ``nmd_user_01``). The
    API manual triggers accept any ``user_id``; only the *automatic* nightly
    consolidation / weekly summary run for this segment.
    """
    default = os.environ.get("NMD_BACKGROUND_USER", DEFAULT_USERNAME).strip() or DEFAULT_USERNAME
    if default.startswith("/"):
        default = DEFAULT_USERNAME
    return default


def build_extractor(config: ServiceConfig):
    """Return an ``LLMExtractor`` when ``NMD_LLM_EXTRACTOR=true``, else None.

    Falls back to the rule-based extractor (None) whenever the LLM provider
    is missing, misconfigured or fails to construct — the decision pipeline
    never becomes unavailable because of the toggle.
    """
    if not config.llm_extractor:
        return None
    try:
        from ..intelligence.llm_extractor import LLMExtractor
        from ..intelligence.providers import provider_from_env

        return LLMExtractor(provider_from_env())
    except Exception as exc:  # provider unavailable/misconfigured → rules
        logger.warning(
            "LLM extractor requested but unavailable (%s); using rule extractor",
            exc,
        )
        return None


def intelligence(bundle, extractor):
    from nmd_host.intelligence.bridge import MemoryIntelligence

    return MemoryIntelligence(
        bundle.repository, user_id=bundle.user_id, extractor=extractor
    )


def decide_with_fallback(bundle, conversation, extractor):
    """Decide with the given extractor, falling back to rules.

    Falls back to the deterministic rule extractor when the LLM extractor
    either raises or returns *no* decisions for non-trivial input — the
    pipeline never silently "forgets" a turn because the model returned an
    empty payload.

    Returns ``(decisions, intelligence)`` so callers can also inspect the
    engine's version of the verdicts (e.g. include-rejected mode).
    """
    engine = intelligence(bundle, extractor)
    try:
        decisions = engine.decide(conversation)
    except Exception as exc:
        if extractor is None:
            raise
        logger.warning(
            "LLM extraction failed (%s); falling back to rule extraction", exc
        )
        engine = intelligence(bundle, None)
        decisions = engine.decide(conversation)
    if extractor is not None and not decisions:
        logger.warning(
            "LLM extraction returned no decisions; falling back to rule extraction"
        )
        engine = intelligence(bundle, None)
        decisions = engine.decide(conversation)
    return decisions, engine


def extractor_usage(extractor) -> Usage:
    """Token usage from the last LLM extraction (zeros when rules-only)."""
    try:
        provider = getattr(extractor, "provider", None)
        last = getattr(provider, "last_usage", None)
        u = last() if callable(last) else None
        if isinstance(u, dict) and (u.get("tokens_in") or u.get("tokens_out")):
            tin, tout = int(u.get("tokens_in", 0)), int(u.get("tokens_out", 0))
            return Usage(tokens_in=tin, tokens_out=tout, tokens_total=tin + tout,
                         estimated=bool(u.get("estimated", True)))
    except Exception:
        pass
    return Usage(tokens_in=0, tokens_out=0, tokens_total=0, estimated=True)


def bundle_for(provider, user_id: str):
    """Resolve the user's ServiceBundle or raise the standard 403."""
    try:
        return provider.bundle(user_id)
    except UserNotFoundError as exc:
        raise HTTPException(
            status_code=403,
            detail=str(exc),
            headers={"WWW-Authenticate": "NebulonMindUser"},
        ) from exc


def require_memory(bundle, memory_id: str):
    memory = bundle.repository.get(memory_id)
    if memory is None:
        raise HTTPException(status_code=404, detail=f"memory {memory_id!r} not found")
    return memory


def health_data(app: Any, provider: Any, backend: str = "down") -> HealthData:
    return HealthData(
        service="NebulonMind",
        version=app.version,
        provider=provider.name,
        backend=backend,
        minds=provider.user_count(),
    )


def session_data(session) -> Any:
    from .schemas import AgentSessionData

    return AgentSessionData(
        session_id=session.session_id,
        user_id=session.user_id,
        created_at=session.created_at,
        last_activity=session.last_activity,
        status=session.status,
        metadata=session.metadata,
        message_count=len(session.transcript),
    )


class ConsoleAssetCacheMiddleware:
    """Do not let browsers cache console assets: every refresh revalidates,
    so a fixed ``main.js`` is picked up without a manual cache purge."""

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            path = scope.get("path", "")
            is_console = (
                path in ("/", "/index", "/api/NebulonMind/web")
                or path == "/api/NebulonMind/dashboard"
                or path.startswith("/api/NebulonMind/dashboard/")
            )
            if is_console:

                async def send_no_cache(message: Message) -> None:
                    if message["type"] == "http.response.start":
                        headers = [
                            (k, v)
                            for k, v in message.get("headers", [])
                            if k.lower() != b"cache-control"
                        ]
                        headers.append((b"cache-control", b"no-cache"))
                        message = {**message, "headers": headers}
                    await send(message)

                await self.app(scope, receive, send_no_cache)
                return
        await self.app(scope, receive, send)
