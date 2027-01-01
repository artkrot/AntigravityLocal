"""Workspace validation, browsing, recent history, file discovery, and Git endpoints."""

from __future__ import annotations

import mimetypes
import os
from pathlib import Path
from urllib.parse import unquote, urlparse

from fastapi import APIRouter, HTTPException, Query, status
from fastapi.responses import FileResponse
from pydantic import BaseModel

from antigravity_local.config import load_settings
from antigravity_local.services.capability_bundles import (
    CapabilityBundle,
    delete_bundle,
    list_bundles,
    save_bundle,
)
from antigravity_local.services.checkpoints import (
    create_file_checkpoint,
    get_checkpoint_diff,
    list_checkpoints,
    resolve_target_in_workspace,
    restore_checkpoint,
)
from antigravity_local.services.context_memory import load_workspace_memory
from antigravity_local.services.diff_review import apply_selected_hunks, compute_hunks
from antigravity_local.services.git_workspace import (
    browse_directory,
    get_git_file_diff,
    get_git_status,
    list_recent_workspaces,
    list_workspace_files,
    record_recent_workspace,
    remove_recent_workspace,
    revert_git_file,
)
from antigravity_local.services.mcp_loader import discover_mcp_servers
from antigravity_local.services.skills_loader import discover_skills
from antigravity_local.services.workspace_rag import index_workspace_rag, query_workspace_rag

router = APIRouter(prefix="/api/workspace", tags=["workspace"])


class WorkspaceValidateRequest(BaseModel):
    """Request body for validating a workspace directory path."""

    path: str
    record: bool = True


class GitRevertRequest(BaseModel):
    """Request body for reverting a single file in a Git workspace."""

    workspace: str
    path: str


class CheckpointRestoreRequest(BaseModel):
    """Request body for restoring a file checkpoint."""

    session_id: str


class DiffReviewPreviewRequest(BaseModel):
    """Request body for previewing per-hunk diffs of a proposed file write."""

    workspace: str
    path: str
    proposed_content: str


class DiffReviewApplyRequest(BaseModel):
    """Request body for selectively applying accepted diff hunks."""

    workspace: str
    path: str
    proposed_content: str
    accepted_hunk_ids: list[int]
    session_id: str | None = None


class WorkspaceRagIndexRequest(BaseModel):
    """Request body for indexing a workspace for local RAG."""

    workspace: str
    provider: str = "lmstudio"
    embedding_model: str | None = None


class WorkspaceRagQueryRequest(BaseModel):
    """Request body for querying the local workspace RAG index."""

    workspace: str
    query: str
    top_k: int = 5
    provider: str = "lmstudio"
    embedding_model: str | None = None


@router.get("/capabilities")
def get_capabilities(workspace: str | None = None) -> dict:
    """Return discovered SKILL.md skills and MCP servers."""
    skills = discover_skills(workspace=workspace)
    mcp_servers = discover_mcp_servers()
    return {
        "skills": [s.model_dump() for s in skills],
        "mcp_servers": [m.model_dump() for m in mcp_servers],
    }


@router.post("/validate")
def validate_workspace(payload: WorkspaceValidateRequest) -> dict:
    """Check whether *path* is an existing local directory and optionally record it."""
    raw = payload.path.strip()
    if not raw:
        return {"valid": False, "resolved_path": None, "error": "Workspace path is empty."}

    candidate = Path(raw).expanduser()
    if not candidate.exists():
        return {"valid": False, "resolved_path": None, "error": "Directory does not exist."}
    if not candidate.is_dir():
        return {"valid": False, "resolved_path": None, "error": "Path is not a directory."}

    resolved = str(candidate.resolve())
    recent = record_recent_workspace(resolved) if payload.record else list_recent_workspaces()
    return {
        "valid": True,
        "resolved_path": resolved,
        "error": None,
        "recent": recent,
    }


@router.get("/recent")
def get_recent_workspaces() -> dict:
    """Return recently used workspace directories."""
    return {"recent": list_recent_workspaces()}


@router.delete("/recent")
def delete_recent_workspace(path: str = Query(..., min_length=1)) -> dict:
    """Remove a workspace path from recent history."""
    return {"recent": remove_recent_workspace(path)}


@router.get("/browse")
def browse_workspace(
    path: str | None = None,
    show_hidden: bool = False,
) -> dict:
    """List subdirectories of *path* (or local roots/drives when omitted)."""
    try:
        return browse_directory(path=path, show_hidden=show_hidden)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc


@router.get("/files")
def workspace_files(
    workspace: str = Query(..., min_length=1),
    q: str = "",
    limit: int = Query(default=50, ge=1, le=200),
) -> dict:
    """List files inside *workspace* matching *q* for `@file` autocomplete."""
    try:
        files = list_workspace_files(workspace=workspace, query=q, limit=limit)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    return {"files": files}


