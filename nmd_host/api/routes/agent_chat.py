"""Agent chat route: tool-calling loop over the user's memory."""

from __future__ import annotations

import logging

from fastapi import APIRouter, Body, HTTPException, Query, Request

from nmd_host.agent.schemas import AgentChatRequest
from nmd_host.utils.constants import DEFAULT_USERNAME
from ..helpers import build_extractor, bundle_for
from ..schemas import AgentChatEnvelope

logger = logging.getLogger("nmd_host.api.routes.agent_chat")

router = APIRouter()


@router.post(
    "/api/NebulonMind/agent/chat",
    tags=["Agent"],
    summary="Agent chat: tool-calling loop over the user's memory",
    description=(
        "Runs the AgentRuntime: an LLM (NMD_LLM_PROVIDER) either "
        "answers directly or calls the memory tools — remember persists "
        "new memories (decision → lifecycle gate → NebulonDB), recall searches "
        "existing ones. The runtime is stateless: prior turns arrive via "
        "{messages}, persistent state lives only in NebulonDB."
    ),
    response_model=AgentChatEnvelope,
    responses={503: {"description": "agent unavailable: LLM provider not configured"}},
)
def agent_chat(
    request: Request,
    body: AgentChatRequest = Body(..., description="Agent chat input"),
    user_id: str = Query(DEFAULT_USERNAME, description="Registered NebulonMind username"),
) -> AgentChatEnvelope:
    config = request.app.state.config
    provider = request.app.state.provider
    if body.raw:
        from nmd_host.agent.schemas import AgentChatData, AgentMessage, Usage
        from nmd_host.intelligence.providers import LLMProviderError, provider_from_env_with_model

        prior = list(body.messages or [])
        prompt = "\n".join(
            [f"{message.role}: {message.content}" for message in prior]
            + [f"User: {body.text}"]
        )
        try:
            llm = provider_from_env_with_model(model=config.agent_model or None)
            reply = llm.complete(prompt, system=None, temperature=0.0)
        except LLMProviderError as exc:
            logger.warning("raw chat LLM call failed: %s", exc)
            raise HTTPException(
                status_code=502,
                detail="agent LLM call failed (timeout / unavailable / rate-limited)",
            ) from exc
        except Exception as exc:
            logger.warning("raw chat unavailable: %s", exc)
            raise HTTPException(
                status_code=503,
                detail="agent unavailable: LLM provider not configured",
            ) from exc
        answer = reply.text if hasattr(reply, "text") else str(reply)
        tokens_in = int(getattr(reply, "tokens_in", 0) or 0)
        tokens_out = int(getattr(reply, "tokens_out", 0) or 0)
        transcript = [
            *prior,
            AgentMessage(role="user", content=body.text),
            AgentMessage(role="assistant", content=answer),
        ]
        data = AgentChatData(
            answer=answer,
            turns=1,
            tool_calls=[],
            transcript=transcript,
            usage=Usage(
                tokens_in=tokens_in,
                tokens_out=tokens_out,
                tokens_total=tokens_in + tokens_out,
                estimated=bool(getattr(reply, "estimated", True)),
            ),
        )
        return AgentChatEnvelope(message="raw llm reply", data=data)
    bundle = bundle_for(provider, user_id)
    from nmd_host.agent import AgentRuntime, build_memory_toolkit
    from nmd_host.agent.schemas import AgentMessage
    from nmd_host.intelligence.providers import LLMProviderError, provider_from_env_with_model

    # Resolve the session transcript (if a session_id was supplied): an
    # unknown/closed session is not an error for chat — it degrades to a
    # stateless one-shot as if the client passed its own history.
    resolved_user = bundle.user_id
    session = None
    prior: list[AgentMessage] = list(body.messages or [])
    if body.session_id:
        session = request.app.state.sessions.get(resolved_user, body.session_id)
        if session is None:
            logger.info(
                "agent chat session %s unknown/closed for %s; treating as stateless",
                body.session_id, user_id,
            )
        else:
            prior = list(session.transcript) + prior

    # Pre-retrieval grounding: surface stored memory relevant to the
    # current utterance before the LLM turn (same lifecycle pipeline the
    # recall tool uses). This anchors answers to what is actually stored
    # even when the model would otherwise answer without recalling. A
    # no-op when nothing relevant is stored, so the agent stays free.
    grounding_memories = bundle.manager.retrieve(
        body.text, top_k=min(5, config.max_top_k), user_id=resolved_user
    )
    if grounding_memories:
        grounding_context = bundle.manager.build_context(
            grounding_memories, max_items=5, max_characters=2000
        )
        if grounding_context:
            prior = [
                AgentMessage(
                    role="tool",
                    content=f"relevant memories:\n{grounding_context}",
                ),
                *prior,
            ]

    try:
        agent_model = config.agent_model if config.agent_model else None
        llm = provider_from_env_with_model(model=agent_model)
    except Exception as exc:
        logger.warning("agent chat unavailable: %s", exc)
        raise HTTPException(
            status_code=503,
            detail="agent unavailable: LLM provider not configured"
            " (set NMD_LLM_PROVIDER and the matching key/model)",
        ) from exc
    tools = build_memory_toolkit(
        bundle.repository,
        bundle.manager,
        resolved_user,
        session_id=body.session_id,
        conversation_id=body.conversation_id,
        extractor=build_extractor(config),
    )
    runtime = AgentRuntime(llm, tools)
    try:
        data = runtime.chat(body.text, messages=prior)
    except LLMProviderError as exc:
        logger.warning("agent chat LLM call failed: %s", exc)
        raise HTTPException(
            status_code=502,
            detail="agent LLM call failed (timeout / unavailable / rate-limited)",
        ) from exc
    try:
        from nmd_host.agent.schemas import Usage as AgentUsage
        tr = getattr(data, "trace", None)
        span = getattr(tr, "llm", None) if tr is not None else None
        tin = int(getattr(span, "tokens_in", 0) or 0)
        tout = int(getattr(span, "tokens_out", 0) or 0)
        data.usage = AgentUsage(tokens_in=tin, tokens_out=tout,
                                tokens_total=tin + tout,
                                estimated=bool(getattr(span, "estimated", True)))
    except Exception:
        pass
    if session is not None and data.transcript:
        request.app.state.sessions.append_messages(
            resolved_user, session.session_id, data.transcript
        )
    # Auto-save the transcript into the DB chat history (best-effort):
    # session/conversation-scoped API chats share one history record
    # (id = session_id) visible under /chats. Console chats carry no
    # session_id and keep their own POST /chats saves — no duplicates.
    # A history failure never fails the chat response.
    chat_key = body.session_id or body.conversation_id
    if chat_key and data.transcript:
        try:
            from nmd_host.stores.chat_history_store import history_store_for, transcript_to_chat
            history_store_for(provider, user_id).save(
                transcript_to_chat(chat_key, user_id, data.transcript)
            )
        except Exception as exc:
            logger.warning(
                "agent chat history auto-save failed for %s: %s", user_id, exc
            )
    # nmd_monitor (P0): persist one trace per chat, best-effort.
    # A monitor failure never fails the chat response.
    try:
        from nmd_host.monitor import MonitorRecorder
        from nmd_host.monitor.store import monitor_store_for
        from ..tracing import request_id_var

        recorder = MonitorRecorder()
        thread_id = (
            body.session_id or body.conversation_id
            or (data.trace.trace_id if data.trace is not None else "")
        )
        llm_provider = getattr(llm, "provider", "") or ""
        llm_model = getattr(llm, "model", None) or agent_model or ""
        monitor_trace = recorder.from_chat(
            data.trace,
            user_id=user_id,
            thread_id=thread_id,
            request_id=request_id_var.get(),
            provider=llm_provider,
            model=llm_model,
            input_text=body.text,
            answer=data.answer,
        )
        if monitor_trace is not None:
            monitor_store_for(provider, user_id).save(monitor_trace)
    except Exception as exc:
        logger.warning("nmd_monitor capture failed for %s: %s", user_id, exc)
    return AgentChatEnvelope(message="agent replied", data=data)
