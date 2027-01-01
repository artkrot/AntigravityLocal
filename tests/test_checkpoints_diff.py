"""Tests for file checkpoints, one-click rollback, and per-hunk diff review."""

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
from antigravity_local.services.agent_manager import AgentManager
from antigravity_local.services.checkpoints import (
    create_file_checkpoint,
    get_checkpoint_diff,
    list_checkpoints,
    restore_checkpoint,
)
from antigravity_local.services.diff_review import apply_selected_hunks, compute_hunks


def test_checkpoints_create_diff_and_restore_existing_and_new_files(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv("ANTIGRAVITY_LOCAL_CONFIG_DIR", str(tmp_path / "cfg"))
    ws = tmp_path / "ws"
    ws.mkdir()

    existing = ws / "notes.txt"
    existing.write_text("line 1\nline 2\n", encoding="utf-8")

    # Snapshot existing file before edit
    cp1 = create_file_checkpoint("sess-cp", str(ws), "notes.txt", "edit_file", call_id="c1")
    assert cp1 is not None
    assert cp1.existed_before is True

    existing.write_text("line 1\nmodified line 2\n", encoding="utf-8")
    diff_info = get_checkpoint_diff("sess-cp", cp1.id)
    assert "-line 2" in diff_info["diff"]
    assert "+modified line 2" in diff_info["diff"]

    restored1 = restore_checkpoint("sess-cp", cp1.id)
    assert restored1.restored is True
    assert existing.read_text(encoding="utf-8") == "line 1\nline 2\n"

    # Snapshot non-existent file before creation
    new_file = ws / "created.txt"
    cp2 = create_file_checkpoint("sess-cp", str(ws), "created.txt", "create_file", call_id="c2")
    assert cp2 is not None
    assert cp2.existed_before is False
    new_file.write_text("hello", encoding="utf-8")
    assert new_file.is_file()

    restore_checkpoint("sess-cp", cp2.id)
    assert not new_file.exists()

    # Path traversal outside workspace must be ignored
    assert create_file_checkpoint("sess-cp", str(ws), "../outside.txt", "edit_file") is None
    assert len(list_checkpoints("sess-cp")) == 2


def test_compute_hunks_and_selective_hunk_application() -> None:
    old_text = "\n".join([f"line {i}" for i in range(1, 25)]) + "\n"
    lines = old_text.splitlines(keepends=True)
    lines[1] = "line 2 CHANGED\n"
    lines[20] = "line 21 CHANGED\n"
    new_text = "".join(lines)

    hunks = compute_hunks(old_text, new_text, "sample.py")
    assert len(hunks) == 2

    # Accept all -> exact new_text
    assert apply_selected_hunks(old_text, new_text, {0, 1}) == new_text
    # Accept none -> exact old_text
    assert apply_selected_hunks(old_text, new_text, set()) == old_text
    # Accept only hunk 0 -> hunk 0 applied, hunk 1 remains original
    partial = apply_selected_hunks(old_text, new_text, {0})
    assert "line 2 CHANGED" in partial
    assert "line 21 CHANGED" not in partial
    assert "line 21\n" in partial


@pytest.mark.asyncio
async def test_tool_hook_creates_checkpoint_and_supports_partial_hunk_approval(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv("ANTIGRAVITY_LOCAL_CONFIG_DIR", str(tmp_path / "cfg"))
    ws = tmp_path / "ws"
    ws.mkdir()

    target = ws / "app.py"
    old_text = "\n".join([f"row_{i} = {i}" for i in range(1, 25)]) + "\n"
    target.write_text(old_text, encoding="utf-8")

    manager = AgentManager()
    settings = AppSettings(require_tool_approval=True)

    class FakeResponse:
        def __aiter__(self) -> AsyncIterator[str]:
            async def _gen() -> AsyncIterator[str]:
                yield "Updated."

            return _gen()

    hook_allows: list[tuple[bool, str]] = []

    class FakeAgent:
        def __init__(self, config: Any) -> None:
            self.hooks = list(getattr(config, "hooks", None) or [])

        async def __aenter__(self) -> FakeAgent:
            return self

        async def __aexit__(self, *args: Any) -> None:
            return None

        async def chat(self, prompt: str) -> FakeResponse:
            ctx = HookContext()
            res = await self.hooks[0].run(
                ctx,
                ToolCall(
                    id="edit-1",
                    name="edit_file",
                    args={
                        "Path": "app.py",
                        "Edits": [
                            {"Target": "row_2 = 2", "Replacement": "row_2 = 200"},
                            {"Target": "row_22 = 22", "Replacement": "row_22 = 2200"},
                        ],
                    },
                ),
            )
            hook_allows.append((res.allow, res.message))
            if res.allow:
                await self.hooks[1].run(ctx, ToolResult(id="edit-1", name="edit_file", result="ok"))
            return FakeResponse()

    monkeypatch.setattr("antigravity_local.services.agent_manager.Agent", FakeAgent)

    events: list[dict[str, Any]] = []

    async def _run() -> None:
        async for ev in manager.stream_chat(
            session_id="s-hunk-1",
            message="Update app.py",
            model="qwen2.5",
            provider="lmstudio",
            base_url="http://localhost:1234/v1",
            settings=settings,
            workspace=str(ws),
        ):
            events.append(ev)
            if ev["event"] == "tool_approval_required":
                hunks = ev["data"]["diff_review"]["hunks"]
                assert len(hunks) == 2
                # Accept only hunk 0, reject hunk 1
                assert manager.resolve_tool_approval(
                    ev["data"]["approval_id"],
                    approved=True,
                    accepted_hunk_ids=[0],
                )

    await asyncio.wait_for(_run(), timeout=5.0)
    await manager.close_all()

    # Partial merge was applied directly and underlying full-write tool was skipped
    assert hook_allows[0][0] is False
    assert "Applied 1/2 selected hunk(s)" in hook_allows[0][1]

    updated = target.read_text(encoding="utf-8")
    assert "row_2 = 200" in updated
    assert "row_22 = 22\n" in updated
    assert "row_22 = 2200" not in updated

    assert any(e["event"] == "checkpoint_created" for e in events)
    cps = list_checkpoints("s-hunk-1")
    assert len(cps) == 1
    restore_checkpoint("s-hunk-1", cps[0].id)
    assert target.read_text(encoding="utf-8") == old_text


def test_workspace_checkpoints_and_diff_review_endpoints(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv("ANTIGRAVITY_LOCAL_CONFIG_DIR", str(tmp_path / "cfg"))
    ws = tmp_path / "ws"
    ws.mkdir()
    sample = ws / "hello.txt"
    sample.write_text("a\nb\nc\n", encoding="utf-8")

    client = TestClient(create_app())

    preview = client.post(
        "/api/workspace/diff-review/preview",
        json={"workspace": str(ws), "path": "hello.txt", "proposed_content": "a\nB\nc\n"},
    )
    assert preview.status_code == 200
    assert len(preview.json()["hunks"]) == 1

    applied = client.post(
        "/api/workspace/diff-review/apply",
        json={
            "workspace": str(ws),
            "path": "hello.txt",
            "proposed_content": "a\nB\nc\n",
            "accepted_hunk_ids": [0],
            "session_id": "api-cp-sess",
        },
    )
    assert applied.status_code == 200
    assert applied.json()["applied_hunks"] == 1
    assert sample.read_text(encoding="utf-8") == "a\nB\nc\n"

    listed = client.get("/api/workspace/checkpoints?session_id=api-cp-sess")
    assert listed.status_code == 200
    cps = listed.json()["checkpoints"]
    assert len(cps) == 1
    cp_id = cps[0]["id"]

    diff_resp = client.get(f"/api/workspace/checkpoints/{cp_id}/diff?session_id=api-cp-sess")
    assert diff_resp.status_code == 200
    assert "-b" in diff_resp.json()["diff"]
    assert "+B" in diff_resp.json()["diff"]

    restored = client.post(
        f"/api/workspace/checkpoints/{cp_id}/restore",
        json={"session_id": "api-cp-sess"},
    )
    assert restored.status_code == 200
    assert restored.json()["restored"] is True
    assert sample.read_text(encoding="utf-8") == "a\nb\nc\n"
