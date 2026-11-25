"""System routes: privileged service-level operations.

Currently one route: NebulonDB connection issuance for first-party agent
runtimes (NebulonAK TaskStore). This is the ONLY route that returns backend
credentials, so it requires a per-user token with the ``admin:db`` scope
granted explicitly (full-access entry tokens do NOT qualify;
least-privilege worker tokens do not). AK must use a dedicated token
carrying ``admin:db``. Issuance is audit-logged with the calling token
id (never the secret).

Credentials are read fresh from :class:`NebulonDBConfig` on every call, so a
Mind restart after rotating ``NEBULONDB_USERNAME``/``NEBULONDB_PASSWORD`` is
picked up with no other change. Callers should cache in memory only and
re-resolve on a 401 from NebulonDB.
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from ...core.config import NebulonDBConfig
from ..helpers import SCOPE_ADMIN_DB, require_service

logger = logging.getLogger("nmd_host.api.routes.system")

router = APIRouter()


def _refuse(status_code: int, message: str) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content={"success": False, "message": message, "data": None},
    )


@router.get(
    "/db_connection",
    tags=["System"],
    summary="Issue NebulonDB connection credentials",
    description=(
        "Returns the NebulonDB REST base URL, username and password for "
        "first-party agent runtimes. Requires a per-user token with an "
        "explicitly granted ``admin:db`` scope (full-access tokens are "
        "refused); refuses otherwise, or "
        "when backend credentials are unconfigured. "
        "Issuance is audit-logged. Cache the result in memory only and "
        "re-resolve on a 401 from NebulonDB."
    ),
)
async def db_connection(request: Request) -> dict:
    """Issue the backend connection triple (base_url/username/password)."""
    # M-02: only an explicitly granted admin:db scope qualifies — a
    # full-access (empty-scope) token is rejected even though it would
    # otherwise pass. AK must use a dedicated token with admin:db.
    info = require_service(request, SCOPE_ADMIN_DB, explicit_scope=True)
    try:
        db = NebulonDBConfig.from_env()
    except Exception as exc:
        return _refuse(503, f"db_connection unavailable: {exc}")
    if not (db.username or "").strip() or not (db.password or ""):
        return _refuse(
            503,
            "db_connection unavailable: backend credentials are not configured "
            "(NEBULONDB_USERNAME / NEBULONDB_PASSWORD).",
        )
    logger.info("db_connection issued to token %s", info.get("token_id", "?"))
    return {
        "success": True,
        "message": "ok",
        "data": {
            "base_url": db.base_url,
            "username": db.username,
            "password": db.password,
        },
    }
