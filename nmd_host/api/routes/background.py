"""Background agent routes: manual triggers + scheduler status."""

from __future__ import annotations

import logging

from fastapi import APIRouter, Body, Query, Request

from nmd_host.utils.constants import DEFAULT_USERNAME
from ..helpers import SCOPE_WRITE, bundle_for, require_service
from ..schemas import (
    BackgroundAgentEnvelope,
    BackgroundAgentReport,
    BackgroundJobStatus,
    BackgroundMemoryRunRequest,
    BackgroundSchedulerStatus,
    BackgroundStatusEnvelope,
    BackgroundTaskRunRequest,
)

logger = logging.getLogger("nmd_host.api.routes.background")

router = APIRouter()


@router.post(
    "/api/NebulonMind/background/memory/run",
    tags=["Background"],
    summary="Run the Memory Agent once (manual trigger)",
    description=(
        "Runs the existing MemoryConsolidator over the user's memories "
        "and reports KEEP / UPDATE / MERGE / IGNORE decisions. In "
        "``consolidate`` mode it also persists one merged memory per "
        "MERGE decision. The agent never deletes memories."
    ),
    response_model=BackgroundAgentEnvelope,
)
def background_memory_run(
    request: Request,
    body: BackgroundMemoryRunRequest = Body(..., description="Memory Agent run options"),
    user_id: str = Query(DEFAULT_USERNAME, description="Registered NebulonMind username"),
) -> BackgroundAgentEnvelope:
    from nmd_host.agents import MemoryAgent

    bundle = bundle_for(request.app.state.provider, user_id, request, require=SCOPE_WRITE)
    report = MemoryAgent(
        bundle.repository,
        bundle.manager,
        user_id=bundle.user_id,
        mode=body.mode,
    ).run()
    return BackgroundAgentEnvelope(
        message="memory agent ran",
        data=BackgroundAgentReport(
            agent="memory",
            user_id=bundle.user_id,
            run_at=report["run_at"],
            data=report,
        ),
    )


@router.post(
    "/api/NebulonMind/background/task/run",
    tags=["Background"],
    summary="Run the Task Agent once (manual trigger)",
    description=(
        "Generates a weekly summary of the user's recent memories, "
        "grouped by category, and persists it as a memory through the "
        "ingest gate (so it is retrievable like any other memory)."
    ),
    response_model=BackgroundAgentEnvelope,
)
def background_task_run(
    request: Request,
    body: BackgroundTaskRunRequest = Body(..., description="Task Agent run options"),
    user_id: str = Query(DEFAULT_USERNAME, description="Registered NebulonMind username"),
) -> BackgroundAgentEnvelope:
    from nmd_host.agents import TaskAgent

    bundle = bundle_for(request.app.state.provider, user_id, request, require=SCOPE_WRITE)
    report = TaskAgent(
        bundle.repository,
        bundle.manager,
        user_id=bundle.user_id,
        days=body.days,
    ).run()
    return BackgroundAgentEnvelope(
        message="task agent ran",
        data=BackgroundAgentReport(
            agent="task",
            user_id=bundle.user_id,
            run_at=report["run_at"],
            data=report,
        ),
    )


@router.get(
    "/api/NebulonMind/background/status",
    tags=["Background"],
    summary="Background scheduler status",
    description=(
        "Lists the registered background jobs (schedule, last run, "
        "runs, last error). State is in-memory and lost on restart; "
        "no persistent store is introduced."
    ),
    response_model=BackgroundStatusEnvelope,
)
def background_status(request: Request) -> BackgroundStatusEnvelope:
    require_service(request)
    snapshot = request.app.state.scheduler.snapshot()
    return BackgroundStatusEnvelope(
        message="background scheduler status",
        data=BackgroundSchedulerStatus(
            running=snapshot["running"],
            poll_seconds=snapshot["poll_seconds"],
            jobs=[BackgroundJobStatus(**job) for job in snapshot["jobs"]],
        ),
    )
