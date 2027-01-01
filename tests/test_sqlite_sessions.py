"""Tests for SQLite + FTS5 session storage, legacy migration, tags/folders/pinning, and pagination."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from antigravity_local.app import create_app
from antigravity_local.services.session_store import (
    ChatMessage,
    append_message,
    create_session,
    get_session,
    get_sessions_db_path,
    get_sessions_dir,
    list_sessions,
)


def test_sqlite_fts5_search_and_legacy_json_migration(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv("ANTIGRAVITY_LOCAL_CONFIG_DIR", str(tmp_path))

    # Seed a legacy per-file JSON session before SQLite is initialized
    legacy_dir = get_sessions_dir()
    legacy_dir.mkdir(parents=True, exist_ok=True)
    legacy_file = legacy_dir / "legacy-1.json"
    legacy_file.write_text(
        json.dumps(
            {
                "id": "legacy-1",
                "title": "Legacy Migration Chat",
                "created_at": "2026-12-30T00:00:00+00:00",
                "updated_at": "2026-12-30T00:00:00+00:00",
                "mode": "single",
                "messages": [
                    {"id": "m1", "role": "user", "content": "Investigate quantum entanglement"},
                    {"id": "m2", "role": "assistant", "content": "Checking Bell inequalities."},
                ],
            }
        ),
        encoding="utf-8",
    )

    loaded = get_session("legacy-1")
    assert loaded is not None
    assert loaded.title == "Legacy Migration Chat"
    assert len(loaded.messages) == 2
    assert get_sessions_db_path().is_file()
    assert not legacy_file.exists()
    assert (legacy_dir / "legacy-1.json.migrated").is_file()

    # Create another SQLite session and verify FTS5 search
    s2 = create_session(title="FastAPI Security", folder="backend", tags=["auth", "hardening"])
    append_message(s2.id, ChatMessage(role="user", content="Configure TrustedHostMiddleware"))

    assert [s.id for s in list_sessions("entanglement")] == ["legacy-1"]
    assert [s.id for s in list_sessions("TrustedHost")] == [s2.id]
    assert [s.id for s in list_sessions("hardening")] == [s2.id]


def test_session_pinning_folders_tags_and_pagination_api(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv("ANTIGRAVITY_LOCAL_CONFIG_DIR", str(tmp_path))
    client = TestClient(create_app())

    s1 = client.post("/api/sessions", json={"title": "Older Unpinned"}).json()
    s2 = client.post("/api/sessions", json={"title": "Newer Unpinned"}).json()

    # Pin s1 and assign folder + tags
    patch_resp = client.patch(
        f"/api/sessions/{s1['id']}",
        json={"pinned": True, "folder": "work", "tags": ["urgent", "api"]},
    )
    assert patch_resp.status_code == 200
    assert patch_resp.json()["pinned"] is True
    assert patch_resp.json()["folder"] == "work"
    assert patch_resp.json()["tags"] == ["urgent", "api"]

    # Pinned session sorts ahead of newer unpinned session
    all_list = client.get("/api/sessions").json()["sessions"]
    assert [s["id"] for s in all_list[:2]] == [s1["id"], s2["id"]]

    # Filter by folder, tag, and pinned_only
    by_folder = client.get("/api/sessions?folder=work").json()["sessions"]
    assert [s["id"] for s in by_folder] == [s1["id"]]

    by_tag = client.get("/api/sessions?tag=urgent").json()["sessions"]
    assert [s["id"] for s in by_tag] == [s1["id"]]

    by_pin = client.get("/api/sessions?pinned_only=true").json()["sessions"]
    assert [s["id"] for s in by_pin] == [s1["id"]]

    # Populate 35 messages and verify pagination endpoint
    for i in range(35):
        append_message(
            s2["id"],
            ChatMessage(role="user" if i % 2 == 0 else "assistant", content=f"Msg {i}"),
        )

    page1 = client.get(f"/api/sessions/{s2['id']}/messages?limit=10").json()
    assert page1["total_messages"] == 35
    assert page1["start_index"] == 25
    assert page1["end_index"] == 35
    assert page1["has_more"] is True
    assert page1["messages"][0]["content"] == "Msg 25"
    assert page1["messages"][-1]["content"] == "Msg 34"

    page2 = client.get(f"/api/sessions/{s2['id']}/messages?limit=10&before=25").json()
    assert page2["start_index"] == 15
    assert page2["end_index"] == 25
    assert page2["has_more"] is True
    assert page2["messages"][0]["content"] == "Msg 15"
