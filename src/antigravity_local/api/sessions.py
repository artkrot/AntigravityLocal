"""Session CRUD, search, branching, truncation, and export API endpoints."""

from __future__ import annotations

import asyncio
import re
from typing import Literal

from fastapi import APIRouter, HTTPException, Query, status
from fastapi.responses import Response
from pydantic import BaseModel, Field

from antigravity_local.services.agent_manager import agent_manager
from antigravity_local.services.checkpoints import clear_session_checkpoints
from antigravity_local.services.context_memory import compact_conversation_history
from antigravity_local.services.session_store import (
    ChatMessage,
    SessionRecord,
    branch_session,
    create_session,
    delete_session,
    export_session_markdown,
    get_session,
    get_session_messages_page,
    list_sessions,
    save_session,
    truncate_messages,
    update_session_params,
    validate_session_id,
)

router = APIRouter(prefix="/api/sessions", tags=["sessions"])


class CreateSessionRequest(BaseModel):
    """Request body for creating a new session."""

    title: str = Field(default="New Chat")
    workspace: str | None = Field(default=None)
    mode: Literal["single", "orchestration"] = Field(default="single")
    model: str | None = Field(default=None)
    provider: str | None = Field(default=None)


class UpdateSessionRequest(BaseModel):
    """Request body for updating a session's title and/or generation parameters."""

    title: str | None = Field(default=None)
    system_prompt: str | None = Field(default=None)
    temperature: float | None = Field(default=None, ge=0.0, le=2.0)
    max_tokens: int | None = Field(default=None, ge=1, le=1_000_000)
    tags: list[str] | None = Field(default=None)
    folder: str | None = Field(default=None)
    pinned: bool | None = Field(default=None)


class TruncateSessionRequest(BaseModel):
    """Request body for truncating a session's message history."""

    keep_count: int = Field(ge=0)


class BranchSessionRequest(BaseModel):
    """Request body for branching a session from a specific message."""

    message_id: str | None = Field(default=None)
    message_index: int | None = Field(default=None, ge=0)
    title: str | None = Field(default=None)


def _validate_id_or_400(session_id: str) -> str:
    try:
        return validate_session_id(session_id)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc


def _safe_filename_slug(title: str, fallback: str) -> str:
    slug = re.sub(r"[^A-Za-z0-9._-]+", "-", title.strip()).strip("-._")
    return (slug[:60] or fallback)


@router.get("")
def api_list_sessions(
    q: str | None = Query(default=None),
    folder: str | None = Query(default=None),
    tag: str | None = Query(default=None),
    pinned_only: bool = Query(default=False),
) -> dict:
    """List saved sessions sorted by pinned/updated, optionally filtered."""
    return {
        "sessions": [
            s.model_dump()
            for s in list_sessions(q, folder=folder, tag=tag, pinned_only=pinned_only)
        ]
    }


@router.post("", status_code=status.HTTP_201_CREATED, response_model=SessionRecord)
def api_create_session(payload: CreateSessionRequest) -> SessionRecord:
    """Create and persist a new conversation session."""
    return create_session(
        title=payload.title,
        mode=payload.mode,
        model=payload.model,
        provider=payload.provider,
        workspace=payload.workspace,
    )


@router.get("/{session_id}", response_model=SessionRecord)
def api_get_session(session_id: str) -> SessionRecord:
    """Load a full persisted conversation by ID."""
    safe_id = _validate_id_or_400(session_id)
    session = get_session(safe_id)
    if session is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Session '{safe_id}' not found.",
        )
    return session


@router.get("/{session_id}/messages")
def api_get_session_messages_page(
    session_id: str,
    limit: int = Query(default=40, ge=1, le=500),
    before: int | None = Query(default=None, ge=0),
) -> dict:
    """Return a paginated slice of messages for *session_id*."""
    safe_id = _validate_id_or_400(session_id)
    page = get_session_messages_page(safe_id, limit=limit, before=before)
    if page is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Session '{safe_id}' not found.",
        )
    return page


