"""Unit tests for Workspace validation, SKILL.md discovery, and MCP config loading."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from google.antigravity import types

from antigravity_local.app import create_app
from antigravity_local.services.mcp_loader import build_sdk_mcp_servers, discover_mcp_servers
from antigravity_local.services.skills_loader import discover_skills


def test_discover_skills_frontmatter_and_fallback(tmp_path: Path) -> None:
    skill_a = tmp_path / "alpha-skill"
    skill_a.mkdir()
    (skill_a / "SKILL.md").write_text(
        "---\nname: alpha\ndescription: First test skill\n---\n# Alpha\n",
        encoding="utf-8",
    )

    skill_b = tmp_path / "beta-skill"
    skill_b.mkdir()
    (skill_b / "SKILL.md").write_text("# No frontmatter here\n", encoding="utf-8")

    found = discover_skills(roots=[tmp_path])
    assert len(found) == 2
    assert found[0].name == "alpha"
    assert found[0].description == "First test skill"
    assert found[1].name == "beta-skill"


def test_discover_and_build_mcp_servers(tmp_path: Path) -> None:
    cfg_path = tmp_path / "mcp.json"
    cfg_path.write_text(
        json.dumps(
            {
                "mcpServers": {
                    "math": {
                        "command": "python",
                        "args": ["math_server.py"],
                    },
                    "remote_docs": {
                        "url": "https://example.com/mcp",
                        "headers": {"Authorization": "Bearer tok"},
                    },
                    "disabled_srv": {
                        "command": "node",
                        "disabled": True,
                    },
                }
            }
        ),
        encoding="utf-8",
    )

    servers = discover_mcp_servers(paths=[cfg_path])
    assert [s.name for s in servers] == ["math", "remote_docs"]
    assert servers[0].transport == "stdio"
    assert servers[1].transport == "http"

    sdk_objs = build_sdk_mcp_servers(["math", "remote_docs"], paths=[cfg_path])
    assert len(sdk_objs) == 2
    assert isinstance(sdk_objs[0], types.McpStdioServer)
    assert isinstance(sdk_objs[1], types.McpStreamableHttpServer)


def test_workspace_api_capabilities_and_validate(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    skills_dir = tmp_path / "skills"
    (skills_dir / "my-skill").mkdir(parents=True)
    (skills_dir / "my-skill" / "SKILL.md").write_text(
        "---\nname: my-skill\ndescription: Demo\n---\n",
        encoding="utf-8",
    )

    mcp_file = tmp_path / "mcp.json"
    mcp_file.write_text(
        json.dumps({"mcpServers": {"fs": {"command": "npx", "args": ["fs-mcp"]}}}),
        encoding="utf-8",
    )

    monkeypatch.setenv("ANTIGRAVITY_LOCAL_SKILLS_DIR", str(skills_dir))
    monkeypatch.setenv("ANTIGRAVITY_LOCAL_MCP_CONFIG", str(mcp_file))

    client = TestClient(create_app())

    caps = client.get("/api/workspace/capabilities")
    assert caps.status_code == 200
    data = caps.json()
    assert len(data["skills"]) == 1
    assert data["skills"][0]["name"] == "my-skill"
    assert len(data["mcp_servers"]) == 1
    assert data["mcp_servers"][0]["name"] == "fs"

    valid_resp = client.post("/api/workspace/validate", json={"path": str(tmp_path)})
    assert valid_resp.status_code == 200
    assert valid_resp.json()["valid"] is True

    missing_resp = client.post(
        "/api/workspace/validate",
        json={"path": str(tmp_path / "does-not-exist")},
    )
    assert missing_resp.status_code == 200
    assert missing_resp.json()["valid"] is False
