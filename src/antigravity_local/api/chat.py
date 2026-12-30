"""Streaming chat and cancellation API endpoints."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator

from fastapi import APIRouter, HTTPException, status
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

from antigravity_local.config import load_settings
from antigravity_local.services.agent_manager import (
    OrchestrationConfig,
    PrivacyViolationError,
    _resolve_base_url,
    agent_manager,
    enforce_orchestration_privacy,
    enforce_privacy,
    get_missing_orchestration_roles,
)
from antigravity_local.services.discovery import discover_models
from antigravity_local.services.mcp_loader import build_sdk_mcp_servers
from antigravity_local.services.session_store import (
    ChatMessage,
    append_message,
    get_session,
    validate_session_id,
)

router = APIRouter(prefix="/api/chat", tags=["chat"])


class ChatStreamRequest(BaseModel):
    """Request body for streaming a chat turn."""

    session_id: str = Field(default="default")
    message: str = Field(min_length=1)
    model: str | None = Field(default=None)
    provider: str | None = Field(default=None)
    base_url: str | None = Field(default=None)
    orchestration: OrchestrationConfig | None = Field(default=None)
    workspace: str | None = Field(default=None)
    enabled_skills: list[str] = Field(default_factory=list)
    enabled_mcp_servers: list[str] = Field(default_factory=list)
    save_user_message: bool = Field(default=True)


class ChatStopRequest(BaseModel):
    """Request body for cancelling an active chat turn."""

    session_id: str = Field(default="default")


def _format_sse(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data)}\n\n"


async def _model_selection_prompt_payload(missing_roles: list[str]) -> dict:
    settings = load_settings()
    models, providers = await discover_models(settings)
    return {
        "status": "model_selection_required",
        "missing_roles": missing_roles,
        "available_models": [m.model_dump() for m in models],
        "providers": [p.model_dump() for p in providers],
        "local_only_lock": settings.local_only_lock,
    }


@router.post("/orchestration/validate")
async def validate_orchestration(payload: OrchestrationConfig) -> dict:
    """Validate orchestration role assignments or prompt for missing model selections."""
    missing = get_missing_orchestration_roles(payload)
    if missing:
        return await _model_selection_prompt_payload(missing)

    settings = load_settings()
    try:
        privacy_mode = enforce_orchestration_privacy(settings, payload)
    except PrivacyViolationError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=str(exc),
        ) from exc

    return {
        "status": "ready",
        "privacy_mode": privacy_mode,
        "roles": [r.model_dump() for r in payload.roles],
    }


def _prepare_turn_history(
    payload: ChatStreamRequest,
    *,
    mode: str,
    model: str | None,
    provider: str | None,
) -> tuple[list[dict[str, str]], str]:
    """Load prior history and persist the incoming user message unless regenerating."""
    existing = get_session(payload.session_id)
    if not payload.save_user_message and existing and existing.messages:
        if existing.messages[-1].role == "user":
            prior = [
                {"role": m.role, "content": m.content}
                for m in existing.messages[:-1]
            ]
            return prior, existing.messages[-1].id

    prior = (
        [{"role": m.role, "content": m.content} for m in existing.messages]
        if existing
        else []
    )
    user_msg = ChatMessage(role="user", content=payload.message)
    append_message(
        payload.session_id,
        user_msg,
        model=model,
        provider=provider,
        mode="orchestration" if mode == "orchestration" else "single",
        workspace=payload.workspace,
    )
    return prior, user_msg.id


@router.post("/stream", response_model=None)
async def chat_stream(payload: ChatStreamRequest) -> StreamingResponse | JSONResponse:
    """Stream an agent chat turn over Server-Sent Events."""
    try:
        validate_session_id(payload.session_id)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc

    settings = load_settings()

    if payload.orchestration and payload.orchestration.enabled:
        missing = get_missing_orchestration_roles(payload.orchestration)
        if missing:
            return JSONResponse(await _model_selection_prompt_payload(missing))
        try:
            enforce_orchestration_privacy(settings, payload.orchestration)
        except PrivacyViolationError as exc:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=str(exc),
            ) from exc

        orch_model_label = " -> ".join(
            f"{r.role}:{r.model}"
            for r in payload.orchestration.roles
            if r.model
        ) or None
        prior_history, user_msg_id = _prepare_turn_history(
            payload,
            mode="orchestration",
            model=orch_model_label,
            provider="orchestration",
        )
        sdk_mcp_servers = build_sdk_mcp_servers(payload.enabled_mcp_servers)

        async def orch_generator() -> AsyncIterator[str]:
            thought_chunks: list[str] = []
            token_chunks: list[str] = []
            async for item in agent_manager.stream_orchestration(
                session_id=payload.session_id,
                message=payload.message,
                orchestration=payload.orchestration,
                settings=settings,
                workspace=payload.workspace,
                skills_paths=payload.enabled_skills or None,
                mcp_servers=sdk_mcp_servers or None,
                history=prior_history,
            ):
                ev = item["event"]
                data = item["data"]
                if ev == "thought":
                    thought_chunks.append(data.get("text", ""))
                elif ev == "token":
                    token_chunks.append(data.get("text", ""))
                elif ev == "done" or (ev == "stopped" and token_chunks):
                    assistant_msg = ChatMessage(
                        role="assistant",
                        content="".join(token_chunks),
                        thoughts="".join(thought_chunks) or None,
                        model=orch_model_label,
                        provider="orchestration",
                    )
                    saved = append_message(
                        payload.session_id,
                        assistant_msg,
                        auto_title=False,
                        model=orch_model_label,
                        provider="orchestration",
                        mode="orchestration",
                        workspace=payload.workspace,
                    )
                    yield _format_sse(
                        "session",
                        {
                            "session_id": saved.id,
                            "title": saved.title,
                            "user_message_id": user_msg_id,
                            "assistant_message_id": assistant_msg.id,
                        },
                    )
                yield _format_sse(ev, data)

        return StreamingResponse(
            orch_generator(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
            },
        )
    else:
        if not payload.model or not payload.provider:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="model and provider are required in single-model mode.",
            )
        target_model = payload.model
        target_provider = payload.provider
        target_base_url = payload.base_url

    assert target_model is not None and target_provider is not None
    resolved_url = _resolve_base_url(target_provider, target_base_url, settings)
    try:
        enforce_privacy(settings, target_provider, resolved_url)
    except PrivacyViolationError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=str(exc),
        ) from exc

    prior_history, user_msg_id = _prepare_turn_history(
        payload,
        mode="single",
        model=target_model,
        provider=target_provider,
    )
    sdk_mcp_servers = build_sdk_mcp_servers(payload.enabled_mcp_servers)

    async def event_generator() -> AsyncIterator[str]:
        thought_chunks: list[str] = []
        token_chunks: list[str] = []
        async for item in agent_manager.stream_chat(
            session_id=payload.session_id,
            message=payload.message,
            model=target_model,
            provider=target_provider,
            base_url=resolved_url,
            settings=settings,
            workspace=payload.workspace,
            skills_paths=payload.enabled_skills or None,
            mcp_servers=sdk_mcp_servers or None,
            history=prior_history,
            mcp_server_names=payload.enabled_mcp_servers or None,
        ):
            ev = item["event"]
            data = item["data"]
            if ev == "thought":
                thought_chunks.append(data.get("text", ""))
            elif ev == "token":
                token_chunks.append(data.get("text", ""))
            elif ev == "done" or (ev == "stopped" and token_chunks):
                assistant_msg = ChatMessage(
                    role="assistant",
                    content="".join(token_chunks),
                    thoughts="".join(thought_chunks) or None,
                    model=target_model,
                    provider=target_provider,
                )
                saved = append_message(
                    payload.session_id,
                    assistant_msg,
                    auto_title=False,
                    model=target_model,
                    provider=target_provider,
                    mode="single",
                    workspace=payload.workspace,
                )
                yield _format_sse(
                    "session",
                    {
                        "session_id": saved.id,
                        "title": saved.title,
                        "user_message_id": user_msg_id,
                        "assistant_message_id": assistant_msg.id,
                    },
                )
            yield _format_sse(ev, data)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
        },
    )


@router.post("/stop")
async def chat_stop(payload: ChatStopRequest) -> dict[str, bool]:
    """Cancel an in-flight chat turn for the given session."""
    return {"stopped": agent_manager.stop(payload.session_id)}
