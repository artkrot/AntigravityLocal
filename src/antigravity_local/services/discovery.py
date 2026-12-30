"""Async model discovery for local OpenAI-compatible servers."""

from __future__ import annotations

import asyncio
import shutil
from typing import Any
from urllib.parse import urlparse, urlunparse

import httpx
from pydantic import BaseModel

from antigravity_local.config import AppSettings, is_loopback_url, resolve_gemini_api_key

DISCOVERY_TIMEOUT_SECONDS = 1.5


class ModelInfo(BaseModel):
    """Normalized model descriptor returned to clients."""

    id: str
    display_name: str
    provider: str
    base_url: str | None = None
    is_local: bool = True


class ProviderStatus(BaseModel):
    """Health/connectivity status for a model provider."""

    provider: str
    online: bool
    base_url: str | None = None
    error: str | None = None


def _ollama_root_url(ollama_v1_url: str) -> str:
    """Derive Ollama's root URL (e.g. http://localhost:11434) from its /v1 URL."""
    parsed = urlparse(ollama_v1_url.rstrip("/"))
    path = parsed.path
    if path.endswith("/v1"):
        path = path[:-3]
    return urlunparse((parsed.scheme, parsed.netloc, path.rstrip("/"), "", "", ""))


def _parse_openai_models(payload: dict, provider: str, base_url: str) -> list[ModelInfo]:
    """Parse an OpenAI-compatible `/v1/models` JSON response."""
    models: list[ModelInfo] = []
    for item in payload.get("data", []):
        model_id = item.get("id")
        if not model_id:
            continue
        models.append(
            ModelInfo(
                id=model_id,
                display_name=model_id,
                provider=provider,
                base_url=base_url,
                is_local=is_loopback_url(base_url),
            )
        )
    return models


async def _probe_lmstudio(
    client: httpx.AsyncClient,
    settings: AppSettings,
) -> tuple[list[ModelInfo], ProviderStatus]:
    base_url = settings.lmstudio_url.rstrip("/")
    if settings.local_only_lock and not is_loopback_url(base_url):
        return [], ProviderStatus(
            provider="lmstudio",
            online=False,
            base_url=base_url,
            error="Blocked by Local-Only Lock (non-loopback URL)",
        )
    try:
        resp = await client.get(f"{base_url}/models", timeout=DISCOVERY_TIMEOUT_SECONDS)
        resp.raise_for_status()
        models = _parse_openai_models(resp.json(), "lmstudio", base_url)
        return models, ProviderStatus(provider="lmstudio", online=True, base_url=base_url)
    except Exception as exc:
        return [], ProviderStatus(
            provider="lmstudio",
            online=False,
            base_url=base_url,
            error=str(exc),
        )


async def _probe_ollama(
    client: httpx.AsyncClient,
    settings: AppSettings,
) -> tuple[list[ModelInfo], ProviderStatus]:
    base_url = settings.ollama_url.rstrip("/")
    if settings.local_only_lock and not is_loopback_url(base_url):
        return [], ProviderStatus(
            provider="ollama",
            online=False,
            base_url=base_url,
            error="Blocked by Local-Only Lock (non-loopback URL)",
        )
    try:
        resp = await client.get(f"{base_url}/models", timeout=DISCOVERY_TIMEOUT_SECONDS)
        resp.raise_for_status()
        models = _parse_openai_models(resp.json(), "ollama", base_url)
        return models, ProviderStatus(provider="ollama", online=True, base_url=base_url)
    except Exception as first_exc:
        # Fallback to Ollama's native /api/tags endpoint
        root_url = _ollama_root_url(base_url)
        try:
            tags_resp = await client.get(f"{root_url}/api/tags", timeout=DISCOVERY_TIMEOUT_SECONDS)
            tags_resp.raise_for_status()
            payload = tags_resp.json()
            models = [
                ModelInfo(
                    id=item["name"],
                    display_name=item["name"],
                    provider="ollama",
                    base_url=base_url,
                    is_local=is_loopback_url(base_url),
                )
                for item in payload.get("models", [])
                if item.get("name")
            ]
            return models, ProviderStatus(provider="ollama", online=True, base_url=base_url)
        except Exception:
            return [], ProviderStatus(
                provider="ollama",
                online=False,
                base_url=base_url,
                error=str(first_exc),
            )


def _parse_agy_models_output(output: str) -> list[ModelInfo]:
    """Parse tab-separated `agy models` output into ModelInfo entries."""
    models: list[ModelInfo] = []
    for line in output.splitlines():
        if "\t" not in line:
            continue
        model_id, display_name = line.split("\t", 1)
        model_id = model_id.strip()
        display_name = display_name.strip() or model_id
        if not model_id:
            continue
        models.append(
            ModelInfo(
                id=model_id,
                display_name=display_name,
                provider="agy",
                base_url=None,
                is_local=False,
            )
        )
    return models


async def _probe_agy() -> tuple[list[ModelInfo], ProviderStatus]:
    """Query `agy models` subprocess for authenticated Google AI Pro models."""
    agy_exe = shutil.which("agy")
    if not agy_exe:
        return [], ProviderStatus(
            provider="agy",
            online=False,
            error="agy CLI not found on PATH",
        )
    try:
        proc = await asyncio.create_subprocess_exec(
            agy_exe,
            "models",
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout_bytes, stderr_bytes = await asyncio.wait_for(proc.communicate(), timeout=6.0)
        stdout_text = stdout_bytes.decode("utf-8", errors="replace")
        stderr_text = stderr_bytes.decode("utf-8", errors="replace").strip()
        models = _parse_agy_models_output(stdout_text)
        if models:
            return models, ProviderStatus(provider="agy", online=True)
        return [], ProviderStatus(
            provider="agy",
            online=False,
            error=stderr_text or "No models returned by agy models",
        )
    except Exception as exc:
        return [], ProviderStatus(provider="agy", online=False, error=str(exc))


async def discover_models(
    settings: AppSettings,
    client: httpx.AsyncClient | None = None,
) -> tuple[list[ModelInfo], list[ProviderStatus]]:
    """Concurrently probe configured local and optional cloud model providers."""
    owns_client = client is None
    if owns_client:
        client = httpx.AsyncClient()
    assert client is not None

    try:
        tasks: list[Any] = [
            _probe_lmstudio(client, settings),
            _probe_ollama(client, settings),
        ]
        if not settings.local_only_lock:
            tasks.append(_probe_agy())
        results = await asyncio.gather(*tasks)
    finally:
        if owns_client:
            await client.aclose()

    models: list[ModelInfo] = []
    statuses: list[ProviderStatus] = []
    for provider_models, status in results:
        models.extend(provider_models)
        statuses.append(status)

    if not settings.local_only_lock and resolve_gemini_api_key(settings):
        for model_id, label in (
            ("gemini-2.5-pro", "Gemini 2.5 Pro"),
            ("gemini-2.5-flash", "Gemini 2.5 Flash"),
        ):
            models.append(
                ModelInfo(
                    id=model_id,
                    display_name=label,
                    provider="gemini",
                    base_url=None,
                    is_local=False,
                )
            )
        statuses.append(ProviderStatus(provider="gemini", online=True))

    return models, statuses
