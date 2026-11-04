"""Configuration dataclasses: NebulonDB backend + NebulonMind service."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from nmd_host.utils.constants import (
    NEBULONDB_API_HOST_DEFAULT,
    NEBULONDB_API_PORT_DEFAULT,
)
from nmd_host.utils.env_helpers import env_bool as _env_bool
from nmd_host.utils.env_helpers import env_float as _env_float
from nmd_host.utils.env_helpers import env_int as _env_int
from .env import (
    _default_env_path,
    _env_first,
    _env_float_first,
    _env_int_first,
    _load_cfg,
    load_dotenv,
)
from .nmd_config import NMDConfig

__all__ = ["NebulonDBConfig", "ServiceConfig"]


@dataclass(frozen=True)
class NebulonDBConfig:
    """Connection settings for the NebulonDB REST API.

    Timeouts are explicit (P1): ``connect_timeout`` bounds the TCP/SSL
    handshake, ``read_timeout`` bounds each response read, ``write_timeout``
    bounds the upload/response for write-heavy calls. Values are separate so
    operators can tune reads vs writes independently.
    """

    host: str = NEBULONDB_API_HOST_DEFAULT
    port: int = NEBULONDB_API_PORT_DEFAULT
    username: str = ""
    password: str = ""
    scheme: str = "http"
    connect_timeout: float = 5.0
    read_timeout: float = 30.0
    write_timeout: float = 60.0

    @property
    def base_url(self) -> str:
        """API base path, e.g. ``http://localhost:6969/api/NebulonDB``."""
        return f"{self.scheme}://{self.host}:{self.port}/api/NebulonDB"

    @classmethod
    def from_env(cls, env_file: Path | None = None) -> NebulonDBConfig:
        """Build config from environment variables, seeded by cfg + ``.env``."""
        _load_cfg()
        load_dotenv(str(env_file or _default_env_path()))
        return cls(
            host=_env_first(
                "NDB_API_HOST", "NEBULONDB_API_HOST",
                default=NEBULONDB_API_HOST_DEFAULT,
            ),
            port=_env_int_first(
                "NDB_API_PORT", "NEBULONDB_API_PORT",
                default=NEBULONDB_API_PORT_DEFAULT,
            ),
            username=os.environ.get("NEBULONDB_USERNAME", ""),
            password=os.environ.get("NEBULONDB_PASSWORD", ""),
            scheme=_env_first("NDB_API_SCHEME", "NEBULONDB_API_SCHEME", default="http"),
            connect_timeout=_env_float_first(
                "NDB_API_CONNECT_TIMEOUT", "NEBULONDB_API_CONNECT_TIMEOUT", default=5.0
            ),
            read_timeout=_env_float_first(
                "NDB_API_READ_TIMEOUT", "NEBULONDB_API_READ_TIMEOUT", default=30.0
            ),
            write_timeout=_env_float_first(
                "NDB_API_WRITE_TIMEOUT", "NEBULONDB_API_WRITE_TIMEOUT", default=60.0
            ),
        )

    @classmethod
    def from_config(cls, cfg: NMDConfig | None = None) -> NebulonDBConfig:
        """Build config from an :class:`NMDConfig` instance (or env fallback)."""
        cfg = cfg or NMDConfig()
        return cls(
            host=cfg.NEBULONDB_API_HOST,
            port=cfg.NEBULONDB_API_PORT,
            username=os.environ.get("NEBULONDB_USERNAME", ""),
            password=os.environ.get("NEBULONDB_PASSWORD", ""),
            scheme=cfg.NEBULONDB_API_SCHEME,
            connect_timeout=cfg.NEBULONDB_API_CONNECT_TIMEOUT,
            read_timeout=cfg.NEBULONDB_API_READ_TIMEOUT,
            write_timeout=cfg.NEBULONDB_API_WRITE_TIMEOUT,
        )


