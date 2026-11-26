"""LLM status route: provider/model configuration, never credentials."""

from __future__ import annotations

import logging
import os

from fastapi import APIRouter, Request

from ..helpers import redact_llm_error, require_service
from ..schemas import LLMStatusData, LLMStatusEnvelope

logger = logging.getLogger("nmd_host.api.routes.llm")

router = APIRouter()


@router.get(
    "/api/NebulonMind/llm/status",
    tags=["Agent"],
    summary="LLM provider status",
    description=(
        "Reports which LLM provider is configured (NMD_LLM_PROVIDER), "
        "whether it constructed successfully, and the active model. "
        "Never returns keys or other credentials."
    ),
    response_model=LLMStatusEnvelope,
)
def llm_status(request: Request) -> LLMStatusEnvelope:
    from nmd_host.intelligence.providers import provider_from_env

    from nmd_host.intelligence.providers import _ensure_llm_env_from_cfg

    # M-16: endpoint/base-URL disclosure requires a token.
    require_service(request)
    _ensure_llm_env_from_cfg()  # env wins; cfg [llm] fills gaps (key stays .env-only)
    name = os.environ.get("NMD_LLM_PROVIDER", "").strip()
    provider = None
    error = None
    if name:
        try:
            provider = provider_from_env()
        except Exception as exc:
            error = redact_llm_error(str(exc))
    model = getattr(provider, "model", None) if provider else None
    if not model:
        model = os.environ.get("NMD_LLM_MODEL", "").strip() or None
    return LLMStatusEnvelope(
        message="ok",
        data=LLMStatusData(
            provider=name,
            configured=provider is not None,
            model=model,
            error=error,
            base_url=os.environ.get("NMD_LLM_BASE_URL", "").strip() or None,
            has_key=bool(os.environ.get("NMD_LLM_API_KEY", "").strip()),
        ),
    )
