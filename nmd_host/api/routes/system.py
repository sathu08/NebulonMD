"""System routes: privileged service-level operations.

Currently one route: NebulonDB connection issuance for first-party agent
runtimes (NebulonAK TaskStore). This is the ONLY route that returns backend
credentials, so it is gated beyond the standard middleware:

* the shared-secret middleware already requires a Bearer/X-API-Key token on
  this prefix whenever ``NMD_API_AUTH_TOKEN`` is set;
* the handler additionally REFUSES (503) when API auth is disabled — an open
  local-dev server must never leak credentials;
* issuance is audit-logged (no secret, no caller identity is available on a
  bearer-only route).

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
        "first-party agent runtimes. Requires the API shared secret; refuses "
        "when API auth is disabled or backend credentials are unconfigured. "
        "Issuance is audit-logged. Cache the result in memory only and "
        "re-resolve on a 401 from NebulonDB."
    ),
)
async def db_connection(request: Request) -> dict:
    """Issue the backend connection triple (base_url/username/password)."""
    config = getattr(request.app.state, "config", None)
    if not (getattr(config, "auth_token", "") or "").strip():
        return _refuse(
            503,
            "db_connection refused: API auth is disabled "
            "(set NMD_API_AUTH_TOKEN to enable credential issuance).",
        )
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
    logger.info("db_connection issued")
    return {
        "success": True,
        "message": "ok",
        "data": {
            "base_url": db.base_url,
            "username": db.username,
            "password": db.password,
        },
    }
