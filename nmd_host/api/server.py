"""NebulonMind API (FastAPI) — the NebulonMind service itself.

This is the service the user asked to expose on port 9696: it wraps the
``NebulonMind`` facade (truth + vectors + graph over the NebulonDB REST API)
and exposes ``/api/NebulonMind/...`` endpoints. It is *not* the NebulonDB
server — that stays on its own port (``NEBULONDB_API_PORT``, default 6969).

Layout:
    api/helpers.py  — shared helpers (health payloads, extractor fallback,
                      bundle lookup, console cache middleware)
    api/schemas.py  — request/response models (pure presentation)
    api/errors.py   — standard error envelope, internals never leak
    api/service.py  — per-user ServiceBundles + injectable providers
    api/routes/*    — health, users, memory/recall/context/relationships,
                      intelligence, agent chat, sessions, evaluation,
                      background and LLM status
    api/server.py   — app factory: middleware, lifespan, router wiring

Every route talks exclusively to its user's ``ServiceBundle`` (repository +
lifecycle manager): CRUD goes through the repository, retrieval and
context through the existing lifecycle pipeline, intelligence through the
existing decision bridge — no business logic is re-implemented here.
"""

from __future__ import annotations

import logging
import os
from contextlib import asynccontextmanager
from typing import Optional

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from ..core.config import (
    NebulonDBConfig,
    ServiceConfig,
    validate_backend_credentials,
    validate_production_config,
)
from nmd_host.utils.constants import (
    AUTO_DELETE_CRON_DEFAULT,
    MEMORY_CONSOLIDATION_CRON_DEFAULT,
    WEEKLY_SUMMARY_CRON_DEFAULT,
)
from nmd_host.utils.env_helpers import env_bool as _env_bool
from nmd_host.agent.session import AgentSessionManager
from .errors import register_exception_handlers
from .helpers import (
    SERVICE_VERSION,
    ConsoleAssetCacheMiddleware,
    background_default_user as _background_default_user,
    build_extractor as _build_extractor,
    bundle_for,
    decide_with_fallback as _decide_with_fallback,
    extractor_usage as _extractor_usage,
    health_data as _health_data,
    intelligence as _intelligence,
    redact_llm_error as _redact_llm_error,
    require_memory as _require_memory,
    session_data as _session_data,
)
from .middleware import (
    AuthMiddleware,
    BodyLimitMiddleware,
    CorrelationIdMiddleware,
    MetricsMiddleware,
    MetricsRegistry,
    RateLimitMiddleware,
    RequestIdFilter,
    ServerTimingMiddleware,
)
from .service import DefaultServiceProvider, ServiceProvider
from .routes.dashboard import WEB_DIR, router as dashboard_router
from .routes.config import router as config_router
from .routes.system import router as system_router
from .routes.chats import router as chats_router
from .routes.monitor import router as monitor_router
from .routes.health import router as health_router
from .routes.users import router as users_router
from .routes.memory import create_router as create_memory_router
from .routes.intelligence import router as intelligence_router
from .routes.agent_chat import router as agent_chat_router
from .routes.sessions import router as sessions_router
from .routes.evaluation import router as evaluation_router
from .routes.background import router as background_router
from .routes.llm import router as llm_router

logger = logging.getLogger("nmd_host.api.server")

__all__ = [
    "SERVICE_VERSION",
    "TAGS",
    "ConsoleAssetCacheMiddleware",
    "create_app",
    # Backwards-compatible re-exports (previously module-level helpers).
    "_background_default_user",
    "_build_extractor",
    "_decide_with_fallback",
    "_extractor_usage",
    "_health_data",
    "_intelligence",
    "_redact_llm_error",
    "_require_memory",
    "_session_data",
]