@router.get("/git/status")
def workspace_git_status(workspace: str = Query(..., min_length=1)) -> dict:
    """Return Git branch and changed files for *workspace*."""
    try:
        return get_git_status(workspace)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(exc),
        ) from exc


@router.get("/git/diff")
def workspace_git_diff(
    workspace: str = Query(..., min_length=1),
    path: str = Query(..., min_length=1),
) -> dict:
    """Return unified diff for *path* inside *workspace*."""
    try:
        return get_git_file_diff(workspace, path)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(exc),
        ) from exc


@router.post("/git/revert")
def workspace_git_revert(payload: GitRevertRequest) -> dict:
    """Revert a modified, staged, or untracked file in *workspace*."""
    try:
        return revert_git_file(payload.workspace, payload.path)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(exc),
        ) from exc


_ALLOWED_MEDIA_EXTENSIONS: frozenset[str] = frozenset(
    {
        ".png",
        ".jpg",
        ".jpeg",
        ".webp",
        ".gif",
        ".bmp",
        ".mp4",
        ".webm",
        ".mov",
        ".mkv",
        ".mp3",
        ".wav",
        ".ogg",
        ".flac",
        ".m4a",
        ".opus",
        ".aac",
    }
)

_MEDIA_TYPE_FALLBACKS: dict[str, str] = {
    ".webp": "image/webp",
    ".mp4": "video/mp4",
    ".webm": "video/webm",
    ".mov": "video/quicktime",
    ".mkv": "video/x-matroska",
    ".mp3": "audio/mpeg",
    ".wav": "audio/wav",
    ".ogg": "audio/ogg",
    ".flac": "audio/flac",
    ".m4a": "audio/mp4",
    ".opus": "audio/opus",
    ".aac": "audio/aac",
}


def _normalize_media_path(raw_path: str, workspace: str | None) -> Path:
    """Normalize a local path or file:// URI into a resolved Path."""
    cleaned = raw_path.strip()
    if cleaned.lower().startswith("file://"):
        parsed = urlparse(cleaned)
        path_part = unquote(parsed.path or "")
        if parsed.netloc and parsed.netloc.lower() != "localhost":
            # Handle file://server/share or drive-like netloc
            path_part = f"//{parsed.netloc}{path_part}"
        elif os.name == "nt" and len(path_part) >= 3 and path_part[0] == "/" and path_part[2] == ":":
            path_part = path_part[1:]
        cleaned = path_part

    candidate = Path(cleaned).expanduser()
    if not candidate.is_absolute() and workspace:
        ws_root = Path(workspace).expanduser()
        candidate = ws_root / candidate
    return candidate.resolve(strict=False)


def _get_allowed_media_roots(workspace: str | None) -> list[Path]:
    """Return deduplicated resolved directories permitted for media serving."""
    settings = load_settings()
    raw_roots: list[str] = []
    if workspace and workspace.strip():
        raw_roots.append(workspace.strip())
    raw_roots.extend(settings.media_output_dirs or [])
    if settings.comfyui_dir and settings.comfyui_dir.strip():
        raw_roots.append(str(Path(settings.comfyui_dir.strip()) / "output"))

    roots: list[Path] = []
    seen: set[str] = set()
    for raw in raw_roots:
        if not raw:
            continue
        p = Path(raw).expanduser()
        if not p.exists() or not p.is_dir():
            continue
        resolved = p.resolve(strict=False)
        key = str(resolved).lower() if os.name == "nt" else str(resolved)
        if key not in seen:
            seen.add(key)
            roots.append(resolved)
    return roots


@router.get("/media")
def serve_local_media(
    path: str = Query(..., min_length=1),
    workspace: str | None = None,
) -> FileResponse:
    """Safely serve an allowlisted image, video, or audio file from workspace or output dirs."""
    target = _normalize_media_path(path, workspace)
    ext = target.suffix.lower()
    if ext not in _ALLOWED_MEDIA_EXTENSIONS:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Unsupported or disallowed media file type.",
        )

    allowed_roots = _get_allowed_media_roots(workspace)
    if not any(target.is_relative_to(root) for root in allowed_roots):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied: media path is outside allowed workspace and output directories.",
        )

    if not target.exists() or not target.is_file():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Media file not found.",
        )

    guessed_type, _ = mimetypes.guess_type(str(target))
    media_type = _MEDIA_TYPE_FALLBACKS.get(ext) or guessed_type or "application/octet-stream"
    return FileResponse(path=target, media_type=media_type, filename=target.name)


