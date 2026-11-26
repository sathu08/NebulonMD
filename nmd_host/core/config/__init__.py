"""
NebulonMind Configuration
==========================================================

This package handles configuration settings for the NebulonMind API. It
mirrors ``NebulonDB``'s ``ndb_host/db/ndb_settings.py``:

* Loads operational settings from a config file (default: ``nebulonmd.cfg``).
* Supports an explicit home override via the ``NEBULONMD_HOME`` environment
  variable (the NebulonMind equivalent of ``NEBULONDB_HOME``).
* Safely resolves variables using ``string.Template`` and ``os.path.expandvars``.
* Secrets (credentials / API keys) are NEVER read from the cfg — they stay in
  ``.env`` / the process environment.

``nmd_host`` never imports the ``ndb_host`` package: every store talks to the
NebulonDB REST service. Connection settings (``NEBULONDB_API_*``) come from
``.env`` at the repository root; the service itself is configured with
``NMD_*`` variables (``NMD_ENV``, ``NMD_API_CORS_ORIGINS``, rate/body limits,
retries, …).

Layout:
    config/env.py         — env/cfg loading primitives
    config/settings.py    — settings schema + WEB_DIR
    config/nmd_config.py  — NMDConfig (nebulonmd.cfg loader)
    config/models.py      — NebulonDBConfig / ServiceConfig
    config/validation.py  — validate_production_config
"""

from __future__ import annotations

from .env import (
    _SECRET_KEYS,
    _default_cfg_path,
    _default_env_path,
    _env_first,
    _env_float_first,
    _env_int_first,
    _load_cfg,
    _nmd_home,
    _repo_root,
    load_dotenv,
)
from .models import NebulonDBConfig, ServiceConfig
from .nmd_config import NMDConfig
from .settings import SETTINGS_GROUPS, WEB_DIR, _coerce_typed
from .validation import validate_backend_credentials, validate_production_config

__all__ = [
    "NMDConfig",
    "NebulonDBConfig",
    "ServiceConfig",
    "SETTINGS_GROUPS",
    "WEB_DIR",
    "load_dotenv",
    "validate_backend_credentials",
    "validate_production_config",
    "_SECRET_KEYS",
    "_coerce_typed",
    "_default_cfg_path",
    "_default_env_path",
    "_env_first",
    "_env_float_first",
    "_env_int_first",
    "_load_cfg",
    "_nmd_home",
    "_repo_root",
]
