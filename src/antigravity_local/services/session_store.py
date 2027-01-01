"""Local JSON session persistence for Antigravity Local."""

from __future__ import annotations

import json
import os
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

from antigravity_local.config import get_config_dir

SESSION_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,128}$")


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _new_message_id() -> str:
    return uuid.uuid4().hex[:12]


def validate_session_id(session_id: str) -> str:
    """Validate that *session_id* is safe for use as a filename stem."""
    if not isinstance(session_id, str) or not SESSION_ID_RE.match(session_id):
        raise ValueError(
            "Invalid session_id: must be 1-128 characters of letters, digits, '-' or '_'."
        )
    return session_id


class ToolCallRecord(BaseModel):
    """Persisted record of a single tool call within an assistant turn."""

    call_id: str
    name: str
    server_name: str | None = Field(default=None)
    args: dict[str, Any] = Field(default_factory=dict)
    output: str | None = Field(default=None)
    error: str | None = Field(default=None)
    status: Literal["running", "completed", "error", "denied"] = Field(default="completed")
    duration_ms: int | None = Field(default=None)
    approval_required: bool = Field(default=False)
    approved: bool | None = Field(default=None)


class ChatMessage(BaseModel):
    """A single persisted user or assistant message."""

    id: str = Field(default_factory=_new_message_id)
    role: Literal["user", "assistant"]
    content: str
    thoughts: str | None = Field(default=None)
    tool_calls: list[ToolCallRecord] = Field(default_factory=list)
    attachments: list[dict[str, Any]] = Field(default_factory=list)
    model: str | None = Field(default=None)
    provider: str | None = Field(default=None)
    telemetry: dict[str, Any] | None = Field(default=None)
    created_at: str = Field(default_factory=_utc_now_iso)


class SessionRecord(BaseModel):
    """Full persisted conversation record."""

    id: str
    title: str = Field(default="New Chat")
    created_at: str = Field(default_factory=_utc_now_iso)
    updated_at: str = Field(default_factory=_utc_now_iso)
    mode: Literal["single", "orchestration"] = Field(default="single")
    model: str | None = Field(default=None)
    provider: str | None = Field(default=None)
    workspace: str | None = Field(default=None)
    system_prompt: str | None = Field(default=None)
    temperature: float | None = Field(default=None, ge=0.0, le=2.0)
    max_tokens: int | None = Field(default=None, ge=1, le=1_000_000)
    parent_session_id: str | None = Field(default=None)
    branched_from_message_id: str | None = Field(default=None)
    messages: list[ChatMessage] = Field(default_factory=list)


class SessionSummary(BaseModel):
    """Lightweight session metadata for sidebar listing and search."""

    id: str
    title: str
    created_at: str
    updated_at: str
    message_count: int
    model: str | None = Field(default=None)
    provider: str | None = Field(default=None)
    mode: Literal["single", "orchestration"] = Field(default="single")
    parent_session_id: str | None = Field(default=None)
    preview: str = Field(default="")


def get_sessions_dir() -> Path:
    """Return the sessions storage directory under the local config dir."""
    return get_config_dir() / "sessions"


def _session_path(session_id: str) -> Path:
    safe_id = validate_session_id(session_id)
    return get_sessions_dir() / f"{safe_id}.json"


# Cache keyed by resolved session file Path -> (st_mtime_ns, st_size, summary, search_blob)
_SESSION_SUMMARY_CACHE: dict[Path, tuple[int, int, SessionSummary, str]] = {}


def _build_search_blob(session: SessionRecord) -> str:
    return (session.title + "\n" + "\n".join(m.content for m in session.messages)).lower()


def _update_summary_cache(path: Path, session: SessionRecord) -> None:
    try:
        st = path.stat()
    except OSError:
        _SESSION_SUMMARY_CACHE.pop(path, None)
        return
    _SESSION_SUMMARY_CACHE[path] = (
        st.st_mtime_ns,
        st.st_size,
        _to_summary(session),
        _build_search_blob(session),
    )


def save_session(session: SessionRecord) -> SessionRecord:
    """Persist *session* atomically to disk and return it."""
    path = _session_path(session.id)
    path.parent.mkdir(parents=True, exist_ok=True)
    session.updated_at = _utc_now_iso()
    tmp_path = path.with_name(f".{path.name}.{uuid.uuid4().hex[:8]}.tmp")
    try:
        tmp_path.write_text(session.model_dump_json(indent=2), encoding="utf-8")
        os.replace(tmp_path, path)
    finally:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
    _update_summary_cache(path, session)
    return session


def get_session(session_id: str) -> SessionRecord | None:
    """Load and return a persisted session, or None if missing/unreadable."""
    path = _session_path(session_id)
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return SessionRecord.model_validate(data)
    except (OSError, ValueError, TypeError):
        return None


