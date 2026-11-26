"""User registry routes (explicit registration, no auto-registration)."""

from __future__ import annotations

import logging

from fastapi import APIRouter, Body, HTTPException, Query, Request

from nmd_host.core.registry import UserNotFoundError
from ..helpers import SCOPE_ADMIN_TOKENS, SCOPE_AGENT, SCOPE_READ, SCOPE_WRITE, bundle_for, require_service

# Scopes minted on the first (entry) token. Everything the owner needs for
# self-service (own memories, agent chat, own token management and console
# settings) — but never admin:db, which needs an explicitly granted scope.
ENTRY_SCOPES = [SCOPE_READ, SCOPE_WRITE, SCOPE_AGENT, SCOPE_ADMIN_TOKENS]
from ..schemas import (
    TokenCreateRequest,
    TokenData,
    TokenEnvelope,
    TokenListData,
    TokenListEnvelope,
    UserCreateRequest,
    UserData,
    UserEnvelope,
)

logger = logging.getLogger("nmd_host.api.routes.users")


def _not_found() -> HTTPException:
    # M-09: identical response for unknown names, bad tokens and
    # cross-user lookups — never confirm or deny a username's existence.
    return HTTPException(status_code=404, detail="not found")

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
        "used; a username alone identifies the client. "
        "M-01: open registration is allowed only while no users exist "
        "(first-user bootstrap). Afterwards a service-admin token is "
        "required. The entry token carries least-privilege scopes "
        "(memory read/write + agent chat), never full access."
    ),
    response_model=UserEnvelope,
    responses={
        401: {"description": "authentication required (after bootstrap)"},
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
        # M-01: open registration is allowed only for the very first user
        # (bootstrap). Use the registered-username count — not the bundle
        # count, which only grows on first use. Uncountable -> admin-only.
        registry = provider.registry()
        registered = registry.user_count() if hasattr(registry, "user_count") else provider.user_count()
    except Exception as exc:
        logger.warning("create_user: user count unavailable, requiring admin: %s", exc)
        registered = 1
    if registered > 0:
        # M-01: after the first (bootstrap) user, registration is admin-only.
        require_service(request, SCOPE_ADMIN_TOKENS)
    try:
        user_id, created = provider.create_user(username)
    except Exception as exc:  # defensive: wrap generic registry failures
        logger.warning("create_user(%r) failed: %s", username, exc)
        raise HTTPException(status_code=503, detail="user registry unavailable") from exc
    token = token_id = None
    save_required = False
    if created:
        # Entry token (multi-token model): shown ONCE, client must save now.
        # Least-privilege default scopes — never full-access (M-01), but
        # including token management so the owner stays self-sufficient.
        # admin:db is deliberately excluded: credential issuance needs an
        # explicitly granted scope (M-02).
        try:
            token, public = provider.registry().issue_token(username, name="initial", scopes=list(ENTRY_SCOPES))
            token_id = public.get("token_id", "")
            save_required = True
        except Exception as exc:  # token issue must not fail registration
            logger.warning("create_user(%r) entry token failed: %s", username, exc)
    return UserEnvelope(
        message=(f"user {username!r} created" if created else f"user {username!r} already registered"),
        data=UserData(
            username=username,
            user_id=user_id,
            created=created,
            token=token,
            token_id=token_id,
            save_required=save_required,
        ),
    )


@router.get(
    "/api/NebulonMind/user/tokens",
    tags=["User"],
    summary="List a user's API tokens (no secrets)",
    response_model=TokenListEnvelope,
)
def list_tokens(
    request: Request,
    user_id: str = Query(..., min_length=1, description="Registered NebulonMind username"),
) -> TokenListEnvelope:
    bundle_for(request.app.state.provider, user_id, request, require=SCOPE_ADMIN_TOKENS)
    try:
        tokens = request.app.state.provider.registry().list_tokens(user_id)
    except UserNotFoundError:
        raise HTTPException(status_code=404, detail=f"user {user_id!r} not registered") from None
    return TokenListEnvelope(
        message=f"{len(tokens)} token(s)",
        data=TokenListData(username=user_id, tokens=[TokenData(**t) for t in tokens]),
    )


@router.post(
    "/api/NebulonMind/user/tokens",
    tags=["User"],
    summary="Create a new API token (plaintext shown once)",
    response_model=TokenEnvelope,
    responses={409: {"description": "duplicate name / limit reached"}},
)
def create_token(
    request: Request,
    body: TokenCreateRequest = Body(..., description="Token label + scopes"),
    user_id: str = Query(..., min_length=1, description="Registered NebulonMind username"),
) -> TokenEnvelope:
    bundle_for(request.app.state.provider, user_id, request, require=SCOPE_ADMIN_TOKENS)
    try:
        plaintext, public = request.app.state.provider.registry().issue_token(
            user_id,
            name=body.name,
            scopes=list(body.scopes or []),
            expires_at=body.expires_at,
        )
    except UserNotFoundError:
        raise HTTPException(status_code=404, detail=f"user {user_id!r} not registered") from None
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    data = TokenData(**public, token=plaintext, save_required=True)
    return TokenEnvelope(message="token created — copy now, shown once", data=data)


@router.delete(
    "/api/NebulonMind/user/tokens/{token_id}",
    tags=["User"],
    summary="Revoke a user's API token",
    response_model=TokenEnvelope,
)
def revoke_token(
    request: Request,
    token_id: str,
    user_id: str = Query(..., min_length=1, description="Registered NebulonMind username"),
) -> TokenEnvelope:
    bundle_for(request.app.state.provider, user_id, request, require=SCOPE_ADMIN_TOKENS)
    try:
        ok = request.app.state.provider.registry().revoke_token(user_id, token_id)
    except UserNotFoundError:
        raise HTTPException(status_code=404, detail=f"user {user_id!r} not registered") from None
    if not ok:
        raise HTTPException(status_code=404, detail=f"token {token_id!r} not found")
    return TokenEnvelope(
        message=f"token {token_id!r} revoked",
        data=TokenData(token_id=token_id, name="", revoked=True),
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
        bundle_for(provider, username, request)
        user_id = provider.registry().resolve(username)
    except (HTTPException, UserNotFoundError):
        raise _not_found() from None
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
        bundle_for(provider, username, request)
        user_id = provider.registry().resolve(username)
    except (HTTPException, UserNotFoundError):
        raise _not_found() from None
    return UserEnvelope(
        message=f"user {username!r} active",
        data=UserData(username=username, user_id=user_id, created=False),
    )
