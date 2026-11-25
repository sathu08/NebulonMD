"""NebulonMind configuration (``nebulonmd.cfg``) read/write API.

Mirrors ``ndb_host/api/routes/dashboard.py`` from NebulonDB: exposes a
grouped, typed settings view (``SETTINGS_GROUPS``) so both the TUI and the
web console can inspect and edit operational settings without touching the
file by hand. Secrets are never stored here — they stay in ``.env`` / the
process environment (see ``_SECRET_KEYS``). Writes validate against the live
parser and refuse unknown sections and secret keys; a service restart is
required for a running process to fully pick up the new values.
"""

from __future__ import annotations

import logging
import subprocess
import sys

from fastapi import APIRouter, HTTPException, Body, Request

from ...core.config import NMDConfig, _load_cfg, _nmd_home
from ..helpers import SCOPE_ADMIN_TOKENS, require_service, validate_llm_base_url

logger = logging.getLogger("nmd_host.api.routes.config")

router = APIRouter()

CFG_FILE = _nmd_home() / "nebulonmd.cfg"


def _cfg() -> NMDConfig:
    """Return a fresh NMDConfig so edits always reflect the current file."""
    if not CFG_FILE.exists():
        raise HTTPException(status_code=404, detail=f"config file not found: {CFG_FILE}")
    try:
        return NMDConfig(CFG_FILE)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"could not load config: {exc}") from exc


# ==========================================================
#        Get Configuration
# ==========================================================


@router.get("/cfg")
async def get_cfg(request: Request) -> dict:
    """Return the ``nebulonmd.cfg`` settings grouped and typed.

    Shape mirrors the NebulonDB console: ``data.groups`` is a list of
    ``{id, title, description, keys: [{key, label, type, hint, value}]}``
    with native (str/int/float/bool) values.     Secret keys are excluded.
    """
    require_service(request, SCOPE_ADMIN_TOKENS)
    cfg = _cfg()
    return {
        "success": True,
        "message": "config loaded",
        "data": {
            "config_path": str(cfg.config_path),
            "groups": cfg.settings_view(),
            "restart_required": True,
        },
    }


# ==========================================================
#        Update Configuration
# ==========================================================


@router.put("/cfg")
async def update_cfg(
    request: Request,
    payload: dict = Body(..., description="{'config': {section: {key: value}}}"),
) -> dict:
    """Update ``nebulonmd.cfg`` entries.

    ``config`` is ``{section: {key: value}}``; every section must already
    exist in the cfg and secret keys are rejected. M-03: the backend
    host/port/scheme are read-only at runtime (set them via the
    environment); M-04: the LLM base URL is validated (https anywhere,
    plain http loopback-only, never with embedded credentials).
    Returns the list of written ``section.key=value`` entries.
    A restart is needed for a running service to fully apply the new values.
    """
    require_service(request, SCOPE_ADMIN_TOKENS)
    config = payload.get("config")
    if not isinstance(config, dict) or not config:
        raise HTTPException(
            status_code=400,
            detail="payload must include a non-empty 'config' mapping",
        )
    # M-03/M-04 pre-checks so the file is never half-written on rejection.
    try:
        for section, keys in config.items():
            if not isinstance(keys, dict):
                raise ValueError(f"value for section '{section}' must be a {{key: value}} mapping")
            for key, value in keys.items():
                ukey = str(key).strip().upper()
                if ukey in ("NDB_API_HOST", "NDB_API_PORT", "NDB_API_SCHEME"):
                    raise ValueError(
                        f"'{section}.{key}' is read-only at runtime — set it via "
                        "the NDB_API_* environment, not the API."
                    )
                if ukey == "NMD_LLM_BASE_URL":
                    validate_llm_base_url(value)
    except ValueError as exc:
        raise HTTPException(
            status_code=403 if "read-only" in str(exc) else 400, detail=str(exc)
        ) from exc
    cfg = _cfg()
    try:
        updated = cfg.update_config(config)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    _load_cfg(CFG_FILE, override=True)
    logger.info("nebulonmd.cfg updated: %s", ", ".join(updated))
    return {
        "success": True,
        "message": "nebulonmd.cfg updated; non-secret settings applied live.",
        "data": {"updated": updated, "live": True, "restart_required": False},
    }


# ==========================================================
#        Restart Service
# ==========================================================


@router.post("/restart")
async def restart_service(
    request: Request,
    payload: dict = Body(default={}, description="{'confirm': true}"),
) -> dict:
    """Trigger a graceful background restart of the NebulonMind service.

    M-03: restarts need explicit confirmation (``{"confirm": true}``) on
    top of the service-admin token, so a stray or replayed call cannot
    bounce the service. The current process cannot restart itself
    in-process (stopping the PID file process kills it before
    ``start_server`` can run), so a detached helper subprocess is spawned
    instead. It waits a short grace period for the HTTP response to flush,
    then stops the running server and starts a replacement. Returns
    immediately with a 202-style acknowledgement.
    """
    require_service(request, SCOPE_ADMIN_TOKENS)
    if not isinstance(payload, dict) or payload.get("confirm") is not True:
        raise HTTPException(
            status_code=400,
            detail="restart requires explicit confirmation: POST {\"confirm\": true}",
        )
    home = str(_nmd_home())
    code = "import time; time.sleep(6); from nmd_host.cli.commands import restart_server; restart_server()"
    try:
        subprocess.Popen(
            [sys.executable, "-c", code],
            cwd=home,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"could not schedule restart: {exc}") from exc
    logger.info("service restart scheduled")
    return {
        "success": True,
        "message": "Service restart scheduled. The console will reconnect shortly.",
        "data": {"restarting": True},
    }
