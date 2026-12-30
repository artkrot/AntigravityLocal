"""Tests for recent workspaces, folder browser, @file & image attachments, and Git diff/revert."""

from __future__ import annotations

import base64
import subprocess
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from google.antigravity import types

from antigravity_local.app import create_app
from antigravity_local.services import agent_manager as agent_manager_module
from antigravity_local.services.agent_manager import ChatAttachment, prepare_attachments
from antigravity_local.services.session_store import get_session


def _init_git_repo(repo_dir: Path) -> None:
    subprocess.run(["git", "init"], cwd=str(repo_dir), check=True, capture_output=True)
    subprocess.run(
        ["git", "config", "user.email", "test@example.com"],
        cwd=str(repo_dir),
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["git", "config", "user.name", "Test User"],
        cwd=str(repo_dir),
        check=True,
        capture_output=True,
    )


def test_recent_workspaces_and_folder_browser(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    cfg_dir = tmp_path / "cfg"
    ws_a = tmp_path / "alpha-proj"
    ws_b = tmp_path / "beta-proj"
    (ws_a / "sub_git" / ".git").mkdir(parents=True)
    (ws_a / "sub_plain").mkdir()
    ws_b.mkdir()
    (ws_a / "file.txt").write_text("not a dir", encoding="utf-8")

    monkeypatch.setenv("ANTIGRAVITY_LOCAL_CONFIG_DIR", str(cfg_dir))
    client = TestClient(create_app())

    # Validate records recent workspaces and deduplicates
    r1 = client.post("/api/workspace/validate", json={"path": str(ws_a)})
    assert r1.status_code == 200
    assert r1.json()["valid"] is True
    assert len(r1.json()["recent"]) == 1

    r2 = client.post("/api/workspace/validate", json={"path": str(ws_b)})
    assert r2.status_code == 200
    r3 = client.post("/api/workspace/validate", json={"path": str(ws_a)})
    assert r3.status_code == 200
    recent = client.get("/api/workspace/recent").json()["recent"]
    assert [Path(item["path"]).name for item in recent] == ["alpha-proj", "beta-proj"]

    # Delete one recent workspace
    del_resp = client.delete(f"/api/workspace/recent?path={ws_b}")
    assert del_resp.status_code == 200
    assert [Path(item["path"]).name for item in del_resp.json()["recent"]] == ["alpha-proj"]

    # Browse directory returns subdirectories only + is_git flag
    browse_resp = client.get(f"/api/workspace/browse?path={ws_a}")
    assert browse_resp.status_code == 200
    body = browse_resp.json()
    assert body["current_path"] == str(ws_a.resolve())
    assert [e["name"] for e in body["entries"]] == ["sub_git", "sub_plain"]
    assert body["entries"][0]["is_git"] is True
    assert body["entries"][1]["is_git"] is False

    # Missing directory returns 400
    bad_browse = client.get(f"/api/workspace/browse?path={tmp_path / 'missing'}")
    assert bad_browse.status_code == 400


def test_workspace_files_listing_and_filtering(tmp_path: Path) -> None:
    ws = tmp_path / "repo"
    (ws / "src" / "pkg").mkdir(parents=True)
    (ws / ".git").mkdir()
    (ws / "node_modules" / "dep").mkdir(parents=True)
    (ws / "__pycache__").mkdir()

    (ws / "README.md").write_text("# Hello", encoding="utf-8")
    (ws / "src" / "main.py").write_text("print('hi')", encoding="utf-8")
    (ws / "src" / "pkg" / "utils.py").write_text("x = 1", encoding="utf-8")
    (ws / ".git" / "config").write_text("ignored", encoding="utf-8")
    (ws / "node_modules" / "dep" / "index.js").write_text("ignored", encoding="utf-8")
    (ws / "__pycache__" / "main.cpython-313.pyc").write_bytes(b"\x00")

    client = TestClient(create_app())

    all_resp = client.get(f"/api/workspace/files?workspace={ws}")
    assert all_resp.status_code == 200
    paths = [f["path"] for f in all_resp.json()["files"]]
    assert "README.md" in paths
    assert "src/main.py" in paths
    assert "src/pkg/utils.py" in paths
    assert all(not p.startswith(".git") for p in paths)
    assert all("node_modules" not in p for p in paths)
    assert all("__pycache__" not in p for p in paths)

    filtered = client.get(f"/api/workspace/files?workspace={ws}&q=util")
    assert filtered.status_code == 200
    assert [f["path"] for f in filtered.json()["files"]] == ["src/pkg/utils.py"]


def test_prepare_attachments_and_multimodal_stream(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    cfg_dir = tmp_path / "cfg"
    ws = tmp_path / "ws"
    (ws / "src").mkdir(parents=True)
    (ws / "src" / "app.py").write_text("def greet():\n    return 'hello'\n", encoding="utf-8")
    (ws / "notes.txt").write_text("Important note", encoding="utf-8")
    (tmp_path / "secret.txt").write_text("TOP SECRET", encoding="utf-8")

    monkeypatch.setenv("ANTIGRAVITY_LOCAL_CONFIG_DIR", str(cfg_dir))

    # Explicit file + inline @file mention
    text_out, imgs_out, meta_out = prepare_attachments(
        "Explain @src/app.py and @notes.txt",
        [ChatAttachment(kind="file", name="app.py", path="src/app.py")],
        str(ws),
    )
    assert "def greet():" in text_out
    assert "Important note" in text_out
    assert imgs_out == []
    assert len(meta_out) == 2

    # Path traversal rejected
    with pytest.raises(ValueError, match="escapes"):
        prepare_attachments(
            "Read this",
            [ChatAttachment(kind="file", name="secret.txt", path="../secret.txt")],
            str(ws),
        )

    # Unsupported image MIME rejected
    tiny_png = base64.b64encode(b"\x89PNG\r\n\x1a\n").decode("ascii")
    with pytest.raises(ValueError, match="Unsupported image MIME"):
        prepare_attachments(
            "Check image",
            [
                ChatAttachment(
                    kind="image",
                    name="bad.svg",
                    mime_type="image/svg+xml",
                    data_base64=tiny_png,
                )
            ],
            str(ws),
        )

    # Valid multimodal stream passes [str, types.Image] to Agent.chat and omits base64 from session
    captured_prompts: list[Any] = []

    class FakeResponse:
        def __init__(self, text: str) -> None:
            self._text = text

        def __aiter__(self) -> AsyncIterator[str]:
            async def _gen() -> AsyncIterator[str]:
                yield self._text

            return _gen()

    class FakeAgent:
        def __init__(self, config: Any) -> None:
            self.config = config

        async def __aenter__(self) -> FakeAgent:
            return self

        async def __aexit__(self, *args: Any) -> None:
            return None

        async def chat(self, prompt: Any) -> FakeResponse:
            captured_prompts.append(prompt)
            return FakeResponse("Saw the image and file!")

    monkeypatch.setattr(agent_manager_module, "Agent", FakeAgent)
    client = TestClient(create_app())

    resp = client.post(
        "/api/chat/stream",
        json={
            "session_id": "mm-session",
            "message": "Inspect @notes.txt and this image",
            "model": "qwen2.5-vl",
            "provider": "lmstudio",
            "workspace": str(ws),
            "attachments": [
                {
                    "kind": "image",
                    "name": "shot.png",
                    "mime_type": "image/png",
                    "data_base64": f"data:image/png;base64,{tiny_png}",
                }
            ],
        },
    )
    assert resp.status_code == 200
    assert "Saw the image and file!" in resp.text

    assert len(captured_prompts) == 1
    sent = captured_prompts[0]
    assert isinstance(sent, list)
    assert isinstance(sent[0], str)
    assert "Important note" in sent[0]
    assert isinstance(sent[1], types.Image)
    assert sent[1].mime_type == "image/png"

    saved = get_session("mm-session")
    assert saved is not None
    user_msg = saved.messages[0]
    assert len(user_msg.attachments) == 2
    assert all("data_base64" not in att for att in user_msg.attachments)


def test_git_status_diff_and_revert(tmp_path: Path) -> None:
    non_git = tmp_path / "plain"
    non_git.mkdir()
    client = TestClient(create_app())

    plain_status = client.get(f"/api/workspace/git/status?workspace={non_git}")
    assert plain_status.status_code == 200
    assert plain_status.json() == {"is_git_repo": False, "branch": None, "files": []}

    repo = tmp_path / "gitrepo"
    repo.mkdir()
    _init_git_repo(repo)
    hello = repo / "hello.txt"
    hello.write_text("line 1\nline 2\n", encoding="utf-8")
    subprocess.run(["git", "add", "hello.txt"], cwd=str(repo), check=True, capture_output=True)
    subprocess.run(
        ["git", "commit", "-m", "initial commit"],
        cwd=str(repo),
        check=True,
        capture_output=True,
    )

    # Modify tracked file and create untracked file
    hello.write_text("line 1\nline 2 modified\nline 3\n", encoding="utf-8")
    new_file = repo / "new.py"
    new_file.write_text("print('new')\n", encoding="utf-8")

    st_resp = client.get(f"/api/workspace/git/status?workspace={repo}")
    assert st_resp.status_code == 200
    st = st_resp.json()
    assert st["is_git_repo"] is True
    assert st["branch"]
    by_path = {f["path"]: f for f in st["files"]}
    assert by_path["hello.txt"]["status"] == "M"
    assert by_path["new.py"]["status"] == "??"

    # Diff for tracked file
    diff_tracked = client.get(f"/api/workspace/git/diff?workspace={repo}&path=hello.txt")
    assert diff_tracked.status_code == 200
    assert "+line 2 modified" in diff_tracked.json()["diff"]
    assert "-line 2" in diff_tracked.json()["diff"]

    # Diff for untracked file
    diff_untracked = client.get(f"/api/workspace/git/diff?workspace={repo}&path=new.py")
    assert diff_untracked.status_code == 200
    assert "+print('new')" in diff_untracked.json()["diff"]

    # Path traversal blocked on diff
    bad_diff = client.get(f"/api/workspace/git/diff?workspace={repo}&path=../plain")
    assert bad_diff.status_code == 400

    # Revert tracked file
    rev1 = client.post(
        "/api/workspace/git/revert",
        json={"workspace": str(repo), "path": "hello.txt"},
    )
    assert rev1.status_code == 200
    assert hello.read_text(encoding="utf-8") == "line 1\nline 2\n"

    # Revert untracked file (deletes it)
    rev2 = client.post(
        "/api/workspace/git/revert",
        json={"workspace": str(repo), "path": "new.py"},
    )
    assert rev2.status_code == 200
    assert not new_file.exists()

    clean_st = client.get(f"/api/workspace/git/status?workspace={repo}").json()
    assert clean_st["files"] == []
