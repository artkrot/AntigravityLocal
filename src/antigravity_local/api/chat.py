"""Streaming chat and cancellation API endpoints."""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import AsyncIterator
from contextlib import suppress
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, status
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

from antigravity_local.config import load_settings
from antigravity_local.services.agent_manager import (
    ChatAttachment,
    OrchestrationConfig,
    PrivacyViolationError,
    _resolve_base_url,
    agent_manager,
    enforce_orchestration_privacy,
    enforce_privacy,
    get_missing_orchestration_roles,
    prepare_attachments,
)
from antigravity_local.services.context_memory import (
    compact_conversation_history,
    load_workspace_memory,
)
from antigravity_local.services.discovery import discover_models
from antigravity_local.services.mcp_loader import build_sdk_mcp_servers
from antigravity_local.services.orchestration_presets import (
    OrchestrationPreset,
    delete_preset,
    list_presets,
    save_preset,
)
from antigravity_local.services.prompt_templates import (
    PromptTemplate,
    delete_template,
    list_templates,
    save_template,
)
from antigravity_local.services.session_store import (
    ChatMessage,
    ToolCallRecord,
    append_message,
    get_session,
    validate_session_id,
)
from antigravity_local.services.workspace_rag import query_workspace_rag

router = APIRouter(prefix="/api/chat", tags=["chat"])


class ChatStreamRequest(BaseModel):
    """Request body for streaming a chat turn."""

    session_id: str = Field(default="default")
    message: str = Field(default="")
    model: str | None = Field(default=None)
    provider: str | None = Field(default=None)
    base_url: str | None = Field(default=None)
    orchestration: OrchestrationConfig | None = Field(default=None)
    workspace: str | None = Field(default=None)
    enabled_skills: list[str] = Field(default_factory=list)
    enabled_mcp_servers: list[str] = Field(default_factory=list)
    save_user_message: bool = Field(default=True)
    require_tool_approval: bool | None = Field(default=None)
    attachments: list[ChatAttachment] = Field(default_factory=list)
    system_prompt: str | None = Field(default=None)
    temperature: float | None = Field(default=None, ge=0.0, le=2.0)
    max_tokens: int | None = Field(default=None, ge=1, le=1_000_000)
    use_workspace_rag: bool = Field(default=False)
    rag_top_k: int = Field(default=4, ge=1, le=10)
    rag_provider: str = Field(default="lmstudio")


class ChatStopRequest(BaseModel):
    """Request body for cancelling an active chat turn."""

    session_id: str = Field(default="default")


class ToolApprovalRequest(BaseModel):
    """Request body for approving or denying a paused tool call."""

    approval_id: str = Field(min_length=1)
    approved: bool
    reason: str | None = Field(default=None)
    accepted_hunk_ids: list[int] | None = Field(default=None)


class PlanApprovalRequest(BaseModel):
    """Request body for approving, editing, or rejecting a paused Planner output."""

    approval_id: str = Field(min_length=1)
    approved: bool
    edited_plan: str | None = Field(default=None)


class RoleRecoveryRequest(BaseModel):
    """Request body for retrying, falling back, or aborting a failed orchestration role."""

    recovery_id: str = Field(min_length=1)
    action: Literal["retry", "fallback", "abort"]
    model: str | None = Field(default=None)
    provider: str | None = Field(default=None)
    base_url: str | None = Field(default=None)


def _format_sse(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data)}\n\n"


SSE_HEARTBEAT_INTERVAL_SECONDS: float = 15.0


async def _iter_with_heartbeat(
    source: AsyncIterator[dict[str, Any]],
    interval: float | None = None,
) -> AsyncIterator[dict[str, Any]]:
    """Yield items from *source*, emitting periodic heartbeat events while idle."""
    effective_interval = (
        SSE_HEARTBEAT_INTERVAL_SECONDS if interval is None else interval
    )
    start_time = time.monotonic()
    next_task: asyncio.Task[dict[str, Any]] | None = None

    async def _next_item() -> dict[str, Any]:
        return await source.__anext__()

    try:
        while True:
            if next_task is None:
                next_task = asyncio.create_task(_next_item())

            done, _ = await asyncio.wait(
                {next_task},
                timeout=effective_interval,
            )
            if next_task not in done:
                yield {
                    "event": "heartbeat",
                    "data": {
                        "elapsed_ms": int((time.monotonic() - start_time) * 1000)
                    },
                }
                continue

            try:
                item = next_task.result()
            except StopAsyncIteration:
                next_task = None
                break
            next_task = None
            yield item
    finally:
        if next_task is not None and not next_task.done():
            next_task.cancel()
            with suppress(asyncio.CancelledError, StopAsyncIteration):
                await next_task


