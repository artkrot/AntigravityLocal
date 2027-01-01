"""Model discovery and local server/model control API endpoints."""

from __future__ import annotations

import logging
import time

import httpx
from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, Field

from antigravity_local.config import get_config_dir, load_settings
from antigravity_local.services.comfyui_control import (
    get_comfyui_status,
    start_comfyui_server,
)
from antigravity_local.services.discovery import discover_models
from antigravity_local.services.lmstudio_control import (
    get_lmstudio_status,
    get_ollama_status,
    list_lms_models,
    load_lms_model,
    pull_ollama_model,
    start_lmstudio_server,
    start_ollama_server,
    unload_lms_model,
)

router = APIRouter(prefix="/api/models", tags=["models"])
logger = logging.getLogger(__name__)


class LmsModelRequest(BaseModel):
    """Request body for loading a specific LM Studio model."""

    model_id: str = Field(min_length=1)


class LmsUnloadRequest(BaseModel):
    """Request body for unloading a specific LM Studio model (or all if omitted)."""

    model_id: str | None = Field(default=None)


class OllamaPullRequest(BaseModel):
    """Request body for pulling an Ollama model from the registry."""

    model: str = Field(min_length=1)


_MODELS_CACHE_TTL_SECONDS = 20.0
_models_cache: tuple[tuple[str, str, int], float, dict] | None = None


def invalidate_models_cache() -> None:
    """Clear the cached `/api/models` discovery payload."""
    global _models_cache
    _models_cache = None


async def _get_models_payload(*, force_refresh: bool = False) -> dict:
    global _models_cache
    settings = load_settings()
    cache_key = (
        str(get_config_dir()),
        settings.model_dump_json(),
        id(discover_models),
    )
    now = time.monotonic()
    if (
        not force_refresh
        and _models_cache is not None
        and _models_cache[0] == cache_key
        and (now - _models_cache[1]) < _MODELS_CACHE_TTL_SECONDS
    ):
        return _models_cache[2]

    models, providers = await discover_models(settings)
    payload = {
        "models": [m.model_dump() for m in models],
        "providers": [p.model_dump() for p in providers],
        "local_only_lock": settings.local_only_lock,
    }
    _models_cache = (cache_key, time.monotonic(), payload)
    return payload


@router.get("")
async def list_models() -> dict:
    """Return discovered models and provider statuses."""
    return await _get_models_payload(force_refresh=False)


@router.post("/refresh")
async def refresh_models() -> dict:
    """Re-probe configured providers and return updated models."""
    return await _get_models_payload(force_refresh=True)


@router.get("/lmstudio/status")
async def lmstudio_status() -> dict:
    """Check whether LM Studio is online and whether it can be auto-started."""
    return await get_lmstudio_status(load_settings())


@router.post("/lmstudio/start")
async def lmstudio_start() -> dict:
    """Attempt to start the local LM Studio server."""
    res = await start_lmstudio_server(load_settings())
    invalidate_models_cache()
    return res


@router.get("/lmstudio/models")
async def lmstudio_models() -> dict:
    """List downloaded and loaded LM Studio models via `lms ls --json`."""
    return await list_lms_models()


@router.post("/lmstudio/load")
async def lmstudio_load(payload: LmsModelRequest) -> dict:
    """Load an LM Studio model into memory via `lms load`."""
    try:
        res = await load_lms_model(payload.model_id, load_settings())
        invalidate_models_cache()
        return res
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc


@router.post("/lmstudio/unload")
async def lmstudio_unload(payload: LmsUnloadRequest) -> dict:
    """Unload an LM Studio model (or all models) via `lms unload`."""
    res = await unload_lms_model(payload.model_id, load_settings())
    invalidate_models_cache()
    return res


@router.get("/ollama/status")
async def ollama_status() -> dict:
    """Check whether Ollama is online and whether it can be auto-started."""
    return await get_ollama_status(load_settings())


@router.post("/ollama/start")
async def ollama_start() -> dict:
    """Attempt to start the local Ollama server."""
    res = await start_ollama_server(load_settings())
    invalidate_models_cache()
    return res


@router.get("/comfyui/status")
async def comfyui_status() -> dict:
    """Check whether local ComfyUI is online and whether it can be auto-started."""
    return await get_comfyui_status(load_settings())


@router.post("/comfyui/start")
async def comfyui_start() -> dict:
    """Attempt to start the local ComfyUI server."""
    return await start_comfyui_server(load_settings())


@router.post("/ollama/pull")
async def ollama_pull(payload: OllamaPullRequest) -> dict:
    """Pull an Ollama model from the registry (blocked while Local-Only Lock is on)."""
    try:
        res = await pull_ollama_model(payload.model, load_settings())
        invalidate_models_cache()
        return res
    except PermissionError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=str(exc),
        ) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc
    except (httpx.HTTPError, OSError, RuntimeError) as exc:
        logger.warning("Ollama pull failed for %s: %s", payload.model, exc)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Ollama pull failed: {exc}",
        ) from exc
