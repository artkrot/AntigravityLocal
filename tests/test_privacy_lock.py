"""Unit tests for Local-Only Lock privacy enforcement."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from antigravity_local.app import create_app
from antigravity_local.config import AppSettings, is_loopback_url, save_settings
from antigravity_local.services.agent_manager import PrivacyViolationError, enforce_privacy


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("http://localhost:1234/v1", True),
        ("http://127.0.0.1:11434/v1", True),
        ("http://[::1]:1234/v1", True),
        ("https://localhost:8443/v1", True),
        ("http://192.168.1.10:1234/v1", False),
        ("https://generativelanguage.googleapis.com", False),
        ("ftp://localhost/foo", False),
        ("", False),
    ],
)
def test_is_loopback_url(url: str, expected: bool) -> None:
    assert is_loopback_url(url) is expected


def test_enforce_privacy_blocks_cloud_and_remote_urls() -> None:
    locked = AppSettings(local_only_lock=True)

    with pytest.raises(PrivacyViolationError):
        enforce_privacy(locked, "gemini", None)

    with pytest.raises(PrivacyViolationError):
        enforce_privacy(locked, "lmstudio", "http://192.168.1.50:1234/v1")

    # Local loopback passes
    enforce_privacy(locked, "lmstudio", "http://localhost:1234/v1")
    enforce_privacy(locked, "ollama", "http://127.0.0.1:11434/v1")


def test_chat_stream_returns_403_when_privacy_lock_violated(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv("ANTIGRAVITY_LOCAL_CONFIG_DIR", str(tmp_path))
    save_settings(AppSettings(local_only_lock=True))

    client = TestClient(create_app())

    resp_cloud = client.post(
        "/api/chat/stream",
        json={
            "session_id": "s1",
            "message": "hello",
            "model": "gemini-2.5-flash",
            "provider": "gemini",
        },
    )
    assert resp_cloud.status_code == 403

    resp_remote = client.post(
        "/api/chat/stream",
        json={
            "session_id": "s1",
            "message": "hello",
            "model": "qwen2.5",
            "provider": "lmstudio",
            "base_url": "http://10.0.0.5:1234/v1",
        },
    )
    assert resp_remote.status_code == 403
