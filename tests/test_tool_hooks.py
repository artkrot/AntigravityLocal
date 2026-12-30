"""Tests for SDK tool lifecycle hooks, SSE tool events, and human-in-the-loop approval."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from google.antigravity.hooks.hooks import HookContext
from google.antigravity.types import ToolCall, ToolResult

from antigravity_local.app import create_app
from antigravity_local.config import AppSettings
from antigravity_local.services.agent_manager import (
    AgentManager,
    OrchestrationConfig,
    OrchestrationRoleConfig,
    requires_tool_approval,
)
from antigravity_local.services.session_store import (
    ChatMessage,
    SessionRecord,
    ToolCallRecord,
    export_session_markdown,
    get_session,
)


def test_requires_tool_approval_classification() -> None:
    # Builtin write/exec tools require approval
    assert requires_tool_approval("run_command") is True
    assert requires_tool_approval("create_file") is True
    assert requires_tool_approval("edit_file") is True
    assert requires_tool_approval("run_workflow") is True

    # Builtin read-only tools do not require approval
    assert requires_tool_approval("view_file") is False
    assert requires_tool_approval("list_directory") is False
    assert requires_tool_approval("search_directory") is False
    assert requires_tool_approval("find_file") is False
    assert requires_tool_approval("read_url_content") is False

    # MCP read-only vs write-capable tools
    assert requires_tool_approval("get_object", server_name="freecad") is False
    assert requires_tool_approval("list_documents", server_name="freecad") is False
    assert requires_tool_approval("create_object", server_name="freecad") is True
    assert requires_tool_approval("execute_code", server_name="freecad") is True
    assert requires_tool_approval("delete_object", server_name="freecad") is True
    assert requires_tool_approval("status_reset", server_name="freecad") is True
    assert requires_tool_approval("read_and_clear", server_name="freecad") is True


@pytest.mark.asyncio
async def test_stream_chat_emits_tool_start_and_tool_end(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    manager = AgentManager()
    settings = AppSettings(require_tool_approval=False)

    class FakeResponse:
        def __init__(self, tokens: list[str]) -> None:
            self._tokens = tokens

        def __aiter__(self) -> AsyncIterator[str]:
            async def _gen() -> AsyncIterator[str]:
                for tok in self._tokens:
                    yield tok

            return _gen()

    class FakeAgent:
        def __init__(self, config: Any) -> None:
            self.config = config
            self.hooks = list(getattr(config, "hooks", None) or [])

        async def __aenter__(self) -> "FakeAgent":
            return self

        async def __aexit__(self, *args: Any) -> None:
            return None

        async def chat(self, prompt: str) -> FakeResponse:
            ctx = HookContext()
            pre_hook = self.hooks[0]
            post_hook = self.hooks[1]

            tc = ToolCall(
                id="call-1",
                name="view_file",
                args={"path": "README.md"},
            )
            res = await pre_hook.run(ctx, tc)
            assert res.allow is True

            tr = ToolResult(
                id="call-1",
                name="view_file",
                result="file contents",
            )
            await post_hook.run(ctx, tr)
            return FakeResponse(["Done."])

    monkeypatch.setattr("antigravity_local.services.agent_manager.Agent", FakeAgent)

    events: list[dict[str, Any]] = []
    async for ev in manager.stream_chat(
        session_id="s-tool-1",
        message="Read README",
        model="qwen2.5",
        provider="lmstudio",
        base_url="http://localhost:1234/v1",
        settings=settings,
    ):
        events.append(ev)

    await manager.close_all()

    names = [e["event"] for e in events]
    assert "tool_start" in names
    assert "tool_end" in names
    assert names.index("tool_start") < names.index("tool_end") < names.index("token")

    start_ev = next(e for e in events if e["event"] == "tool_start")
    assert start_ev["data"]["call_id"] == "call-1"
    assert start_ev["data"]["name"] == "view_file"
    assert start_ev["data"]["args"] == {"path": "README.md"}
    assert start_ev["data"]["approval_required"] is False

    end_ev = next(e for e in events if e["event"] == "tool_end")
    assert end_ev["data"]["call_id"] == "call-1"
    assert end_ev["data"]["status"] == "completed"
    assert end_ev["data"]["output"] == "file contents"
    assert isinstance(end_ev["data"]["duration_ms"], int)


@pytest.mark.asyncio
async def test_stream_chat_approval_gate_approve_and_deny(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    manager = AgentManager()
    settings = AppSettings(require_tool_approval=True)

    hook_decisions: list[tuple[str, bool, str]] = []

    class FakeResponse:
        def __aiter__(self) -> AsyncIterator[str]:
            async def _gen() -> AsyncIterator[str]:
                yield "Finished."

            return _gen()

    class FakeAgent:
        def __init__(self, config: Any) -> None:
            self.hooks = list(getattr(config, "hooks", None) or [])

        async def __aenter__(self) -> "FakeAgent":
            return self

        async def __aexit__(self, *args: Any) -> None:
            return None

        async def chat(self, prompt: str) -> FakeResponse:
            ctx = HookContext()
            pre_hook = self.hooks[0]
            post_hook = self.hooks[1]

            # 1. Read-only tool should bypass approval
            ro_res = await pre_hook.run(
                ctx,
                ToolCall(id="ro-1", name="view_file", args={"path": "a.py"}),
            )
            hook_decisions.append(("ro-1", ro_res.allow, ro_res.message))
            await post_hook.run(ctx, ToolResult(id="ro-1", name="view_file", result="ok"))

            # 2. Write/exec tool should pause for approval (will be approved)
            w_res = await pre_hook.run(
                ctx,
                ToolCall(id="cmd-1", name="run_command", args={"CommandLine": "echo hi"}),
            )
            hook_decisions.append(("cmd-1", w_res.allow, w_res.message))
            if w_res.allow:
                await post_hook.run(ctx, ToolResult(id="cmd-1", name="run_command", result="hi"))

            # 3. Write/exec tool should pause for approval (will be denied)
            d_res = await pre_hook.run(
                ctx,
                ToolCall(id="cmd-2", name="edit_file", args={"Path": "x.py"}),
            )
            hook_decisions.append(("cmd-2", d_res.allow, d_res.message))
            return FakeResponse()

    monkeypatch.setattr("antigravity_local.services.agent_manager.Agent", FakeAgent)

    events: list[dict[str, Any]] = []

    async def _run() -> None:
        async for ev in manager.stream_chat(
            session_id="s-approval",
            message="Run tools",
            model="qwen2.5",
            provider="lmstudio",
            base_url="http://localhost:1234/v1",
            settings=settings,
        ):
            events.append(ev)
            if ev["event"] == "tool_approval_required":
                aid = ev["data"]["approval_id"]
                name = ev["data"]["name"]
                if name == "run_command":
                    assert manager.resolve_tool_approval(aid, approved=True) is True
                elif name == "edit_file":
                    assert (
                        manager.resolve_tool_approval(
                            aid, approved=False, reason="Blocked by test"
                        )
                        is True
                    )

    await asyncio.wait_for(_run(), timeout=5.0)
    await manager.close_all()

    assert hook_decisions[0] == ("ro-1", True, "")
    assert hook_decisions[1] == ("cmd-1", True, "")
    assert hook_decisions[2] == ("cmd-2", False, "Blocked by test")

    approval_reqs = [e for e in events if e["event"] == "tool_approval_required"]
    assert [e["data"]["name"] for e in approval_reqs] == ["run_command", "edit_file"]

    end_by_id = {
        e["data"]["call_id"]: e["data"]
        for e in events
        if e["event"] == "tool_end"
    }
    assert end_by_id["ro-1"]["status"] == "completed"
    assert end_by_id["cmd-1"]["status"] == "completed"
    assert end_by_id["cmd-2"]["status"] == "denied"
    assert end_by_id["cmd-2"]["error"] == "Blocked by test"
    assert end_by_id["cmd-2"]["duration_ms"] is None


@pytest.mark.asyncio
async def test_stop_while_awaiting_approval_cleans_up_pending(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    manager = AgentManager()
    settings = AppSettings(require_tool_approval=True)

    class FakeAgent:
        def __init__(self, config: Any) -> None:
            self.hooks = list(getattr(config, "hooks", None) or [])

        async def __aenter__(self) -> "FakeAgent":
            return self

        async def __aexit__(self, *args: Any) -> None:
            return None

        async def chat(self, prompt: str) -> Any:
            ctx = HookContext()
            await self.hooks[0].run(
                ctx,
                ToolCall(id="hang-1", name="run_command", args={"CommandLine": "sleep 10"}),
            )
            raise AssertionError("Should not reach after stop()")

    monkeypatch.setattr("antigravity_local.services.agent_manager.Agent", FakeAgent)

    events: list[dict[str, Any]] = []

    async def _run() -> None:
        async for ev in manager.stream_chat(
            session_id="s-stop-approval",
            message="Run command",
            model="qwen2.5",
            provider="lmstudio",
            base_url="http://localhost:1234/v1",
            settings=settings,
        ):
            events.append(ev)
            if ev["event"] == "tool_approval_required":
                assert manager.stop("s-stop-approval") is True

    await asyncio.wait_for(_run(), timeout=5.0)
    await manager.close_all()

    assert manager._pending_approvals == {}
    assert any(e["event"] == "stopped" for e in events)


@pytest.mark.asyncio
async def test_stream_orchestration_emits_role_tagged_tool_events(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    manager = AgentManager()
    settings = AppSettings(require_tool_approval=False)
    orch = OrchestrationConfig(
        enabled=True,
        roles=[
            OrchestrationRoleConfig(
                role="planner",
                model="qwen2.5",
                provider="lmstudio",
                base_url="http://localhost:1234/v1",
            )
        ],
    )

    class FakeResponse:
        def __aiter__(self) -> AsyncIterator[str]:
            async def _gen() -> AsyncIterator[str]:
                yield "Plan ready."

            return _gen()

    class FakeAgent:
        def __init__(self, config: Any) -> None:
            self.hooks = list(getattr(config, "hooks", None) or [])

        async def __aenter__(self) -> "FakeAgent":
            return self

        async def __aexit__(self, *args: Any) -> None:
            return None

        async def chat(self, prompt: str) -> FakeResponse:
            ctx = HookContext()
            await self.hooks[0].run(ctx, ToolCall(id="p1", name="view_file", args={"path": "x"}))
            await self.hooks[1].run(ctx, ToolResult(id="p1", name="view_file", result="ok"))
            return FakeResponse()

    monkeypatch.setattr("antigravity_local.services.agent_manager.Agent", FakeAgent)

    events: list[dict[str, Any]] = []
    async for ev in manager.stream_orchestration(
        session_id="s-orch-tool",
        message="Plan",
        orchestration=orch,
        settings=settings,
    ):
        events.append(ev)

    start_ev = next(e for e in events if e["event"] == "tool_start")
    end_ev = next(e for e in events if e["event"] == "tool_end")
    assert start_ev["data"]["role"] == "planner"
    assert end_ev["data"]["role"] == "planner"


def test_export_session_markdown_fences_triple_backticks_in_tool_output() -> None:
    session = SessionRecord(
        id="fence-test",
        title="Fence Test",
        messages=[
            ChatMessage(
                role="assistant",
                content="Done.",
                tool_calls=[
                    ToolCallRecord(
                        call_id="c1",
                        name="view_file",
                        status="completed",
                        output="```python\nprint('hi')\n```",
                    )
                ],
            )
        ],
    )
    md = export_session_markdown(session)
    assert "````\n```python\nprint('hi')\n```\n````" in md


def test_tool_approval_endpoint_and_session_persistence(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv("ANTIGRAVITY_LOCAL_CONFIG_DIR", str(tmp_path))

    called: list[tuple[str, bool, str | None]] = []

    def fake_resolve(approval_id: str, approved: bool, reason: str | None = None) -> bool:
        called.append((approval_id, approved, reason))
        return approval_id == "valid-123"

    monkeypatch.setattr(
        "antigravity_local.api.chat.agent_manager.resolve_tool_approval",
        fake_resolve,
    )

    async def fake_stream_chat(**kwargs: Any) -> AsyncIterator[dict[str, Any]]:
        yield {
            "event": "tool_start",
            "data": {
                "call_id": "c1",
                "name": "run_command",
                "server_name": None,
                "args": {"CommandLine": "pytest"},
                "approval_required": True,
            },
        }
        yield {
            "event": "tool_approval_resolved",
            "data": {
                "approval_id": "valid-123",
                "call_id": "c1",
                "name": "run_command",
                "approved": True,
                "reason": None,
            },
        }
        yield {
            "event": "tool_end",
            "data": {
                "call_id": "c1",
                "name": "run_command",
                "server_name": None,
                "output": "35 passed",
                "error": None,
                "status": "completed",
                "duration_ms": 42,
            },
        }
        yield {"event": "token", "data": {"text": "All tests passed."}}
        yield {"event": "done", "data": {"session_id": kwargs["session_id"]}}

    monkeypatch.setattr("antigravity_local.api.chat.agent_manager.stream_chat", fake_stream_chat)

    client = TestClient(create_app())

    ok_resp = client.post(
        "/api/chat/tool-approval",
        json={"approval_id": "valid-123", "approved": True},
    )
    assert ok_resp.status_code == 200
    assert ok_resp.json() == {"resolved": True, "approval_id": "valid-123", "approved": True}

    missing_resp = client.post(
        "/api/chat/tool-approval",
        json={"approval_id": "unknown", "approved": False},
    )
    assert missing_resp.status_code == 404
    assert called == [("valid-123", True, None), ("unknown", False, None)]

    stream_resp = client.post(
        "/api/chat/stream",
        json={
            "session_id": "tool-sess",
            "message": "Run tests",
            "model": "qwen2.5",
            "provider": "lmstudio",
            "require_tool_approval": True,
        },
    )
    assert stream_resp.status_code == 200
    assert "event: tool_start" in stream_resp.text
    assert "event: tool_end" in stream_resp.text

    saved = get_session("tool-sess")
    assert saved is not None
    assert len(saved.messages) == 2
    assistant_msg = saved.messages[1]
    assert len(assistant_msg.tool_calls) == 1
    tc = assistant_msg.tool_calls[0]
    assert tc.name == "run_command"
    assert tc.status == "completed"
    assert tc.approved is True
    assert tc.duration_ms == 42
    assert tc.output == "35 passed"

    md = export_session_markdown(saved)
    assert "Tool: run_command — completed (42 ms)" in md
    assert "35 passed" in md
