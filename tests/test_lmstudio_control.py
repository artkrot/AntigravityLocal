"""Unit tests for LM Studio startup status, auto-start, and Auth Help UI."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from antigravity_local.app import create_app
from antigravity_local.config import AppSettings, save_settings


def test_lmstudio_status_endpoint_when_offline_with_cli(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv("ANTIGRAVITY_LOCAL_CONFIG_DIR", str(tmp_path))
    save_settings(AppSettings(lmstudio_url="http://localhost:1234/v1"))

    async def fake_online(*args, **kwargs) -> bool:
        return False

    monkeypatch.setattr("antigravity_local.services.lmstudio_control.is_lmstudio_online", fake_online)
    monkeypatch.setattr("antigravity_local.services.lmstudio_control.find_lms_cli", lambda: "C:\\lms\\lms.exe")
    monkeypatch.setattr("antigravity_local.services.lmstudio_control.find_lmstudio_exe", lambda: None)

    client = TestClient(create_app())
    resp = client.get("/api/models/lmstudio/status")
    assert resp.status_code == 200
    data = resp.json()
    assert data["online"] is False
    assert data["can_autostart"] is True
    assert data["lms_cli"] == "C:\\lms\\lms.exe"


def test_lmstudio_start_endpoint_cli_and_missing(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv("ANTIGRAVITY_LOCAL_CONFIG_DIR", str(tmp_path))
    save_settings(AppSettings(lmstudio_url="http://localhost:1234/v1"))

    # Case 1: neither CLI nor app exe found
    async def fake_offline(*args, **kwargs) -> bool:
        return False

    monkeypatch.setattr("antigravity_local.services.lmstudio_control.is_lmstudio_online", fake_offline)
    monkeypatch.setattr("antigravity_local.services.lmstudio_control.find_lms_cli", lambda: None)
    monkeypatch.setattr("antigravity_local.services.lmstudio_control.find_lmstudio_exe", lambda: None)

    client = TestClient(create_app())
    missing_resp = client.post("/api/models/lmstudio/start")
    assert missing_resp.status_code == 200
    assert missing_resp.json()["started"] is False
    assert missing_resp.json()["method"] == "none"

    # Case 2: lms CLI present and brings server online
    calls = {"count": 0}

    async def fake_online_after_start(*args, **kwargs) -> bool:
        calls["count"] += 1
        return calls["count"] > 1

    class FakeProc:
        async def communicate(self):
            return b"", b""

    async def fake_exec(*args, **kwargs):
        return FakeProc()

    monkeypatch.setattr("antigravity_local.services.lmstudio_control.is_lmstudio_online", fake_online_after_start)
    monkeypatch.setattr("antigravity_local.services.lmstudio_control.find_lms_cli", lambda: "C:\\lms\\lms.exe")
    monkeypatch.setattr("antigravity_local.services.lmstudio_control.asyncio.create_subprocess_exec", fake_exec)

    started_resp = client.post("/api/models/lmstudio/start")
    assert started_resp.status_code == 200
    data = started_resp.json()
    assert data["started"] is True
    assert data["online"] is True
    assert data["method"] == "lms_cli"


def test_index_includes_auth_help_and_lmstudio_banner() -> None:
    client = TestClient(create_app())
    resp = client.get("/")
    assert resp.status_code == 200
    assert "help-modal" in resp.text
    assert "lmstudio-banner" in resp.text
    assert "https://aistudio.google.com/app/api-keys" in resp.text
