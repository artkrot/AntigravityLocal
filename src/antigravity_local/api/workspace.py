"""Workspace validation, browsing, recent history, file discovery, and Git endpoints."""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, HTTPException, Query, status
from pydantic import BaseModel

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

router = APIRouter(prefix="/api/workspace", tags=["workspace"])


class WorkspaceValidateRequest(BaseModel):
    """Request body for validating a workspace directory path."""

    path: str
    record: bool = True


class GitRevertRequest(BaseModel):
    """Request body for reverting a single file in a Git workspace."""

    workspace: str
    path: str


@router.get("/capabilities")
async def get_capabilities(workspace: str | None = None) -> dict:
    """Return discovered SKILL.md skills and MCP servers."""
    skills = discover_skills(workspace=workspace)
    mcp_servers = discover_mcp_servers()
    return {
        "skills": [s.model_dump() for s in skills],
        "mcp_servers": [m.model_dump() for m in mcp_servers],
    }


@router.post("/validate")
async def validate_workspace(payload: WorkspaceValidateRequest) -> dict:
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
async def get_recent_workspaces() -> dict:
    """Return recently used workspace directories."""
    return {"recent": list_recent_workspaces()}


@router.delete("/recent")
async def delete_recent_workspace(path: str = Query(..., min_length=1)) -> dict:
    """Remove a workspace path from recent history."""
    return {"recent": remove_recent_workspace(path)}


@router.get("/browse")
async def browse_workspace(
    path: str | None = None,
    show_hidden: bool = False,
) -> dict:
    """List subdirectories of *path* (or local drives/roots when omitted)."""
    try:
        return browse_directory(path=path, show_hidden=show_hidden)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc


@router.get("/files")
async def workspace_files(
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
async def workspace_git_status(workspace: str = Query(..., min_length=1)) -> dict:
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
async def workspace_git_diff(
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
async def workspace_git_revert(payload: GitRevertRequest) -> dict:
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
