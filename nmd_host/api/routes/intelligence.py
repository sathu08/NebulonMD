"""Intelligence routes: conversation → decisions and process (Phase 4.5)."""

from __future__ import annotations

import logging

from fastapi import APIRouter, Body, Query, Request

from nmd_host.intelligence.converter import candidate_to_memory
from nmd_host.lifecycle.manager import IngestionResult
from nmd_host.utils.constants import DEFAULT_USERNAME
from ..helpers import build_extractor, bundle_for, decide_with_fallback, extractor_usage
from ..schemas import (
    DecideData,
    DecideEnvelope,
    IngestReport,
    IntelligenceDecideRequest,
    IntelligenceProcessRequest,
    ProcessData,
    ProcessEnvelope,
)

logger = logging.getLogger("nmd_host.api.routes.intelligence")

router = APIRouter()


@router.post(
    "/api/NebulonMind/intelligence/decide",
    tags=["Intelligence"],
    summary="Conversation → memory decisions (no storage)",
    description=(
        "Runs the existing MemoryDecisionEngine over a conversation and "
        "returns validated decisions. Nothing is persisted."
    ),
    response_model=DecideEnvelope,
)
def decide(
    request: Request,
    body: IntelligenceDecideRequest = Body(..., description="Conversation input"),
    user_id: str = Query(DEFAULT_USERNAME, description="Registered NebulonMind username"),
) -> DecideEnvelope:
    bundle = bundle_for(request.app.state.provider, user_id)
    conversation = body.to_conversation()
    extractor = build_extractor(request.app.state.config)
    accepted, engine = decide_with_fallback(bundle, conversation, extractor)
    rejected: list | None = None
    if body.include_rejected:
        rejected = [
            d for d in engine.engine.decide(conversation) if not d.should_remember
        ]
    return DecideEnvelope(
        message=f"{len(accepted)} decision(s)",
        data=DecideData(decisions=accepted, rejected=rejected,
                        usage=extractor_usage(extractor)),
    )


@router.post(
    "/api/NebulonMind/intelligence/process",
    tags=["Intelligence"],
    summary="Conversation → decisions → lifecycle gate → store",
    description=(
        "Decides over a conversation, gates each candidate "
        "through the lifecycle manager's ingest() and stores "
        "only the STORE-approved memories. DUPLICATE / EXPIRED / INVALID "
        "candidates are reported with their reason and never stored."
    ),
    response_model=ProcessEnvelope,
)
def process(
    request: Request,
    body: IntelligenceProcessRequest = Body(..., description="Conversation input"),
    user_id: str = Query(DEFAULT_USERNAME, description="Registered NebulonMind username"),
) -> ProcessEnvelope:
    bundle = bundle_for(request.app.state.provider, user_id)
    conversation = body.to_conversation()
    extractor = build_extractor(request.app.state.config)
    decisions, _ = decide_with_fallback(bundle, conversation, extractor)
    ingestions: list[IngestReport] = []
    if body.persist:
        for decision in decisions:
            memory = candidate_to_memory(decision.candidate, bundle.user_id)
            verdict: IngestionResult = bundle.manager.ingest(
                memory, user_id=bundle.user_id
            )
            existing_id = (
                verdict.existing_memory.memory_id
                if verdict.existing_memory is not None
                else None
            )
            report = IngestReport(
                action=verdict.action,
                reason=verdict.reason,
                existing_memory_id=existing_id,
                superseded_memory_ids=verdict.superseded_memory_ids,
            )
            if verdict.action in ("STORE", "SUPERSEDE"):
                stored = bundle.repository.create(memory)
                if verdict.action == "SUPERSEDE":
                    bundle.manager.archive_superseded(
                        stored.memory_id or "", verdict.superseded_memory_ids
                    )
                report.memory_id = stored.memory_id
            ingestions.append(report)
    return ProcessEnvelope(
        message=(
            f"{sum(1 for r in ingestions if r.action in ('STORE', 'SUPERSEDE'))} "
            "memory(ies) stored"
        ),
        data=ProcessData(decisions=decisions, ingestions=ingestions,
                         usage=extractor_usage(extractor)),
    )