def create_session(
    title: str = "New Chat",
    session_id: str | None = None,
    *,
    mode: Literal["single", "orchestration"] = "single",
    model: str | None = None,
    provider: str | None = None,
    workspace: str | None = None,
) -> SessionRecord:
    """Create, persist, and return a new SessionRecord."""
    sid = validate_session_id(session_id) if session_id is not None else uuid.uuid4().hex
    clean_title = (title or "").strip() or "New Chat"
    now = _utc_now_iso()
    record = SessionRecord(
        id=sid,
        title=clean_title,
        created_at=now,
        updated_at=now,
        mode=mode,
        model=model,
        provider=provider,
        workspace=workspace,
    )
    return save_session(record)


def ensure_session(
    session_id: str,
    *,
    mode: Literal["single", "orchestration"] = "single",
    model: str | None = None,
    provider: str | None = None,
    workspace: str | None = None,
) -> SessionRecord:
    """Return an existing session or create a new one with *session_id*."""
    existing = get_session(session_id)
    if existing is not None:
        return existing
    return create_session(
        session_id=session_id,
        mode=mode,
        model=model,
        provider=provider,
        workspace=workspace,
    )


def _derive_auto_title(content: str) -> str:
    collapsed = " ".join(content.split())
    if not collapsed:
        return "New Chat"
    if len(collapsed) <= 60:
        return collapsed
    return collapsed[:57].rstrip() + "..."


def _to_summary(session: SessionRecord) -> SessionSummary:
    preview = ""
    if session.messages:
        last_text = " ".join(session.messages[-1].content.split())
        preview = last_text[:100]
    return SessionSummary(
        id=session.id,
        title=session.title,
        created_at=session.created_at,
        updated_at=session.updated_at,
        message_count=len(session.messages),
        model=session.model,
        provider=session.provider,
        mode=session.mode,
        parent_session_id=session.parent_session_id,
        preview=preview,
    )


def list_sessions(query: str | None = None) -> list[SessionSummary]:
    """List saved sessions sorted by updated_at descending, optionally filtered."""
    sessions_dir = get_sessions_dir()
    if not sessions_dir.is_dir():
        return []

    needle = (query or "").strip().lower()
    summaries: list[SessionSummary] = []

    current_paths = list(sessions_dir.glob("*.json"))
    current_set = set(current_paths)
    for cached_path in list(_SESSION_SUMMARY_CACHE.keys()):
        if cached_path.parent == sessions_dir and cached_path not in current_set:
            _SESSION_SUMMARY_CACHE.pop(cached_path, None)

    for path in current_paths:
        try:
            st = path.stat()
        except OSError:
            _SESSION_SUMMARY_CACHE.pop(path, None)
            continue

        cached = _SESSION_SUMMARY_CACHE.get(path)
        if cached is not None and cached[0] == st.st_mtime_ns and cached[1] == st.st_size:
            summary, search_blob = cached[2], cached[3]
        else:
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                session = SessionRecord.model_validate(data)
            except (OSError, ValueError, TypeError):
                continue
            summary = _to_summary(session)
            search_blob = _build_search_blob(session)
            _SESSION_SUMMARY_CACHE[path] = (
                st.st_mtime_ns,
                st.st_size,
                summary,
                search_blob,
            )

        if needle and needle not in search_blob:
            continue

        summaries.append(summary)

    summaries.sort(key=lambda s: s.updated_at, reverse=True)
    return summaries


def rename_session(session_id: str, title: str) -> SessionRecord | None:
    """Rename an existing session and return it, or None if not found."""
    clean_title = (title or "").strip()
    if not clean_title:
        raise ValueError("Session title must not be empty.")
    session = get_session(session_id)
    if session is None:
        return None
    session.title = clean_title
    return save_session(session)


def update_session_params(
    session_id: str,
    *,
    title: str | None = None,
    system_prompt: str | None = None,
    temperature: float | None = None,
    max_tokens: int | None = None,
    fields_set: set[str] | None = None,
) -> SessionRecord | None:
    """Update title and/or per-session generation parameters on an existing session."""
    session = get_session(session_id)
    if session is None:
        return None
    provided = fields_set if fields_set is not None else {
        k
        for k, v in (
            ("title", title),
            ("system_prompt", system_prompt),
            ("temperature", temperature),
            ("max_tokens", max_tokens),
        )
        if v is not None
    }
    if "title" in provided:
        clean_title = (title or "").strip()
        if not clean_title:
            raise ValueError("Session title must not be empty.")
        session.title = clean_title
    if "system_prompt" in provided:
        clean_sp = (system_prompt or "").strip()
        session.system_prompt = clean_sp or None
    if "temperature" in provided:
        session.temperature = temperature
    if "max_tokens" in provided:
        session.max_tokens = max_tokens
    return save_session(session)


def delete_session(session_id: str) -> bool:
    """Delete a persisted session file. Returns True if it existed."""
    path = _session_path(session_id)
    _SESSION_SUMMARY_CACHE.pop(path, None)
    if not path.is_file():
        return False
    path.unlink()
    return True


