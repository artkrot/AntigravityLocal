"""Tests for Lightweight Multimedia & ComfyUI UX features."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from antigravity_local.app import create_app
from antigravity_local.config import AppSettings, save_settings


def test_workspace_media_endpoint_serves_allowed_and_blocks_disallowed(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    cfg_dir = tmp_path / "config"
    ws_dir = tmp_path / "workspace"
    out_dir = tmp_path / "comfy_output"
    outside_dir = tmp_path / "outside"
    ws_dir.mkdir()
    out_dir.mkdir()
    outside_dir.mkdir()

    monkeypatch.setenv("ANTIGRAVITY_LOCAL_CONFIG_DIR", str(cfg_dir))
    save_settings(
        AppSettings(
            media_output_dirs=[str(out_dir)],
            comfyui_dir=str(tmp_path / "missing_comfy"),
        )
    )

    ws_img = ws_dir / "render.png"
    ws_img.write_bytes(b"\x89PNG\r\n\x1a\nfake")
    out_vid = out_dir / "clip.mp4"
    out_vid.write_bytes(b"ftypmp42fake")
    out_aud = out_dir / "track.wav"
    out_aud.write_bytes(b"RIFFfakeWAVE")
    ws_txt = ws_dir / "secret.txt"
    ws_txt.write_text("not media", encoding="utf-8")
    outside_img = outside_dir / "leak.png"
    outside_img.write_bytes(b"\x89PNG\r\n\x1a\nleak")

    client = TestClient(create_app())

    # Serve relative path from workspace
    r1 = client.get(
        "/api/workspace/media",
        params={"path": "render.png", "workspace": str(ws_dir)},
    )
    assert r1.status_code == 200
    assert r1.headers["content-type"].startswith("image/png")
    assert r1.content.startswith(b"\x89PNG")

    # Serve video from configured media_output_dirs
    r2 = client.get("/api/workspace/media", params={"path": str(out_vid)})
    assert r2.status_code == 200
    assert r2.headers["content-type"].startswith("video/mp4")

    # Serve audio via file:/// URI
    r3 = client.get("/api/workspace/media", params={"path": out_aud.as_uri()})
    assert r3.status_code == 200
    assert r3.headers["content-type"].startswith("audio/wav")

    # Block non-media extensions
    r4 = client.get(
        "/api/workspace/media",
        params={"path": str(ws_txt), "workspace": str(ws_dir)},
    )
    assert r4.status_code == 403

    # Block path traversal and outside directories
    r5 = client.get(
        "/api/workspace/media",
        params={"path": "../outside/leak.png", "workspace": str(ws_dir)},
    )
    assert r5.status_code == 403

    r6 = client.get(
        "/api/workspace/media",
        params={"path": str(outside_img), "workspace": str(ws_dir)},
    )
    assert r6.status_code == 403

    # Missing file inside allowed root -> 404
    r7 = client.get(
        "/api/workspace/media",
        params={"path": "does_not_exist.png", "workspace": str(ws_dir)},
    )
    assert r7.status_code == 404


def test_chat_stream_emits_sse_heartbeat_for_slow_turns(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv("ANTIGRAVITY_LOCAL_CONFIG_DIR", str(tmp_path))
    save_settings(AppSettings(local_only_lock=True))
    monkeypatch.setattr("antigravity_local.api.chat.SSE_HEARTBEAT_INTERVAL_SECONDS", 0.03)

    async def slow_stream_chat(**kwargs: Any) -> AsyncIterator[dict[str, Any]]:
        await asyncio.sleep(0.11)
        yield {"event": "token", "data": {"text": "hello"}}
        yield {"event": "done", "data": {"session_id": kwargs["session_id"]}}

    monkeypatch.setattr("antigravity_local.api.chat.agent_manager.stream_chat", slow_stream_chat)

    client = TestClient(create_app())
    resp = client.post(
        "/api/chat/stream",
        json={
            "session_id": "hb-test",
            "message": "Generate a long video",
            "model": "qwen2.5",
            "provider": "lmstudio",
        },
    )
    assert resp.status_code == 200
    assert "event: heartbeat" in resp.text

    heartbeat_payloads: list[dict[str, Any]] = []
    for frame in resp.text.split("\n\n"):
        if "event: heartbeat" in frame:
            for line in frame.splitlines():
                if line.startswith("data:"):
                    heartbeat_payloads.append(json.loads(line[5:].strip()))
    assert heartbeat_payloads
    assert heartbeat_payloads[0]["elapsed_ms"] >= 0
    assert "event: token" in resp.text
    assert "event: done" in resp.text


def test_capability_bundles_crud_and_builtin_protection(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv("ANTIGRAVITY_LOCAL_CONFIG_DIR", str(tmp_path))
    client = TestClient(create_app())

    initial = client.get("/api/workspace/bundles")
    assert initial.status_code == 200
    bundles = initial.json()["bundles"]
    assert any(b["id"] == "builtin-comfyui-video" and b["builtin"] is True for b in bundles)
    assert any(b["id"] == "builtin-audio" and b["builtin"] is True for b in bundles)
    assert any(b["id"] == "builtin-3d-modeling" and b["builtin"] is True for b in bundles)

    created = client.post(
        "/api/workspace/bundles",
        json={
            "id": "custom-fx",
            "name": "Custom FX",
            "description": "My custom bundle",
            "skills": ["wan_video"],
            "mcp_servers": ["comfyui"],
        },
    )
    assert created.status_code == 200
    assert created.json()["builtin"] is False

    # Cannot overwrite or delete built-in bundles
    assert (
        client.post(
            "/api/workspace/bundles",
            json={"id": "builtin-audio", "name": "Hack", "skills": [], "mcp_servers": []},
        ).status_code
        == 400
    )
    assert client.delete("/api/workspace/bundles/builtin-audio").status_code == 400

    # Delete user bundle succeeds
    deleted = client.delete("/api/workspace/bundles/custom-fx")
    assert deleted.status_code == 200
    assert deleted.json()["deleted"] is True


def test_comfyui_status_and_start_endpoints(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    cfg_dir = tmp_path / "config"
    comfy_dir = tmp_path / "ComfyUI_windows_portable"
    comfy_dir.mkdir()
    bat_file = comfy_dir / "run_nvidia_gpu.bat"
    bat_file.write_text("@echo off\n", encoding="utf-8")

    monkeypatch.setenv("ANTIGRAVITY_LOCAL_CONFIG_DIR", str(cfg_dir))
    save_settings(AppSettings(comfyui_dir=str(comfy_dir), comfyui_url="http://127.0.0.1:8188"))

    async def fake_offline(*args: Any, **kwargs: Any) -> bool:
        return False

    monkeypatch.setattr("antigravity_local.services.comfyui_control.is_comfyui_online", fake_offline)

    client = TestClient(create_app())
    status_resp = client.get("/api/models/comfyui/status")
    assert status_resp.status_code == 200
    status_data = status_resp.json()
    assert status_data["online"] is False
    assert status_data["can_autostart"] is True
    assert status_data["start_script"] == str(bat_file)

    # Start when script is missing
    monkeypatch.setattr("antigravity_local.services.comfyui_control.find_comfyui_start_script", lambda s: None)
    missing_resp = client.post("/api/models/comfyui/start")
    assert missing_resp.status_code == 200
    assert missing_resp.json()["started"] is False
    assert missing_resp.json()["method"] == "none"

    # Start when script exists and brings ComfyUI online
    monkeypatch.setattr(
        "antigravity_local.services.comfyui_control.find_comfyui_start_script",
        lambda s: str(bat_file),
    )
    calls = {"count": 0}

    async def fake_online_after_start(*args: Any, **kwargs: Any) -> bool:
        calls["count"] += 1
        return calls["count"] > 1

    spawned: list[Any] = []

    def fake_popen(cmd: list[str], **kwargs: Any) -> object:
        spawned.append((cmd, kwargs))
        return object()

    monkeypatch.setattr(
        "antigravity_local.services.comfyui_control.is_comfyui_online",
        fake_online_after_start,
    )
    monkeypatch.setattr("antigravity_local.services.comfyui_control.subprocess.Popen", fake_popen)

    start_resp = client.post("/api/models/comfyui/start")
    assert start_resp.status_code == 200
    start_data = start_resp.json()
    assert start_data["started"] is True
    assert start_data["online"] is True
    assert start_data["method"] == "bat_script"
    assert len(spawned) == 1

    # Already running case
    async def fake_always_online(*args: Any, **kwargs: Any) -> bool:
        return True

    monkeypatch.setattr("antigravity_local.services.comfyui_control.is_comfyui_online", fake_always_online)
    already_resp = client.post("/api/models/comfyui/start")
    assert already_resp.status_code == 200
    assert already_resp.json()["method"] == "already_running"


def test_static_multimedia_comfyui_ui_assets_present() -> None:
    client = TestClient(create_app())

    html_resp = client.get("/")
    assert html_resp.headers.get("cache-control") == "no-store"
    html = html_resp.text
    assert "cap-search" in html
    assert "cap-bundles-bar" in html
    assert "comfyui-banner" in html
    assert "comfyui-status-row" in html
    assert "setting-comfyui-url" in html
    assert "setting-media-output-dirs" in html

    css = client.get("/styles.css").text
    assert ".msg-media-gallery" in css
    assert ".media-preview-card" in css
    assert ".cap-bundle-pill" in css
    assert ".cap-item-checked" in css

    api_js = client.get("/js/api.js").text
    assert "fetchCapabilityBundles" in api_js
    assert "fetchComfyUiStatus" in api_js
    assert 'eventName === "heartbeat"' in api_js

    chat_js = client.get("/js/chat.js").text
    assert "extractLocalMediaPaths" in chat_js
    assert "buildLocalMediaUrl" in chat_js
    assert "msg-media-gallery" in chat_js

    app_js_resp = client.get("/js/app.js")
    assert app_js_resp.headers.get("cache-control") == "no-cache"
    ws_js_resp = client.get("/js/workspace_panel.js")
    assert ws_js_resp.status_code == 200
    assert ws_js_resp.headers.get("cache-control") == "no-cache"
    ws_js = ws_js_resp.text
    assert "applyCapabilityBundle" in ws_js
    assert "syncComfyUiStatus" in ws_js
    assert "onHeartbeat" in app_js_resp.text
    assert "filterAndSortCapabilities" in ws_js
    assert "compareAlpha" in client.get("/js/state.js").text
    assert "cap-item-checked" in ws_js
    assert 'addEventListener("search"' in app_js_resp.text
