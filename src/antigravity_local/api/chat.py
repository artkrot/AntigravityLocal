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


@router.post("/stream", response_model=None)
async def chat_stream(payload: ChatStreamRequest) -> StreamingResponse | JSONResponse:
    """Stream an agent chat turn over Server-Sent Events."""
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

        sdk_mcp_servers = build_sdk_mcp_servers(payload.enabled_mcp_servers)

        async def orch_generator() -> AsyncIterator[str]:
            async for item in agent_manager.stream_orchestration(
                session_id=payload.session_id,
                message=payload.message,
                orchestration=payload.orchestration,
                settings=settings,
                workspace=payload.workspace,
                skills_paths=payload.enabled_skills or None,
                mcp_servers=sdk_mcp_servers or None,
            ):
                yield _format_sse(item["event"], item["data"])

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

    sdk_mcp_servers = build_sdk_mcp_servers(payload.enabled_mcp_servers)

    async def event_generator() -> AsyncIterator[str]:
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
        ):
            yield _format_sse(item["event"], item["data"])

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