def append_message(
    session_id: str,
    message: ChatMessage,
    *,
    auto_title: bool = True,
    model: str | None = None,
    provider: str | None = None,
    mode: Literal["single", "orchestration"] | None = None,
    workspace: str | None = None,
) -> SessionRecord:
    """Append a message to *session_id* (creating it if needed) and persist."""
    session = ensure_session(
        session_id,
        mode=mode or "single",
        model=model,
        provider=provider,
        workspace=workspace,
    )
    session.messages.append(message)
    if auto_title and session.title == "New Chat" and message.role == "user":
        session.title = _derive_auto_title(message.content)
    if model is not None:
        session.model = model
    if provider is not None:
        session.provider = provider
    if mode is not None:
        session.mode = mode
    if workspace is not None:
        session.workspace = workspace
    return save_session(session)


def truncate_messages(session_id: str, keep_count: int) -> SessionRecord | None:
    """Truncate a session's messages to the first *keep_count* items."""
    session = get_session(session_id)
    if session is None:
        return None
    clamped = max(0, min(keep_count, len(session.messages)))
    session.messages = session.messages[:clamped]
    return save_session(session)


def branch_session(
    session_id: str,
    *,
    message_id: str | None = None,
    message_index: int | None = None,
    title: str | None = None,
) -> SessionRecord | None:
    """Create an independent branched copy of *session_id* up to a cutoff message."""
    source = get_session(session_id)
    if source is None:
        return None

    if message_id is not None:
        cutoff_idx = next(
            (idx for idx, m in enumerate(source.messages) if m.id == message_id),
            None,
        )
        if cutoff_idx is None:
            raise ValueError(f"Message '{message_id}' not found in session '{session_id}'.")
    elif message_index is not None:
        if message_index < 0 or message_index >= len(source.messages):
            raise ValueError(
                f"message_index {message_index} is out of range for session '{session_id}'."
            )
        cutoff_idx = message_index
    else:
        cutoff_idx = len(source.messages) - 1

    copied_messages: list[ChatMessage] = []
    cutoff_msg: ChatMessage | None = None
    if cutoff_idx >= 0 and source.messages:
        cutoff_msg = source.messages[cutoff_idx]
        for msg in source.messages[: cutoff_idx + 1]:
            copied_messages.append(msg.model_copy(deep=True))

    now = _utc_now_iso()
    branch_title = (title or "").strip() or f"{source.title} (Branch)"
    branched = SessionRecord(
        id=uuid.uuid4().hex,
        title=branch_title,
        created_at=now,
        updated_at=now,
        mode=source.mode,
        model=source.model,
        provider=source.provider,
        workspace=source.workspace,
        parent_session_id=source.id,
        branched_from_message_id=cutoff_msg.id if cutoff_msg else None,
        messages=copied_messages,
    )
    return save_session(branched)


def _md_code_fence(text: str) -> str:
    """Return a backtick fence longer than any backtick run in *text*."""
    runs = re.findall(r"`+", text)
    max_len = max((len(r) for r in runs), default=0)
    return "`" * max(3, max_len + 1)


def export_session_markdown(session: SessionRecord) -> str:
    """Render a SessionRecord as a readable Markdown transcript."""
    lines = [
        f"# {session.title}",
        "",
        f"- **Session ID:** `{session.id}`",
        f"- **Updated:** {session.updated_at}",
        f"- **Mode:** {session.mode}",
    ]
    if session.provider or session.model:
        model_label = ":".join(part for part in (session.provider, session.model) if part)
        lines.append(f"- **Model:** `{model_label}`")
    if session.workspace:
        lines.append(f"- **Workspace:** `{session.workspace}`")
    if session.parent_session_id:
        lines.append(f"- **Branched From:** `{session.parent_session_id}`")

    lines.append("")
    for msg in session.messages:
        if msg.role == "user":
            lines.append("## You")
        else:
            if msg.provider or msg.model:
                tag = ":".join(part for part in (msg.provider, msg.model) if part)
                lines.append(f"## Assistant ({tag})")
            else:
                lines.append("## Assistant")
        lines.append("")
        if msg.thoughts:
            lines.extend(
                [
                    "<details>",
                    "<summary>Thinking / Reasoning</summary>",
                    "",
                    msg.thoughts,
                    "",
                    "</details>",
                    "",
                ]
            )
        if msg.tool_calls:
            for tc in msg.tool_calls:
                duration_str = f" ({tc.duration_ms} ms)" if tc.duration_ms is not None else ""
                server_str = f" [{tc.server_name}]" if tc.server_name else ""
                lines.extend(
                    [
                        "<details>",
                        f"<summary>Tool: {tc.name}{server_str} — {tc.status}{duration_str}</summary>",
                        "",
                        "**Arguments:**",
                        "```json",
                        json.dumps(tc.args, indent=2, ensure_ascii=False),
                        "```",
                    ]
                )
                if tc.error:
                    fence = _md_code_fence(tc.error)
                    lines.extend(["", "**Error:**", fence, tc.error, fence])
                elif tc.output is not None:
                    fence = _md_code_fence(tc.output)
                    lines.extend(["", "**Output:**", fence, tc.output, fence])
                lines.extend(["", "</details>", ""])
        lines.append(msg.content)
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"
