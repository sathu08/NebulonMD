"""Service routes: liveness, readiness, health alias and Prometheus metrics."""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, PlainTextResponse

from ..helpers import SERVICE_VERSION, health_data, require_service
from ..schemas import HealthEnvelope

router = APIRouter()


@router.get(
    "/api/NebulonMind/health/live",
    tags=["Service"],
    summary="Liveness probe",
    description=(
        "Answers 200 as long as the process is up and accepting "
        "requests. Never depends on the backend — a dead NebulonDB must "
        "not take the whole service out of the load balancer."
    ),
    response_model=HealthEnvelope,
)
def health_live(request: Request) -> HealthEnvelope:
    provider = request.app.state.provider
    return HealthEnvelope(
        message="alive",
        data=health_data(
            request.app,
            provider,
            "up" if provider.verify_backend() else "in-memory" if provider.name == "in-memory" else "down",
        ),
    )


@router.get(
    "/api/NebulonMind/health/ready",
    tags=["Service"],
    summary="Readiness probe",
    description=(
        "Answers 200 only when the service can do useful work: for the "
        "NebulonDB provider this requires the backend to be reachable "
        "and authenticated. Returns 503 while NebulonDB is unavailable — "
        "the load balancer then drains this instance. The service still "
        "boots with the backend down (startup policy) and recovers "
        "without a restart once the backend returns."
    ),
    response_model=HealthEnvelope,
    responses={503: {"description": "not ready: backend unavailable"}},
)
def health_ready(request: Request) -> HealthEnvelope:
    provider = request.app.state.provider
    if provider.verify_backend():
        return HealthEnvelope(message="ready", data=health_data(request.app, provider, "up"))
    if provider.name == "in-memory":
        return HealthEnvelope(message="ready", data=health_data(request.app, provider, "in-memory"))

    return JSONResponse(
        status_code=503,
        content=HealthEnvelope(
            success=False,
            message="not ready: NebulonDB backend unavailable",
            data=health_data(request.app, provider, "down"),
        ).model_dump(),
    )


@router.get(
    "/api/NebulonMind/health",
    tags=["Service"],
    summary="Service + backend health (compat: liveness + backend info)",
    description=(
        "Compatibility alias that merged probes historically: reports "
        "service metadata and backend reachability exactly like the "
        "liveness probe. New deployments should use /health/live and "
        "/health/ready for unambiguous semantics. Connection settings "
        "and credentials are never included. M-16: requires a token — "
        "it discloses the user count."
    ),
    response_model=HealthEnvelope,
)
def health(request: Request) -> HealthEnvelope:
    require_service(request)
    provider = request.app.state.provider
    return HealthEnvelope(
        message="NebulonMind service running",
        data=health_data(
            request.app,
            provider,
            "up" if provider.verify_backend() else ("down" if provider.name == "nebulondb" else "in-memory"),
        ),
    )


@router.get(
    "/metrics",
    tags=["Service"],
    summary="Prometheus metrics (text exposition)",
    include_in_schema=False,
)
def metrics_endpoint(request: Request) -> PlainTextResponse:
    # M-16: metrics expose route-level traffic — require a token.
    require_service(request)
    return PlainTextResponse(
        request.app.state.metrics.render(SERVICE_VERSION),
        media_type="text/plain; version=0.0.4",
    )
