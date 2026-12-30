"""Unit tests for Milestone 4: optional Gemini cloud, agy CLI detection, and hybrid orchestration."""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from google.antigravity import LocalAgentConfig, LocalOpenAIAgentConfig

from antigravity_local.app import create_app
from antigravity_local.config import AppSettings, save_settings
from antigravity_local.services.agent_manager import AgentManager
from antigravity_local.services.discovery import discover_models


@pytest.mark.asyncio
async def test_discover_hides_cloud_when_locked_and_exposes_when_unlocked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("offline", request=request)

    monkeypatch.setattr("antigravity_local.services.discovery.shutil.which", lambda cmd: "C:\\bin\\agy.exe")

    locked = AppSettings(local_only_lock=True, gemini_api_key="test-key")
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        models_locked, _ = await discover_models(locked, client=client)
    assert models_locked == []

    unlocked = AppSettings(local_only_lock=False, gemini_api_key="test-key")
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        models_unlocked, statuses = await discover_models(unlocked, client=client)

    providers = {m.provider for m in models_unlocked}
    assert "gemini" in providers
    assert "agy" in providers
    assert all(not m.is_local for m in models_unlocked)
    assert any(s.provider == "gemini" and s.online for s in statuses)
    assert any(s.provider == "agy" and s.online for s in statuses)


def test_build_config_for_gemini_and_local() -> None:
    manager = AgentManager()
    settings = AppSettings(local_only_lock=False, gemini_api_key="AIza-test")

    gemini_cfg = manager._build_config("gemini-2.5-pro", "gemini", None, settings)
    assert isinstance(gemini_cfg, LocalAgentConfig)

    local_cfg = manager._build_config("qwen2.5", "lmstudio", "http://localhost:1234/v1", settings)
    assert isinstance(local_cfg, LocalOpenAIAgentConfig)


def test_hybrid_orchestration_stream_routing_and_lock(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv("ANTIGRAVITY_LOCAL_CONFIG_DIR", str(tmp_path))

    async def fake_stream_orchestration(**kwargs: Any) -> AsyncIterator[dict[str, Any]]:
        yield {"event": "token", "data": {"text": "[Planner — gemini:gemini-2.5-pro]\nPlan"}}
        yield {"event": "token", "data": {"text": "[Executor — lmstudio:qwen2.5]\nDone"}}
        yield {"event": "done", "data": {"session_id": kwargs["session_id"]}}

    monkeypatch.setattr(
        "antigravity_local.api.chat.agent_manager.stream_orchestration",
        fake_stream_orchestration,
    )

    payload = {
        "session_id": "hyb-1",
        "message": "Build a CLI",
        "orchestration": {
            "enabled": True,
            "roles": [
                {"role": "planner", "model": "gemini-2.5-pro", "provider": "gemini"},
                {"role": "executor", "model": "qwen2.5", "provider": "lmstudio"},
            ],
        },
    }

    # Blocked when locked
    save_settings(AppSettings(local_only_lock=True))
    client = TestClient(create_app())
    blocked = client.post("/api/chat/stream", json=payload)
    assert blocked.status_code == 403

    # Allowed and routed to stream_orchestration when unlocked
    save_settings(AppSettings(local_only_lock=False, gemini_api_key="AIza-test"))
    allowed = client.post("/api/chat/stream", json=payload)
    assert allowed.status_code == 200
    assert "gemini:gemini-2.5-pro" in allowed.text
    assert "lmstudio:qwen2.5" in allowed.text
