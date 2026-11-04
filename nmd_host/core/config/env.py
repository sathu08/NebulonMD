"""Environment + cfg loading primitives for NebulonMind configuration.

Extracted from ``nmd_host/core/config.py`` so the settings model, the
dataclasses and production validation can live in small modules. Secrets are
NEVER read from the cfg — they stay in ``.env`` / the process environment.
"""

from __future__ import annotations

import os

from configparser import ConfigParser
from pathlib import Path

__all__ = [
    "_SECRET_KEYS",
    "_default_cfg_path",
    "_default_env_path",
    "_env_first",
    "_env_float_first",
    "_env_int_first",
    "_load_cfg",
    "_nmd_home",
    "_repo_root",
    "load_dotenv",
]


def _env_first(*names: str, default: str = "") -> str:
    """First non-empty env value among ``names`` (new short name wins).

    Precedence everywhere in this module: ``NDB_API_*`` before
    ``NEBULONDB_API_*``, ``NMD_API_HOST/PORT`` before
    ``NEBULONDMIND_API_HOST/PORT``. Old names keep working as fallback so
    existing ``.env`` files and deployments never break on upgrade.
    """
    for name in names:
        raw = os.environ.get(name, "")
        if raw is not None and str(raw).strip() != "":
            return str(raw).strip()
    return default


def _env_int_first(*names: str, default: int = 0) -> int:
    for name in names:
        raw = (os.environ.get(name) or "").strip()
        if not raw:
            continue
        try:
            return int(raw)
        except (ValueError, TypeError):
            continue
    return default


def _env_float_first(*names: str, default: float = 0.0) -> float:
    for name in names:
        raw = (os.environ.get(name) or "").strip()
        if not raw:
            continue
        try:
            return float(raw)
        except (ValueError, TypeError):
            continue
    return default


try:
    from dotenv import load_dotenv
except ImportError:  # pragma: no cover - minimal fallback parser
    def load_dotenv(path: str = ".env", override: bool = False, **kwargs) -> bool:
        """Read KEY=VALUE lines from a dotenv file into ``os.environ``."""
        env_file = Path(path)
        if not env_file.exists():
            return False
        for line in env_file.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            key = key.strip()
            value = value.strip().strip('"').strip("'")
            if override or not os.environ.get(key):
                os.environ[key] = value
        return True


# Keys that are secrets / credentials and therefore are NEVER read from the
# INI config file — they must come from ``.env`` / the process environment.
_SECRET_KEYS = frozenset(
    {
        "NEBULONDB_USERNAME",
        "NEBULONDB_PASSWORD",
        "NMD_LLM_API_KEY",
        "NMD_API_AUTH_TOKEN",
        "OPENAI_API_KEY",
        "ANTHROPIC_API_KEY",
        "GEMINI_API_KEY",
        "DASHSCOPE_API_KEY",
        "NVIDIA_API_KEY",
    }
)


def _repo_root() -> Path:
    """Return the repository root derived from this file's location."""
    return Path(__file__).resolve().parents[3]


def _nmd_home() -> Path:
    """Resolve the NebulonMind home directory.

    Mirrors ``NEBULONDB_HOME``: an explicit ``NEBULONMD_HOME`` override
    wins; otherwise fall back to the repository root derived from this file.
    Lets ``.env`` / ``nebulonmd.cfg`` (and web assets) be found no matter
    which directory the process is launched from.
    """
    override = os.environ.get("NEBULONMD_HOME")
    if override:
        return Path(override).expanduser().resolve()
    return _repo_root()


def _default_env_path() -> Path:
    return _nmd_home() / ".env"


def _default_cfg_path() -> Path:
    override = os.environ.get("NEBULONMD_CONFIG")
    if override:
        return Path(override).expanduser().resolve()
    return _nmd_home() / "nebulonmd.cfg"


# New short env names and their legacy equivalents. ``_load_cfg`` must not
# seed a cfg value under the short name when the operator already set *any*
# of the equivalent names — otherwise the cfg would silently beat an explicit
# legacy env var (``NEBULONDB_API_SCHEME=https`` vs cfg ``ndb_api_scheme``).
_ENV_ALIAS_PAIRS = (
    ("NDB_API_", "NEBULONDB_API_"),
    ("NMD_API_", "NEBULONDMIND_API_"),
)


def _env_aliases(key: str) -> tuple[str, ...]:
    """Return legacy/equivalent names for ``key`` (empty when none exist)."""
    aliases: list[str] = []
    for short, legacy in _ENV_ALIAS_PAIRS:
        if key.startswith(short):
            aliases.append(legacy + key[len(short):])
        elif key.startswith(legacy):
            aliases.append(short + key[len(legacy):])
    return tuple(aliases)


def _load_cfg(cfg_path: Path | None = None, override: bool = False) -> bool:
    """Load non-secret settings from ``nebulonmd.cfg`` into ``os.environ``.

    Mirrors ``NebulonDB``'s ``nebulondb.cfg``: the INI file stores operational
    settings (hosts, ports, weights, sizes), while secrets (username,
    password, API keys) stay in ``.env`` / the process environment and are
    never read from the cfg.

    Precedence: an explicitly-set environment variable always wins, including
    when it was set under a legacy alias (``NEBULONDB_API_*`` vs ``NDB_API_*``).
    """
    cfg_file = cfg_path or _default_cfg_path()
    if not cfg_file.exists():
        return False
    parser = ConfigParser()
    try:
        parser.read(cfg_file, encoding="utf-8")
    except Exception:  # defensive: corrupt cfg must not break startup
        return False
    loaded = False
    for section in parser.sections():
        for key, value in parser.items(section):
            key = key.upper()
            if key in _SECRET_KEYS:
                continue
            value = value.strip()
            explicitly_set = key in os.environ or any(
                alias in os.environ for alias in _env_aliases(key)
            )
            if override or not explicitly_set:
                os.environ[key] = value
                loaded = True
    return loaded