@router.get("/bundles")
def workspace_list_bundles() -> dict:
    """Return built-in and user-saved skill + MCP capability bundles."""
    return {"bundles": [b.model_dump() for b in list_bundles()]}


@router.post("/bundles")
def workspace_save_bundle(payload: CapabilityBundle) -> dict:
    """Save or update a user capability bundle."""
    try:
        saved = save_bundle(payload)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc
    return saved.model_dump()


@router.delete("/bundles/{bundle_id}")
def workspace_delete_bundle(bundle_id: str) -> dict:
    """Delete a user-saved capability bundle."""
    try:
        deleted = delete_bundle(bundle_id)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc
    if not deleted:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Bundle '{bundle_id}' not found.",
        )
    return {"deleted": True, "id": bundle_id}


@router.get("/checkpoints")
def workspace_list_checkpoints(session_id: str = Query(..., min_length=1)) -> dict:
    """List pre-edit file checkpoints for *session_id* (newest first)."""
    return {"checkpoints": [c.model_dump() for c in list_checkpoints(session_id)]}


@router.get("/checkpoints/{checkpoint_id}/diff")
def workspace_checkpoint_diff(
    checkpoint_id: str,
    session_id: str = Query(..., min_length=1),
) -> dict:
    """Return the unified diff between a checkpoint snapshot and current file."""
    try:
        return get_checkpoint_diff(session_id, checkpoint_id)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.post("/checkpoints/{checkpoint_id}/restore")
def workspace_restore_checkpoint(
    checkpoint_id: str,
    payload: CheckpointRestoreRequest,
) -> dict:
    """Roll back a workspace file to its pre-edit checkpoint state."""
    try:
        rec = restore_checkpoint(payload.session_id, checkpoint_id)
        return {"restored": True, "checkpoint": rec.model_dump()}
    except FileNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.post("/diff-review/preview")
def workspace_diff_review_preview(payload: DiffReviewPreviewRequest) -> dict:
    """Compute per-hunk unified diffs for a proposed file write."""
    resolved_pair = resolve_target_in_workspace(payload.workspace, payload.path)
    if resolved_pair is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Target path is invalid or outside workspace.",
        )
    target_path, rel_posix = resolved_pair
    old_text = (
        target_path.read_text(encoding="utf-8", errors="replace")
        if target_path.is_file()
        else ""
    )
    hunks = compute_hunks(old_text, payload.proposed_content, rel_posix)
    return {"path": rel_posix, "hunks": [h.model_dump() for h in hunks]}


@router.post("/diff-review/apply")
def workspace_diff_review_apply(payload: DiffReviewApplyRequest) -> dict:
    """Selectively apply accepted diff hunks to a workspace file."""
    resolved_pair = resolve_target_in_workspace(payload.workspace, payload.path)
    if resolved_pair is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Target path is invalid or outside workspace.",
        )
    target_path, rel_posix = resolved_pair
    old_text = (
        target_path.read_text(encoding="utf-8", errors="replace")
        if target_path.is_file()
        else ""
    )
    hunks = compute_hunks(old_text, payload.proposed_content, rel_posix)
    accepted = set(payload.accepted_hunk_ids)
    cp_dict = None
    if accepted and hunks:
        if payload.session_id:
            cp = create_file_checkpoint(
                payload.session_id,
                payload.workspace,
                rel_posix,
                "diff_review",
            )
            if cp is not None:
                cp_dict = cp.model_dump()
        merged = apply_selected_hunks(old_text, payload.proposed_content, accepted)
        target_path.parent.mkdir(parents=True, exist_ok=True)
        target_path.write_text(merged, encoding="utf-8")

    return {
        "path": rel_posix,
        "applied_hunks": len(accepted & {h.id for h in hunks}),
        "total_hunks": len(hunks),
        "checkpoint": cp_dict,
    }


@router.get("/memory")
def workspace_memory(workspace: str = Query(..., min_length=1)) -> dict:
    """Return discovered per-workspace project memory files (AGENTS.md, rules)."""
    return load_workspace_memory(workspace)


@router.post("/rag/index")
async def workspace_rag_index(payload: WorkspaceRagIndexRequest) -> dict:
    """Index workspace files for local RAG using LM Studio / Ollama embeddings."""
    try:
        return await index_workspace_rag(
            payload.workspace,
            load_settings(),
            provider=payload.provider,
            embedding_model=payload.embedding_model,
        )
    except PermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.post("/rag/query")
async def workspace_rag_query(payload: WorkspaceRagQueryRequest) -> dict:
    """Query the local workspace RAG index."""
    try:
        return await query_workspace_rag(
            payload.workspace,
            payload.query,
            load_settings(),
            top_k=payload.top_k,
            provider=payload.provider,
            embedding_model=payload.embedding_model,
        )
    except PermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
