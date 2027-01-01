"""Settings API endpoints (never returning plaintext secrets)."""

from __future__ import annotations

import uuid
from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel, Field

from antigravity_local.api.models import invalidate_models_cache
from antigravity_local.config import AppSettings, CustomEndpoint, load_settings, save_settings
from antigravity_local.services import secret_store

router = APIRouter(prefix="/api/settings", tags=["settings"])


class CustomEndpointPublic(BaseModel):
    """Public representation of a custom endpoint without exposing api_key."""

    id: str
    name: str
    base_url: str
    enabled: bool = True
    has_api_key: bool = False


class AppSettingsResponse(BaseModel):
    """Public representation of application settings without plaintext secrets."""

    lmstudio_url: str
    ollama_url: str
    local_only_lock: bool
    use_lightweight_preset: bool
    require_tool_approval: bool
    has_gemini_api_key: bool = False
    custom_endpoints: list[CustomEndpointPublic] = Field(default_factory=list)
    litert_model_paths: list[str] = Field(default_factory=list)
    litert_backend: Literal["cpu", "gpu", "npu"] = "gpu"
    media_output_dirs: list[str] = Field(default_factory=list)
    comfyui_url: str
    comfyui_dir: str
    host: str
    port: int


class CustomEndpointUpdate(BaseModel):
    """Update payload for a custom OpenAI-compatible endpoint."""

    id: str = Field(default_factory=lambda: uuid.uuid4().hex[:8])
    name: str = Field(min_length=1, max_length=80)
    base_url: str = Field(min_length=1)
    api_key: str | None = Field(default=None)
    clear_api_key: bool = Field(default=False)
    enabled: bool = Field(default=True)


class AppSettingsUpdate(BaseModel):
    """Update payload for application settings."""

    lmstudio_url: str = Field(default="http://localhost:1234/v1")
    ollama_url: str = Field(default="http://localhost:11434/v1")
    local_only_lock: bool = Field(default=True)
    use_lightweight_preset: bool = Field(default=True)
    require_tool_approval: bool = Field(default=True)
    gemini_api_key: str | None = Field(default=None)
    clear_gemini_api_key: bool = Field(default=False)
    custom_endpoints: list[CustomEndpointUpdate] = Field(default_factory=list)
    litert_model_paths: list[str] = Field(default_factory=list)
    litert_backend: Literal["cpu", "gpu", "npu"] = Field(default="gpu")
    media_output_dirs: list[str] = Field(
        default_factory=lambda: [r"D:\AI\ComfyUI_windows_portable\output"]
    )
    comfyui_url: str = Field(default="http://127.0.0.1:8188")
    comfyui_dir: str = Field(default=r"D:\AI\ComfyUI_windows_portable")
    host: str = Field(default="127.0.0.1")
    port: int = Field(default=8765)


def _to_public_settings(settings: AppSettings) -> AppSettingsResponse:
    return AppSettingsResponse(
        lmstudio_url=settings.lmstudio_url,
        ollama_url=settings.ollama_url,
        local_only_lock=settings.local_only_lock,
        use_lightweight_preset=settings.use_lightweight_preset,
        require_tool_approval=settings.require_tool_approval,
        has_gemini_api_key=bool((settings.gemini_api_key or "").strip()),
        custom_endpoints=[
            CustomEndpointPublic(
                id=ep.id,
                name=ep.name,
                base_url=ep.base_url,
                enabled=ep.enabled,
                has_api_key=bool((ep.api_key or "").strip()),
            )
            for ep in settings.custom_endpoints
        ],
        litert_model_paths=list(settings.litert_model_paths),
        litert_backend=settings.litert_backend,
        media_output_dirs=list(settings.media_output_dirs),
        comfyui_url=settings.comfyui_url,
        comfyui_dir=settings.comfyui_dir,
        host=settings.host,
        port=settings.port,
    )


@router.get("", response_model=AppSettingsResponse)
async def get_settings() -> AppSettingsResponse:
    """Return current application settings with secrets masked."""
    return _to_public_settings(load_settings())


@router.put("", response_model=AppSettingsResponse)
async def update_settings(payload: AppSettingsUpdate) -> AppSettingsResponse:
    """Persist updated application settings and return sanitized settings."""
    existing = load_settings()

    if payload.clear_gemini_api_key:
        gemini_key: str | None = None
    elif (payload.gemini_api_key or "").strip():
        gemini_key = payload.gemini_api_key.strip()  # type: ignore[union-attr]
    else:
        gemini_key = existing.gemini_api_key

    existing_ep_by_id = {ep.id: ep for ep in existing.custom_endpoints}
    merged_endpoints: list[CustomEndpoint] = []
    for ep in payload.custom_endpoints:
        prev_ep = existing_ep_by_id.get(ep.id)
        if ep.clear_api_key:
            ep_key: str | None = None
        elif (ep.api_key or "").strip():
            ep_key = ep.api_key.strip()  # type: ignore[union-attr]
        else:
            ep_key = prev_ep.api_key if prev_ep else None
        merged_endpoints.append(
            CustomEndpoint(
                id=ep.id,
                name=ep.name,
                base_url=ep.base_url,
                api_key=ep_key,
                enabled=ep.enabled,
            )
        )

    kept_ids = {ep.id for ep in merged_endpoints}
    for old_id in existing_ep_by_id:
        if old_id not in kept_ids:
            secret_store.delete_secret(f"custom_endpoint:{old_id}:api_key")

    next_settings = AppSettings(
        lmstudio_url=payload.lmstudio_url,
        ollama_url=payload.ollama_url,
        local_only_lock=payload.local_only_lock,
        use_lightweight_preset=payload.use_lightweight_preset,
        require_tool_approval=payload.require_tool_approval,
        gemini_api_key=gemini_key,
        custom_endpoints=merged_endpoints,
        litert_model_paths=payload.litert_model_paths,
        litert_backend=payload.litert_backend,
        media_output_dirs=payload.media_output_dirs,
        comfyui_url=payload.comfyui_url,
        comfyui_dir=payload.comfyui_dir,
        host=payload.host,
        port=payload.port,
    )

    saved = save_settings(next_settings)
    invalidate_models_cache()
    return _to_public_settings(saved)
