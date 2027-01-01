"""Tests for context compaction, per-workspace project memory, and local workspace RAG."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from antigravity_local.app import create_app
from antigravity_local.config import AppSettings
from antigravity_local.services.context_memory import (
    compact_conversation_history,
    load_workspace_memory,
)
from antigravity_local.services.session_store import ChatMessage, append_message, create_session
from antigravity_local.services.workspace_rag import (
    index_workspace_rag,
    query_workspace_rag,
)


def test_compact_conversation_history_budget_and_force() -> None:
    short_history = [
        {"role": "user", "content": f"Turn {i}"}
        for i in range(4)
    ]
    kept, meta = compact_conversation_history(short_history, model="qwen2.5", keep_recent=6)
    assert kept == short_history
    assert meta is None

    long_history = [
        {"role": "user" if i % 2 == 0 else "assistant", "content": f"Edit src/file_{i}.py " + ("x" * 200)}
        for i in range(12)
    ]
    compacted, comp_meta = compact_conversation_history(
        long_history,
        model="local",
        context_window=400,
        threshold_ratio=0.5,
        keep_recent=4,
    )
    assert comp_meta is not None
    assert comp_meta["compacted"] is True
    assert comp_meta["condensed_turns"] == 8
    assert comp_meta["kept_recent"] == 4
    assert len(compacted) == 5
    assert "[Compacted conversation summary" in compacted[0]["content"]
    assert "src/file_0.py" in compacted[0]["content"]

    forced, force_meta = compact_conversation_history(
        long_history,
        model="gemini-2.5-pro",
        keep_recent=4,
        force=True,
    )
    assert force_meta is not None
    assert len(forced) == 5


def test_load_workspace_memory_discovers_agents_and_rules(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "AGENTS.md").write_text("Always run pytest before committing.", encoding="utf-8")
    rules_dir = ws / ".antigravity" / "rules"
    rules_dir.mkdir(parents=True)
    (rules_dir / "style.md").write_text("Use ruff and mypy.", encoding="utf-8")

    mem = load_workspace_memory(str(ws))
    paths = [s["path"] for s in mem["sources"]]
    assert paths == ["AGENTS.md", ".antigravity/rules/style.md"]
    assert "Always run pytest before committing." in mem["combined_text"]
    assert "Use ruff and mypy." in mem["combined_text"]

    capped = load_workspace_memory(str(ws), max_chars=20)
    assert len(capped["sources"]) == 1
    assert "[truncated]" in capped["combined_text"]


@pytest.mark.asyncio
async def test_workspace_rag_embeddings_and_lexical_fallback_and_privacy_lock(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv("ANTIGRAVITY_LOCAL_CONFIG_DIR", str(tmp_path / "cfg"))
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "auth.py").write_text("def verify_bearer_token(token: str) -> bool:\n    return token == 'ok'\n", encoding="utf-8")
    (ws / "math_utils.py").write_text("def add_numbers(a: int, b: int) -> int:\n    return a + b\n", encoding="utf-8")

    # 1. Mock local /embeddings endpoint
    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.read().decode("utf-8"))
        inputs = payload.get("input", [])
        data = []
        for idx, text in enumerate(inputs):
            vec = (
                [1.0, 0.0]
                if ("verify_bearer_token" in text or "bearer" in text.lower())
                else [0.0, 1.0]
            )
            data.append({"index": idx, "embedding": vec})
        return httpx.Response(200, json={"data": data})

    transport = httpx.MockTransport(handler)
    settings = AppSettings(local_only_lock=True, lmstudio_url="http://127.0.0.1:1234/v1")
    async with httpx.AsyncClient(transport=transport) as client:
        idx_res = await index_workspace_rag(str(ws), settings, client=client)
        assert idx_res["backend"] == "embeddings"
        assert idx_res["total_chunks"] == 2

        q_res = await query_workspace_rag(
            str(ws),
            "How do we verify bearer token?",
            settings,
            top_k=2,
            client=client,
        )
        assert q_res["backend"] == "embeddings"
        assert q_res["results"][0]["path"] == "auth.py"

    # 2. Offline embedding server falls back to lexical scoring
    def offline_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("Connection refused", request=request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(offline_handler)) as offline_client:
        idx_fb = await index_workspace_rag(str(ws), settings, client=offline_client)
        assert idx_fb["backend"] == "lexical_fallback"
        q_fb = await query_workspace_rag(
            str(ws),
            "add_numbers",
            settings,
            top_k=2,
            client=offline_client,
        )
        assert q_fb["backend"] == "lexical_fallback"
        assert q_fb["results"][0]["path"] == "math_utils.py"

    # 3. Local-Only Lock blocks non-loopback embedding URL
    locked_remote = AppSettings(local_only_lock=True, lmstudio_url="http://192.168.1.50:1234/v1")
    with pytest.raises(PermissionError):
        await index_workspace_rag(str(ws), locked_remote)


def test_memory_rag_compact_and_chat_endpoints(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv("ANTIGRAVITY_LOCAL_CONFIG_DIR", str(tmp_path / "cfg"))
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "AGENTS.md").write_text("Project rule: keep functions small.", encoding="utf-8")
    (ws / "service.py").write_text("def compute_invoice_total():\n    return 42\n", encoding="utf-8")

    client = TestClient(create_app())

    mem_resp = client.get(f"/api/workspace/memory?workspace={ws}")
    assert mem_resp.status_code == 200
    assert mem_resp.json()["sources"][0]["path"] == "AGENTS.md"

    idx_resp = client.post("/api/workspace/rag/index", json={"workspace": str(ws)})
    assert idx_resp.status_code == 200
    assert idx_resp.json()["total_chunks"] >= 1

    q_resp = client.post(
        "/api/workspace/rag/query",
        json={"workspace": str(ws), "query": "compute_invoice_total"},
    )
    assert q_resp.status_code == 200
    assert q_resp.json()["results"][0]["path"] == "service.py"

    # Create a session with 8 turns and compact it via API
    sess = create_session(session_id="compact-sess", title="Compact Test", workspace=str(ws))
    for i in range(8):
        append_message(
            sess.id,
            ChatMessage(role="user" if i % 2 == 0 else "assistant", content=f"Turn {i} details"),
        )
    compact_resp = client.post(f"/api/sessions/{sess.id}/compact")
    assert compact_resp.status_code == 200
    assert compact_resp.json()["compacted"] is True
    assert len(compact_resp.json()["session"]["messages"]) == 5

    # Verify chat stream injects workspace memory into system_prompt
    captured: list[dict[str, Any]] = []

    async def fake_stream_chat(**kwargs: Any) -> AsyncIterator[dict[str, Any]]:
        captured.append(kwargs)
        yield {"event": "token", "data": {"text": "OK"}}
        yield {"event": "done", "data": {"session_id": kwargs["session_id"]}}

    monkeypatch.setattr("antigravity_local.api.chat.agent_manager.stream_chat", fake_stream_chat)
    stream_resp = client.post(
        "/api/chat/stream",
        json={
            "session_id": "mem-chat",
            "message": "Check invoice total",
            "model": "qwen2.5",
            "provider": "lmstudio",
            "workspace": str(ws),
            "use_workspace_rag": True,
        },
    )
    assert stream_resp.status_code == 200
    assert len(captured) == 1
    assert "Project rule: keep functions small." in (captured[0]["system_prompt"] or "")
    assert "compute_invoice_total" in captured[0]["message"]
