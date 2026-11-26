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

    This is the startup username (``NMD_BACKGROUND_USER``, set at
    ``nebulonmind start`` via prompt or env). Empty when no startup user
    was configured — callers must skip user-bound work then. The API
    manual triggers accept any ``user_id``; only the *automatic* nightly
    consolidation / weekly summary run for this segment.
    """
    default = (os.environ.get("NMD_BACKGROUND_USER", "") or "").strip()
    if not default or default.startswith("/"):
        return ""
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

    return MemoryIntelligence(bundle.repository, user_id=bundle.user_id, extractor=extractor)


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
        logger.warning("LLM extraction failed (%s); falling back to rule extraction", exc)
        engine = intelligence(bundle, None)
        decisions = engine.decide(conversation)
    if extractor is not None and not decisions:
        logger.warning("LLM extraction returned no decisions; falling back to rule extraction")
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
            return Usage(
                tokens_in=tin, tokens_out=tout, tokens_total=tin + tout, estimated=bool(u.get("estimated", True))
            )
    except Exception:
        pass
    return Usage(tokens_in=0, tokens_out=0, tokens_total=0, estimated=True)


def _presented_token(request) -> str:
    """Extract Bearer / X-API-Key from a FastAPI request (empty when absent)."""
    try:
        auth = (request.headers.get("authorization") or "").strip()
        if auth:
            scheme, _, creds = auth.partition(" ")
            if scheme.lower() == "bearer" and creds.strip():
                return creds.strip()
        api_key = (request.headers.get("x-api-key") or "").strip()
        if api_key:
            return api_key
    except Exception:
        pass
    return ""


# Token scopes (least privilege). A token with an EMPTY scope list is a
# full-access token (the default for entry tokens); a token with a
# non-empty list may only call routes whose ``require`` scope it holds.
SCOPE_READ = "memory:read"
SCOPE_WRITE = "memory:write"
SCOPE_AGENT = "agent:chat"
SCOPE_ADMIN_TOKENS = "admin:tokens"
SCOPE_ADMIN_DB = "admin:db"


def _scopes_allow(granted: list, required: str | None) -> bool:
    """Empty ``granted`` (or ``None`` require) means full access."""
    if not required:
        return True
    if not granted:
        return True
    return required in granted


def _deny_scope(required: str) -> HTTPException:
    return HTTPException(
        status_code=403,
        detail=f"token lacks required scope {required!r}",
        headers={"WWW-Authenticate": "Bearer"},
    )


def validate_llm_base_url(value: object) -> str:
    """Validate a runtime LLM base-URL write (M-04).

    Allows ``https`` anywhere and ``http`` only for loopback hosts, and
    rejects embedded credentials. Raises ``ValueError`` otherwise.
    """
    from urllib.parse import urlsplit

    text = str(value or "").strip()
    try:
        parts = urlsplit(text)
    except Exception as exc:
        raise ValueError(f"invalid LLM base URL: {exc}") from exc
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError("LLM base URL must be an http(s) URL with a host")
    if "@" in (parts.netloc or ""):
        raise ValueError("LLM base URL must not embed credentials")
    if parts.scheme == "http" and parts.hostname not in ("localhost", "127.0.0.1", "::1"):
        raise ValueError("plain-http LLM endpoints are allowed only for loopback hosts")
    return text


def bundle_for(provider, user_id: str, request=None, require: str | None = None):
    """Resolve the user's ServiceBundle or raise the standard 403/401.

    Token rule (multi-token, per-user):
    * a valid per-user ``nmd_...`` token must own ``user_id``.
    * users with zero tokens stay open (backfill + offline tests).
    * users with >=1 non-revoked token REQUIRE a valid token -> 401 otherwise.
    * cross-user use (alice token + ``?user_id=bob``) -> 403.
    * ``require`` (a scope) is enforced on verified tokens: empty-scope
      tokens are full-access; scoped tokens must hold it -> 403 otherwise.
    ``request=None`` (background jobs / internal) bypasses token checks.
    """
    try:
        bundle = provider.bundle(user_id)
    except UserNotFoundError as exc:
        raise HTTPException(
            status_code=403,
            detail=str(exc),
            headers={"WWW-Authenticate": "NebulonMindUser"},
        ) from exc
    if request is None:
        return bundle
    presented = _presented_token(request)
    try:
        registry = provider.registry()
    except Exception as exc:
        # M-06: identity-store failure must fail closed, never open.
        logger.error("identity registry unavailable: %s", exc)
        raise HTTPException(
            status_code=503,
            detail="identity service unavailable",
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc
    identity_error = False
    verified = None
    if presented and registry is not None and hasattr(registry, "verify_token"):
        try:
            verified = registry.verify_token(presented)
        except Exception as exc:
            logger.error("token verification failed: %s", exc)
            identity_error = True
            verified = None
    if verified is not None:
        if (verified.get("username") or "") != (user_id or "").strip():
            raise HTTPException(
                status_code=403,
                detail="token does not own this user",
                headers={"WWW-Authenticate": "Bearer"},
            )
        granted = list(verified.get("scopes") or [])
        if not _scopes_allow(granted, require):
            raise _deny_scope(require)
        return bundle
    if identity_error:
        # M-06: a failed check is not "no token presented".
        raise HTTPException(
            status_code=503,
            detail="identity service unavailable",
            headers={"WWW-Authenticate": "Bearer"},
        )
    # No valid per-user token presented: enforce when the user owns tokens
    # or was registered with authentication required (M-05: revocation
    # never clears the flag, so revoking the last token cannot open
    # the account).
    needs_token = False
    if registry is not None and hasattr(registry, "user_has_tokens"):
        try:
            needs_token = bool(registry.user_has_tokens(user_id))
        except Exception as exc:
            logger.error("token ownership check failed: %s", exc)
            raise HTTPException(
                status_code=503,
                detail="identity service unavailable",
                headers={"WWW-Authenticate": "Bearer"},
            ) from exc
    if not needs_token and registry is not None and hasattr(registry, "auth_required"):
        try:
            needs_token = bool(registry.auth_required(user_id))
        except UserNotFoundError:
            raise
        except Exception as exc:
            logger.error("auth-required check failed: %s", exc)
            raise HTTPException(
                status_code=503,
                detail="identity service unavailable",
                headers={"WWW-Authenticate": "Bearer"},
            ) from exc
    if needs_token:
        raise HTTPException(
            status_code=401,
            detail="authentication required (per-user token)",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return bundle


def require_service(request, require: str | None = None, explicit_scope: bool = False) -> dict:
    """Gate for user-less service routes (config, system, scheduler status).

    Requires a valid per-user token (any user) and, when ``require`` is set,
    the matching scope (empty-scope tokens are full-access, unless
    ``explicit_scope`` is True — used for credential issuance, where only
    an explicitly granted scope qualifies). Returns the
    verified token info. No ``user_id`` binding — the token owner is whoever
    holds it. Raises 401 (missing/invalid) or 403 (scope).
    """
    presented = _presented_token(request)
    provider = getattr(request.app.state, "provider", None)
    try:
        registry = provider.registry() if provider is not None and hasattr(provider, "registry") else None
    except Exception as exc:
        # M-06: identity-store failure must fail closed, never open.
        logger.error("service identity registry unavailable: %s", exc)
        raise HTTPException(
            status_code=503,
            detail="identity service unavailable",
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc
    verified = None
    identity_error = False
    if presented and registry is not None and hasattr(registry, "verify_token"):
        try:
            verified = registry.verify_token(presented)
        except Exception as exc:
            logger.error("service token verification failed: %s", exc)
            identity_error = True
            verified = None
    if identity_error:
        raise HTTPException(
            status_code=503,
            detail="identity service unavailable",
            headers={"WWW-Authenticate": "Bearer"},
        )
    if verified is None:
        raise HTTPException(
            status_code=401,
            detail="authentication required (per-user token)",
            headers={"WWW-Authenticate": "Bearer"},
        )
    granted = list(verified.get("scopes") or [])
    if explicit_scope and not granted:
        # M-02: full-access tokens do not qualify for credential issuance.
        raise _deny_scope(require)
    if not _scopes_allow(granted, require):
        raise _deny_scope(require)
    return verified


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
                        headers = [(k, v) for k, v in message.get("headers", []) if k.lower() != b"cache-control"]
                        headers.append((b"cache-control", b"no-cache"))
                        message = {**message, "headers": headers}
                    await send(message)

                await self.app(scope, receive, send_no_cache)
                return
        await self.app(scope, receive, send)