def _record_tool_event(
    event: str,
    data: dict[str, Any],
    tool_calls_by_id: dict[str, ToolCallRecord],
    tool_call_order: list[str],
) -> None:
    """Update per-turn tool call records from an emitted SSE tool event."""
    call_id = data.get("call_id")
    if not call_id:
        return

    if event == "tool_start":
        if call_id not in tool_calls_by_id:
            tool_call_order.append(call_id)
        raw_args = data.get("args")
        args_dict: dict[str, Any] = raw_args if isinstance(raw_args, dict) else {}
        tool_calls_by_id[call_id] = ToolCallRecord(
            call_id=call_id,
            name=str(data.get("name") or "tool"),
            server_name=data.get("server_name"),
            args=args_dict,
            status="running",
            approval_required=bool(data.get("approval_required", False)),
        )
    elif event == "tool_approval_resolved":
        rec = tool_calls_by_id.get(call_id)
        if rec is not None:
            rec.approved = bool(data.get("approved"))
    elif event == "tool_end":
        rec = tool_calls_by_id.get(call_id)
        if rec is None:
            tool_call_order.append(call_id)
            rec = ToolCallRecord(
                call_id=call_id,
                name=str(data.get("name") or "tool"),
                server_name=data.get("server_name"),
            )
            tool_calls_by_id[call_id] = rec
        rec.output = data.get("output")
        rec.error = data.get("error")
        status_val = data.get("status")
        if status_val in {"running", "completed", "error", "denied"}:
            rec.status = status_val
        rec.duration_ms = data.get("duration_ms")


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
    attachments_meta: list[dict[str, Any]] | None = None,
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
    display_text = payload.message.strip() or (
        f"[{len(attachments_meta or [])} attachment(s)]"
    )
    user_msg = ChatMessage(
        role="user",
        content=display_text,
        attachments=attachments_meta or [],
    )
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

    if not payload.message.strip() and not payload.attachments:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="message or attachments must be provided.",
        )

    try:
        augmented_message, sdk_images, attachments_meta = prepare_attachments(
            payload.message,
            payload.attachments,
            payload.workspace,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc

    settings = load_settings()

    if payload.use_workspace_rag and payload.workspace:
        try:
            rag_res = await query_workspace_rag(
                payload.workspace,
                payload.message.strip() or augmented_message,
                settings,
                top_k=payload.rag_top_k,
                provider=payload.rag_provider,
            )
        except PermissionError as exc:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=str(exc),
            ) from exc
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=str(exc),
            ) from exc
        if rag_res.get("results"):
            rag_blocks = [
                f"### {r['path']} (lines {r['start_line']}-{r['end_line']})\n```\n{r['text']}\n```"
                for r in rag_res["results"]
            ]
            augmented_message = (
                "Retrieved workspace RAG context:\n\n"
                + "\n\n".join(rag_blocks)
                + f"\n\n{augmented_message}"
            )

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
            attachments_meta=attachments_meta,
        )
        sdk_mcp_servers = build_sdk_mcp_servers(payload.enabled_mcp_servers)

        orch_cfg = payload.orchestration
        assert orch_cfg is not None

        async def orch_generator() -> AsyncIterator[str]:
            thought_chunks: list[str] = []
            token_chunks: list[str] = []
            tool_calls_by_id: dict[str, ToolCallRecord] = {}
            tool_call_order: list[str] = []
            last_telemetry: dict[str, Any] | None = None
            async for item in _iter_with_heartbeat(
                agent_manager.stream_orchestration(
                    session_id=payload.session_id,
                    message=augmented_message,
                    orchestration=orch_cfg,
                    settings=settings,
                    workspace=payload.workspace,
                    skills_paths=payload.enabled_skills or None,
                    mcp_servers=sdk_mcp_servers or None,
                    history=prior_history,
                    require_tool_approval=payload.require_tool_approval,
                    images=sdk_images or None,
                )
            ):
                ev = item["event"]
                data = item["data"]
                if ev == "thought":
                    thought_chunks.append(data.get("text", ""))
                elif ev == "token":
                    token_chunks.append(data.get("text", ""))
                elif ev == "telemetry":
                    last_telemetry = data if isinstance(data, dict) else None
                elif ev in {"tool_start", "tool_approval_resolved", "tool_end"}:
                    _record_tool_event(ev, data, tool_calls_by_id, tool_call_order)
                elif ev == "done" or (ev == "stopped" and (token_chunks or tool_call_order)):
                    assistant_msg = ChatMessage(
                        role="assistant",
                        content="".join(token_chunks),
                        thoughts="".join(thought_chunks) or None,
                        tool_calls=[tool_calls_by_id[cid] for cid in tool_call_order],
                        model=orch_model_label,
                        provider="orchestration",
                        telemetry=last_telemetry,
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
                "X-Accel-Buffering": "no",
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
        attachments_meta=attachments_meta,
    )
    existing_session = get_session(payload.session_id)
    effective_system_prompt = (
        payload.system_prompt
        if payload.system_prompt is not None
        else (existing_session.system_prompt if existing_session else None)
    )
    workspace_mem = load_workspace_memory(payload.workspace)
    if workspace_mem["combined_text"]:
        mem_block = workspace_mem["combined_text"]
        effective_system_prompt = (
            f"{mem_block}\n\n{effective_system_prompt}"
            if effective_system_prompt and effective_system_prompt.strip()
            else mem_block
        )

    prior_history, compaction_meta = compact_conversation_history(
        prior_history,
        model=target_model,
    )
    effective_temperature = (
        payload.temperature
        if payload.temperature is not None
        else (existing_session.temperature if existing_session else None)
    )
    effective_max_tokens = (
        payload.max_tokens
        if payload.max_tokens is not None
        else (existing_session.max_tokens if existing_session else None)
    )
    sdk_mcp_servers = build_sdk_mcp_servers(payload.enabled_mcp_servers)

    async def event_generator() -> AsyncIterator[str]:
        thought_chunks: list[str] = []
        token_chunks: list[str] = []
        tool_calls_by_id: dict[str, ToolCallRecord] = {}
        tool_call_order: list[str] = []
        last_telemetry: dict[str, Any] | None = None
        if compaction_meta is not None:
            yield _format_sse("context_compacted", compaction_meta)
        async for item in _iter_with_heartbeat(
            agent_manager.stream_chat(
                session_id=payload.session_id,
                message=augmented_message,
                model=target_model,
                provider=target_provider,
                base_url=resolved_url,
                settings=settings,
                workspace=payload.workspace,
                skills_paths=payload.enabled_skills or None,
                mcp_servers=sdk_mcp_servers or None,
                history=prior_history,
                mcp_server_names=payload.enabled_mcp_servers or None,
                require_tool_approval=payload.require_tool_approval,
                images=sdk_images or None,
                system_prompt=effective_system_prompt,
                temperature=effective_temperature,
                max_tokens=effective_max_tokens,
            )
        ):
            ev = item["event"]
            data = item["data"]
            if ev == "thought":
                thought_chunks.append(data.get("text", ""))
            elif ev == "token":
                token_chunks.append(data.get("text", ""))
            elif ev == "telemetry":
                last_telemetry = data if isinstance(data, dict) else None
            elif ev in {"tool_start", "tool_approval_resolved", "tool_end"}:
                _record_tool_event(ev, data, tool_calls_by_id, tool_call_order)
            elif ev == "done" or (ev == "stopped" and (token_chunks or tool_call_order)):
                assistant_msg = ChatMessage(
                    role="assistant",
                    content="".join(token_chunks),
                    thoughts="".join(thought_chunks) or None,
                    tool_calls=[tool_calls_by_id[cid] for cid in tool_call_order],
                    model=target_model,
                    provider=target_provider,
                    telemetry=last_telemetry,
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
            "X-Accel-Buffering": "no",
        },
    )


