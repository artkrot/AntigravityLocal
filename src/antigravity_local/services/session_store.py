"""SQLite + FTS5 session persistence for Antigravity Local."""

from __future__ import annotations

import json
import logging
import re
import sqlite3
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

from antigravity_local.config import get_config_dir

logger = logging.getLogger(__name__)

SESSION_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,128}$")
_TAG_SEP = "\x1f"
_FTS_TOKEN_RE = re.compile(r"[A-Za-z0-9_]+")


def _utc_now_iso() -> str:
    return datetime.now(UTC).isoformat()


def _new_message_id() -> str:
    return uuid.uuid4().hex[:12]


def validate_session_id(session_id: str) -> str:
    """Validate that *session_id* is safe for use as a session identifier."""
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
    tags: list[str] = Field(default_factory=list)
    folder: str | None = Field(default=None)
    pinned: bool = Field(default=False)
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
    tags: list[str] = Field(default_factory=list)
    folder: str | None = Field(default=None)
    pinned: bool = Field(default=False)
    preview: str = Field(default="")


def get_sessions_dir() -> Path:
    """Return the legacy JSON sessions directory under the local config dir."""
    return get_config_dir() / "sessions"


def get_sessions_db_path() -> Path:
    """Return the SQLite database path for sessions."""
    return get_config_dir() / "sessions.db"


def _normalize_tags(tags: list[str] | None) -> list[str]:
    if not tags:
        return []
    seen: set[str] = set()
    cleaned: list[str] = []
    for raw in tags:
        item = str(raw).strip()
        if item and item not in seen:
            seen.add(item)
            cleaned.append(item)
    return cleaned


def _encode_tags(tags: list[str]) -> str:
    return _TAG_SEP.join(_normalize_tags(tags))


def _decode_tags(tags_csv: str | None) -> list[str]:
    if not tags_csv:
        return []
    return [t for t in tags_csv.split(_TAG_SEP) if t]


def _build_preview(messages: list[ChatMessage]) -> str:
    if not messages:
        return ""
    return " ".join(messages[-1].content.split())[:100]


def _build_body_text(messages: list[ChatMessage]) -> str:
    return "\n".join(m.content for m in messages if m.content)


