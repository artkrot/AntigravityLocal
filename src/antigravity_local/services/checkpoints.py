"""File snapshot checkpoints and one-click rollback before agent edits."""

from __future__ import annotations

import difflib
import json
import re
import shutil
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from antigravity_local.config import get_config_dir
from antigravity_local.services.git_workspace import resolve_workspace_file

_SAFE_SESSION_RE = re.compile(r"[^A-Za-z0-9._-]+")


def _safe_session_id(session_id: str) -> str:
    cleaned = _SAFE_SESSION_RE.sub("_", (session_id or "").strip())
    return cleaned or "default"


def _checkpoints_dir(session_id: str) -> Path:
    return get_config_dir() / "checkpoints" / _safe_session_id(session_id)


def _index_path(session_id: str) -> Path:
    return _checkpoints_dir(session_id) / "index.json"


class CheckpointRecord(BaseModel):
    """Metadata for a pre-edit workspace file snapshot."""

    id: str
    session_id: str
    workspace: str
    path: str
    tool_name: str
    call_id: str | None = None
    existed_before: bool
    snapshot_file: str | None = None
    created_at: str
    restored: bool = False


def resolve_target_in_workspace(
    workspace: str,
    raw_path: str,
) -> tuple[Path, str] | None:
    """Resolve *raw_path* (relative or absolute) safely inside *workspace*."""
    if not workspace or not raw_path or not raw_path.strip():
        return None
    ws_root = Path(workspace).expanduser().resolve()
    candidate = Path(raw_path.strip()).expanduser()
    try:
        if candidate.is_absolute():
            rel = candidate.resolve().relative_to(ws_root).as_posix()
        else:
            rel = raw_path.strip().replace("\\", "/")
        resolved = resolve_workspace_file(str(ws_root), rel)
        rel_posix = resolved.relative_to(ws_root).as_posix()
        return resolved, rel_posix
    except (ValueError, OSError):
        return None


def _load_index(session_id: str) -> list[CheckpointRecord]:
    idx_path = _index_path(session_id)
    if not idx_path.exists():
        return []
    try:
        raw = json.loads(idx_path.read_text(encoding="utf-8"))
        if isinstance(raw, list):
            return [CheckpointRecord.model_validate(item) for item in raw]
    except (OSError, ValueError, TypeError):
        return []
    return []


def _save_index(session_id: str, records: list[CheckpointRecord]) -> None:
    cp_dir = _checkpoints_dir(session_id)
    cp_dir.mkdir(parents=True, exist_ok=True)
    _index_path(session_id).write_text(
        json.dumps([r.model_dump() for r in records], indent=2),
        encoding="utf-8",
    )


def create_file_checkpoint(
    session_id: str,
    workspace: str,
    file_path: str,
    tool_name: str,
    call_id: str | None = None,
) -> CheckpointRecord | None:
    """Snapshot *file_path* inside *workspace* prior to an agent edit."""
    resolved_pair = resolve_target_in_workspace(workspace, file_path)
    if resolved_pair is None:
        return None
    target, rel_posix = resolved_pair
    ws_root = str(Path(workspace).expanduser().resolve())

    cp_id = uuid.uuid4().hex[:12]
    cp_dir = _checkpoints_dir(session_id)
    cp_dir.mkdir(parents=True, exist_ok=True)

    existed_before = target.is_file()
    snapshot_file: str | None = None
    if existed_before:
        snapshot_file = f"{cp_id}.bak"
        (cp_dir / snapshot_file).write_bytes(target.read_bytes())

    record = CheckpointRecord(
        id=cp_id,
        session_id=session_id,
        workspace=ws_root,
        path=rel_posix,
        tool_name=tool_name,
        call_id=call_id,
        existed_before=existed_before,
        snapshot_file=snapshot_file,
        created_at=datetime.now(UTC).isoformat(),
        restored=False,
    )
    records = _load_index(session_id)
    records.append(record)
    _save_index(session_id, records)
    return record


def list_checkpoints(session_id: str) -> list[CheckpointRecord]:
    """Return all checkpoints for *session_id*, newest first."""
    return list(reversed(_load_index(session_id)))


def restore_checkpoint(session_id: str, checkpoint_id: str) -> CheckpointRecord:
    """Restore a workspace file to its pre-edit checkpoint state."""
    records = _load_index(session_id)
    target_rec: CheckpointRecord | None = None
    for rec in records:
        if rec.id == checkpoint_id:
            target_rec = rec
            break
    if target_rec is None:
        raise FileNotFoundError(f"Checkpoint '{checkpoint_id}' not found.")

    resolved_pair = resolve_target_in_workspace(target_rec.workspace, target_rec.path)
    if resolved_pair is None:
        raise ValueError(f"Checkpoint path '{target_rec.path}' is outside workspace.")
    dest_path, _ = resolved_pair

    if target_rec.existed_before:
        if not target_rec.snapshot_file:
            raise FileNotFoundError("Checkpoint snapshot file is missing.")
        bak_path = _checkpoints_dir(session_id) / target_rec.snapshot_file
        if not bak_path.is_file():
            raise FileNotFoundError("Checkpoint snapshot file is missing on disk.")
        dest_path.parent.mkdir(parents=True, exist_ok=True)
        dest_path.write_bytes(bak_path.read_bytes())
    else:
        if dest_path.is_file():
            dest_path.unlink()

    target_rec.restored = True
    _save_index(session_id, records)
    return target_rec


def get_checkpoint_diff(session_id: str, checkpoint_id: str) -> dict[str, Any]:
    """Return a unified diff between the checkpoint snapshot and the current file."""
    records = _load_index(session_id)
    target_rec = next((r for r in records if r.id == checkpoint_id), None)
    if target_rec is None:
        raise FileNotFoundError(f"Checkpoint '{checkpoint_id}' not found.")

    resolved_pair = resolve_target_in_workspace(target_rec.workspace, target_rec.path)
    if resolved_pair is None:
        raise ValueError(f"Checkpoint path '{target_rec.path}' is outside workspace.")
    dest_path, _ = resolved_pair

    before_text = ""
    if target_rec.existed_before and target_rec.snapshot_file:
        bak_path = _checkpoints_dir(session_id) / target_rec.snapshot_file
        if bak_path.is_file():
            before_text = bak_path.read_text(encoding="utf-8", errors="replace")

    after_text = ""
    if dest_path.is_file():
        after_text = dest_path.read_text(encoding="utf-8", errors="replace")

    diff_lines = list(
        difflib.unified_diff(
            before_text.splitlines(),
            after_text.splitlines(),
            fromfile=f"a/{target_rec.path} (checkpoint)",
            tofile=f"b/{target_rec.path} (current)",
            lineterm="",
        )
    )
    return {
        "id": target_rec.id,
        "path": target_rec.path,
        "existed_before": target_rec.existed_before,
        "diff": "\n".join(diff_lines),
    }


def clear_session_checkpoints(session_id: str) -> None:
    """Delete all stored checkpoints for *session_id*."""
    cp_dir = _checkpoints_dir(session_id)
    if cp_dir.exists():
        shutil.rmtree(cp_dir, ignore_errors=True)
