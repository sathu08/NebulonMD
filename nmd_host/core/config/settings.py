"""Human-friendly settings schema + package asset paths."""

from __future__ import annotations

from pathlib import Path

# Web console static assets live inside the package (``nmd_host/web_dir``),
# not under ``NMD_HOME`` — the frontend ships with the code, not with runtime
# state.
WEB_DIR = Path(__file__).resolve().parents[2] / "web_dir"


def _coerce_typed(raw: str, type_name: str):
    """Coerce a raw cfg string to the native Python value for a setting type."""
    raw = (raw or "").strip()
    if type_name == "bool":
        return raw.lower() in ("1", "true", "yes", "on")
    if type_name == "int":
        try:
            return int(raw)
        except (ValueError, TypeError):
            return 0
    if type_name == "float":
        try:
            return float(raw)
        except (ValueError, TypeError):
            return 0.0
    return raw


# Human-friendly settings schema shown in the dashboard/TUI. Mirrors the
# NebulonDB console config layout: grouped settings with a title, a
# description and typed, labelled keys — not raw INI sections.
SETTINGS_GROUPS: list = [
    {
        "id": "paths",
        "title": "Paths",
        "description": "Filesystem locations used by NebulonMind.",
        "keys": [
            {
                "key": "nmd_home",
                "type": "str",
                "label": "NebulonMind home",
                "hint": "Root directory for .env, logs and the pid file.",
            },
        ],
    },
    {
        "id": "backend",
        "title": "Backend · NebulonDB",
        "description": (
            "How NebulonMind reaches the NebulonDB service (short ndb_api_* keys; old nebulondb_api_* still accepted)."
        ),
        "keys": [
            {"key": "ndb_api_host", "type": "str", "label": "Host"},
            {"key": "ndb_api_port", "type": "int", "label": "Port"},
            {"key": "ndb_api_scheme", "type": "str", "label": "Scheme", "hint": "http or https."},
            {"key": "ndb_api_connect_timeout", "type": "float", "label": "Connect timeout (s)"},
            {"key": "ndb_api_read_timeout", "type": "float", "label": "Read timeout (s)"},
            {"key": "ndb_api_write_timeout", "type": "float", "label": "Write timeout (s)"},
        ],
    },
    {
        "id": "server",
        "title": "Server · API",
        "description": (
            "The NebulonMind API service (default 0.0.0.0:9696; short "
            "nmd_api_host/port keys, old nebulondmind_api_* still accepted)."
        ),
        "keys": [
            {"key": "nmd_api_host", "type": "str", "label": "Bind host"},
            {"key": "nmd_api_port", "type": "int", "label": "Port"},
            {"key": "nmd_api_workers", "type": "int", "label": "Workers"},
            {"key": "nmd_api_graceful_shutdown_seconds", "type": "int", "label": "Graceful shutdown (s)"},
            {"key": "nmd_api_max_body_bytes", "type": "int", "label": "Max body bytes"},
            {"key": "nmd_api_backend_retries", "type": "int", "label": "Backend retries"},
            {"key": "nmd_api_rate_limit_per_minute", "type": "int", "label": "Rate limit (per minute)"},
            {"key": "nmd_api_max_top_k", "type": "int", "label": "Max top-k"},
            {"key": "nmd_api_max_context_characters", "type": "int", "label": "Max context characters"},
            {
                "key": "nmd_api_cors_origins",
                "type": "str",
                "label": "CORS origins",
                "hint": "Comma-separated origins allowed from the browser.",
            },
            {"key": "nmd_api_allow_plaintext_http", "type": "bool", "label": "Allow plaintext HTTP"},
            {"key": "nmd_env", "type": "str", "label": "Environment"},
            {"key": "nmd_expected_backend_version", "type": "str", "label": "Expected backend version"},
        ],
    },
    {
        "id": "secrets_store",
        "title": "Secrets store",
        "description": "NebulonDB corpus/segment used for credential storage.",
        "keys": [
            {"key": "nmd_secrets_corpus", "type": "str", "label": "Corpus"},
            {"key": "nmd_secrets_segment", "type": "str", "label": "Segment"},
        ],
    },
    {
        "id": "llm",
        "title": "LLM",
        "description": "Provider and model used by the agent and the extractor.",
        "keys": [
            {"key": "nmd_llm_provider", "type": "str", "label": "Provider"},
            {"key": "nmd_llm_model", "type": "str", "label": "Model"},
            {"key": "nmd_llm_base_url", "type": "str", "label": "Base URL (for 'other' provider)"},
            {"key": "nmd_llm_timeout", "type": "int", "label": "Timeout (s)"},
            {"key": "nmd_llm_max_tokens", "type": "int", "label": "Max output tokens"},
            {"key": "nmd_llm_max_retries", "type": "int", "label": "Max retries"},
            {"key": "nmd_llm_extractor", "type": "bool", "label": "LLM extractor"},
            {"key": "nmd_llm_extractor_lenient", "type": "bool", "label": "Lenient extraction (fallback to rules)"},
        ],
    },
    {
        "id": "lifecycle",
        "title": "Lifecycle",
        "description": "Memory lifecycle defaults (TTL, cleanup).",
        "keys": [
            {"key": "nmd_temporary_ttl_seconds", "type": "int", "label": "Temporary memory TTL (s)"},
            {"key": "nmd_lifecycle_auto_cleanup", "type": "bool", "label": "Auto cleanup"},
            {"key": "nmd_lifecycle_auto_cleanup_cron", "type": "str", "label": "Auto cleanup schedule (cron)"},
        ],
    },
    {
        "id": "retrieval",
        "title": "Retrieval",
        "description": "Default retrieval sizes.",
        "keys": [
            {"key": "nmd_retrieval_top_k", "type": "int", "label": "Top-k"},
            {"key": "nmd_retrieval_candidates", "type": "int", "label": "Candidates"},
        ],
    },
    {
        "id": "ranking",
        "title": "Ranking",
        "description": "Weights for the Step 3 ranking pipeline.",
        "keys": [
            {"key": "nmd_ranking_semantic_weight", "type": "float", "label": "Semantic weight"},
            {"key": "nmd_ranking_importance_weight", "type": "float", "label": "Importance weight"},
            {"key": "nmd_ranking_confidence_weight", "type": "float", "label": "Confidence weight"},
            {"key": "nmd_ranking_recency_weight", "type": "float", "label": "Recency weight"},
            {"key": "nmd_ranking_recency_half_life_days", "type": "int", "label": "Recency half-life (days)"},
        ],
    },
    {
        "id": "context",
        "title": "Context",
        "description": "LLM context builder limits.",
        "keys": [
            {"key": "nmd_context_max_items", "type": "int", "label": "Max items"},
            {"key": "nmd_context_max_characters", "type": "int", "label": "Max characters"},
        ],
    },
    {
        "id": "agent",
        "title": "Agent",
        "description": "Step 6 agent runtime settings.",
        "keys": [
            {"key": "nmd_agent_model", "type": "str", "label": "Model"},
            {"key": "nmd_agent_temperature", "type": "float", "label": "Temperature"},
            {"key": "nmd_agent_max_turns", "type": "int", "label": "Max turns"},
            {"key": "nmd_agent_max_recall", "type": "int", "label": "Max recall"},
            {"key": "nmd_agent_max_sessions", "type": "int", "label": "Max sessions"},
            {"key": "nmd_agent_session_ttl_seconds", "type": "int", "label": "Session TTL (s)"},
            {"key": "nmd_agent_durable_sessions", "type": "bool", "label": "Durable sessions"},
            {"key": "nmd_agent_system_prompt", "type": "str", "label": "System prompt"},
            {"key": "nmd_agent_router", "type": "bool", "label": "Intent router (force recall)"},
            {"key": "nmd_agent_concise_answers", "type": "bool", "label": "Concise memory answers"},
        ],
    },
    {
        "id": "background",
        "title": "Background",
        "description": "Background agents (scheduled jobs).",
        "keys": [
            {"key": "nmd_background_user", "type": "str", "label": "Default user"},
            {"key": "nmd_background_persist_state", "type": "bool", "label": "Persist state"},
        ],
    },
    {
        "id": "monitor",
        "title": "Monitor · nmd_monitor",
        "description": "Own LangSmith-equivalent: persisted agent traces + stats (see docs/MONITOR_PLAN.md).",
        "keys": [
            {"key": "nmd_monitor_enabled", "type": "bool", "label": "Enabled"},
            {"key": "nmd_monitor_project", "type": "str", "label": "Project"},
            {"key": "nmd_monitor_sample_rate", "type": "float", "label": "Sample rate (0-1)"},
            {"key": "nmd_monitor_redact", "type": "bool", "label": "Redact long bodies"},
            {"key": "nmd_monitor_max_body_chars", "type": "int", "label": "Max body chars"},
            {"key": "nmd_monitor_retention_days", "type": "int", "label": "Retention (days)"},
        ],
    },
    {
        "id": "runner",
        "title": "Runner",
        "description": "Server launch behaviour.",
        "keys": [
            {"key": "nmd_skip_backend_check", "type": "bool", "label": "Skip backend check"},
        ],
    },
]
