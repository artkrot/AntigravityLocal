"""LM Studio server detection and auto-start helpers."""

from __future__ import annotations

import asyncio
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any

import httpx

from antigravity_local.config import AppSettings, is_loopback_url

PROBE_TIMEOUT_SECONDS = 1.5


def find_lms_cli() -> str | None:
    """Locate LM Studio's `lms` CLI binary if installed."""
    on_path = shutil.which("lms")
    if on_path:
        return on_path

    home = Path.home()
    candidates = [
        home / ".lmstudio" / "bin" / "lms.exe",
        home / ".cache" / "lm-studio" / "bin" / "lms.exe",
        home / ".lmstudio" / "bin" / "lms",
    ]
    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)
    return None


def find_lmstudio_exe() -> str | None:
    """Locate the LM Studio desktop executable on Windows if installed."""
    local_app_data = os.environ.get("LOCALAPPDATA")
    if not local_app_data:
        return None
    base = Path(local_app_data)
    candidates = [
        base / "Programs" / "LM Studio" / "LM Studio.exe",
        base / "LM-Studio" / "LM Studio.exe",
    ]
    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)
    return None


async def is_lmstudio_online(
    settings: AppSettings,
    client: httpx.AsyncClient | None = None,
) -> bool:
    """Return True if the configured LM Studio server responds to `/models`."""
    base_url = settings.lmstudio_url.rstrip("/")
    if settings.local_only_lock and not is_loopback_url(base_url):
        return False

    owns_client = client is None
    if owns_client:
        client = httpx.AsyncClient()
    assert client is not None

    try:
        resp = await client.get(f"{base_url}/models", timeout=PROBE_TIMEOUT_SECONDS)
        return resp.status_code < 500
    except Exception:
        return False
    finally:
        if owns_client:
            await client.aclose()


async def get_lmstudio_status(
    settings: AppSettings,
    client: httpx.AsyncClient | None = None,
) -> dict[str, Any]:
    """Return LM Studio connectivity status and local auto-start availability."""
    online = await is_lmstudio_online(settings, client=client)
    lms_cli = find_lms_cli()
    app_exe = find_lmstudio_exe()
    return {
        "online": online,
        "url": settings.lmstudio_url.rstrip("/"),
        "lms_cli": lms_cli,
        "app_exe": app_exe,
        "can_autostart": bool(lms_cli or app_exe),
    }


async def start_lmstudio_server(settings: AppSettings) -> dict[str, Any]:
    """Attempt to start LM Studio's local server via `lms` CLI or desktop app."""
    if await is_lmstudio_online(settings):
        return {
            "started": True,
            "online": True,
            "method": "already_running",
            "message": "LM Studio server is already running.",
        }

    lms_cli = find_lms_cli()
    if lms_cli:
        try:
            proc = await asyncio.create_subprocess_exec(
                lms_cli,
                "server",
                "start",
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            await asyncio.wait_for(proc.communicate(), timeout=10.0)
        except Exception as exc:
            return {
                "started": False,
                "online": False,
                "method": "lms_cli",
                "message": f"Failed to run lms server start: {exc}",
            }

        online = await is_lmstudio_online(settings)
        return {
            "started": True,
            "online": online,
            "method": "lms_cli",
            "message": (
                "LM Studio server started."
                if online
                else "Ran `lms server start`, but the server is still warming up. Click Refresh in a moment."
            ),
        }

    app_exe = find_lmstudio_exe()
    if app_exe:
        try:
            creationflags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(
                subprocess, "CREATE_NEW_PROCESS_GROUP", 0
            )
            subprocess.Popen(
                [app_exe],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=creationflags,
            )
            return {
                "started": True,
                "online": False,
                "method": "app_launch",
                "message": "Launched LM Studio app. Enable Local Server in the Developer tab, then click Refresh.",
            }
        except Exception as exc:
            return {
                "started": False,
                "online": False,
                "method": "app_launch",
                "message": f"Failed to launch LM Studio: {exc}",
            }

    return {
        "started": False,
        "online": False,
        "method": "none",
        "message": "LM Studio was not found automatically. Start LM Studio manually or install it from https://lmstudio.ai.",
    }
