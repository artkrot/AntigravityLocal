"""API endpoint tests for health, settings, models, and SSE chat streaming."""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from antigravity_local import __version__
from antigravity_local.app import create_app
from antigravity_local.services.discovery import ModelInfo, ProviderStatus


def test_health_endpoint() -> None:
    client = TestClient(create_app())
    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok", "version": __version__}


def test_settings_get_and_put_persistence(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv("ANTIGRAVITY_LOCAL_CONFIG_DIR", str(tmp_path))
    client = TestClient(create_app())

    initial = client.get("/api/settings")
    assert initial.status_code == 200
    initial_json = initial.json()
    assert initial_json["local_only_lock"] is True
    assert initial_json["require_tool_approval"] is True
    assert initial_json["has_gemini_api_key"] is False
    assert "gemini_api_key" not in initial_json

    updated_payload = {
        "lmstudio_url": "http://127.0.0.1:1234/v1",
        "ollama_url": "http://127.0.0.1:11434/v1",
        "local_only_lock": False,
        "use_lightweight_preset": False,
        "require_tool_approval": True,
        "gemini_api_key": None,
        "custom_endpoints": [],
        "litert_model_paths": [],
        "litert_backend": "gpu",
        "media_output_dirs": [r"D:\AI\ComfyUI_windows_portable\output"],
        "comfyui_url": "http://127.0.0.1:8188",
        "comfyui_dir": r"D:\AI\ComfyUI_windows_portable",
        "host": "127.0.0.1",
        "port": 9000,
    }
    put_resp = client.put("/api/settings", json=updated_payload)
    assert put_resp.status_code == 200
    expected_public = {
        k: v for k, v in updated_payload.items() if k != "gemini_api_key"
    }
    expected_public["has_gemini_api_key"] = False
    assert put_resp.json() == expected_public

    get_again = client.get("/api/settings")
    assert get_again.status_code == 200
    assert get_again.json() == expected_public


def test_models_endpoint(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("ANTIGRAVITY_LOCAL_CONFIG_DIR", str(tmp_path))

    async def fake_discover(settings: Any) -> tuple[list[ModelInfo], list[ProviderStatus]]:
        return (
            [
                ModelInfo(
                    id="local-model",
                    display_name="local-model",
                    provider="lmstudio",
                    base_url="http://localhost:1234/v1",
                    is_local=True,
                )
            ],
            [ProviderStatus(provider="lmstudio", online=True, base_url="http://localhost:1234/v1")],
        )

    monkeypatch.setattr("antigravity_local.api.models.discover_models", fake_discover)

    client = TestClient(create_app())
    resp = client.get("/api/models")
    assert resp.status_code == 200
    data = resp.json()
    assert data["local_only_lock"] is True
    assert len(data["models"]) == 1
    assert data["models"][0]["id"] == "local-model"


def test_chat_stream_sse_formatting_and_stop(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv("ANTIGRAVITY_LOCAL_CONFIG_DIR", str(tmp_path))

    async def fake_stream_chat(**kwargs: Any) -> AsyncIterator[dict[str, Any]]:
        yield {"event": "thought", "data": {"text": "Thinking..."}}
        yield {"event": "token", "data": {"text": "Hello "}}
        yield {"event": "token", "data": {"text": "world!"}}
        yield {"event": "done", "data": {"session_id": kwargs["session_id"]}}

    monkeypatch.setattr("antigravity_local.api.chat.agent_manager.stream_chat", fake_stream_chat)
    monkeypatch.setattr("antigravity_local.api.chat.agent_manager.stop", lambda sid: sid == "s1")

    client = TestClient(create_app())
    resp = client.post(
        "/api/chat/stream",
        json={
            "session_id": "s1",
            "message": "Hi",
            "model": "qwen2.5",
            "provider": "lmstudio",
        },
    )
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/event-stream")
    body = resp.text
    assert 'event: thought\ndata: {"text": "Thinking..."}' in body
    assert 'event: token\ndata: {"text": "Hello "}' in body
    assert 'event: done\ndata: {"session_id": "s1"}' in body

    stop_resp = client.post("/api/chat/stop", json={"session_id": "s1"})
    assert stop_resp.status_code == 200
    assert stop_resp.json() == {"stopped": True}


def test_static_web_ui_served() -> None:
    client = TestClient(create_app())

    index_resp = client.get("/")
    assert index_resp.status_code == 200
    assert "text/html" in index_resp.headers["content-type"]
    assert "Antigravity Local" in index_resp.text

    css_resp = client.get("/styles.css")
    assert css_resp.status_code == 200

    app_js_resp = client.get("/js/app.js")
    assert app_js_resp.status_code == 200


def test_static_js_es_modules_have_no_duplicate_exports_or_broken_imports() -> None:
    import re
    from collections import Counter

    js_dir = Path("src/antigravity_local/static/js")
    exports_by_file: dict[str, set[str]] = {}
    for f in sorted(js_dir.glob("*.js")):
        text = f.read_text(encoding="utf-8")
        top_decls = re.findall(
            r"^(?:export\s+)?(?:async\s+)?(?:function|const|let|var)\s+(\w+)",
            text,
            re.M,
        )
        dups = {k: v for k, v in Counter(top_decls).items() if v > 1}
        assert not dups, f"Duplicate top-level declarations in {f.name}: {dups}"
        exports_by_file[f.name] = set(
            re.findall(
                r"^export\s+(?:async\s+)?(?:function|const|let|var)\s+(\w+)",
                text,
                re.M,
            )
        )

    for f in sorted(js_dir.glob("*.js")):
        text = f.read_text(encoding="utf-8")
        for m in re.finditer(
            r"import\s*\{([^}]+)\}\s*from\s*['\"]\./([^'\"]+)['\"]",
            text,
        ):
            target = m.group(2)
            assert target in exports_by_file, f"{f.name} imports missing module {target}"
            for raw_sym in m.group(1).split(","):
                sym = raw_sym.strip().split(" as ")[0].strip()
                if sym:
                    assert sym in exports_by_file[target], (
                        f"{f.name} imports '{sym}' which is not exported by {target}"
                    )
