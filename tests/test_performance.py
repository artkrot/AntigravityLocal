"""Performance & caching regression tests."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from antigravity_local.app import create_app
from antigravity_local.config import AppSettings
from antigravity_local.services.discovery import ModelInfo, ProviderStatus, discover_models
from antigravity_local.services.session_store import (
    ChatMessage,
    append_message,
    create_session,
    delete_session,
    list_sessions,
)


def test_workspace_routes_not_duplicated() -> None:
    from antigravity_local.api import workspace

    route_keys = [
        (getattr(route, "path", None), tuple(sorted(getattr(route, "methods", None) or ())))
        for route in workspace.router.routes
    ]
    assert len(route_keys) == len(set(route_keys))
    assert route_keys.count(("/api/workspace/media", ("GET",))) == 1
    assert route_keys.count(("/api/workspace/bundles", ("GET",))) == 1
    assert route_keys.count(("/api/workspace/bundles", ("POST",))) == 1
    assert route_keys.count(("/api/workspace/bundles/{bundle_id}", ("DELETE",))) == 1


@pytest.mark.asyncio
async def test_ollama_connect_error_skips_redundant_tags_probe() -> None:
    seen_urls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_urls.append(str(request.url))
        raise httpx.ConnectError("Connection refused", request=request)

    settings = AppSettings()
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        models, statuses = await discover_models(settings, client=client)

    assert models == []
    assert seen_urls.count("http://localhost:11434/v1/models") == 1
    assert "http://localhost:11434/api/tags" not in seen_urls
    status_map = {s.provider: s for s in statuses}
    assert status_map["ollama"].online is False


def test_models_endpoint_caches_within_ttl_and_invalidates(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv("ANTIGRAVITY_LOCAL_CONFIG_DIR", str(tmp_path))

    calls = 0

    async def fake_discover(settings: Any) -> tuple[list[ModelInfo], list[ProviderStatus]]:
        nonlocal calls
        calls += 1
        return (
            [
                ModelInfo(
                    id=f"model-{calls}",
                    display_name=f"model-{calls}",
                    provider="lmstudio",
                    base_url="http://localhost:1234/v1",
                    is_local=True,
                )
            ],
            [ProviderStatus(provider="lmstudio", online=True, base_url="http://localhost:1234/v1")],
        )

    monkeypatch.setattr("antigravity_local.api.models.discover_models", fake_discover)

    client = TestClient(create_app())

    r1 = client.get("/api/models")
    assert r1.status_code == 200
    assert r1.json()["models"][0]["id"] == "model-1"
    assert calls == 1

    # Second GET hits cache
    r2 = client.get("/api/models")
    assert r2.status_code == 200
    assert r2.json()["models"][0]["id"] == "model-1"
    assert calls == 1

    # POST /api/models/refresh bypasses cache
    r3 = client.post("/api/models/refresh")
    assert r3.status_code == 200
    assert r3.json()["models"][0]["id"] == "model-2"
    assert calls == 2

    # PUT /api/settings invalidates cache
    settings_payload = client.get("/api/settings").json()
    settings_payload["port"] = 8766
    put_resp = client.put("/api/settings", json=settings_payload)
    assert put_resp.status_code == 200

    r4 = client.get("/api/models")
    assert r4.status_code == 200
    assert r4.json()["models"][0]["id"] == "model-3"
    assert calls == 3


def test_list_sessions_uses_summary_cache_and_reflects_edits_and_deletes(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv("ANTIGRAVITY_LOCAL_CONFIG_DIR", str(tmp_path))

    s1 = create_session(title="Cached Session")
    append_message(s1.id, ChatMessage(role="user", content="alpha beta"))

    first = list_sessions()
    assert len(first) == 1
    assert first[0].message_count == 1

    # Subsequent list_sessions() should not need to parse JSON again
    import antigravity_local.services.session_store as store

    orig_loads = store.json.loads

    def fail_loads(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("json.loads should not be called for unchanged cached session")

    monkeypatch.setattr(store.json, "loads", fail_loads)
    cached_all = list_sessions()
    cached_search = list_sessions("beta")
    assert len(cached_all) == 1
    assert len(cached_search) == 1
    assert list_sessions("nonexistent") == []

    monkeypatch.setattr(store.json, "loads", orig_loads)

    # Appending updates the cache entry immediately
    append_message(s1.id, ChatMessage(role="assistant", content="gamma delta"))
    updated = list_sessions("delta")
    assert len(updated) == 1
    assert updated[0].message_count == 2

    # Deleting evicts the entry immediately
    assert delete_session(s1.id) is True
    assert list_sessions() == []
