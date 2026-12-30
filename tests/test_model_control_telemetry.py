"""Unit tests for Feature 5: model load/unload, Ollama controls, custom/LiteRT providers, dynamic Gemini discovery, and telemetry HUD."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from google.antigravity import LiteRTAgentConfig, LocalOpenAIAgentConfig, UsageMetadata

from antigravity_local.app import create_app
from antigravity_local.config import AppSettings, CustomEndpoint, save_settings
from antigravity_local.services.agent_manager import (
    AgentManager,
    PrivacyViolationError,
    compute_turn_telemetry,
    enforce_privacy,
)
from antigravity_local.services.discovery import discover_models
from antigravity_local.services.session_store import get_session


def test_lms_list_load_unload_endpoints(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv("ANTIGRAVITY_LOCAL_CONFIG_DIR", str(tmp_path))
    save_settings(AppSettings())

    calls: list[tuple[str, ...]] = []

    class FakeProc:
        def __init__(self, stdout_data: bytes, returncode: int = 0) -> None:
            self._stdout = stdout_data
            self.returncode = returncode

        async def communicate(self) -> tuple[bytes, bytes]:
            return self._stdout, b""

    async def fake_exec(*args: Any, **kwargs: Any) -> FakeProc:
        calls.append(tuple(str(a) for a in args))
        if "ls" in args:
            payload = json.dumps(
                [
                    {
                        "modelKey": "qwen2.5-coder-7b",
                        "displayName": "Qwen 2.5 Coder 7B",
                        "loaded": True,
                        "maxContextLength": 32768,
                    },
                    {
                        "modelKey": "gemma-3-4b",
                        "displayName": "Gemma 3 4B",
                        "loaded": False,
                    },
                ]
            ).encode("utf-8")
            return FakeProc(payload)
        return FakeProc(b"ok")

    monkeypatch.setattr(
        "antigravity_local.services.lmstudio_control.find_lms_cli",
        lambda: "C:\\lms\\lms.exe",
    )
    monkeypatch.setattr(
        "antigravity_local.services.lmstudio_control.asyncio.create_subprocess_exec",
        fake_exec,
    )

    client = TestClient(create_app())

    ls_resp = client.get("/api/models/lmstudio/models")
    assert ls_resp.status_code == 200
    ls_data = ls_resp.json()
    assert ls_data["available"] is True
    assert len(ls_data["models"]) == 2
    assert ls_data["models"][0]["loaded"] is True
    assert ls_data["models"][1]["loaded"] is False

    load_resp = client.post(
        "/api/models/lmstudio/load",
        json={"model_id": "gemma-3-4b"},
    )
    assert load_resp.status_code == 200
    assert load_resp.json()["ok"] is True

    unload_resp = client.post("/api/models/lmstudio/unload", json={"model_id": None})
    assert unload_resp.status_code == 200
    assert unload_resp.json()["ok"] is True
    assert unload_resp.json()["model_id"] == "--all"

    assert any("load" in c and "gemma-3-4b" in c for c in calls)
    assert any("unload" in c and "--all" in c for c in calls)


def test_ollama_status_start_and_pull_lock(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv("ANTIGRAVITY_LOCAL_CONFIG_DIR", str(tmp_path))
    save_settings(AppSettings(local_only_lock=True))

    async def fake_ollama_online(*args: Any, **kwargs: Any) -> bool:
        return True

    monkeypatch.setattr(
        "antigravity_local.services.lmstudio_control.is_ollama_online",
        fake_ollama_online,
    )
    monkeypatch.setattr(
        "antigravity_local.services.lmstudio_control.find_ollama_cli",
        lambda: "C:\\ollama\\ollama.exe",
    )

    client = TestClient(create_app())

    status_resp = client.get("/api/models/ollama/status")
    assert status_resp.status_code == 200
    assert status_resp.json()["online"] is True
    assert status_resp.json()["can_autostart"] is True

    start_resp = client.post("/api/models/ollama/start")
    assert start_resp.status_code == 200
    assert start_resp.json()["method"] == "already_running"

    # Pull blocked when Local-Only Lock is ON
    blocked_pull = client.post("/api/models/ollama/pull", json={"model": "llama3.2:latest"})
    assert blocked_pull.status_code == 403

    # Pull succeeds when unlocked
    save_settings(AppSettings(local_only_lock=False))

    async def fake_pull(model_name: str, settings: AppSettings) -> dict[str, Any]:
        return {"ok": True, "model": model_name, "status": "success"}

    monkeypatch.setattr("antigravity_local.api.models.pull_ollama_model", fake_pull)
    ok_pull = client.post("/api/models/ollama/pull", json={"model": "llama3.2:latest"})
    assert ok_pull.status_code == 200
    assert ok_pull.json()["ok"] is True


@pytest.mark.asyncio
async def test_custom_endpoints_and_litert_discovery_and_config(tmp_path: Path) -> None:
    litert_file = tmp_path / "gemma-3-1b.task"
    litert_file.write_bytes(b"litert-dummy")

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url == httpx.URL("http://localhost:8080/v1/models"):
            assert request.headers.get("authorization") == "Bearer secret-tok"
            return httpx.Response(
                200,
                json={"data": [{"id": "llama.cpp-local", "context_length": 65536}]},
            )
        if request.url == httpx.URL("http://192.168.1.99:8000/v1/models"):
            return httpx.Response(200, json={"data": [{"id": "vllm-lan"}]})
        raise httpx.ConnectError("offline", request=request)

    settings_locked = AppSettings(
        local_only_lock=True,
        custom_endpoints=[
            CustomEndpoint(
                id="llamacpp1",
                name="llama.cpp",
                base_url="http://localhost:8080/v1",
                api_key="secret-tok",
            ),
            CustomEndpoint(
                id="lan1",
                name="LAN vLLM",
                base_url="http://192.168.1.99:8000/v1",
            ),
        ],
        litert_model_paths=[str(litert_file), str(tmp_path / "missing.task")],
        litert_backend="cpu",
    )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        models, statuses = await discover_models(settings_locked, client=client)

    ids = {m.id for m in models}
    assert "llama.cpp-local" in ids
    assert "vllm-lan" not in ids
    assert str(litert_file) in ids

    status_map = {s.provider: s for s in statuses}
    assert status_map["custom:llamacpp1"].online is True
    assert "Local-Only Lock" in (status_map["custom:lan1"].error or "")
    assert status_map["litert"].online is True

    # Privacy enforcement & AgentManager config building
    with pytest.raises(PrivacyViolationError):
        enforce_privacy(settings_locked, "custom:lan1", "http://192.168.1.99:8000/v1")

    manager = AgentManager()
    custom_cfg = manager._build_config(
        "llama.cpp-local",
        "custom:llamacpp1",
        "http://localhost:8080/v1",
        settings_locked,
    )
    assert isinstance(custom_cfg, LocalOpenAIAgentConfig)
    assert custom_cfg.env == {"OPENAI_API_KEY": "secret-tok"}

    litert_cfg = manager._build_config(
        str(litert_file),
        "litert",
        None,
        settings_locked,
    )
    assert isinstance(litert_cfg, LiteRTAgentConfig)
    assert litert_cfg.model_path == str(litert_file)


@pytest.mark.asyncio
async def test_dynamic_gemini_models_discovery() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if "generativelanguage.googleapis.com" in str(request.url):
            assert request.headers.get("x-goog-api-key") == "AIza-dyn"
            return httpx.Response(
                200,
                json={
                    "models": [
                        {
                            "name": "models/gemini-2.5-pro-preview",
                            "displayName": "Gemini 2.5 Pro Preview",
                            "supportedGenerationMethods": ["generateContent"],
                            "inputTokenLimit": 2097152,
                        },
                        {
                            "name": "models/text-embedding-004",
                            "displayName": "Embedding",
                            "supportedGenerationMethods": ["embedContent"],
                        },
                    ]
                },
            )
        raise httpx.ConnectError("offline", request=request)

    settings = AppSettings(local_only_lock=False, gemini_api_key="AIza-dyn")
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        models, _ = await discover_models(settings, client=client)

    gemini_models = [m for m in models if m.provider == "gemini"]
    assert len(gemini_models) == 1
    assert gemini_models[0].id == "gemini-2.5-pro-preview"
    assert gemini_models[0].display_name == "Gemini 2.5 Pro Preview"
    assert gemini_models[0].context_window == 2097152


def test_compute_turn_telemetry_and_sse_persistence(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv("ANTIGRAVITY_LOCAL_CONFIG_DIR", str(tmp_path))

    local_tel = compute_turn_telemetry(
        provider="lmstudio",
        model="qwen2.5-coder-7b",
        base_url="http://localhost:1234/v1",
        prompt_text="Hello " * 20,
        output_text="World " * 40,
        thought_text="",
        t_start=10.0,
        t_first_token=10.2,
        t_end=11.2,
    )
    assert local_tel["is_local"] is True
    assert local_tel["estimated_cost_usd"] == 0.0
    assert local_tel["cloud_equivalent_cost_usd"] > 0.0
    assert local_tel["ttft_ms"] == 200
    assert local_tel["tokens_per_sec"] > 0

    cloud_tel = compute_turn_telemetry(
        provider="gemini",
        model="gemini-2.5-pro",
        base_url=None,
        prompt_text="hi",
        output_text="ok",
        thought_text="",
        t_start=1.0,
        t_first_token=1.1,
        t_end=2.1,
        usage_metadata=UsageMetadata(
            prompt_token_count=1000,
            candidates_token_count=500,
            total_token_count=1500,
        ),
    )
    assert cloud_tel["is_local"] is False
    assert cloud_tel["estimated_tokens"] is False
    assert cloud_tel["total_tokens"] == 1500
    assert cloud_tel["estimated_cost_usd"] > 0.0

    # Verify /api/chat/stream forwards telemetry SSE event and persists it
    async def fake_stream_chat(**kwargs: Any) -> AsyncIterator[dict[str, Any]]:
        yield {"event": "token", "data": {"text": "Answer"}}
        yield {"event": "telemetry", "data": local_tel}
        yield {"event": "done", "data": {"session_id": kwargs["session_id"]}}

    monkeypatch.setattr("antigravity_local.api.chat.agent_manager.stream_chat", fake_stream_chat)
    save_settings(AppSettings(local_only_lock=True))

    client = TestClient(create_app())
    resp = client.post(
        "/api/chat/stream",
        json={
            "session_id": "tel-1",
            "message": "Test telemetry",
            "model": "qwen2.5-coder-7b",
            "provider": "lmstudio",
        },
    )
    assert resp.status_code == 200
    assert "event: telemetry" in resp.text

    sess = get_session("tel-1")
    assert sess is not None
    assert sess.messages[-1].telemetry is not None
    assert sess.messages[-1].telemetry["is_local"] is True
