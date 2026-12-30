"""Model discovery API endpoints."""

from __future__ import annotations

from fastapi import APIRouter

from antigravity_local.config import load_settings
from antigravity_local.services.discovery import discover_models

router = APIRouter(prefix="/api/models", tags=["models"])


async def _get_models_payload() -> dict:
    settings = load_settings()
    models, providers = await discover_models(settings)
    return {
        "models": [m.model_dump() for m in models],
        "providers": [p.model_dump() for p in providers],
        "local_only_lock": settings.local_only_lock,
    }


@router.get("")
async def list_models() -> dict:
    """Return discovered models and provider statuses."""
    return await _get_models_payload()


@router.post("/refresh")
async def refresh_models() -> dict:
    """Re-probe configured providers and return updated models."""
    return await _get_models_payload()
