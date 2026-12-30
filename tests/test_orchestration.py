"""Unit tests for Hybrid Orchestration Mode model selection & privacy validation."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from antigravity_local.app import create_app
from antigravity_local.config import AppSettings, save_settings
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
