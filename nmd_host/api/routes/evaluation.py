"""Agent evaluation routes: bundled dataset + benchmark run."""

from __future__ import annotations

import logging

from fastapi import APIRouter, Body, HTTPException, Query, Request

from nmd_host.utils.constants import DEFAULT_USERNAME
from ..helpers import SCOPE_WRITE, bundle_for, require_service
from ..schemas import (
    EvaluationData,
    EvaluationDatasetData,
    EvaluationDatasetEnvelope,
    EvaluationItemData,
    EvaluationMetrics,
    EvaluationRunEnvelope,
    EvaluationRunRequest,
)

logger = logging.getLogger("nmd_host.api.routes.evaluation")

router = APIRouter()


@router.get(
    "/api/NebulonMind/evaluation/dataset",
    tags=["Evaluation"],
    summary="Bundled evaluation dataset",
    description=(
        "Returns the bundled benchmark dataset (memory_test_v1) that POST /evaluation/run evaluates by default."
    ),
    response_model=EvaluationDatasetEnvelope,
)
def evaluation_dataset(request: Request) -> EvaluationDatasetEnvelope:
    # M-16: the benchmark dataset is not public.
    require_service(request)
    from nmd_host.evaluation.runner import DATASET_PATH, load_dataset

    name = "memory_test_v1"
    description = ""
    if DATASET_PATH.exists():
        import json

        raw = json.loads(DATASET_PATH.read_text(encoding="utf-8"))
        name = raw.get("name", name)
        description = raw.get("description", "")
    return EvaluationDatasetEnvelope(
        message="dataset loaded",
        data=EvaluationDatasetData(
            name=name,
            description=description,
            items=load_dataset(),
        ),
    )


@router.post(
    "/api/NebulonMind/evaluation/run",
    tags=["Evaluation"],
    summary="Run the agent evaluation",
    description=(
        "Runs the agent over the bundled benchmark dataset (or an "
        "inline ``items`` list) and reports metrics: tool selection "
        "accuracy, retrieval accuracy, answer correctness, hallucination "
        "rate, latency and token usage. Requires a configured LLM provider "
        "(NMD_LLM_PROVIDER + key/model). The report is also saved under "
        "evaluation_reports/."
    ),
    response_model=EvaluationRunEnvelope,
    responses={503: {"description": "LLM provider not configured"}},
)
def evaluation_run(
    request: Request,
    body: EvaluationRunRequest = Body(..., description="Evaluation input"),
    user_id: str = Query(DEFAULT_USERNAME, description="Registered NebulonMind username"),
) -> EvaluationRunEnvelope:
    from nmd_host.evaluation.runner import (
        EvaluationRunner,
        load_dataset,
        save_report,
    )
    from nmd_host.intelligence.providers import provider_from_env

    try:
        llm = provider_from_env()
    except Exception as exc:
        logger.warning("evaluation run unavailable: %s", exc)
        raise HTTPException(
            status_code=503,
            detail=("evaluation requires an LLM provider (set NMD_LLM_PROVIDER and the matching key/model)"),
        ) from exc
    bundle = bundle_for(request.app.state.provider, user_id, request, require=SCOPE_WRITE)
    runner = EvaluationRunner(
        llm,
        bundle.repository,
        bundle.manager,
        user_id=bundle.user_id,
        top_k=body.top_k,
    )
    items = body.items if body.items is not None else load_dataset()
    report = runner.run(items[: body.max_items], seed=body.seed)
    try:
        save_report(report, dataset_name=body.dataset, user_id=bundle.user_id)
    except Exception as exc:  # defensive: reports are best-effort
        logger.warning("evaluation report save failed: %s", exc)
    return EvaluationRunEnvelope(
        message="evaluation complete",
        data=EvaluationData(
            dataset=body.dataset,
            metrics=EvaluationMetrics(**report["metrics"]),
            results=[EvaluationItemData(**item) for item in report["results"]],
        ),
    )
