"""Unit tests for Hybrid Orchestration Mode model selection & privacy validation."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from antigravity_local.app import create_app
from antigravity_local.config import AppSettings, save_settings
from antigravity_local.services.agent_manager import (
    AgentManager,
    OrchestrationConfig,
    OrchestrationRoleConfig,
)
from antigravity_local.services.discovery import ModelInfo, ProviderStatus


def _mock_discover(monkeypatch: pytest.MonkeyPatch) -> None:
    async def fake_discover(settings: Any) -> tuple[list[ModelInfo], list[ProviderStatus]]:
        return (
            [
                ModelInfo(
                    id="qwen2.5-coder-7b",
                    display_name="qwen2.5-coder-7b",
                    provider="lmstudio",
                    base_url="http://localhost:1234/v1",
                    is_local=True,
                ),
                ModelInfo(
                    id="gemma4:26b",
                    display_name="gemma4:26b",
                    provider="ollama",
                    base_url="http://localhost:11434/v1",
                    is_local=True,
                ),
            ],
            [
                ProviderStatus(provider="lmstudio", online=True, base_url="http://localhost:1234/v1"),
                ProviderStatus(provider="ollama", online=True, base_url="http://localhost:11434/v1"),
            ],
        )

    monkeypatch.setattr("antigravity_local.api.chat.discover_models", fake_discover)


def test_orchestration_prompts_for_models_when_roles_missing(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv("ANTIGRAVITY_LOCAL_CONFIG_DIR", str(tmp_path))
    save_settings(AppSettings(local_only_lock=True))
    _mock_discover(monkeypatch)

    client = TestClient(create_app())

    resp = client.post(
        "/api/chat/orchestration/validate",
        json={"enabled": True, "roles": []},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "model_selection_required"
    assert data["missing_roles"] == ["planner", "executor"]
    assert len(data["available_models"]) == 2
    assert data["local_only_lock"] is True

    # Also verify /api/chat/stream gates on missing role models before executing
    incomplete_stream = client.post(
        "/api/chat/stream",
        json={
            "session_id": "orch-2",
            "message": "Build a feature",
            "orchestration": {
                "enabled": True,
                "roles": [
                    {"role": "planner", "model": "qwen2.5-coder-7b", "provider": "lmstudio"},
                    {"role": "executor"},
                ],
            },
        },
    )
    assert incomplete_stream.status_code == 200
    assert incomplete_stream.json()["status"] == "model_selection_required"
    assert incomplete_stream.json()["missing_roles"] == ["executor"]


def test_orchestration_hybrid_local_and_google_respects_privacy_lock(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv("ANTIGRAVITY_LOCAL_CONFIG_DIR", str(tmp_path))
    _mock_discover(monkeypatch)

    hybrid_payload = {
        "enabled": True,
        "roles": [
            {"role": "planner", "model": "gemini-2.5-pro", "provider": "gemini"},
            {"role": "executor", "model": "qwen2.5-coder-7b", "provider": "lmstudio"},
        ],
    }

    # Blocked when Local-Only Lock is ON
    save_settings(AppSettings(local_only_lock=True))
    client = TestClient(create_app())
    blocked = client.post("/api/chat/orchestration/validate", json=hybrid_payload)
    assert blocked.status_code == 403

    # Allowed and classified as 'hybrid' when Local-Only Lock is OFF
    save_settings(AppSettings(local_only_lock=False))
    allowed = client.post("/api/chat/orchestration/validate", json=hybrid_payload)
    assert allowed.status_code == 200
    data = allowed.json()
    assert data["status"] == "ready"
    assert data["privacy_mode"] == "hybrid"


def test_orchestration_all_local_allowed_when_locked(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv("ANTIGRAVITY_LOCAL_CONFIG_DIR", str(tmp_path))
    save_settings(AppSettings(local_only_lock=True))

    client = TestClient(create_app())
    resp = client.post(
        "/api/chat/orchestration/validate",
        json={
            "enabled": True,
            "roles": [
                {"role": "planner", "model": "gemma4:26b", "provider": "ollama"},
                {"role": "executor", "model": "qwen2.5-coder-7b", "provider": "lmstudio"},
            ],
        },
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "ready"
    assert data["privacy_mode"] == "local"


def _make_fake_agent_cls(behavior):
    """Build a FakeAgent class whose chat(prompt) delegates to *behavior(config, prompt)*."""

    class FakeResponse:
        def __init__(self, chunks: list[str]) -> None:
            self._chunks = chunks

        def __aiter__(self) -> AsyncIterator[str]:
            async def _gen() -> AsyncIterator[str]:
                for c in self._chunks:
                    yield c

            return _gen()

    class FakeAgent:
        def __init__(self, config: Any) -> None:
            self.config = config

        async def __aenter__(self) -> "FakeAgent":
            return self

        async def __aexit__(self, *args: Any) -> None:
            return None

        async def chat(self, prompt: str) -> FakeResponse:
            chunks = await behavior(self.config, prompt)
            return FakeResponse(chunks)

    return FakeAgent


@pytest.mark.asyncio
async def test_plan_approval_gate_approve_and_edit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    manager = AgentManager()
    settings = AppSettings(local_only_lock=True)
    seen_prompts: list[tuple[str, str]] = []

    async def behavior(config: Any, prompt: str) -> list[str]:
        seen_prompts.append((config.model, prompt))
        if config.model == "planner-m":
            return ["1. Draft step"]
        return ["Executed!"]

    monkeypatch.setattr(
        "antigravity_local.services.agent_manager.Agent",
        _make_fake_agent_cls(behavior),
    )

    orch = OrchestrationConfig(
        enabled=True,
        plan_approval_gate=True,
        roles=[
            OrchestrationRoleConfig(
                role="planner",
                model="planner-m",
                provider="lmstudio",
                base_url="http://localhost:1234/v1",
            ),
            OrchestrationRoleConfig(
                role="executor",
                model="executor-m",
                provider="lmstudio",
                base_url="http://localhost:1234/v1",
            ),
        ],
    )

    events: list[dict[str, Any]] = []
    async for ev in manager.stream_orchestration(
        session_id="plan-edit-1",
        message="Build X",
        orchestration=orch,
        settings=settings,
    ):
        events.append(ev)
        if ev["event"] == "plan_approval_required":
            assert ev["data"]["role"] == "planner"
            assert ev["data"]["next_role"] == "executor"
            assert ev["data"]["plan"] == "1. Draft step"
            assert (
                manager.resolve_plan_approval(
                    ev["data"]["approval_id"],
                    approved=True,
                    edited_plan="1. Edited step",
                )
                is True
            )

    names = [e["event"] for e in events]
    assert "plan_approval_required" in names
    resolved = next(e for e in events if e["event"] == "plan_approval_resolved")
    assert resolved["data"]["approved"] is True
    assert resolved["data"]["edited"] is True
    assert "done" in names
    assert len(seen_prompts) == 2
    assert "1. Edited step" in seen_prompts[1][1]
    assert "1. Draft step" not in seen_prompts[1][1]


@pytest.mark.asyncio
async def test_plan_approval_gate_reject_stops_before_executor(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    manager = AgentManager()
    settings = AppSettings(local_only_lock=True)
    called_models: list[str] = []

    async def behavior(config: Any, prompt: str) -> list[str]:
        called_models.append(config.model)
        return ["Draft plan"]

    monkeypatch.setattr(
        "antigravity_local.services.agent_manager.Agent",
        _make_fake_agent_cls(behavior),
    )

    orch = OrchestrationConfig(
        enabled=True,
        plan_approval_gate=True,
        roles=[
            OrchestrationRoleConfig(
                role="planner",
                model="planner-m",
                provider="lmstudio",
                base_url="http://localhost:1234/v1",
            ),
            OrchestrationRoleConfig(
                role="executor",
                model="executor-m",
                provider="lmstudio",
                base_url="http://localhost:1234/v1",
            ),
        ],
    )

    events: list[dict[str, Any]] = []
    async for ev in manager.stream_orchestration(
        session_id="plan-reject-1",
        message="Build X",
        orchestration=orch,
        settings=settings,
    ):
        events.append(ev)
        if ev["event"] == "plan_approval_required":
            assert (
                manager.resolve_plan_approval(
                    ev["data"]["approval_id"],
                    approved=False,
                )
                is True
            )

    assert called_models == ["planner-m"]
    resolved = next(e for e in events if e["event"] == "plan_approval_resolved")
    assert resolved["data"]["approved"] is False
    assert any(e["event"] == "stopped" for e in events)
    assert not any(e["event"] == "done" for e in events)


@pytest.mark.asyncio
async def test_stop_while_awaiting_plan_approval_cleans_up(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    manager = AgentManager()
    settings = AppSettings(local_only_lock=True)

    async def behavior(config: Any, prompt: str) -> list[str]:
        return ["Plan text"]

    monkeypatch.setattr(
        "antigravity_local.services.agent_manager.Agent",
        _make_fake_agent_cls(behavior),
    )

    orch = OrchestrationConfig(
        enabled=True,
        plan_approval_gate=True,
        roles=[
            OrchestrationRoleConfig(
                role="planner",
                model="planner-m",
                provider="lmstudio",
                base_url="http://localhost:1234/v1",
            ),
            OrchestrationRoleConfig(
                role="executor",
                model="executor-m",
                provider="lmstudio",
                base_url="http://localhost:1234/v1",
            ),
        ],
    )

    events: list[dict[str, Any]] = []

    async def _run() -> None:
        async for ev in manager.stream_orchestration(
            session_id="plan-stop-1",
            message="Build X",
            orchestration=orch,
            settings=settings,
        ):
            events.append(ev)
            if ev["event"] == "plan_approval_required":
                assert manager.stop("plan-stop-1") is True

    await asyncio.wait_for(_run(), timeout=5.0)

    assert manager._pending_plan_approvals == {}
    assert any(e["event"] == "stopped" for e in events)


@pytest.mark.asyncio
async def test_custom_three_role_pipeline_and_system_prompts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    manager = AgentManager()
    settings = AppSettings(local_only_lock=True)
    recorded: list[tuple[str, Any]] = []

    async def behavior(config: Any, prompt: str) -> list[str]:
        recorded.append((config.model, config.system_instructions))
        return [f"out-{config.model}"]

    monkeypatch.setattr(
        "antigravity_local.services.agent_manager.Agent",
        _make_fake_agent_cls(behavior),
    )

    orch = OrchestrationConfig(
        enabled=True,
        plan_approval_gate=False,
        roles=[
            OrchestrationRoleConfig(
                role="planner",
                model="m1",
                provider="lmstudio",
                system_prompt="Plan carefully",
            ),
            OrchestrationRoleConfig(
                role="coder",
                model="m2",
                provider="lmstudio",
                system_prompt="Code cleanly",
            ),
            OrchestrationRoleConfig(
                role="reviewer",
                model="m3",
                provider="lmstudio",
                system_prompt="Review thoroughly",
            ),
        ],
    )

    events = [
        ev
        async for ev in manager.stream_orchestration(
            session_id="three-role-1",
            message="Implement Y",
            orchestration=orch,
            settings=settings,
        )
    ]

    assert any(e["event"] == "done" for e in events)
    assert recorded == [
        ("m1", "Plan carefully"),
        ("m2", "Code cleanly"),
        ("m3", "Review thoroughly"),
    ]


@pytest.mark.asyncio
async def test_orchestration_auto_retry_and_fallback_on_timeout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    manager = AgentManager()
    settings = AppSettings(local_only_lock=True)
    attempts: list[str] = []

    async def behavior(config: Any, prompt: str) -> list[str]:
        attempts.append(config.model)
        if config.model == "primary-m":
            await asyncio.sleep(0.2)
            return ["too late"]
        return ["fallback-ok"]

    monkeypatch.setattr(
        "antigravity_local.services.agent_manager.Agent",
        _make_fake_agent_cls(behavior),
    )

    orch = OrchestrationConfig(
        enabled=True,
        auto_fallback=True,
        default_timeout_seconds=0.05,
        default_max_retries=1,
        roles=[
            OrchestrationRoleConfig(
                role="executor",
                model="primary-m",
                provider="lmstudio",
                fallback_model="backup-m",
                fallback_provider="ollama",
            )
        ],
    )

    events = [
        ev
        async for ev in manager.stream_orchestration(
            session_id="retry-fb-1",
            message="Run",
            orchestration=orch,
            settings=settings,
        )
    ]

    assert attempts == ["primary-m", "primary-m", "backup-m"]
    assert len([e for e in events if e["event"] == "role_retry"]) == 1
    fb = next(e for e in events if e["event"] == "role_fallback")
    assert fb["data"]["from_model"] == "primary-m"
    assert fb["data"]["to_model"] == "backup-m"
    assert any(e["event"] == "done" for e in events)


def test_orchestration_fallback_privacy_lock(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv("ANTIGRAVITY_LOCAL_CONFIG_DIR", str(tmp_path))

    payload = {
        "enabled": True,
        "roles": [
            {
                "role": "executor",
                "model": "qwen2.5-coder-7b",
                "provider": "lmstudio",
                "fallback_model": "gemini-2.5-pro",
                "fallback_provider": "gemini",
            }
        ],
    }

    save_settings(AppSettings(local_only_lock=True))
    client = TestClient(create_app())
    assert client.post("/api/chat/orchestration/validate", json=payload).status_code == 403

    save_settings(AppSettings(local_only_lock=False))
    resp = client.post("/api/chat/orchestration/validate", json=payload)
    assert resp.status_code == 200
    assert resp.json()["privacy_mode"] == "hybrid"


@pytest.mark.asyncio
async def test_orchestration_interactive_recovery_retry_with_override_and_abort(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    manager = AgentManager()
    settings = AppSettings(local_only_lock=True)

    async def behavior(config: Any, prompt: str) -> list[str]:
        if config.model == "bad-m":
            raise RuntimeError("tool call failed")
        return ["recovered!"]

    monkeypatch.setattr(
        "antigravity_local.services.agent_manager.Agent",
        _make_fake_agent_cls(behavior),
    )

    orch = OrchestrationConfig(
        enabled=True,
        auto_fallback=False,
        default_max_retries=0,
        interactive_recovery=True,
        roles=[
            OrchestrationRoleConfig(
                role="coder",
                model="bad-m",
                provider="lmstudio",
            )
        ],
    )

    # 1. Retry with override model
    events: list[dict[str, Any]] = []
    async for ev in manager.stream_orchestration(
        session_id="rec-retry",
        message="Fix bug",
        orchestration=orch,
        settings=settings,
    ):
        events.append(ev)
        if ev["event"] == "role_error_recovery_required":
            assert (
                manager.resolve_role_recovery(
                    ev["data"]["recovery_id"],
                    action="retry",
                    model="good-m",
                    provider="lmstudio",
                )
                is True
            )

    assert any(e["event"] == "done" for e in events)
    assert any("recovered!" in e["data"].get("text", "") for e in events if e["event"] == "token")

    # 2. Abort on error
    abort_events: list[dict[str, Any]] = []
    async for ev in manager.stream_orchestration(
        session_id="rec-abort",
        message="Fix bug",
        orchestration=orch,
        settings=settings,
    ):
        abort_events.append(ev)
        if ev["event"] == "role_error_recovery_required":
            assert (
                manager.resolve_role_recovery(
                    ev["data"]["recovery_id"],
                    action="abort",
                )
                is True
            )

    assert any(e["event"] == "stopped" for e in abort_events)
    assert not any(e["event"] == "done" for e in abort_events)


def test_orchestration_presets_crud_and_recovery_privacy(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv("ANTIGRAVITY_LOCAL_CONFIG_DIR", str(tmp_path))
    save_settings(AppSettings(local_only_lock=True))
    client = TestClient(create_app())

    # List built-in presets
    list_resp = client.get("/api/chat/orchestration/presets")
    assert list_resp.status_code == 200
    presets = list_resp.json()["presets"]
    assert len(presets) >= 3
    assert any(p["id"] == "builtin-plan-execute" and p["builtin"] is True for p in presets)

    # Save a user preset
    save_resp = client.post(
        "/api/chat/orchestration/presets",
        json={
            "name": "My 3-Step Pipeline",
            "plan_approval_gate": True,
            "roles": [
                {"role": "planner", "system_prompt": "Plan"},
                {"role": "coder", "system_prompt": "Code"},
                {"role": "reviewer", "system_prompt": "Review"},
            ],
        },
    )
    assert save_resp.status_code == 200
    saved = save_resp.json()
    assert saved["builtin"] is False
    preset_id = saved["id"]

    # Update same preset
    upd_resp = client.post(
        "/api/chat/orchestration/presets",
        json={
            "id": preset_id,
            "name": "My Updated Pipeline",
            "plan_approval_gate": False,
            "roles": [{"role": "planner"}],
        },
    )
    assert upd_resp.status_code == 200
    assert upd_resp.json()["name"] == "My Updated Pipeline"

    # Reject deleting built-in preset
    del_builtin = client.delete("/api/chat/orchestration/presets/builtin-plan-execute")
    assert del_builtin.status_code == 400

    # Delete user preset
    del_user = client.delete(f"/api/chat/orchestration/presets/{preset_id}")
    assert del_user.status_code == 200
    assert del_user.json() == {"deleted": True, "id": preset_id}

    # Recovery endpoint enforces privacy lock and 404s on unknown ID
    blocked_rec = client.post(
        "/api/chat/orchestration/recover",
        json={
            "recovery_id": "unknown-id",
            "action": "retry",
            "model": "gemini-2.5-pro",
            "provider": "gemini",
        },
    )
    assert blocked_rec.status_code == 403

    missing_rec = client.post(
        "/api/chat/orchestration/recover",
        json={"recovery_id": "unknown-id", "action": "abort"},
    )
    assert missing_rec.status_code == 404


def test_plan_approval_endpoint_and_404(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv("ANTIGRAVITY_LOCAL_CONFIG_DIR", str(tmp_path))

    def fake_resolve(
        approval_id: str,
        *,
        approved: bool,
        edited_plan: str | None = None,
    ) -> bool:
        return approval_id == "plan-ok"

    monkeypatch.setattr(
        "antigravity_local.api.chat.agent_manager.resolve_plan_approval",
        fake_resolve,
    )

    client = TestClient(create_app())
    ok = client.post(
        "/api/chat/orchestration/plan-approval",
        json={"approval_id": "plan-ok", "approved": True, "edited_plan": "Updated"},
    )
    assert ok.status_code == 200
    assert ok.json() == {"resolved": True, "approval_id": "plan-ok", "approved": True}

    missing = client.post(
        "/api/chat/orchestration/plan-approval",
        json={"approval_id": "missing", "approved": False},
    )
    assert missing.status_code == 404