@router.post("/stop")
async def chat_stop(payload: ChatStopRequest) -> dict[str, bool]:
    """Cancel an in-flight chat turn for the given session."""
    return {"stopped": agent_manager.stop(payload.session_id)}


@router.post("/tool-approval")
async def chat_tool_approval(payload: ToolApprovalRequest) -> dict[str, Any]:
    """Approve or deny a paused tool call waiting on human-in-the-loop review."""
    resolve_kwargs: dict[str, Any] = {
        "approved": payload.approved,
        "reason": payload.reason,
    }
    if payload.accepted_hunk_ids is not None:
        resolve_kwargs["accepted_hunk_ids"] = payload.accepted_hunk_ids
    resolved = agent_manager.resolve_tool_approval(
        payload.approval_id,
        **resolve_kwargs,
    )
    if not resolved:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Pending tool approval '{payload.approval_id}' not found or already resolved.",
        )
    return {
        "resolved": True,
        "approval_id": payload.approval_id,
        "approved": payload.approved,
    }


@router.post("/orchestration/plan-approval")
async def orchestration_plan_approval(payload: PlanApprovalRequest) -> dict[str, Any]:
    """Approve, optionally edit, or reject a paused orchestration plan."""
    resolved = agent_manager.resolve_plan_approval(
        payload.approval_id,
        approved=payload.approved,
        edited_plan=payload.edited_plan,
    )
    if not resolved:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Pending plan approval '{payload.approval_id}' not found or already resolved.",
        )
    return {
        "resolved": True,
        "approval_id": payload.approval_id,
        "approved": payload.approved,
    }


