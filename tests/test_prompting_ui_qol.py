"""Unit tests for Feature 6: per-session parameters, prompt templates, enhanced markdown, theme, and shortcuts."""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from antigravity_local.app import create_app
from antigravity_local.config import AppSettings, save_settings
from antigravity_local.services.agent_manager import AgentManager


def test_session_params_patch_and_persistence(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv("ANTIGRAVITY_LOCAL_CONFIG_DIR", str(tmp_path))
    client = TestClient(create_app())

    created = client.post("/api/sessions", json={"title": "Initial Title"})
    assert created.status_code == 201
    sid = created.json()["id"]

    # Update generation parameters without changing title
    patched = client.patch(
        f"/api/sessions/{sid}",
        json={
            "system_prompt": "Be concise and cite files.",
            "temperature": 0.3,
            "max_tokens": 2048,
        },
    )
    assert patched.status_code == 200
    body = patched.json()
    assert body["title"] == "Initial Title"
    assert body["system_prompt"] == "Be concise and cite files."
    assert body["temperature"] == 0.3
    assert body["max_tokens"] == 2048

    # Rename still works and preserves existing params
    renamed = client.patch(f"/api/sessions/{sid}", json={"title": "Renamed Chat"})
    assert renamed.status_code == 200
    assert renamed.json()["title"] == "Renamed Chat"
    assert renamed.json()["system_prompt"] == "Be concise and cite files."

    # Clear parameters back to None
    cleared = client.patch(
        f"/api/sessions/{sid}",
        json={"system_prompt": None, "temperature": None, "max_tokens": None},
    )
    assert cleared.status_code == 200
    assert cleared.json()["system_prompt"] is None
    assert cleared.json()["temperature"] is None
    assert cleared.json()["max_tokens"] is None


def test_chat_stream_forwards_session_params_and_builds_config(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv("ANTIGRAVITY_LOCAL_CONFIG_DIR", str(tmp_path))
    save_settings(AppSettings(local_only_lock=True))

    captured: dict[str, Any] = {}

    async def fake_stream_chat(**kwargs: Any) -> AsyncIterator[dict[str, Any]]:
        captured.update(kwargs)
        yield {"event": "token", "data": {"text": "ok"}}
        yield {"event": "done", "data": {"session_id": kwargs["session_id"]}}

    monkeypatch.setattr("antigravity_local.api.chat.agent_manager.stream_chat", fake_stream_chat)

    client = TestClient(create_app())
    sid = client.post("/api/sessions", json={"title": "Param Session"}).json()["id"]
    client.patch(
        f"/api/sessions/{sid}",
        json={
            "system_prompt": "Always respond in haiku.",
            "temperature": 0.4,
            "max_tokens": 512,
        },
    )

    resp = client.post(
        "/api/chat/stream",
        json={
            "session_id": sid,
            "message": "Hello",
            "model": "qwen2.5",
            "provider": "lmstudio",
        },
    )
    assert resp.status_code == 200
    assert captured["system_prompt"] == "Always respond in haiku."
    assert captured["temperature"] == 0.4
    assert captured["max_tokens"] == 512

    # Verify AgentManager._build_config applies system_instructions, budget_config, and temperature env
    manager = AgentManager()
    cfg = manager._build_config(
        "qwen2.5",
        "lmstudio",
        "http://localhost:1234/v1",
        AppSettings(local_only_lock=True),
        system_instructions="Always respond in haiku.",
        temperature=0.4,
        max_tokens=512,
    )
    assert cfg.system_instructions == "Always respond in haiku."
    assert cfg.budget_config is not None
    assert cfg.budget_config.max_output_tokens == 512
    assert cfg.env == {"ANTIGRAVITY_TEMPERATURE": "0.4"}


def test_prompt_templates_crud_and_builtin_protection(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv("ANTIGRAVITY_LOCAL_CONFIG_DIR", str(tmp_path))
    client = TestClient(create_app())

    initial = client.get("/api/chat/templates")
    assert initial.status_code == 200
    templates = initial.json()["templates"]
    assert any(t["command"] == "explain" and t["builtin"] is True for t in templates)
    assert any(t["command"] == "review" and t["builtin"] is True for t in templates)

    # Create a custom template
    created = client.post(
        "/api/chat/templates",
        json={
            "id": "custom-audit",
            "name": "Security Audit",
            "command": "/audit",
            "description": "Check for security flaws",
            "content": "Audit this code for security vulnerabilities:\n\n",
        },
    )
    assert created.status_code == 200
    assert created.json()["command"] == "audit"
    assert created.json()["builtin"] is False

    # Cannot delete or overwrite built-in templates
    del_builtin = client.delete("/api/chat/templates/builtin-explain")
    assert del_builtin.status_code == 400

    overwrite_builtin = client.post(
        "/api/chat/templates",
        json={
            "id": "builtin-explain",
            "name": "Hack",
            "command": "explain",
            "content": "x",
        },
    )
    assert overwrite_builtin.status_code == 400

    # Delete custom template succeeds
    deleted = client.delete("/api/chat/templates/custom-audit")
    assert deleted.status_code == 200
    assert deleted.json()["deleted"] is True


def test_static_ui_qol_assets_present() -> None:
    client = TestClient(create_app())

    html = client.get("/").text
    assert "theme-toggle-btn" in html
    assert "session-params-panel" in html
    assert "quick-model-modal" in html
    assert "templates-modal" in html

    css = client.get("/styles.css").text
    assert 'data-theme="light"' in css
    assert ".md-table-wrap" in css
    assert ".tok-kw" in css

    chat_js = client.get("/js/chat.js").text
    assert "highlightCode" in chat_js
    assert "isSafeLinkUrl" in chat_js
    assert "blockquote" in chat_js
    assert "md-table-wrap" in chat_js

    assert client.get("/js/app.js").status_code == 200
    models_js = client.get("/js/models_panel.js").text
    assert "openQuickModelSwitcher" in models_js
    assert "Escape" in client.get("/js/app.js").text
    assert "antigravity_theme" in client.get("/js/app.js").text
