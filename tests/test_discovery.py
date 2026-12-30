"""Unit tests for local model discovery."""

from __future__ import annotations

import httpx
import pytest

from antigravity_local.config import AppSettings
from antigravity_local.services.discovery import discover_models


@pytest.mark.asyncio
async def test_discover_lmstudio_and_ollama_openai_endpoints() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url == httpx.URL("http://localhost:1234/v1/models"):
            return httpx.Response(
                200,
                json={"data": [{"id": "qwen2.5-coder-7b-instruct"}]},
            )
        if request.url == httpx.URL("http://localhost:11434/v1/models"):
            return httpx.Response(
                200,
                json={"data": [{"id": "gemma4:26b"}, {"id": "llama3.2:latest"}]},
            )
        return httpx.Response(404)

    settings = AppSettings()
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        models, statuses = await discover_models(settings, client=client)

    assert len(models) == 3
    assert [m.provider for m in models] == ["lmstudio", "ollama", "ollama"]
    assert all(m.is_local for m in models)
    assert {s.provider: s.online for s in statuses} == {"lmstudio": True, "ollama": True}


@pytest.mark.asyncio
async def test_discover_ollama_falls_back_to_api_tags() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url == httpx.URL("http://localhost:1234/v1/models"):
            raise httpx.ConnectError("Connection refused", request=request)
        if request.url == httpx.URL("http://localhost:11434/v1/models"):
            return httpx.Response(404)
        if request.url == httpx.URL("http://localhost:11434/api/tags"):
            return httpx.Response(
                200,
                json={"models": [{"name": "mistral:7b"}]},
            )
        return httpx.Response(404)

    settings = AppSettings()
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        models, statuses = await discover_models(settings, client=client)

    assert len(models) == 1
    assert models[0].id == "mistral:7b"
    assert models[0].provider == "ollama"
    status_map = {s.provider: s for s in statuses}
    assert status_map["lmstudio"].online is False
    assert status_map["ollama"].online is True


@pytest.mark.asyncio
async def test_discover_skips_non_loopback_when_locked() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError(f"Unexpected network call to {request.url}")

    settings = AppSettings(
        lmstudio_url="http://192.168.1.50:1234/v1",
        ollama_url="https://remote-ollama.example.com/v1",
        local_only_lock=True,
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        models, statuses = await discover_models(settings, client=client)

    assert models == []
    assert all(not s.online for s in statuses)
    assert all("Local-Only Lock" in (s.error or "") for s in statuses)
