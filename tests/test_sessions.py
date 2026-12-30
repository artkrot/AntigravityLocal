"""Tests for persistent sessions, branching, truncation, export, and multi-turn Agent memory."""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from antigravity_local.app import create_app
from antigravity_local.config import AppSettings
from antigravity_local.services.agent_manager import AgentManager
from antigravity_local.services.session_store import ChatMessage, append_message, get_session


def test_sessions_crud_search_and_export(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv("ANTIGRAVITY_LOCAL_CONFIG_DIR", str(tmp_path))
    client = TestClient(create_app())

    # Create two sessions
    r1 = client.post(
        "/api/sessions",
        json={"title": "Alpha Topic", "model": "qwen2.5", "provider": "lmstudio"},
    )
    assert r1.status_code == 201
    s1 = r1.json()
    assert s1["title"] == "Alpha Topic"

    r2 = client.post(
        "/api/sessions",
        json={"title": "Beta Topic", "model": "gemma4", "provider": "ollama"},
    )
    assert r2.status_code == 201
    s2 = r2.json()

    append_message(s2["id"], ChatMessage(role="user", content="Discuss quantum entanglement"))

    # List all
    listed = client.get("/api/sessions")
    assert listed.status_code == 200
    assert len(listed.json()["sessions"]) == 2

    # Search by title
    by_title = client.get("/api/sessions?q=Alpha")
    assert by_title.status_code == 200
    assert [s["id"] for s in by_title.json()["sessions"]] == [s1["id"]]

    # Search by message body
    by_body = client.get("/api/sessions?q=entanglement")
    assert by_body.status_code == 200
    assert [s["id"] for s in by_body.json()["sessions"]] == [s2["id"]]

    # Rename
    renamed = client.patch(f"/api/sessions/{s1['id']}", json={"title": "Alpha Renamed"})
    assert renamed.status_code == 200
    assert renamed.json()["title"] == "Alpha Renamed"

    # Export Markdown & JSON
    md_resp = client.get(f"/api/sessions/{s2['id']}/export?format=md")
    assert md_resp.status_code == 200
    assert "text/markdown" in md_resp.headers["content-type"]
    assert "# Beta Topic" in md_resp.text
    assert "Discuss quantum entanglement" in md_resp.text

    json_resp = client.get(f"/api/sessions/{s2['id']}/export?format=json")
    assert json_resp.status_code == 200
    assert json_resp.headers["content-type"].startswith("application/json")
    assert json_resp.json()["id"] == s2["id"]

    # Path traversal / invalid ID rejected
    bad_id = client.get("/api/sessions/..%2Fevil")
    assert bad_id.status_code in {400, 404}
    bad_id_2 = client.get("/api/sessions/bad$id")
    assert bad_id_2.status_code == 400

    # Delete
    deleted = client.delete(f"/api/sessions/{s1['id']}")
    assert deleted.status_code == 200
    assert deleted.json() == {"deleted": True, "session_id": s1["id"]}
    assert client.get(f"/api/sessions/{s1['id']}").status_code == 404


def test_chat_stream_persists_turns_and_supports_truncate_branch_and_regenerate(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv("ANTIGRAVITY_LOCAL_CONFIG_DIR", str(tmp_path))

    seen_histories: list[list[dict[str, str]]] = []

    async def fake_stream_chat(**kwargs: Any) -> AsyncIterator[dict[str, Any]]:
        seen_histories.append(list(kwargs.get("history") or []))
        yield {"event": "thought", "data": {"text": "Reasoning..."}}
        yield {"event": "token", "data": {"text": f"Reply to: {kwargs['message']}"}}
        yield {"event": "done", "data": {"session_id": kwargs["session_id"]}}

    monkeypatch.setattr("antigravity_local.api.chat.agent_manager.stream_chat", fake_stream_chat)

    client = TestClient(create_app())

    # Turn 1
    r1 = client.post(
        "/api/chat/stream",
        json={
            "session_id": "conv-1",
            "message": "Hello first turn",
            "model": "qwen2.5",
            "provider": "lmstudio",
        },
    )
    assert r1.status_code == 200
    assert "event: session" in r1.text
    assert 'event: done\ndata: {"session_id": "conv-1"}' in r1.text
    assert seen_histories[-1] == []

    # Turn 2
    r2 = client.post(
        "/api/chat/stream",
        json={
            "session_id": "conv-1",
            "message": "Second turn",
            "model": "qwen2.5",
            "provider": "lmstudio",
        },
    )
    assert r2.status_code == 200
    assert len(seen_histories[-1]) == 2
    assert seen_histories[-1][0]["content"] == "Hello first turn"
    assert seen_histories[-1][1]["content"] == "Reply to: Hello first turn"

    saved = get_session("conv-1")
    assert saved is not None
    assert saved.title == "Hello first turn"
    assert len(saved.messages) == 4
    assert saved.messages[1].thoughts == "Reasoning..."

    # Branch at message index 1 (first assistant reply)
    branch_resp = client.post(
        "/api/sessions/conv-1/branch",
        json={"message_index": 1},
    )
    assert branch_resp.status_code == 201
    branched = branch_resp.json()
    assert branched["parent_session_id"] == "conv-1"
    assert branched["branched_from_message_id"] == saved.messages[1].id
    assert len(branched["messages"]) == 2
    # Source session unchanged
    assert len(get_session("conv-1").messages) == 4

    # Truncate to keep_count=3 (removes 2nd assistant reply, leaving 2nd user prompt at end)
    trunc_resp = client.post(
        "/api/sessions/conv-1/truncate",
        json={"keep_count": 3},
    )
    assert trunc_resp.status_code == 200
    assert len(trunc_resp.json()["messages"]) == 3

    # Regenerate with save_user_message=False
    regen_resp = client.post(
        "/api/chat/stream",
        json={
            "session_id": "conv-1",
            "message": "Second turn",
            "model": "gemma4:26b",
            "provider": "ollama",
            "save_user_message": False,
        },
    )
    assert regen_resp.status_code == 200
    # History passed should exclude the trailing user prompt being regenerated
    assert len(seen_histories[-1]) == 2
    after_regen = get_session("conv-1")
    assert after_regen is not None
    assert len(after_regen.messages) == 4
    assert after_regen.messages[3].model == "gemma4:26b"
    assert after_regen.messages[3].provider == "ollama"


@pytest.mark.asyncio
async def test_agent_manager_reuses_live_agent_and_resets_on_model_switch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    created_agents: list[Any] = []

    class FakeResponse:
        def __init__(self, text: str) -> None:
            self._text = text
            self.thoughts = None

        def __aiter__(self) -> AsyncIterator[str]:
            async def _gen() -> AsyncIterator[str]:
                yield self._text

            return _gen()

    class FakeAgent:
        def __init__(self, config: Any) -> None:
            self.config = config
            self.entered = False
            self.exited = False
            self.prompts: list[str] = []
            created_agents.append(self)

        async def __aenter__(self) -> FakeAgent:
            self.entered = True
            return self

        async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
            self.exited = True

        async def chat(self, prompt: str) -> FakeResponse:
            self.prompts.append(prompt)
            return FakeResponse(f"ok:{len(self.prompts)}")

    monkeypatch.setattr("antigravity_local.services.agent_manager.Agent", FakeAgent)

    manager = AgentManager()
    settings = AppSettings(local_only_lock=True)

    # Turn 1 creates Agent #1
    ev1 = [
        e
        async for e in manager.stream_chat(
            session_id="mem-1",
            message="My name is Alice.",
            model="qwen2.5",
            provider="lmstudio",
            base_url="http://localhost:1234/v1",
            settings=settings,
        )
    ]
    assert ev1[-1]["event"] == "done"
    assert len(created_agents) == 1
    assert created_agents[0].entered is True
    assert created_agents[0].exited is False

    # Turn 2 with same session_id and config reuses Agent #1 without re-creating
    ev2 = [
        e
        async for e in manager.stream_chat(
            session_id="mem-1",
            message="What is my name?",
            model="qwen2.5",
            provider="lmstudio",
            base_url="http://localhost:1234/v1",
            settings=settings,
            history=[
                {"role": "user", "content": "My name is Alice."},
                {"role": "assistant", "content": "ok:1"},
            ],
        )
    ]
    assert ev2[-1]["event"] == "done"
    assert len(created_agents) == 1
    assert created_agents[0].prompts == ["My name is Alice.", "What is my name?"]

    # Turn 3 with a different model closes Agent #1, creates Agent #2, and replays history
    ev3 = [
        e
        async for e in manager.stream_chat(
            session_id="mem-1",
            message="Repeat my name.",
            model="llama3.2",
            provider="ollama",
            base_url="http://localhost:11434/v1",
            settings=settings,
            history=[
                {"role": "user", "content": "My name is Alice."},
                {"role": "assistant", "content": "ok:1"},
                {"role": "user", "content": "What is my name?"},
                {"role": "assistant", "content": "ok:2"},
            ],
        )
    ]
    assert ev3[-1]["event"] == "done"
    assert len(created_agents) == 2
    assert created_agents[0].exited is True
    assert "My name is Alice." in created_agents[1].prompts[0]
    assert "Repeat my name." in created_agents[1].prompts[0]

    await manager.close_all()
    assert created_agents[1].exited is True
