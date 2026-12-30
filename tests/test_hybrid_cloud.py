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
from antigravity_local.services.discovery import (
    ModelInfo,
    ProviderStatus,
    _parse_agy_models_output,
    discover_models,
)


def test_parse_agy_models_output() -> None:
    sample = (
        "Fetching available models...\n"
        "gemini-4-neon-high\tGemini Neon (High)\n"
        "gemini-4-neon-low\tGemini Neon (Low)\n"
        "claude-opus-5-5-medium\tClaude Opus 5.5 (Medium)\n"
    )
    parsed = _parse_agy_models_output(sample)
    assert len(parsed) == 3
    assert parsed[0].id == "gemini-4-neon-high"
    assert parsed[0].display_name == "Gemini Neon (High)"
    assert parsed[0].provider == "agy"
    assert parsed[0].is_local is False


@pytest.mark.asyncio
async def test_discover_hides_cloud_when_locked_and_exposes_when_unlocked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("offline", request=request)

    async def fake_probe_agy() -> tuple[list[ModelInfo], ProviderStatus]:
        return (
            [
                ModelInfo(
                    id="gemini-4-neon-high",
                    display_name="Gemini Neon (High)",
                    provider="agy",
                    base_url=None,
                    is_local=False,
                )
            ],
            ProviderStatus(provider="agy", online=True),
        )

    monkeypatch.setattr("antigravity_local.services.discovery._probe_agy", fake_probe_agy)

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
    assert any(m.id == "gemini-4-neon-high" and m.display_name == "Gemini Neon (High)" for m in models_unlocked)
    assert all(not m.is_local for m in models_unlocked)
    assert any(s.provider == "gemini" and s.online for s in statuses)
    assert any(s.provider == "agy" and s.online for s in statuses)


@pytest.mark.asyncio
async def test_agy_stream_chat_executes_cli(monkeypatch: pytest.MonkeyPatch) -> None:
    class FakeStdout:
        def __init__(self) -> None:
            self._chunks = [b"Hello from ", b"agy!", b""]

        async def read(self, n: int) -> bytes:
            return self._chunks.pop(0)

    class FakeStderr:
        async def read(self) -> bytes:
            return b""

    class FakeProc:
        def __init__(self) -> None:
            self.stdout = FakeStdout()
            self.stderr = FakeStderr()
            self.returncode = 0

        async def wait(self) -> int:
            return 0

    async def fake_exec(*args: Any, **kwargs: Any) -> FakeProc:
        assert "-p" in args
        assert "--model" in args
        assert "gemini-4-neon-low" in args
        return FakeProc()

    monkeypatch.setattr("antigravity_local.services.agent_manager.shutil.which", lambda cmd: "C:\\bin\\agy.exe")
    monkeypatch.setattr("antigravity_local.services.agent_manager.asyncio.create_subprocess_exec", fake_exec)

    manager = AgentManager()
    settings = AppSettings(local_only_lock=False)
    events = [
        ev
        async for ev in manager.stream_chat(
            session_id="agy-test",
            message="Hi",
            model="gemini-4-neon-low",
            provider="agy",
            base_url=None,
            settings=settings,
        )
    ]
    tokens = "".join(e["data"]["text"] for e in events if e["event"] == "token")
    assert tokens == "Hello from agy!"
    assert events[-1]["event"] == "done"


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
