"""``NMDConfig`` — NebulonMind ``nebulonmd.cfg`` loader."""

from __future__ import annotations

import os
from configparser import ConfigParser
from pathlib import Path
from string import Template
from collections.abc import Sequence

from nmd_host.utils.constants import (
    API_HOST_DEFAULT,
    API_PORT_DEFAULT,
    AUTO_DELETE_CRON_DEFAULT,
    DEFAULT_USERNAME,
    GRACEFUL_SHUTDOWN_SECONDS_DEFAULT,
    NEBULONDB_API_HOST_DEFAULT,
    NEBULONDB_API_PORT_DEFAULT,
)
from .env import _SECRET_KEYS, _repo_root
from .settings import SETTINGS_GROUPS, WEB_DIR, _coerce_typed

__all__ = ["NMDConfig"]


class NMDConfig:
    """
    NebulonMind Configuration Loader

    Loads configuration from a specified config file (default: `nebulonmd.cfg`),
    supports environment overrides, safely resolves variables using
    string.Template and os.path.expandvars.
    """

    def __init__(self, config_path: str | Path = None):
        """
        Initialize the NebulonMind configuration loader.

        Args:
            config_path (str): Path to the configuration file. When ``None``,
                resolves ``NEBULONMD_HOME`` (falling back to the repository
                root derived from this file) and reads ``nebulonmd.cfg``.
        """
        if config_path is None:
            nmd_home = os.environ.get("NEBULONMD_HOME", _repo_root())
            config_path = Path(nmd_home) / "nebulonmd.cfg"
        else:
            config_path = Path(config_path)

        self.config_path = config_path.resolve()
        if not self.config_path.exists():
            raise FileNotFoundError(f"Config file not found: {self.config_path}")

        try:
            self._config = ConfigParser()
            self._config.read(self.config_path, encoding="utf-8")
        except Exception as e:
            raise RuntimeError(
                f"Failed to load config file '{self.config_path}': {e}"
            ) from e

        self._validate_sections()
        self._apply_env_override()
        self._load_paths()
        self._load_backend()
        self._load_server()
        self._load_secrets_store()
        self._load_llm()
        self._load_lifecycle()
        self._load_retrieval()
        self._load_ranking()
        self._load_context()
        self._load_agent()
        self._load_background()
        self._load_monitor()
        self._load_runner()

    # ------------------------------
    #  Private Utility Methods
    # ------------------------------

    @staticmethod
    def _resolve_path(path_vars: dict, value: str) -> Path:
        """Resolve variables using provided path_vars and environment, return a Path."""
        resolved = os.path.expandvars(Template(value).safe_substitute(path_vars))
        return Path(resolved).resolve()

    def _raw(self, section: str, key: str) -> str:
        return self._config.get(section, key, fallback="")

    def _raw_first(self, section: str, keys: Sequence[str], fallback: str = "") -> str:
        """First non-empty cfg value among ``keys`` (new short name wins).

        Mirrors :func:`_env_first` for the INI file: e.g. ``ndb_api_host``
        before ``nebulondb_api_host``. Old keys keep working as fallback.
        """
        for key in keys:
            try:
                value = self._config.get(section, key, fallback=None)
            except Exception:
                value = None
            if value is not None and str(value).strip() != "":
                return str(value).strip()
        return fallback

    def _getint(self, section: str, key: str, fallback: int = 0) -> int:
        try:
            return int(self._raw(section, key).strip() or str(fallback))
        except (ValueError, TypeError):
            return fallback

    def _getfloat(self, section: str, key: str, fallback: float = 0.0) -> float:
        try:
            return float(self._raw(section, key).strip() or str(fallback))
        except (ValueError, TypeError):
            return fallback

    def _getint_first(self, section: str, keys: Sequence[str], fallback: int = 0) -> int:
        for key in keys:
            try:
                value = self._config.get(section, key, fallback=None)
            except Exception:
                value = None
            if value is None or str(value).strip() == "":
                continue
            try:
                return int(str(value).strip())
            except (ValueError, TypeError):
                continue
        return fallback

    def _getfloat_first(self, section: str, keys: Sequence[str], fallback: float = 0.0) -> float:
        for key in keys:
            try:
                value = self._config.get(section, key, fallback=None)
            except Exception:
                value = None
            if value is None or str(value).strip() == "":
                continue
            try:
                return float(str(value).strip())
            except (ValueError, TypeError):
                continue
        return fallback

    def _getbool(self, section: str, key: str, fallback: bool = False) -> bool:
        value = self._raw(section, key).strip().lower()
        if value in ("", "none"):
            return fallback
        return value in ("1", "true", "yes", "on")

    def _write(self):
        """Persist current config state back to disk."""
        with self.config_path.open("w", encoding="utf-8") as f:
            self._config.write(f)

    def _validate_sections(self):
        required_sections = ["paths", "backend", "server"]
        for section in required_sections:
            if section not in self._config:
                raise KeyError(
                    f"Missing required section: '{section}' in config file."
                )

        if "nmd_home" not in self._config["paths"]:
            raise KeyError("Missing 'nmd_home' in [paths] section.")

    def current_values(self) -> dict:
        """Return ``{section: {key: value}}`` exactly as stored in the cfg."""
        return {
            section: dict(self._config.items(section))
            for section in self._config.sections()
        }

    def settings_view(self) -> list:
        """Return the grouped, typed settings for the dashboard/TUI.

        Mirrors the NebulonDB console config layout: each group carries a
        title/description and typed, labelled keys with native Python values.
        Secret keys are excluded.
        """
        values = self.current_values()
        groups = []
        for group in SETTINGS_GROUPS:
            section = group["id"]
            keys = []
            for meta in group["keys"]:
                key = meta["key"]
                if key.upper() in _SECRET_KEYS:
                    continue
                raw = values.get(section, {}).get(key, "")
                keys.append(
                    {
                        "key": key,
                        "label": meta.get("label", key),
                        "type": meta.get("type", "str"),
                        "hint": meta.get("hint", ""),
                        "value": _coerce_typed(raw, meta.get("type", "str")),
                    }
                )
            groups.append(
                {
                    "id": section,
                    "title": group["title"],
                    "description": group.get("description", ""),
                    "keys": keys,
                }
            )
        return groups

    def update_config(self, updates: dict) -> list:
        """Update cfg entries and persist the file.

        ``updates`` has the shape ``{section: {key: value}}``. Only sections
        already present in the cfg are accepted (so required sections such as
        ``paths``/``backend``/``server`` can never be dropped), and secret
        keys (_SECRET_KEYS) are rejected — they belong in ``.env``, never in
        the cfg. Values are coerced to strings. Returns the list of
        ``section.key=value`` entries that were written. A restart is needed
        for a running service to fully apply the new values.
        """
        if not isinstance(updates, dict) or not updates:
            raise ValueError("updates must be a non-empty {section: {key: value}} mapping")
        updated = []
        for section, keys in updates.items():
            if section not in self._config:
                raise ValueError(
                    f"unknown section '{section}' — existing sections: "
                    f"{', '.join(self._config.sections())}"
                )
            if not isinstance(keys, dict):
                raise ValueError(
                    f"value for section '{section}' must be a {{key: value}} mapping"
                )
            for key, value in keys.items():
                key = str(key).strip()
                if not key:
                    continue
                if key.upper() in _SECRET_KEYS:
                    raise ValueError(
                        f"'{section}.{key}' is a secret — keep it in .env, "
                        "not nebulonmd.cfg"
                    )
                self._config.set(section, key, str(value).strip())
                updated.append(f"{section}.{key}={value}")
        self._write()
        return updated

    def set_background_user(self, username: str) -> None:
        """Persist the active conversation username to ``nebulonmd.cfg``.

        Writes ``NMD_BACKGROUND_USER`` in the ``[background]`` section so the
        next TUI/server launch defaults to the same user.

        Values that are empty or look like a slash command (``/create`` etc.)
        are refused — they are never valid usernames and must not leak into
        the persisted default (which ``_load_cfg`` re-exports to the env).
        """
        username = (username or "").strip()
        if not username or username.startswith("/"):
            return
        if not self._config.has_section("background"):
            self._config.add_section("background")
        self._config.set("background", "NMD_BACKGROUND_USER", username)
        self.NMD_BACKGROUND_USER = username
        self._write()

    def _apply_env_override(self):
        updated = False

        # Override NMD home directory
        env_home = os.environ.get("NEBULONMD_HOME")
        if env_home and self._config.get("paths", "nmd_home") != env_home:
            self._config.set("paths", "nmd_home", env_home)
            updated = True

        if updated:
            self._write()

    # ------------------------------
    #  Load Config Sections
    # ------------------------------

    def _load_paths(self):
        paths = dict(self._config["paths"])
        self.NMD_HOME = Path(
            self._resolve_path(paths, self._config.get("paths", "nmd_home"))
        )
        self.ENV_FILE = self.NMD_HOME / ".env"
        self.WEB_DIR = WEB_DIR
        self.LOG_DIR = self.NMD_HOME / "logs"
        self.PID_FILE = self.NMD_HOME / "nebulonmind.pid"

    def _load_backend(self):
        # Canonical short keys (ndb_api_*); legacy nebulondb_api_* accepted.
        self.NEBULONDB_API_HOST = self._raw_first(
            "backend", ("NDB_API_HOST", "NEBULONDB_API_HOST"),
            fallback=NEBULONDB_API_HOST_DEFAULT,
        )
        self.NEBULONDB_API_PORT = self._getint_first(
            "backend", ("NDB_API_PORT", "NEBULONDB_API_PORT"), NEBULONDB_API_PORT_DEFAULT
        )
        self.NEBULONDB_API_SCHEME = self._raw_first(
            "backend", ("NDB_API_SCHEME", "NEBULONDB_API_SCHEME"), fallback="http"
        )
        self.NEBULONDB_API_CONNECT_TIMEOUT = self._getfloat_first(
            "backend", ("NDB_API_CONNECT_TIMEOUT", "NEBULONDB_API_CONNECT_TIMEOUT"), 5.0
        )
        self.NEBULONDB_API_READ_TIMEOUT = self._getfloat_first(
            "backend", ("NDB_API_READ_TIMEOUT", "NEBULONDB_API_READ_TIMEOUT"), 30.0
        )
        self.NEBULONDB_API_WRITE_TIMEOUT = self._getfloat_first(
            "backend", ("NDB_API_WRITE_TIMEOUT", "NEBULONDB_API_WRITE_TIMEOUT"), 60.0
        )

    def _load_server(self):
        # Canonical short keys (nmd_api_host/port); legacy nebulondmind_* accepted.
        self.NEBULONDMIND_API_HOST = self._raw_first(
            "server", ("NMD_API_HOST", "NEBULONDMIND_API_HOST"),
            fallback=API_HOST_DEFAULT,
        )
        self.NEBULONDMIND_API_PORT = self._getint_first(
            "server", ("NMD_API_PORT", "NEBULONDMIND_API_PORT"), API_PORT_DEFAULT
        )
        self.NMD_API_WORKERS = self._getint("server", "NMD_API_WORKERS", 1)
        self.NMD_API_GRACEFUL_SHUTDOWN_SECONDS = self._getint(
            "server",
            "NMD_API_GRACEFUL_SHUTDOWN_SECONDS",
            GRACEFUL_SHUTDOWN_SECONDS_DEFAULT,
        )
        self.NMD_API_MAX_BODY_BYTES = self._getint(
            "server", "NMD_API_MAX_BODY_BYTES", 1_048_576
        )
        self.NMD_API_BACKEND_RETRIES = self._getint(
            "server", "NMD_API_BACKEND_RETRIES", 2
        )
        self.NMD_API_RATE_LIMIT_PER_MINUTE = self._getint(
            "server", "NMD_API_RATE_LIMIT_PER_MINUTE", 0
        )
        self.NMD_API_MAX_TOP_K = self._getint("server", "NMD_API_MAX_TOP_K", 50)
        self.NMD_API_MAX_CONTEXT_CHARACTERS = self._getint(
            "server", "NMD_API_MAX_CONTEXT_CHARACTERS", 100_000
        )
        self.NMD_API_CORS_ORIGINS = self._config.get(
            "server", "NMD_API_CORS_ORIGINS", fallback=""
        )
        self.NMD_API_ALLOW_PLAINTEXT_HTTP = self._getbool(
            "server", "NMD_API_ALLOW_PLAINTEXT_HTTP"
        )
        self.NMD_ENV = self._config.get("server", "NMD_ENV", fallback="development")
        self.NMD_EXPECTED_BACKEND_VERSION = self._config.get(
            "server", "NMD_EXPECTED_BACKEND_VERSION", fallback=""
        )

    def _load_secrets_store(self):
        self.NMD_SECRETS_CORPUS = self._config.get(
            "secrets_store", "NMD_SECRETS_CORPUS", fallback="nmd_Secrets"
        )
        self.NMD_SECRETS_SEGMENT = self._config.get(
            "secrets_store", "NMD_SECRETS_SEGMENT", fallback="Authentication"
        )

    def _load_llm(self):
        self.NMD_LLM_PROVIDER = self._config.get("llm", "NMD_LLM_PROVIDER", fallback="")
        self.NMD_LLM_MODEL = self._config.get("llm", "NMD_LLM_MODEL", fallback="")
        self.NMD_LLM_BASE_URL = self._config.get("llm", "NMD_LLM_BASE_URL", fallback="")
        self.NMD_LLM_TIMEOUT = self._getint("llm", "NMD_LLM_TIMEOUT", 60)
        self.NMD_LLM_MAX_TOKENS = self._getint("llm", "NMD_LLM_MAX_TOKENS", 16384)
        self.NMD_LLM_MAX_RETRIES = self._getint("llm", "NMD_LLM_MAX_RETRIES", 3)
        self.NMD_LLM_EXTRACTOR = self._getbool("llm", "NMD_LLM_EXTRACTOR")
        self.NMD_LLM_EXTRACTOR_LENIENT = self._getbool("llm", "NMD_LLM_EXTRACTOR_LENIENT")
        self.NMD_LLM_THINKING = self._getbool("llm", "NMD_LLM_THINKING")

    def _load_lifecycle(self):
        self.NMD_TEMPORARY_TTL_SECONDS = self._getint(
            "lifecycle", "NMD_TEMPORARY_TTL_SECONDS", 2_592_000
        )
        self.NMD_LIFECYCLE_AUTO_CLEANUP = self._getbool(
            "lifecycle", "NMD_LIFECYCLE_AUTO_CLEANUP"
        )
        self.NMD_LIFECYCLE_AUTO_CLEANUP_CRON = (
            self._raw("lifecycle", "NMD_LIFECYCLE_AUTO_CLEANUP_CRON").strip()
            or AUTO_DELETE_CRON_DEFAULT
        )

    def _load_retrieval(self):
        self.NMD_RETRIEVAL_TOP_K = self._getint("retrieval", "NMD_RETRIEVAL_TOP_K", 5)
        self.NMD_RETRIEVAL_CANDIDATES = self._getint(
            "retrieval", "NMD_RETRIEVAL_CANDIDATES", 15
        )

    def _load_ranking(self):
        self.NMD_RANKING_SEMANTIC_WEIGHT = self._getfloat(
            "ranking", "NMD_RANKING_SEMANTIC_WEIGHT", 0.50
        )
        self.NMD_RANKING_IMPORTANCE_WEIGHT = self._getfloat(
            "ranking", "NMD_RANKING_IMPORTANCE_WEIGHT", 0.20
        )
        self.NMD_RANKING_CONFIDENCE_WEIGHT = self._getfloat(
            "ranking", "NMD_RANKING_CONFIDENCE_WEIGHT", 0.15
        )
        self.NMD_RANKING_RECENCY_WEIGHT = self._getfloat(
            "ranking", "NMD_RANKING_RECENCY_WEIGHT", 0.15
        )
        self.NMD_RANKING_RECENCY_HALF_LIFE_DAYS = self._getint(
            "ranking", "NMD_RANKING_RECENCY_HALF_LIFE_DAYS", 30
        )

    def _load_context(self):
        self.NMD_CONTEXT_MAX_ITEMS = self._getint("context", "NMD_CONTEXT_MAX_ITEMS", 10)
        self.NMD_CONTEXT_MAX_CHARACTERS = self._getint(
            "context", "NMD_CONTEXT_MAX_CHARACTERS", 6000
        )

    def _load_agent(self):
        self.NMD_AGENT_MODEL = self._config.get("agent", "NMD_AGENT_MODEL", fallback="")
        self.NMD_AGENT_TEMPERATURE = self._getfloat("agent", "NMD_AGENT_TEMPERATURE", 0.0)
        self.NMD_AGENT_MAX_TURNS = self._getint("agent", "NMD_AGENT_MAX_TURNS", 4)
        self.NMD_AGENT_MAX_RECALL = self._getint("agent", "NMD_AGENT_MAX_RECALL", 0)
        self.NMD_AGENT_MAX_SESSIONS = self._getint("agent", "NMD_AGENT_MAX_SESSIONS", 100)
        self.NMD_AGENT_SESSION_TTL_SECONDS = self._getint(
            "agent", "NMD_AGENT_SESSION_TTL_SECONDS", 3600
        )
        self.NMD_AGENT_DURABLE_SESSIONS = self._getbool(
            "agent", "NMD_AGENT_DURABLE_SESSIONS"
        )
        self.NMD_AGENT_SYSTEM_PROMPT = self._config.get(
            "agent", "NMD_AGENT_SYSTEM_PROMPT", fallback=""
        )
        self.NMD_AGENT_ROUTER = self._getbool(
            "agent", "NMD_AGENT_ROUTER", True
        )
        self.NMD_AGENT_CONCISE_ANSWERS = self._getbool(
            "agent", "NMD_AGENT_CONCISE_ANSWERS", True
        )

    def _load_background(self):
        self.NMD_BACKGROUND_USER = self._config.get(
            "background", "NMD_BACKGROUND_USER", fallback=DEFAULT_USERNAME
        )
        self.NMD_BACKGROUND_PERSIST_STATE = self._getbool(
            "background", "NMD_BACKGROUND_PERSIST_STATE"
        )

    def _load_monitor(self):
        self.NMD_MONITOR_ENABLED = self._getbool("monitor", "NMD_MONITOR_ENABLED", True)
        self.NMD_MONITOR_PROJECT = self._config.get(
            "monitor", "NMD_MONITOR_PROJECT", fallback="default"
        )
        self.NMD_MONITOR_SAMPLE_RATE = self._getfloat("monitor", "NMD_MONITOR_SAMPLE_RATE", 1.0)
        self.NMD_MONITOR_REDACT = self._getbool("monitor", "NMD_MONITOR_REDACT", True)
        self.NMD_MONITOR_MAX_BODY_CHARS = self._getint("monitor", "NMD_MONITOR_MAX_BODY_CHARS", 2000)
        self.NMD_MONITOR_RETENTION_DAYS = self._getint("monitor", "NMD_MONITOR_RETENTION_DAYS", 90)

    def _load_runner(self):
        self.NMD_SKIP_BACKEND_CHECK = self._getbool("runner", "NMD_SKIP_BACKEND_CHECK")