TAGS = [
    {
        "name": "Memory",
        "description": "CRUD for Memory objects (Phase 4.2) — truth + vectors + graph writes via the repository.",
    },
    {
        "name": "Recall",
        "description": "Semantic recall through the lifecycle pipeline (Phase 4.3) — one retrieval system.",
    },
    {
        "name": "Context",
        "description": "Bounded, provenance-carrying LLM context (Phase 4.4) — the existing MemoryContextBuilder.",
    },
    {
        "name": "Intelligence",
        "description": "Conversation → memory decisions and ingestion (Phase 4.5) — decision/ingestion flow, no storage bypass.",
    },
    {"name": "Relationships", "description": "Entity linking through the existing relate() functionality (Phase 4.6)."},
    {
        "name": "Agent",
        "description": "Agent Runtime: stateless tool-calling chat over the memory tools (remember/recall).",
    },
    {
        "name": "Evaluation",
        "description": "Agent Evaluation: benchmark the agent over a dataset (retrieval, tool selection, answer correctness, hallucination, latency, tokens).",
    },
    {
        "name": "Monitor",
        "description": "nmd_monitor: own LangSmith-equivalent — persisted agent traces, stats and (P1+) feedback/datasets. See docs/MONITOR_PLAN.md.",
    },
    {
        "name": "Background",
        "description": "Background Agents: nightly memory consolidation (Memory Agent) and weekly work summaries (Task Agent), scheduled in-process; manual run triggers + scheduler status.",
    },
    {
        "name": "User",
        "description": "Explicit username registration: a username is mapped to an opaque user_id via /user/create_user; /user/setup switches to an already-registered username. Unregistered usernames are rejected everywhere.",
    },
    {"name": "Service", "description": "Health checks and service metadata (Phase 4.12)."},
    {"name": "System", "description": "Privileged service operations (NebulonDB credential issuance)."},
]


