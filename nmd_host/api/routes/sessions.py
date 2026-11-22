"""Agent session routes (in-process transcripts, bounded per user)."""

from __future__ import annotations

import logging

from fastapi import APIRouter, Body, HTTPException, Query, Request

from nmd_host.utils.constants import DEFAULT_USERNAME
from ..helpers import SCOPE_AGENT, bundle_for, session_data
from ..schemas import (
    AgentSessionCreate,
    AgentSessionEnvelope,
    AgentSessionListData,
    AgentSessionListEnvelope,
    DeleteData,
    DeleteEnvelope,
)

logger = logging.getLogger("nmd_host.api.routes.sessions")

router = APIRouter()


@router.post(
    "/api/NebulonMind/agent/session",
    status_code=201,
    tags=["Agent"],
    summary="Create an agent session",
    description=(
        "Starts a logical session for the user. Sessions live in process "
        "memory only (bounded by NMD_AGENT_MAX_SESSIONS and "
        "NMD_AGENT_SESSION_TTL_SECONDS); durable memory content still "
        "flows through NebulonDB, never a new persistent store. Pass the "
        "returned session_id to /agent/chat to keep a multi-turn "
        "conversation coherent without resending history."
    ),
    response_model=AgentSessionEnvelope,
    responses={400: {"description": "session capacity exhausted for this user"}},
)
def create_agent_session(
    request: Request,
    body: AgentSessionCreate = Body(default_factory=AgentSessionCreate),
    user_id: str = Query(DEFAULT_USERNAME, description="Registered NebulonMind username"),
) -> AgentSessionEnvelope:
    resolved_user = bundle_for(request.app.state.provider, user_id, request, require=SCOPE_AGENT).user_id
    try:
        session = request.app.state.sessions.create(resolved_user, body.metadata)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return AgentSessionEnvelope(message="agent session created", data=session_data(session))


@router.get(
    "/api/NebulonMind/agent/session/{session_id}",
    tags=["Agent"],
    summary="Get an agent session",
    description=(
        "Returns the session if it exists, is active and not expired. 404 for unknown, closed or expired sessions."
    ),
    response_model=AgentSessionEnvelope,
    responses={404: {"description": "session not found / inactive"}},
)
def get_agent_session(
    request: Request,
    session_id: str,
    user_id: str = Query(DEFAULT_USERNAME, description="Registered NebulonMind username"),
) -> AgentSessionEnvelope:
    resolved_user = bundle_for(request.app.state.provider, user_id, request, require=SCOPE_AGENT).user_id
    session = request.app.state.sessions.get(resolved_user, session_id)
    if session is None:
        raise HTTPException(status_code=404, detail=f"agent session {session_id!r} not found (or closed/expired)")
    return AgentSessionEnvelope(message="ok", data=session_data(session))


@router.get(
    "/api/NebulonMind/agent/sessions",
    tags=["Agent"],
    summary="List a user's active agent sessions",
    description=(
        "Returns the summary of every live session for the user "
        "(no transcripts — use GET /agent/session/{id} for a single one)."
    ),
    response_model=AgentSessionListEnvelope,
)
def list_agent_sessions(
    request: Request,
    user_id: str = Query(DEFAULT_USERNAME, description="Registered NebulonMind username"),
) -> AgentSessionListEnvelope:
    resolved_user = bundle_for(request.app.state.provider, user_id, request, require=SCOPE_AGENT).user_id
    sessions = [session_data(session) for session in request.app.state.sessions.list_active(resolved_user)]
    return AgentSessionListEnvelope(
        message=f"{len(sessions)} active session(s)",
        data=AgentSessionListData(sessions=sessions),
    )


@router.delete(
    "/api/NebulonMind/agent/session/{session_id}",
    tags=["Agent"],
    summary="Close an agent session",
    description=(
        "Closes and drops the session (in-memory). Its memories stay in "
        "NebulonDB — closing a session never deletes stored memories."
    ),
    response_model=DeleteEnvelope,
    responses={404: {"description": "session not found / inactive"}},
)
def close_agent_session(
    request: Request,
    session_id: str,
    user_id: str = Query(DEFAULT_USERNAME, description="Registered NebulonMind username"),
) -> DeleteEnvelope:
    resolved_user = bundle_for(request.app.state.provider, user_id, request, require=SCOPE_AGENT).user_id
    if not request.app.state.sessions.close(resolved_user, session_id):
        raise HTTPException(status_code=404, detail=f"agent session {session_id!r} not found (or already closed)")
    return DeleteEnvelope(
        message="agent session closed",
        data=DeleteData(memory_id=session_id),
    )
