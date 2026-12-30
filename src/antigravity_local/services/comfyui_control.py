"""Local ComfyUI server detection and optional quick-start helpers."""

from __future__ import annotations

import asyncio
import os
import subprocess
from pathlib import Path
from typing import Any

import httpx

from antigravity_local.config import AppSettings, is_loopback_url

PROBE_TIMEOUT_SECONDS = 1.5

_START_SCRIPT_CANDIDATES = (
    "run_nvidia_gpu_fast_fp16_accumulation.bat",
    "run_nvidia_gpu.bat",
    "run_cpu.bat",
)


def find_comfyui_start_script(settings: AppSettings) -> str | None:
    """Locate a ComfyUI startup script in the configured ComfyUI directory."""
    raw_dir = os.environ.get("ANTIGRAVITY_LOCAL_COMFYUI_DIR") or settings.comfyui_dir
    if not raw_dir or not raw_dir.strip():
        return None
    base = Path(raw_dir.strip()).expanduser()
    if not base.is_dir():
        return None
    for name in _START_SCRIPT_CANDIDATES:
        candidate = base / name
        if candidate.is_file():
            return str(candidate)
    return None


async def is_comfyui_online(
    settings: AppSettings,
    client: httpx.AsyncClient | None = None,
) -> bool:
    """Return True if the configured ComfyUI server responds to `/system_stats`."""
    base_url = (settings.comfyui_url or "").strip().rstrip("/")
    if not base_url:
        return False
    if settings.local_only_lock and not is_loopback_url(base_url):
        return False

    owns_client = client is None
    if owns_client:
        client = httpx.AsyncClient()
    assert client is not None

    try:
        resp = await client.get(
            f"{base_url}/system_stats",
            timeout=PROBE_TIMEOUT_SECONDS,
        )
        return resp.status_code < 500
    except Exception:
        return False
    finally:
        if owns_client:
            await client.aclose()


async def get_comfyui_status(
    settings: AppSettings,
    client: httpx.AsyncClient | None = None,
) -> dict[str, Any]:
    """Return ComfyUI connectivity status and local auto-start availability."""
    online = await is_comfyui_online(settings, client=client)
    start_script = find_comfyui_start_script(settings)
    base_url = (settings.comfyui_url or "").strip().rstrip("/")
    can_autostart = bool(start_script) and (
        not settings.local_only_lock or is_loopback_url(base_url)
    )
    return {
        "online": online,
        "url": base_url,
        "comfyui_dir": settings.comfyui_dir,
        "start_script": start_script,
        "can_autostart": can_autostart,
    }


async def start_comfyui_server(settings: AppSettings) -> dict[str, Any]:
    """Attempt to start the local ComfyUI server using its startup script."""
    base_url = (settings.comfyui_url or "").strip().rstrip("/")
    if settings.local_only_lock and not is_loopback_url(base_url):
        return {
            "started": False,
            "online": False,
            "method": "blocked",
            "message": f"Non-loopback ComfyUI URL '{base_url}' is blocked while Local-Only Lock is enabled.",
        }

    if await is_comfyui_online(settings):
        return {
            "started": True,
            "online": True,
            "method": "already_running",
            "message": "ComfyUI server is already running.",
        }

    start_script = find_comfyui_start_script(settings)
    if not start_script:
        return {
            "started": False,
            "online": False,
            "method": "none",
            "message": (
                f"ComfyUI startup script was not found in '{settings.comfyui_dir}'. "
                "Start ComfyUI manually or update the ComfyUI folder in Settings."
            ),
        }

    try:
        script_path = Path(start_script)
        creationflags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(
            subprocess, "CREATE_NEW_PROCESS_GROUP", 0
        )
        cmd = (
            ["cmd", "/c", str(script_path)]
            if os.name == "nt"
            else ["sh", str(script_path)]
        )
        subprocess.Popen(
            cmd,
            cwd=str(script_path.parent),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=creationflags,
        )
        await asyncio.sleep(0.8)
    except Exception as exc:
        return {
            "started": False,
            "online": False,
            "method": "bat_script",
            "message": f"Failed to start ComfyUI: {exc}",
        }

    online = await is_comfyui_online(settings)
    return {
        "started": True,
        "online": online,
        "method": "bat_script",
        "message": (
            "ComfyUI server started."
            if online
            else "Launched ComfyUI startup script; server is warming up. Click Refresh in a moment."
        ),
    }