def create_app(
    provider: Optional[ServiceProvider] = None,
    config: Optional[ServiceConfig] = None,
) -> FastAPI:
    """Build the NebulonMind API app.

    ``provider`` may be injected (tests use ``InMemoryServiceProvider`` so
    no NebulonDB is required); the default is the production
    ``DefaultServiceProvider`` backed by the NebulonDB REST API. ``config``
    may be injected (tests/operators); the default is
    ``ServiceConfig.from_env()`` which is validated fail-fast whenever
    ``NMD_ENV=production`` (P2 — invalid production configuration refuses to
    boot rather than running with a weakened posture).
    """
    config = config or ServiceConfig.from_env()
    provider = provider or DefaultServiceProvider(backend_retries=config.backend_retries)

    problems = validate_production_config(config, NebulonDBConfig.from_env())
    if problems:
        details = "; ".join(problems)
        raise RuntimeError(f"invalid production configuration (NMD_ENV=production): {details}")
    # M-10: sample credentials are refused in every environment, not just
    # production — otherwise a dev deployment silently runs on public creds.
    sample_problems = validate_backend_credentials(NebulonDBConfig.from_env())
    if sample_problems:
        raise RuntimeError(f"invalid backend credentials (refusing to boot): {'; '.join(sample_problems)}")

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        # Startup: reachability probe is advisory — if the backend is down
        # the service still boots, /health/live stays green and
        # /health/ready reports not-ready (503) until NebulonDB returns.
        if provider.verify_backend():
            logger.info("NebulonMind API started; NebulonDB backend reachable")
        else:
            logger.warning(
                "NebulonMind API started; NebulonDB backend unreachable (readiness reports not-ready until it returns)"
            )
        if config.expected_backend_version:
            if provider.name != "nebulondb":
                logger.info(
                    "NMD_EXPECTED_BACKEND_VERSION=%s set but provider has no "
                    "backend version endpoint (in-memory provider); skipped",
                    config.expected_backend_version,
                )
            else:
                try:
                    provider.verify_backend()
                    logger.info(
                        "backend compatibility check passed "
                        "(expected NMD_EXPECTED_BACKEND_VERSION=%s; backend "
                        "has no version endpoint, verified reachability)",
                        config.expected_backend_version,
                    )
                except Exception:  # pragma: no cover - defensive startup
                    logger.warning(
                        "backend compatibility check failed; startup policy is "
                        "advisory (readiness will report not-ready)"
                    )
        # Background agents: start the scheduler with the service.
        try:
            await app.state.scheduler.start()
        except Exception:  # pragma: no cover - defensive startup
            logger.exception("background scheduler failed to start")
        # Username registry: ensure the identity corpus/segment exist and
        # register the startup username (from `nebulonmind start`) so
        # scheduled jobs run. Skipped when no startup user is configured —
        # any *client* username still registers explicitly via
        # /user/create_user (never auto-seeded).
        try:
            provider.bootstrap()
            default_user = _background_default_user()
            if default_user:
                provider.create_user(default_user)
        except Exception:  # pragma: no cover - defensive startup
            logger.warning("username registry bootstrap failed (retried per request)")
            if provider.verify_backend():
                logger.exception("username registry bootstrap failed with backend up")
        yield
        # Shutdown: stop accepting new requests and release every user's
        # repository/mind resources (in-flight requests are allowed to
        # finish by uvicorn's graceful shutdown -- see serve.py).
        try:
            await app.state.scheduler.stop()
        except Exception:  # pragma: no cover - defensive shutdown
            logger.exception("background scheduler failed to stop cleanly")
        provider.close()
        app.state.sessions.clear()
        logger.info("NebulonMind API shut down; provider closed")

    app = FastAPI(
        title="NebulonMind API",
        description=(
            "Memory layer service for AI assistants, built on NebulonDB. "
            "Every write/read is persisted through the NebulonDB REST API "
            "and ranked through the lifecycle pipeline; decision "
            "endpoints are available under /intelligence. "
            "All responses use the StandardResponse envelope "
            "{success, message, data}. Clients identify by username: they "
            "register explicitly via /user/create_user and present a "
            "per-user token — unregistered usernames are rejected. "
            "NebulonDB credentials stay inside NebulonMind. Only the "
            "liveness probe is public; health detail, metrics, LLM status "
            "and the evaluation dataset require a token, and the API docs "
            "are disabled in production."
        ),
        version=SERVICE_VERSION,
        openapi_tags=TAGS,
        lifespan=lifespan,
        # M-16: no interactive docs on a production deployment.
        docs_url=None if config.env == "production" else "/docs",
        redoc_url=None if config.env == "production" else "/redoc",
        openapi_url=None if config.env == "production" else "/openapi.json",
    )

    metrics = MetricsRegistry()
    app.state.metrics = metrics
    app.state.config = config
    app.state.provider = provider

    # Background agents scheduler (registered jobs below, once
    # ``bundle_for`` exists; started/stopped with the service lifecycle).
    from ..agents import BackgroundScheduler

    # Durable scheduler state (``NMD_BACKGROUND_PERSIST_STATE=true``) persists
    # last-run/results in NebulonDB so a restart does not reset job history.
    # Needs the production provider's shared backend client; skipped otherwise.
    backend_client = getattr(provider, "client", None)
    job_state_store = None
    if config.background_persist_state and backend_client is not None:
        from ..agents.state_store import NebulonDBJobStateStore

        job_state_store = NebulonDBJobStateStore(backend_client)
    scheduler = BackgroundScheduler(store=job_state_store)
    app.state.scheduler = scheduler

    from ..agent.config import AgentConfig

    _agent_config = AgentConfig.from_env()
    app.state.agent_config = _agent_config

    # Durable agent sessions (``NMD_AGENT_DURABLE_SESSIONS=true``): a
    # NebulonDB-backed store lets the in-memory SessionManager re-hydrate
    # sessions after a restart. Supports only the production provider
    # (no client under the in-memory test provider).
    session_store = None
    if _agent_config.durable_sessions and backend_client is not None:
        from ..agent.session_store import NebulonDBSessionStore

        session_store = NebulonDBSessionStore(backend_client)
    app.state.sessions = AgentSessionManager(
        max_sessions_per_user=_agent_config.max_sessions_per_user,
        session_ttl_seconds=float(_agent_config.session_ttl_seconds),
        store=session_store,
    )

    if config.cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=list(config.cors_origins),
            allow_credentials=True,
            allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
            allow_headers=[
                "Content-Type",
                "X-Request-ID",
            ],
            expose_headers=[
                "X-Request-ID",
                "X-Server-Time",
                "X-Duration-Ms",
            ],
        )
    # Middleware order (first added = innermost): metrics → body limit →
    # rate limit → auth → correlation ID → console assets → server timing
    # (outermost, so X-Duration-Ms covers the full stack).
    app.add_middleware(MetricsMiddleware, registry=metrics)
    app.add_middleware(BodyLimitMiddleware, max_bytes=config.max_body_bytes, metrics=metrics)
    app.add_middleware(
        RateLimitMiddleware,
        per_minute=config.rate_limit_per_minute,
        metrics=metrics,
    )
    app.add_middleware(AuthMiddleware)
    app.add_middleware(CorrelationIdMiddleware)
    app.add_middleware(ConsoleAssetCacheMiddleware)
    app.add_middleware(ServerTimingMiddleware)

    _request_id_filter = RequestIdFilter()
    nmd_logger = logging.getLogger("nmd_host")
    if not any(isinstance(f, RequestIdFilter) for f in nmd_logger.filters):
        nmd_logger.addFilter(_request_id_filter)

    register_exception_handlers(app)

    # Default background jobs: nightly memory consolidation
    # (2:00 AM), a weekly summary (Sundays 9:00 AM) and the auto-delete
    # sweep for expired memories (daily, cron from nebulonmd.cfg) — all
    # for the configured default user. Manual triggers hit the endpoints
    # below.
    def _register_background_jobs() -> None:
        from ..agents import MemoryAgent, TaskAgent

        default_user = _background_default_user()
        if not default_user:
            logger.warning(
                "no startup username configured (NMD_BACKGROUND_USER empty): "
                "automatic background jobs disabled; manual triggers per "
                "user_id still work"
            )
            return
        auto_delete_cron = os.environ.get("NMD_LIFECYCLE_AUTO_CLEANUP_CRON", "").strip() or AUTO_DELETE_CRON_DEFAULT

        def memory_job() -> dict:
            bundle = bundle_for(provider, default_user)
            return MemoryAgent(
                bundle.repository,
                bundle.manager,
                user_id=default_user,
                mode="consolidate",
            ).run()

        def task_job() -> dict:
            bundle = bundle_for(provider, default_user)
            return TaskAgent(
                bundle.repository,
                bundle.manager,
                user_id=default_user,
                days=7,
            ).run()

        def auto_delete_job() -> dict:
            # Re-read on every run so a cfg change + restart applies without
            # re-registering; PERMANENT/ARCHIVED memories are never touched.
            if not _env_bool("NMD_LIFECYCLE_AUTO_CLEANUP", False):
                return {
                    "agent": "auto_delete",
                    "user_id": default_user,
                    "skipped": True,
                    "reason": "NMD_LIFECYCLE_AUTO_CLEANUP is disabled",
                }
            bundle = bundle_for(provider, default_user)
            deleted = bundle.manager.cleanup(user_id=default_user)
            return {
                "agent": "auto_delete",
                "user_id": default_user,
                "skipped": False,
                "deleted_memory_ids_count": deleted,
            }

        scheduler.register(
            "memory",
            memory_job,
            schedule=os.environ.get("NMD_MEMORY_CONSOLIDATION_CRON", MEMORY_CONSOLIDATION_CRON_DEFAULT),
        )
        scheduler.register(
            "task_weekly_summary",
            task_job,
            schedule=os.environ.get("NMD_WEEKLY_SUMMARY_CRON", WEEKLY_SUMMARY_CRON_DEFAULT),
        )
        scheduler.register(
            "auto_delete_expired",
            auto_delete_job,
            schedule=auto_delete_cron,
        )

    _register_background_jobs()

    # ------------------------------------------------------------------ #
    # Routes                                                             #
    # ------------------------------------------------------------------ #
    app.include_router(health_router)
    app.include_router(users_router)
    app.include_router(create_memory_router(config))
    app.include_router(intelligence_router)
    app.include_router(agent_chat_router)
    app.include_router(sessions_router)
    app.include_router(evaluation_router)
    app.include_router(background_router)
    app.include_router(llm_router)

    # ------------------------------------------------------------------ #
    # Web console + system management (dashboard)                         #
    # ------------------------------------------------------------------ #
    app.include_router(
        dashboard_router,
        prefix="/api/NebulonMind/dashboard",
        tags=["Dashboard"],
    )
    app.include_router(
        config_router,
        prefix="/api/NebulonMind/config",
        tags=["Config"],
    )
    app.include_router(
        system_router,
        prefix="/api/NebulonMind/system",
        tags=["System"],
    )
    app.include_router(
        chats_router,
        prefix="/api/NebulonMind",
        tags=["Chats"],
    )
    app.include_router(
        monitor_router,
        prefix="/api/NebulonMind/monitor",
        tags=["Monitor"],
    )
    # Serve CSS/JS (and any other) console assets from web_dir under the
    # same prefix; the router routes registered above win on conflict.
    app.mount(
        "/api/NebulonMind/dashboard",
        StaticFiles(directory=WEB_DIR, html=True),
        name="web_console",
    )

    _FAVICON_SVG = (
        "<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 64 64'>"
        "<rect width='64' height='64' rx='14' fill='#0d1117'/>"
        "<text x='32' y='43' font-family='Arial,sans-serif' font-size='36' "
        "font-weight='bold' fill='#4cc38a' text-anchor='middle'>M</text></svg>"
    )

    @app.get("/favicon.ico", include_in_schema=False)
    async def favicon() -> Response:
        """Serve the console icon (avoids 404 noise in logs and devtools)."""
        return Response(content=_FAVICON_SVG, media_type="image/svg+xml")

    return app
