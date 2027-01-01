"""Async model discovery for local OpenAI-compatible servers."""

from __future__ import annotations

import asyncio
import logging
import shutil
from pathlib import Path
from typing import Any
from urllib.parse import urlparse, urlunparse

import httpx
from pydantic import BaseModel

from antigravity_local.config import (
    AppSettings,
    CustomEndpoint,
    is_loopback_url,
    resolve_gemini_api_key,
)

DISCOVERY_TIMEOUT_SECONDS = 1.5
GEMINI_DISCOVERY_TIMEOUT_SECONDS = 3.0
GEMINI_MODELS_URL = "https://generativelanguage.googleapis.com/v1beta/models"
logger = logging.getLogger(__name__)


class ModelInfo(BaseModel):
    """Normalized model descriptor returned to clients."""

    id: str
    display_name: str
    provider: str
    base_url: str | None = None
    is_local: bool = True
    context_window: int | None = None
    provider_label: str | None = None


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


def _parse_openai_models(
    payload: dict,
    provider: str,
    base_url: str,
    *,
    provider_label: str | None = None,
) -> list[ModelInfo]:
    """Parse an OpenAI-compatible `/v1/models` JSON response."""
    models: list[ModelInfo] = []
    for item in payload.get("data", []):
        model_id = item.get("id")
        if not model_id:
            continue
        ctx_raw = (
            item.get("context_length")
            or item.get("max_context_length")
            or item.get("context_window")
        )
        ctx_val = int(ctx_raw) if isinstance(ctx_raw, int) and ctx_raw > 0 else None
        models.append(
            ModelInfo(
                id=model_id,
                display_name=model_id,
                provider=provider,
                base_url=base_url,
                is_local=is_loopback_url(base_url),
                context_window=ctx_val,
                provider_label=provider_label,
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
    except (httpx.HTTPError, ValueError, OSError, TimeoutError) as exc:
        logger.debug("LM Studio probe failed at %s: %s", base_url, exc)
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
    except (httpx.ConnectError, httpx.TimeoutException) as conn_exc:
        return [], ProviderStatus(
            provider="ollama",
            online=False,
            base_url=base_url,
            error=str(conn_exc),
        )
    except (httpx.HTTPError, ValueError, OSError, TimeoutError) as first_exc:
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
        except (httpx.HTTPError, ValueError, OSError, TimeoutError) as tags_exc:
            logger.debug("Ollama /api/tags fallback failed at %s: %s", root_url, tags_exc)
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
    except (OSError, TimeoutError, ValueError) as exc:
        logger.debug("agy models probe failed: %s", exc)
        return [], ProviderStatus(provider="agy", online=False, error=str(exc))


async def _probe_custom_endpoint(
    client: httpx.AsyncClient,
    endpoint: CustomEndpoint,
    settings: AppSettings,
) -> tuple[list[ModelInfo], ProviderStatus]:
    """Probe a user-configured OpenAI-compatible endpoint (llama.cpp, vLLM, LAN)."""
    provider_id = f"custom:{endpoint.id}"
    base_url = endpoint.base_url.rstrip("/")
    if settings.local_only_lock and not is_loopback_url(base_url):
        return [], ProviderStatus(
            provider=provider_id,
            online=False,
            base_url=base_url,
            error="Blocked by Local-Only Lock (non-loopback URL)",
        )
    headers: dict[str, str] = {}
    if endpoint.api_key and endpoint.api_key.strip():
        headers["Authorization"] = f"Bearer {endpoint.api_key.strip()}"
    try:
        resp = await client.get(
            f"{base_url}/models",
            headers=headers,
            timeout=DISCOVERY_TIMEOUT_SECONDS,
        )
        resp.raise_for_status()
        models = _parse_openai_models(
            resp.json(),
            provider_id,
            base_url,
            provider_label=endpoint.name,
        )
        return models, ProviderStatus(
            provider=provider_id,
            online=True,
            base_url=base_url,
        )
    except (httpx.HTTPError, ValueError, OSError, TimeoutError) as exc:
        logger.debug("Custom endpoint probe failed for %s: %s", base_url, exc)
        return [], ProviderStatus(
            provider=provider_id,
            online=False,
            base_url=base_url,
            error=str(exc),
        )


def _probe_litert(settings: AppSettings) -> tuple[list[ModelInfo], ProviderStatus | None]:
    """Discover locally configured LiteRT model files."""
    raw_paths = [p.strip() for p in settings.litert_model_paths if p and p.strip()]
    if not raw_paths:
        return [], None

    models: list[ModelInfo] = []
    missing: list[str] = []
    for raw in raw_paths:
        path = Path(raw).expanduser()
        if path.is_file():
            models.append(
                ModelInfo(
                    id=str(path),
                    display_name=path.name,
                    provider="litert",
                    base_url=None,
                    is_local=True,
                    provider_label="Local: LiteRT",
                )
            )
        else:
            missing.append(raw)

    error = (
        f"Missing LiteRT model file(s): {', '.join(missing)}"
        if missing and not models
        else None
    )
    return models, ProviderStatus(
        provider="litert",
        online=bool(models),
        base_url=None,
        error=error,
    )


def _default_gemini_models() -> list[ModelInfo]:
    return [
        ModelInfo(
            id="gemini-2.5-pro",
            display_name="Gemini 2.5 Pro",
            provider="gemini",
            base_url=None,
            is_local=False,
            context_window=1_048_576,
            provider_label="Cloud: Gemini API",
        ),
        ModelInfo(
            id="gemini-2.5-flash",
            display_name="Gemini 2.5 Flash",
            provider="gemini",
            base_url=None,
            is_local=False,
            context_window=1_048_576,
            provider_label="Cloud: Gemini API",
        ),
    ]


async def _probe_gemini(
    client: httpx.AsyncClient,
    settings: AppSettings,
) -> tuple[list[ModelInfo], ProviderStatus]:
    """Query Google's `/v1beta/models` endpoint when Local-Only Lock is off."""
    api_key = resolve_gemini_api_key(settings)
    if not api_key:
        return [], ProviderStatus(
            provider="gemini",
            online=False,
            error="GEMINI_API_KEY not configured",
        )
    try:
        resp = await client.get(
            GEMINI_MODELS_URL,
            headers={"x-goog-api-key": api_key},
            timeout=GEMINI_DISCOVERY_TIMEOUT_SECONDS,
        )
        resp.raise_for_status()
        payload = resp.json()
        models: list[ModelInfo] = []
        for item in payload.get("models", []):
            raw_name = str(item.get("name") or "")
            methods = item.get("supportedGenerationMethods") or []
            if "generateContent" not in methods:
                continue
            if "gemini" not in raw_name.lower():
                continue
            model_id = raw_name.removeprefix("models/").strip()
            if not model_id:
                continue
            display_name = str(item.get("displayName") or model_id).strip()
            ctx_limit = item.get("inputTokenLimit")
            ctx_val = (
                int(ctx_limit)
                if isinstance(ctx_limit, int) and ctx_limit > 0
                else None
            )
            models.append(
                ModelInfo(
                    id=model_id,
                    display_name=display_name,
                    provider="gemini",
                    base_url=None,
                    is_local=False,
                    context_window=ctx_val,
                    provider_label="Cloud: Gemini API",
                )
            )
        if models:
            return models, ProviderStatus(provider="gemini", online=True)
        return _default_gemini_models(), ProviderStatus(
            provider="gemini",
            online=True,
            error="No generateContent Gemini models returned; using defaults",
        )
    except (httpx.HTTPError, ValueError, OSError, TimeoutError) as exc:
        logger.warning("Gemini model discovery failed, using defaults: %s", exc)
        return _default_gemini_models(), ProviderStatus(
            provider="gemini",
            online=True,
            error=f"Fallback defaults ({exc})",
        )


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
        for ep in settings.custom_endpoints:
            if ep.enabled:
                tasks.append(_probe_custom_endpoint(client, ep, settings))
        if not settings.local_only_lock:
            tasks.append(_probe_agy())
            if resolve_gemini_api_key(settings):
                tasks.append(_probe_gemini(client, settings))
        results = await asyncio.gather(*tasks)
    finally:
        if owns_client:
            await client.aclose()

    models: list[ModelInfo] = []
    statuses: list[ProviderStatus] = []
    for provider_models, status in results:
        models.extend(provider_models)
        statuses.append(status)

    litert_models, litert_status = _probe_litert(settings)
    if litert_status is not None:
        models.extend(litert_models)
        statuses.append(litert_status)

    return models, statuses