@router.patch("/{session_id}", response_model=SessionRecord)
def api_rename_session(
    session_id: str,
    payload: UpdateSessionRequest,
) -> SessionRecord:
    """Rename a saved session or update its generation parameters."""
    safe_id = _validate_id_or_400(session_id)
    try:
        updated = update_session_params(
            safe_id,
            title=payload.title,
            system_prompt=payload.system_prompt,
            temperature=payload.temperature,
            max_tokens=payload.max_tokens,
            tags=payload.tags,
            folder=payload.folder,
            pinned=payload.pinned,
            fields_set=set(payload.model_fields_set),
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc
    if updated is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Session '{safe_id}' not found.",
        )
    return updated


@router.delete("/{session_id}")
async def api_delete_session(session_id: str) -> dict:
    """Delete a saved session and close any active in-memory agent."""
    safe_id = _validate_id_or_400(session_id)
    await agent_manager.reset_session(safe_id)
    clear_session_checkpoints(safe_id)
    deleted = await asyncio.to_thread(delete_session, safe_id)
    if not deleted:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Session '{safe_id}' not found.",
        )
    return {"deleted": True, "session_id": safe_id}


@router.post("/{session_id}/truncate", response_model=SessionRecord)
async def api_truncate_session(
    session_id: str,
    payload: TruncateSessionRequest,
) -> SessionRecord:
    """Truncate messages after *keep_count* (used before edit/regenerate)."""
    safe_id = _validate_id_or_400(session_id)
    await agent_manager.reset_session(safe_id)
    updated = await asyncio.to_thread(truncate_messages, safe_id, payload.keep_count)
    if updated is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Session '{safe_id}' not found.",
        )
    return updated


@router.post(
    "/{session_id}/branch",
    status_code=status.HTTP_201_CREATED,
    response_model=SessionRecord,
)
def api_branch_session(
    session_id: str,
    payload: BranchSessionRequest,
) -> SessionRecord:
    """Branch a conversation into a new independent session."""
    safe_id = _validate_id_or_400(session_id)
    try:
        branched = branch_session(
            safe_id,
            message_id=payload.message_id,
            message_index=payload.message_index,
            title=payload.title,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc
    if branched is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Session '{safe_id}' not found.",
        )
    return branched


@router.post("/{session_id}/compact")
async def api_compact_session(session_id: str) -> dict:
    """Compact older conversation turns in *session_id* into a summary message."""
    safe_id = _validate_id_or_400(session_id)
    session = get_session(safe_id)
    if session is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Session '{safe_id}' not found.",
        )

    raw_history = [{"role": m.role, "content": m.content} for m in session.messages]
    compacted, meta = compact_conversation_history(
        raw_history,
        model=session.model or "local",
        keep_recent=4,
        force=True,
    )
    if meta is None:
        return {"compacted": False, "session": session.model_dump()}

    await agent_manager.reset_session(safe_id)
    kept_tail = session.messages[-4:]
    summary_msg = ChatMessage(role="assistant", content=compacted[0]["content"])
    session.messages = [summary_msg, *kept_tail]
    saved = await asyncio.to_thread(save_session, session)
    return {**meta, "session": saved.model_dump()}


@router.get("/{session_id}/export")
def api_export_session(
    session_id: str,
    format: Literal["md", "json"] = Query(default="md"),
) -> Response:
    """Export a conversation as downloadable Markdown or JSON."""
    safe_id = _validate_id_or_400(session_id)
    session = get_session(safe_id)
    if session is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Session '{safe_id}' not found.",
        )

    slug = _safe_filename_slug(session.title, safe_id)
    if format == "json":
        return Response(
            content=session.model_dump_json(indent=2),
            media_type="application/json",
            headers={
                "Content-Disposition": f'attachment; filename="{slug}.json"',
            },
        )

    md_text = export_session_markdown(session)
    return Response(
        content=md_text,
        media_type="text/markdown; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="{slug}.md"',
        },
    )
