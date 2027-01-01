"""Settings API endpoints."""

from __future__ import annotations

from fastapi import APIRouter

from antigravity_local.api.models import invalidate_models_cache
from antigravity_local.config import AppSettings, load_settings, save_settings

router = APIRouter(prefix="/api/settings", tags=["settings"])


@router.get("", response_model=AppSettings)
async def get_settings() -> AppSettings:
    """Return current application settings."""
    return load_settings()


@router.put("", response_model=AppSettings)
async def update_settings(payload: AppSettings) -> AppSettings:
    """Persist updated application settings."""
    saved = save_settings(payload)
    invalidate_models_cache()
    return saved