@router.post("/orchestration/recover")
async def orchestration_recover(payload: RoleRecoveryRequest) -> dict[str, Any]:
    """Retry, fall back, or abort after an orchestration role failure."""
    if payload.action in {"retry", "fallback"} and payload.provider:
        settings = load_settings()
        resolved_url = _resolve_base_url(payload.provider, payload.base_url, settings)
        try:
            enforce_privacy(settings, payload.provider, resolved_url)
        except PrivacyViolationError as exc:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=str(exc),
            ) from exc

    resolved = agent_manager.resolve_role_recovery(
        payload.recovery_id,
        action=payload.action,
        model=payload.model,
        provider=payload.provider,
        base_url=payload.base_url,
    )
    if not resolved:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Pending role recovery '{payload.recovery_id}' not found or already resolved.",
        )
    return {
        "resolved": True,
        "recovery_id": payload.recovery_id,
        "action": payload.action,
    }


@router.get("/orchestration/presets")
async def orchestration_list_presets() -> dict[str, list[dict[str, Any]]]:
    """Return built-in and user-saved orchestration presets."""
    return {"presets": [p.model_dump() for p in list_presets()]}


@router.post("/orchestration/presets")
async def orchestration_save_preset(payload: OrchestrationPreset) -> dict[str, Any]:
    """Save or update a user orchestration preset."""
    try:
        saved = save_preset(payload)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc
    return saved.model_dump()


@router.delete("/orchestration/presets/{preset_id}")
async def orchestration_delete_preset(preset_id: str) -> dict[str, Any]:
    """Delete a user-saved orchestration preset."""
    try:
        deleted = delete_preset(preset_id)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc
    if not deleted:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Preset '{preset_id}' not found.",
        )
    return {"deleted": True, "id": preset_id}


@router.get("/templates")
async def chat_list_templates() -> dict[str, list[dict[str, Any]]]:
    """Return built-in and user-saved prompt templates."""
    return {"templates": [t.model_dump() for t in list_templates()]}


@router.post("/templates")
async def chat_save_template(payload: PromptTemplate) -> dict[str, Any]:
    """Save or update a user prompt template."""
    try:
        saved = save_template(payload)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc
    return saved.model_dump()


@router.delete("/templates/{template_id}")
async def chat_delete_template(template_id: str) -> dict[str, Any]:
    """Delete a user-saved prompt template."""
    try:
        deleted = delete_template(template_id)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc
    if not deleted:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Template '{template_id}' not found.",
        )
    return {"deleted": True, "id": template_id}
