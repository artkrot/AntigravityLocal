"""LM Studio and Ollama server detection, auto-start, and model management helpers."""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any
from urllib.parse import urlparse, urlunparse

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


async def list_lms_models() -> dict[str, Any]:
    """List downloaded and loaded LM Studio models via `lms ls --json`."""
    lms_cli = find_lms_cli()
    if not lms_cli:
        return {
            "available": False,
            "models": [],
            "error": "lms CLI not found on PATH or standard LM Studio directories.",
        }
    try:
        proc = await asyncio.create_subprocess_exec(
            lms_cli,
            "ls",
            "--json",
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout_bytes, stderr_bytes = await asyncio.wait_for(proc.communicate(), timeout=10.0)
        stdout_text = stdout_bytes.decode("utf-8", errors="replace").strip()
        stderr_text = stderr_bytes.decode("utf-8", errors="replace").strip()
        if proc.returncode != 0:
            return {
                "available": True,
                "models": [],
                "error": stderr_text or f"lms ls exited with code {proc.returncode}",
            }
        raw = json.loads(stdout_text or "[]")
        if not isinstance(raw, list):
            raw = []
    except Exception as exc:
        return {
            "available": True,
            "models": [],
            "error": str(exc),
        }

    normalized: list[dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        model_id = (
            item.get("modelKey")
            or item.get("path")
            or item.get("id")
            or item.get("identifier")
        )
        if not model_id:
            continue
        loaded_flag = item.get("loaded")
        if loaded_flag is None and isinstance(item.get("status"), str):
            loaded_flag = item["status"].strip().lower() == "loaded"
        normalized.append(
            {
                "id": str(model_id),
                "display_name": str(item.get("displayName") or model_id),
                "loaded": bool(loaded_flag),
                "size_bytes": item.get("sizeBytes"),
                "max_context_length": item.get("maxContextLength"),
            }
        )
    return {"available": True, "models": normalized, "error": None}


async def load_lms_model(model_id: str, settings: AppSettings) -> dict[str, Any]:
    """Load an LM Studio model into memory via `lms load <model_id> -y`."""
    clean_id = (model_id or "").strip()
    if not clean_id:
        raise ValueError("model_id must not be empty.")
    lms_cli = find_lms_cli()
    if not lms_cli:
        return {
            "ok": False,
            "model_id": clean_id,
            "message": "lms CLI not found.",
            "output": "",
        }
    try:
        proc = await asyncio.create_subprocess_exec(
            lms_cli,
            "load",
            clean_id,
            "-y",
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout_bytes, stderr_bytes = await asyncio.wait_for(proc.communicate(), timeout=60.0)
        output = (
            stdout_bytes.decode("utf-8", errors="replace").strip()
            or stderr_bytes.decode("utf-8", errors="replace").strip()
        )
        ok = proc.returncode == 0
        return {
            "ok": ok,
            "model_id": clean_id,
            "message": f"Loaded {clean_id}." if ok else (output or f"Failed to load {clean_id}."),
            "output": output,
        }
    except Exception as exc:
        return {
            "ok": False,
            "model_id": clean_id,
            "message": f"Failed to load {clean_id}: {exc}",
            "output": "",
        }


async def unload_lms_model(model_id: str | None, settings: AppSettings) -> dict[str, Any]:
    """Unload a specific LM Studio model or all loaded models via `lms unload`."""
    clean_id = (model_id or "").strip() or None
    lms_cli = find_lms_cli()
    if not lms_cli:
        return {
            "ok": False,
            "model_id": clean_id or "--all",
            "message": "lms CLI not found.",
            "output": "",
        }
    cmd = [lms_cli, "unload", clean_id] if clean_id else [lms_cli, "unload", "--all"]
    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout_bytes, stderr_bytes = await asyncio.wait_for(proc.communicate(), timeout=30.0)
        output = (
            stdout_bytes.decode("utf-8", errors="replace").strip()
            or stderr_bytes.decode("utf-8", errors="replace").strip()
        )
        ok = proc.returncode == 0
        target_label = clean_id or "all models"
        return {
            "ok": ok,
            "model_id": clean_id or "--all",
            "message": f"Unloaded {target_label}." if ok else (output or f"Failed to unload {target_label}."),
            "output": output,
        }
    except Exception as exc:
        return {
            "ok": False,
            "model_id": clean_id or "--all",
            "message": f"Failed to unload model: {exc}",
            "output": "",
        }


def find_ollama_cli() -> str | None:
    """Locate the `ollama` CLI binary if installed."""
    on_path = shutil.which("ollama")
    if on_path:
        return on_path
    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        candidate = Path(local_app_data) / "Programs" / "Ollama" / "ollama.exe"
        if candidate.is_file():
            return str(candidate)
    return None


def _ollama_root(url: str) -> str:
    """Derive Ollama's root URL (without `/v1`) from the configured URL."""
    parsed = urlparse(url.rstrip("/"))
    path = parsed.path
    if path.endswith("/v1"):
        path = path[:-3]
    return urlunparse((parsed.scheme, parsed.netloc, path.rstrip("/"), "", "", ""))


async def is_ollama_online(
    settings: AppSettings,
    client: httpx.AsyncClient | None = None,
) -> bool:
    """Return True if the configured Ollama server responds to `/api/tags`."""
    base_url = settings.ollama_url.rstrip("/")
    if settings.local_only_lock and not is_loopback_url(base_url):
        return False
    root = _ollama_root(base_url)

    owns_client = client is None
    if owns_client:
        client = httpx.AsyncClient()
    assert client is not None

    try:
        resp = await client.get(f"{root}/api/tags", timeout=PROBE_TIMEOUT_SECONDS)
        return resp.status_code < 500
    except Exception:
        return False
    finally:
        if owns_client:
            await client.aclose()


async def get_ollama_status(
    settings: AppSettings,
    client: httpx.AsyncClient | None = None,
) -> dict[str, Any]:
    """Return Ollama connectivity status and local auto-start availability."""
    online = await is_ollama_online(settings, client=client)
    ollama_cli = find_ollama_cli()
    return {
        "online": online,
        "url": settings.ollama_url.rstrip("/"),
        "ollama_cli": ollama_cli,
        "can_autostart": bool(ollama_cli),
    }


async def start_ollama_server(settings: AppSettings) -> dict[str, Any]:
    """Attempt to start the local Ollama server (`ollama serve`)."""
    if await is_ollama_online(settings):
        return {
            "started": True,
            "online": True,
            "method": "already_running",
            "message": "Ollama server is already running.",
        }

    ollama_cli = find_ollama_cli()
    if not ollama_cli:
        return {
            "started": False,
            "online": False,
            "method": "none",
            "message": "Ollama CLI was not found on PATH. Install Ollama from https://ollama.com.",
        }

    try:
        creationflags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(
            subprocess, "CREATE_NEW_PROCESS_GROUP", 0
        )
        subprocess.Popen(
            [ollama_cli, "serve"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=creationflags,
        )
        await asyncio.sleep(0.8)
    except Exception as exc:
        return {
            "started": False,
            "online": False,
            "method": "ollama_cli",
            "message": f"Failed to start Ollama: {exc}",
        }

    online = await is_ollama_online(settings)
    return {
        "started": True,
        "online": online,
        "method": "ollama_cli",
        "message": (
            "Ollama server started."
            if online
            else "Started `ollama serve`; server is warming up. Click Refresh in a moment."
        ),
    }


async def pull_ollama_model(
    model_name: str,
    settings: AppSettings,
    client: httpx.AsyncClient | None = None,
) -> dict[str, Any]:
    """Pull an Ollama model from the registry via `/api/pull` (requires Local-Only Lock off)."""
    clean_name = (model_name or "").strip()
    if not clean_name:
        raise ValueError("Model name must not be empty.")
    if settings.local_only_lock:
        raise PermissionError(
            "Turn off Local-Only Lock to pull models from the Ollama registry."
        )

    root = _ollama_root(settings.ollama_url.rstrip("/"))
    owns_client = client is None
    if owns_client:
        client = httpx.AsyncClient()
    assert client is not None

    try:
        resp = await client.post(
            f"{root}/api/pull",
            json={"name": clean_name, "stream": False},
            timeout=300.0,
        )
        resp.raise_for_status()
        data = resp.json() if resp.content else {}
        return {
            "ok": True,
            "model": clean_name,
            "status": str(data.get("status") or "success"),
        }
    finally:
        if owns_client:
            await client.aclose()
