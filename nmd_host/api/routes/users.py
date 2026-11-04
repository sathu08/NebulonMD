"""User registry routes (explicit registration, no auto-registration)."""

from __future__ import annotations

import logging

from fastapi import APIRouter, Body, HTTPException, Query, Request

from nmd_host.core.registry import UserNotFoundError
from ..schemas import UserCreateRequest, UserData, UserEnvelope

logger = logging.getLogger("nmd_host.api.routes.users")

router = APIRouter()


@router.post(
    "/api/NebulonMind/user/create_user",
    status_code=201,
    tags=["User"],
    summary="Register a username (explicit, idempotent)",
    description=(
        "Registers a username, generating the opaque ``user_id`` "
        "(``unique_id``) it maps to. Idempotent: re-calling with an "
        "already-registered username returns the stored user_id with "
        "``created=false``. Usernames are *never* auto-registered — every "
        "other endpoint interprets its ``user_id`` query parameter as a "
        "username and rejects unregistered ones (403). No password is "
        "used; a username alone identifies the client."
    ),
    response_model=UserEnvelope,
    responses={
        403: {"description": "username registration rejected"},
    },
)
def create_user(
    request: Request,
    body: UserCreateRequest = Body(..., description="Username to register"),
) -> UserEnvelope:
    username = body.username
    provider = request.app.state.provider
    try:
        user_id, created = provider.create_user(username)
    except Exception as exc:  # defensive: wrap generic registry failures
        logger.warning("create_user(%r) failed: %s", username, exc)
        raise HTTPException(
            status_code=503, detail="user registry unavailable"
        ) from exc
    return UserEnvelope(
        message=(
            f"user {username!r} created" if created
            else f"user {username!r} already registered"
        ),
        data=UserData(username=username, user_id=user_id, created=created),
    )


@router.get(
    "/api/NebulonMind/user/resolve",
    tags=["User"],
    summary="Resolve a registered username (never auto-registers)",
    description=(
        "Looks up the opaque ``user_id`` mapped to an already-registered "
        "username. Unlike ``/user/create_user`` this endpoint NEVER "
        "registers: an unregistered username returns 404 so the client "
        "can offer the ``/create`` flow instead of silently creating."
    ),
    response_model=UserEnvelope,
    responses={404: {"description": "username not registered"}},
)
def resolve_user(
    request: Request,
    username: str = Query(..., min_length=1, description="Registered username"),
) -> UserEnvelope:
    provider = request.app.state.provider
    try:
        user_id = provider.registry().resolve(username)
    except UserNotFoundError:
        raise HTTPException(
            status_code=404,
            detail=f"user {username!r} not registered; call /user/create_user",
        ) from None
    return UserEnvelope(
        message=f"user {username!r} resolved",
        data=UserData(username=username, user_id=user_id, created=False),
    )


@router.post(
    "/api/NebulonMind/user/setup",
    tags=["User"],
    summary="Switch to an already-registered username (never auto-registers)",
    description=(
        "POST twin of ``/user/resolve``: activates an existing username "
        "and returns its ``user_id``. Unlike ``/user/create_user`` this "
        "endpoint NEVER registers — an unregistered username returns 404 "
        "(via the standard envelope) so the client can offer the "
        "``/create`` flow instead. Idempotent and side-effect free."
    ),
    response_model=UserEnvelope,
    responses={404: {"description": "username not registered"}},
)
def setup_user(
    request: Request,
    body: UserCreateRequest = Body(..., description="Username to activate"),
) -> UserEnvelope:
    username = body.username
    provider = request.app.state.provider
    try:
        user_id = provider.registry().resolve(username)
    except UserNotFoundError:
        raise HTTPException(
            status_code=404,
            detail=f"user {username!r} not registered; call /user/create_user",
        ) from None
    return UserEnvelope(
        message=f"user {username!r} active",
        data=UserData(username=username, user_id=user_id, created=False),
    )