@dataclass(frozen=True)
class ServiceConfig:
    """Operational settings for the NebulonMind service itself (port 9696).

    Every field maps to one ``NMD_*`` environment variable so a production
    deployment is fully declarative. ``env`` selects the validation regime;
    production requires real backend credentials, HTTPS and an explicit
    rate limit (fail fast — see ``validate_production_config``).
    """

    env: str = "development"
    cors_origins: tuple[str, ...] = ()
    max_body_bytes: int = 1_048_576
    max_top_k: int = 50
    max_context_characters: int = 100_000
    rate_limit_per_minute: int = 0
    backend_retries: int = 2
    allow_plaintext_http: bool = False
    expected_backend_version: str = ""
    workers: int = 1
    graceful_shutdown_seconds: int = 30
    secrets_corpus: str = "nmd_Secrets"
    secrets_segment: str = "Authentication"
    llm_extractor: bool = False
    auth_token: str = ""
    background_persist_state: bool = False
    agent_model: str = ""
    monitor_enabled: bool = True
    monitor_project: str = "default"
    monitor_sample_rate: float = 1.0
    monitor_redact: bool = True
    monitor_max_body_chars: int = 2000
    monitor_retention_days: int = 90

    @classmethod
    def from_env(cls, env_file: Path | None = None) -> ServiceConfig:
        """Build config from environment variables, seeded by cfg + ``.env``."""
        _load_cfg()
        load_dotenv(str(env_file or _default_env_path()), override=True)
        origins = tuple(
            origin.strip()
            for origin in os.environ.get("NMD_API_CORS_ORIGINS", "").split(",")
            if origin.strip()
        )
        return cls(
            env=os.environ.get("NMD_ENV", "development").strip().lower(),
            cors_origins=origins,
            max_body_bytes=_env_int("NMD_API_MAX_BODY_BYTES", 1_048_576),
            max_top_k=_env_int("NMD_API_MAX_TOP_K", 50),
            max_context_characters=_env_int("NMD_API_MAX_CONTEXT_CHARACTERS", 100_000),
            rate_limit_per_minute=_env_int("NMD_API_RATE_LIMIT_PER_MINUTE", 0),
            backend_retries=_env_int("NMD_API_BACKEND_RETRIES", 2),
            allow_plaintext_http=_env_bool("NMD_API_ALLOW_PLAINTEXT_HTTP"),
            expected_backend_version=os.environ.get(
                "NMD_EXPECTED_BACKEND_VERSION", ""
            ).strip(),
            workers=_env_int("NMD_API_WORKERS", 1),
            graceful_shutdown_seconds=_env_int("NMD_API_GRACEFUL_SHUTDOWN_SECONDS", 30),
            secrets_corpus=os.environ.get(
                "NMD_SECRETS_CORPUS", "nmd_Secrets"
            ).strip() or "nmd_Secrets",
            secrets_segment=os.environ.get(
                "NMD_SECRETS_SEGMENT", "Authentication"
            ).strip() or "Authentication",
            llm_extractor=_env_bool("NMD_LLM_EXTRACTOR"),
            auth_token=os.environ.get("NMD_API_AUTH_TOKEN", "").strip(),
            background_persist_state=_env_bool("NMD_BACKGROUND_PERSIST_STATE"),
            agent_model=os.environ.get("NMD_AGENT_MODEL", "").strip(),
            monitor_enabled=_env_bool("NMD_MONITOR_ENABLED", True),
            monitor_project=os.environ.get("NMD_MONITOR_PROJECT", "default").strip() or "default",
            monitor_sample_rate=_env_float("NMD_MONITOR_SAMPLE_RATE", 1.0),
            monitor_redact=_env_bool("NMD_MONITOR_REDACT", True),
            monitor_max_body_chars=_env_int("NMD_MONITOR_MAX_BODY_CHARS", 2000),
            monitor_retention_days=_env_int("NMD_MONITOR_RETENTION_DAYS", 90),
        )

    @classmethod
    def from_config(cls, cfg: NMDConfig | None = None) -> ServiceConfig:
        """Build config from an :class:`NMDConfig` instance (or env fallback)."""
        cfg = cfg or NMDConfig()
        origins = tuple(
            origin.strip()
            for origin in cfg.NMD_API_CORS_ORIGINS.split(",")
            if origin.strip()
        )
        return cls(
            env=cfg.NMD_ENV.strip().lower(),
            cors_origins=origins,
            max_body_bytes=cfg.NMD_API_MAX_BODY_BYTES,
            max_top_k=cfg.NMD_API_MAX_TOP_K,
            max_context_characters=cfg.NMD_API_MAX_CONTEXT_CHARACTERS,
            rate_limit_per_minute=cfg.NMD_API_RATE_LIMIT_PER_MINUTE,
            backend_retries=cfg.NMD_API_BACKEND_RETRIES,
            allow_plaintext_http=cfg.NMD_API_ALLOW_PLAINTEXT_HTTP,
            expected_backend_version=cfg.NMD_EXPECTED_BACKEND_VERSION.strip(),
            workers=cfg.NMD_API_WORKERS,
            graceful_shutdown_seconds=cfg.NMD_API_GRACEFUL_SHUTDOWN_SECONDS,
            secrets_corpus=cfg.NMD_SECRETS_CORPUS.strip() or "nmd_Secrets",
            secrets_segment=cfg.NMD_SECRETS_SEGMENT.strip() or "Authentication",
            llm_extractor=cfg.NMD_LLM_EXTRACTOR,
            auth_token=os.environ.get("NMD_API_AUTH_TOKEN", "").strip(),
            background_persist_state=cfg.NMD_BACKGROUND_PERSIST_STATE,
            agent_model=cfg.NMD_AGENT_MODEL.strip(),
            monitor_enabled=cfg.NMD_MONITOR_ENABLED,
            monitor_project=cfg.NMD_MONITOR_PROJECT.strip() or "default",
            monitor_sample_rate=cfg.NMD_MONITOR_SAMPLE_RATE,
            monitor_redact=cfg.NMD_MONITOR_REDACT,
            monitor_max_body_chars=cfg.NMD_MONITOR_MAX_BODY_CHARS,
            monitor_retention_days=cfg.NMD_MONITOR_RETENTION_DAYS,
        )