def _init_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS sessions (
            id TEXT PRIMARY KEY,
            title TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            mode TEXT NOT NULL,
            model TEXT,
            provider TEXT,
            workspace TEXT,
            system_prompt TEXT,
            temperature REAL,
            max_tokens INTEGER,
            parent_session_id TEXT,
            branched_from_message_id TEXT,
            folder TEXT,
            tags_csv TEXT NOT NULL DEFAULT '',
            pinned INTEGER NOT NULL DEFAULT 0,
            message_count INTEGER NOT NULL DEFAULT 0,
            preview TEXT NOT NULL DEFAULT '',
            messages_json TEXT NOT NULL DEFAULT '[]'
        );
        CREATE INDEX IF NOT EXISTS idx_sessions_pin_updated
            ON sessions(pinned DESC, updated_at DESC);
        CREATE VIRTUAL TABLE IF NOT EXISTS sessions_fts USING fts5(
            session_id UNINDEXED,
            title,
            folder,
            tags,
            body
        );
        """
    )


def _upsert_session_row(conn: sqlite3.Connection, session: SessionRecord) -> None:
    norm_tags = _normalize_tags(session.tags)
    session.tags = norm_tags
    clean_folder = (session.folder or "").strip() or None
    session.folder = clean_folder
    preview = _build_preview(session.messages)
    messages_json = json.dumps(
        [m.model_dump() for m in session.messages],
        ensure_ascii=False,
    )
    conn.execute(
        """
        INSERT INTO sessions (
            id, title, created_at, updated_at, mode, model, provider,
            workspace, system_prompt, temperature, max_tokens,
            parent_session_id, branched_from_message_id,
            folder, tags_csv, pinned, message_count, preview, messages_json
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(id) DO UPDATE SET
            title = excluded.title,
            updated_at = excluded.updated_at,
            mode = excluded.mode,
            model = excluded.model,
            provider = excluded.provider,
            workspace = excluded.workspace,
            system_prompt = excluded.system_prompt,
            temperature = excluded.temperature,
            max_tokens = excluded.max_tokens,
            parent_session_id = excluded.parent_session_id,
            branched_from_message_id = excluded.branched_from_message_id,
            folder = excluded.folder,
            tags_csv = excluded.tags_csv,
            pinned = excluded.pinned,
            message_count = excluded.message_count,
            preview = excluded.preview,
            messages_json = excluded.messages_json
        """,
        (
            session.id,
            session.title,
            session.created_at,
            session.updated_at,
            session.mode,
            session.model,
            session.provider,
            session.workspace,
            session.system_prompt,
            session.temperature,
            session.max_tokens,
            session.parent_session_id,
            session.branched_from_message_id,
            clean_folder,
            _encode_tags(norm_tags),
            1 if session.pinned else 0,
            len(session.messages),
            preview,
            messages_json,
        ),
    )
    conn.execute("DELETE FROM sessions_fts WHERE session_id = ?", (session.id,))
    conn.execute(
        "INSERT INTO sessions_fts (session_id, title, folder, tags, body) VALUES (?, ?, ?, ?, ?)",
        (
            session.id,
            session.title,
            clean_folder or "",
            " ".join(norm_tags),
            _build_body_text(session.messages),
        ),
    )


def _migrate_legacy_json_if_needed(conn: sqlite3.Connection) -> None:
    sessions_dir = get_sessions_dir()
    if not sessions_dir.is_dir():
        return
    json_files = sorted(sessions_dir.glob("*.json"))
    if not json_files:
        return

    for path in json_files:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            session = SessionRecord.model_validate(data)
            validate_session_id(session.id)
        except (OSError, ValueError, TypeError) as exc:
            logger.warning("Skipping unreadable legacy session file %s: %s", path, exc)
            continue

        exists = conn.execute(
            "SELECT 1 FROM sessions WHERE id = ?",
            (session.id,),
        ).fetchone()
        if exists is None:
            _upsert_session_row(conn, session)

        migrated_path = path.with_suffix(".json.migrated")
        try:
            path.rename(migrated_path)
        except OSError as exc:
            logger.debug("Could not rename migrated session %s: %s", path, exc)


def _connect(*, migrate: bool = True) -> sqlite3.Connection:
    db_path = get_sessions_db_path()
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path, timeout=10.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    _init_schema(conn)
    if migrate:
        with conn:
            _migrate_legacy_json_if_needed(conn)
    return conn


def _row_to_summary(row: sqlite3.Row) -> SessionSummary:
    return SessionSummary(
        id=row["id"],
        title=row["title"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        message_count=int(row["message_count"]),
        model=row["model"],
        provider=row["provider"],
        mode=row["mode"],
        parent_session_id=row["parent_session_id"],
        tags=_decode_tags(row["tags_csv"]),
        folder=row["folder"],
        pinned=bool(row["pinned"]),
        preview=row["preview"] or "",
    )


def _row_to_record(row: sqlite3.Row) -> SessionRecord:
    raw_msgs = json.loads(row["messages_json"] or "[]")
    messages = [ChatMessage.model_validate(m) for m in raw_msgs]
    return SessionRecord(
        id=row["id"],
        title=row["title"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        mode=row["mode"],
        model=row["model"],
        provider=row["provider"],
        workspace=row["workspace"],
        system_prompt=row["system_prompt"],
        temperature=row["temperature"],
        max_tokens=row["max_tokens"],
        parent_session_id=row["parent_session_id"],
        branched_from_message_id=row["branched_from_message_id"],
        tags=_decode_tags(row["tags_csv"]),
        folder=row["folder"],
        pinned=bool(row["pinned"]),
        messages=messages,
    )


def save_session(session: SessionRecord) -> SessionRecord:
    """Persist *session* atomically to SQLite and return it."""
    validate_session_id(session.id)
    session.updated_at = _utc_now_iso()
    conn = _connect()
    try:
        with conn:
            _upsert_session_row(conn, session)
    finally:
        conn.close()
    return session


def get_session(session_id: str) -> SessionRecord | None:
    """Load and return a persisted session, or None if missing."""
    safe_id = validate_session_id(session_id)
    conn = _connect()
    try:
        row = conn.execute(
            "SELECT * FROM sessions WHERE id = ?",
            (safe_id,),
        ).fetchone()
        if row is None:
            return None
        return _row_to_record(row)
    finally:
        conn.close()


def get_session_messages_page(
    session_id: str,
    *,
    limit: int = 40,
    before: int | None = None,
) -> dict[str, Any] | None:
    """Return a paginated slice of messages for *session_id*."""
    session = get_session(session_id)
    if session is None:
        return None
    total = len(session.messages)
    end_idx = total if before is None else max(0, min(before, total))
    start_idx = max(0, end_idx - max(1, limit))
    page = [m.model_dump() for m in session.messages[start_idx:end_idx]]
    return {
        "session_id": session.id,
        "total_messages": total,
        "start_index": start_idx,
        "end_index": end_idx,
        "has_more": start_idx > 0,
        "messages": page,
    }


def create_session(
    title: str = "New Chat",
    session_id: str | None = None,
    *,
    mode: Literal["single", "orchestration"] = "single",
    model: str | None = None,
    provider: str | None = None,
    workspace: str | None = None,
    folder: str | None = None,
    tags: list[str] | None = None,
    pinned: bool = False,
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
        folder=(folder or "").strip() or None,
        tags=_normalize_tags(tags),
        pinned=pinned,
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


def _build_fts_match(query: str) -> str | None:
    tokens = _FTS_TOKEN_RE.findall(query)
    if not tokens:
        return None
    return " AND ".join(f'"{tok}"*' for tok in tokens)


def list_sessions(
    query: str | None = None,
    *,
    folder: str | None = None,
    tag: str | None = None,
    pinned_only: bool = False,
) -> list[SessionSummary]:
    """List saved sessions sorted by pinned DESC, updated_at DESC, optionally filtered."""
    conn = _connect()
    try:
        clauses: list[str] = []
        params: list[Any] = []

        if folder is not None and folder.strip():
            clauses.append("s.folder = ?")
            params.append(folder.strip())
        if pinned_only:
            clauses.append("s.pinned = 1")

        needle = (query or "").strip()
        if needle:
            fts_expr = _build_fts_match(needle)
            like_pattern = f"%{needle.lower()}%"
            if fts_expr:
                clauses.append(
                    "(s.id IN (SELECT session_id FROM sessions_fts WHERE sessions_fts MATCH ?) "
                    "OR LOWER(s.title) LIKE ? OR LOWER(COALESCE(s.folder, '')) LIKE ? "
                    "OR LOWER(s.tags_csv) LIKE ? OR LOWER(s.messages_json) LIKE ?)"
                )
                params.extend([fts_expr, like_pattern, like_pattern, like_pattern, like_pattern])
            else:
                clauses.append(
                    "(LOWER(s.title) LIKE ? OR LOWER(COALESCE(s.folder, '')) LIKE ? "
                    "OR LOWER(s.tags_csv) LIKE ? OR LOWER(s.messages_json) LIKE ?)"
                )
                params.extend([like_pattern, like_pattern, like_pattern, like_pattern])

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = (
            "SELECT s.id, s.title, s.created_at, s.updated_at, s.mode, s.model, "
            "s.provider, s.parent_session_id, s.folder, s.tags_csv, s.pinned, "
            "s.message_count, s.preview "
            f"FROM sessions s {where_sql} "
            "ORDER BY s.pinned DESC, s.updated_at DESC"
        )
        rows = conn.execute(sql, params).fetchall()
        summaries = [_row_to_summary(row) for row in rows]
        if tag is not None and tag.strip():
            target_tag = tag.strip().lower()
            summaries = [
                s for s in summaries if any(t.lower() == target_tag for t in s.tags)
            ]
        return summaries
    finally:
        conn.close()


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
    tags: list[str] | None = None,
    folder: str | None = None,
    pinned: bool | None = None,
    fields_set: set[str] | None = None,
) -> SessionRecord | None:
    """Update title, organization metadata, and/or generation parameters on a session."""
    session = get_session(session_id)
    if session is None:
        return None
    provided = (
        fields_set
        if fields_set is not None
        else {
            k
            for k, v in (
                ("title", title),
                ("system_prompt", system_prompt),
                ("temperature", temperature),
                ("max_tokens", max_tokens),
                ("tags", tags),
                ("folder", folder),
                ("pinned", pinned),
            )
            if v is not None
        }
    )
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
    if "tags" in provided:
        session.tags = _normalize_tags(tags)
    if "folder" in provided:
        session.folder = (folder or "").strip() or None
    if "pinned" in provided and pinned is not None:
        session.pinned = bool(pinned)
    return save_session(session)


def delete_session(session_id: str) -> bool:
    """Delete a persisted session. Returns True if it existed."""
    safe_id = validate_session_id(session_id)
    conn = _connect()
    try:
        with conn:
            cur = conn.execute("DELETE FROM sessions WHERE id = ?", (safe_id,))
            conn.execute("DELETE FROM sessions_fts WHERE session_id = ?", (safe_id,))
            return cur.rowcount > 0
    finally:
        conn.close()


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
        folder=source.folder,
        tags=list(source.tags),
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
    if session.folder:
        lines.append(f"- **Folder:** `{session.folder}`")
    if session.tags:
        lines.append(f"- **Tags:** {', '.join(f'`{t}`' for t in session.tags)}")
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
