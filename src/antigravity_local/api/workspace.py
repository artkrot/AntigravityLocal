"""Workspace validation and Skills/MCP capability discovery endpoints."""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter
from pydantic import BaseModel

from antigravity_local.services.mcp_loader import discover_mcp_servers
from antigravity_local.services.skills_loader import discover_skills

router = APIRouter(prefix="/api/workspace", tags=["workspace"])


class WorkspaceValidateRequest(BaseModel):
    """Request body for validating a workspace directory path."""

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
    """Check whether *path* is an existing local directory."""
    raw = payload.path.strip()
    if not raw:
        return {"valid": False, "resolved_path": None, "error": "Workspace path is empty."}

    candidate = Path(raw).expanduser()
    if not candidate.exists():
        return {"valid": False, "resolved_path": None, "error": "Directory does not exist."}
    if not candidate.is_dir():
        return {"valid": False, "resolved_path": None, "error": "Path is not a directory."}

    return {
        "valid": True,
        "resolved_path": str(candidate.resolve()),
        "error": None,
    }
