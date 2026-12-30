"""Discovery and SDK config builder for MCP servers."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Literal

from google.antigravity import types
from pydantic import BaseModel


class McpServerInfo(BaseModel):
    """Normalized metadata for a configured MCP server."""

    name: str
    transport: Literal["stdio", "http"]
    detail: str


def default_mcp_config_paths() -> list[Path]:
    """Return candidate JSON files containing mcpServers definitions."""
    override = os.environ.get("ANTIGRAVITY_LOCAL_MCP_CONFIG")
    if override:
        return [Path(p).expanduser() for p in override.split(os.pathsep) if p.strip()]

    home = Path.home()
    return [
        home / ".antigravity-local" / "mcp_servers.json",
        home / ".gemini" / "antigravity" / "mcp_config.json",
    ]


def load_mcp_raw_configs(paths: list[Path] | None = None) -> dict[str, dict[str, Any]]:
    """Load and merge mcpServers entries from candidate JSON config files."""
    config_paths = paths if paths is not None else default_mcp_config_paths()
    merged: dict[str, dict[str, Any]] = {}

    for path in config_paths:
        if not path.is_file():
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError):
            continue
        if not isinstance(data, dict):
            continue
        servers = data.get("mcpServers")
        if not isinstance(servers, dict):
            continue
        for name, cfg in servers.items():
            if isinstance(name, str) and isinstance(cfg, dict) and not cfg.get("disabled"):
                merged[name] = cfg

    return merged


def discover_mcp_servers(paths: list[Path] | None = None) -> list[McpServerInfo]:
    """Return normalized metadata for all discovered MCP servers."""
    raw = load_mcp_raw_configs(paths)
    servers: list[McpServerInfo] = []

    for name, cfg in sorted(raw.items(), key=lambda kv: kv[0].lower()):
        command = cfg.get("command")
        url = cfg.get("url") or cfg.get("serverUrl")
        if command:
            args = cfg.get("args") or []
            detail = " ".join([str(command), *[str(a) for a in args]])
            servers.append(McpServerInfo(name=name, transport="stdio", detail=detail))
        elif url:
            servers.append(McpServerInfo(name=name, transport="http", detail=str(url)))

    return servers


def build_sdk_mcp_servers(
    enabled_names: list[str],
    paths: list[Path] | None = None,
) -> list[Any]:
    """Convert enabled MCP server names into google.antigravity MCP config objects."""
    if not enabled_names:
        return []

    raw = load_mcp_raw_configs(paths)
    enabled_set = set(enabled_names)
    sdk_servers: list[Any] = []

    for name, cfg in raw.items():
        if name not in enabled_set:
            continue
        command = cfg.get("command")
        url = cfg.get("url") or cfg.get("serverUrl")
        if command:
            sdk_servers.append(
                types.McpStdioServer(
                    name=name,
                    command=str(command),
                    args=[str(a) for a in (cfg.get("args") or [])],
                    env=cfg.get("env") or None,
                )
            )
        elif url:
            sdk_servers.append(
                types.McpStreamableHttpServer(
                    name=name,
                    url=str(url),
                    headers=cfg.get("headers") or None,
                )
            )

    return sdk_servers
