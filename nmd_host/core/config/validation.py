"""Production fail-fast validation (P2)."""

from __future__ import annotations

from collections.abc import Sequence

from .models import NebulonDBConfig, ServiceConfig

__all__ = ["validate_backend_credentials", "validate_production_config"]


# Credentials baked into the sample ``.env`` for local development. These are
# rejected outright everywhere (see ``validate_backend_credentials``) — never
# valid credentials in any environment.
_SAMPLE_DEV_CREDENTIALS = (("nmd_user_01", "nmd_user_01"),)


def _sample_credential_problem(backend: NebulonDBConfig | None) -> str | None:
    """Reject the shipped sample backend credentials in every environment."""
    if backend is not None and (backend.username, backend.password) in _SAMPLE_DEV_CREDENTIALS:
        return "sample NEBULONDB_* credentials (nmd_user_01/nmd_user_01) are not allowed in any environment"
    return None


def validate_backend_credentials(backend: NebulonDBConfig | None) -> Sequence[str]:
    """Env-independent backend credential check (M-10).

    Sample credentials are refused everywhere, not just production —
    otherwise a non-production deployment silently runs with public creds.
    """
    problem = _sample_credential_problem(backend)
    return [problem] if problem else []


def validate_production_config(
    service: ServiceConfig,
    backend: NebulonDBConfig | None = None,
) -> Sequence[str]:
    """Fail-fast validation of production settings (P2).

    Returns a list of human-readable problems (empty when the configuration
    is acceptable). Only enforced when ``NMD_ENV=production``; the service
    refuses to boot with any problem rather than run with a weakened posture.

    Rules:
    * NebulonDB credentials are set and not the sample ``nmd_user_01/nmd_user_01``.
    * Backend calls use HTTPS unless ``NMD_API_ALLOW_PLAINTEXT_HTTP=true``
      (explicit override for isolated networks with TLS at the proxy).
    * A rate limit is configured (``NMD_API_RATE_LIMIT_PER_MINUTE > 0``).

    Every data route requires a per-user ``nmd_...`` API token (issued via
    ``POST /user/create_user`` or ``POST /user/tokens``); tokens are scoped
    and revocable — NebulonDB access always stays authenticated inside
    ``NebulonMind``.
    """
    problems: list[str] = []
    if service.env != "production":
        return problems
    if backend is not None:
        if not backend.username or not backend.password:
            problems.append("NEBULONDB_USERNAME and NEBULONDB_PASSWORD must be set")
        sample = _sample_credential_problem(backend)
        if sample is not None:
            problems.append(sample.replace("in any environment", "in production"))
        if backend.scheme != "https" and not service.allow_plaintext_http:
            problems.append(
                "NDB_API_SCHEME (or legacy NEBULONDB_API_SCHEME) must be https "
                "in production (set NMD_API_ALLOW_PLAINTEXT_HTTP=true only for "
                "isolated networks)"
            )
    if service.rate_limit_per_minute <= 0:
        problems.append("NMD_API_RATE_LIMIT_PER_MINUTE must be > 0 in production")
    return problems
