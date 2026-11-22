"""Memory, recall, context and relationship routes (Phases 4.2–4.6).

``create_router`` takes the service config so query bounds (``le=``) are
captured at registration time, exactly like the original closures.
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Body, HTTPException, Query, Request
from fastapi.responses import JSONResponse

from nmd_host.core.config import ServiceConfig
from nmd_host.core.models import RetentionPolicy
from nmd_host.intelligence.converter import _temporary_expires_at
from nmd_host.utils.constants import DEFAULT_USERNAME
from ..helpers import SCOPE_READ, SCOPE_WRITE, bundle_for, require_memory
from ..schemas import (
    ContextData,
    ContextEnvelope,
    DeleteData,
    DeleteEnvelope,
    MemoryCreate,
    MemoryData,
    MemoryEnvelope,
    MemoryUpdate,
    RelateData,
    RelateEnvelope,
    SearchData,
    SearchEnvelope,
)

logger = logging.getLogger("nmd_host.api.routes.memory")


def create_router(config: ServiceConfig) -> APIRouter:
    router = APIRouter()

    @router.post(
        "/api/NebulonMind/memory",
        status_code=201,
        tags=["Memory"],
        summary="Store a memory",
        description=(
            "Persists a Memory across truth (COSMOS), meaning (ORBIT "
            "vectors) and relationships (ORBIT Mesh). The memory is pinned "
            "to the ``user_id`` query parameter. With ``gate=true`` the same "
            "ingest gate as ``/intelligence/process`` runs first: "
            "expired memories are refused, TEMPORARY memories without an "
            "expiry are stamped with the ``NMD_TEMPORARY_TTL_SECONDS`` "
            "default, and a duplicate resolves to the existing memory "
            "(HTTP 200, idempotent) instead of being stored again."
        ),
        response_model=MemoryEnvelope,
    )
    def store_memory(
        request: Request,
        memory: MemoryCreate = Body(..., description="The memory to store"),
        user_id: str = Query(DEFAULT_USERNAME, description="Registered NebulonMind username"),
        gate: bool = Query(
            False,
            description=(
                "Run the ingest gate (expiry + retention + "
                "deduplication) before storing. Idempotent: a duplicate "
                "returns the existing memory with HTTP 200."
            ),
        ),
    ) -> MemoryEnvelope:
        bundle = bundle_for(request.app.state.provider, user_id, request, require=SCOPE_WRITE)
        memory.user_id = bundle.user_id
        superseded_after: list[str] = []
        if gate:
            if memory.lifecycle.retention_policy is RetentionPolicy.TEMPORARY and memory.lifecycle.expires_at is None:
                memory.lifecycle.expires_at = _temporary_expires_at()
            verdict = bundle.manager.ingest(memory, user_id=bundle.user_id)
            if verdict.action == "DUPLICATE":
                existing = verdict.existing_memory or memory
                return JSONResponse(
                    status_code=200,
                    content=MemoryEnvelope(
                        message=f"{verdict.reason}; existing memory returned",
                        data=MemoryData(memory=existing),
                    ).model_dump(mode="json"),
                )
            if verdict.action in ("INVALID", "EXPIRED"):
                raise HTTPException(status_code=422, detail=verdict.reason)
            superseded_after = verdict.superseded_memory_ids
        try:
            stored = bundle.repository.create(memory)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        if superseded_after:
            bundle.manager.archive_superseded(stored.memory_id or "", superseded_after)
        message = (
            f"memory stored ({len(superseded_after)} conflicting memory/memories superseded)"
            if superseded_after
            else "memory stored"
        )
        return MemoryEnvelope(message=message, data=MemoryData(memory=stored))

    @router.get(
        "/api/NebulonMind/memory/{memory_id}",
        tags=["Memory"],
        summary="Get a memory",
        response_model=MemoryEnvelope,
    )
    def get_memory(
        request: Request,
        memory_id: str,
        user_id: str = Query(DEFAULT_USERNAME, description="Registered NebulonMind username"),
    ) -> MemoryEnvelope:
        memory = require_memory(bundle_for(request.app.state.provider, user_id, request, require=SCOPE_READ), memory_id)
        return MemoryEnvelope(message="ok", data=MemoryData(memory=memory))

    @router.put(
        "/api/NebulonMind/memory/{memory_id}",
        tags=["Memory"],
        summary="Update a memory",
        description=(
            "Partially updates a memory: only the provided fields are replaced, everything else is preserved."
        ),
        response_model=MemoryEnvelope,
    )
    def update_memory(
        request: Request,
        memory_id: str,
        update: MemoryUpdate = Body(..., description="Fields to replace"),
        user_id: str = Query(DEFAULT_USERNAME, description="Registered NebulonMind username"),
    ) -> MemoryEnvelope:
        data = update.model_dump(exclude_unset=True, mode="json")
        try:
            updated = bundle_for(request.app.state.provider, user_id, request, require=SCOPE_WRITE).repository.update(
                memory_id, data
            )
        except KeyError:
            raise HTTPException(status_code=404, detail=f"memory {memory_id!r} not found") from None
        return MemoryEnvelope(message="memory updated", data=MemoryData(memory=updated))

    @router.delete(
        "/api/NebulonMind/memory/{memory_id}",
        tags=["Memory"],
        summary="Delete a memory",
        description="Deletes in the inverse write order: graph → vector → truth.",
        response_model=DeleteEnvelope,
    )
    def delete_memory(
        request: Request,
        memory_id: str,
        user_id: str = Query(DEFAULT_USERNAME, description="Registered NebulonMind username"),
    ) -> DeleteEnvelope:
        deleted = bundle_for(request.app.state.provider, user_id, request, require=SCOPE_WRITE).repository.delete(
            memory_id
        )
        if not deleted:
            raise HTTPException(status_code=404, detail=f"memory {memory_id!r} not found")
        return DeleteEnvelope(message="memory deleted", data=DeleteData(memory_id=memory_id))

    @router.get(
        "/api/NebulonMind/search",
        tags=["Recall"],
        summary="Semantic recall (lifecycle-ranked)",
        description=(
            "Retrieves memories through the single lifecycle pipeline "
            "(retention filter → ranking → deduplication → top-k). With "
            "``expand=true`` candidates first pass through depth-1 graph "
            "expansion before the same ranking pipeline."
        ),
        response_model=SearchEnvelope,
    )
    def search(
        request: Request,
        query: str = Query(..., min_length=1, description="Natural-language query"),
        top_k: int = Query(5, ge=1, le=config.max_top_k, description="Number of memories to return"),
        expand: bool = Query(False, description="depth-1 graph expansion"),
        user_id: str = Query(DEFAULT_USERNAME, description="Registered NebulonMind username"),
    ) -> SearchEnvelope:
        bundle = bundle_for(request.app.state.provider, user_id, request, require=SCOPE_READ)
        if expand:
            candidates = bundle.recall_candidates(query, top_k * 3, expand=True)
            results = bundle.manager.retriever.filter_and_rank(query, candidates, top_k=top_k, user_id=bundle.user_id)
        else:
            results = bundle.manager.retrieve(query, top_k=top_k, user_id=bundle.user_id)
        return SearchEnvelope(
            message=f"{len(results)} memory(ies) recalled",
            data=SearchData(query=query, top_k=top_k, expand=expand, results=results),
        )

    @router.post(
        "/api/NebulonMind/memory/context",
        tags=["Context"],
        summary="Build bounded LLM context for a query",
        description=(
            "Retrieves through the lifecycle pipeline, then formats a bounded, "
            "provenance-carrying context string with the existing "
            "MemoryContextBuilder (no call to any LLM)."
        ),
        response_model=ContextEnvelope,
    )
    def build_context(
        request: Request,
        query: str = Query(..., min_length=1, description="Natural-language query"),
        top_k: int = Query(5, ge=1, le=config.max_top_k),
        max_items: int = Query(10, ge=1, le=config.max_top_k),
        max_characters: int = Query(6000, ge=100, le=config.max_context_characters),
        user_id: str = Query(DEFAULT_USERNAME, description="Registered NebulonMind username"),
    ) -> ContextEnvelope:
        bundle = bundle_for(request.app.state.provider, user_id, request, require=SCOPE_READ)
        memories = bundle.manager.retrieve(query, top_k=top_k, user_id=bundle.user_id)
        context = bundle.manager.build_context(
            memories,
            max_items=max_items,
            max_characters=max_characters,
        )
        return ContextEnvelope(
            message="context built",
            data=ContextData(
                query=query,
                context=context,
                memory_ids=[m.memory_id for m in memories],
            ),
        )

    @router.post(
        "/api/NebulonMind/memory/{memory_id}/relate",
        tags=["Relationships"],
        summary="Link a memory to an entity",
        description="Adds a memory → entity edge in the graph (idempotent).",
        response_model=RelateEnvelope,
    )
    def relate_memory(
        request: Request,
        memory_id: str,
        entity: str = Query(..., min_length=1, description="Entity label to link"),
        relation: str = Query("HAS_ENTITY", min_length=1, description="Edge relation label"),
        user_id: str = Query(DEFAULT_USERNAME, description="Registered NebulonMind username"),
    ) -> RelateEnvelope:
        bundle = bundle_for(request.app.state.provider, user_id, request, require=SCOPE_WRITE)
        require_memory(bundle, memory_id)
        bundle.relate(memory_id, entity, relation)
        return RelateEnvelope(
            message=f"linked {memory_id} -> {entity}",
            data=RelateData(memory_id=memory_id, entity=entity, relation=relation),
        )

    return router
