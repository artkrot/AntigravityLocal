"""Configuration, local persistence, and loopback URL validation."""

from __future__ import annotations

import json
import os
import uuid
from pathlib import Path
from typing import Literal
from urllib.parse import urlparse

from pydantic import BaseModel, Field

LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})


def is_loopback_url(url: str) -> bool:
    """Return True if *url* targets a local loopback address."""
    if not url:
        return False
    try:
        parsed = urlparse(url.strip())
    except ValueError:
        return False
    if parsed.scheme not in {"http", "https"}:
        return False
    host = (parsed.hostname or "").lower()
    return host in LOOPBACK_HOSTS


class CustomEndpoint(BaseModel):
    """User-configured OpenAI-compatible model server endpoint (llama.cpp, vLLM, LAN)."""

    id: str = Field(default_factory=lambda: uuid.uuid4().hex[:8])
    name: str = Field(min_length=1, max_length=80)
    base_url: str = Field(min_length=1)
    api_key: str | None = Field(default=None)
    enabled: bool = Field(default=True)


class AppSettings(BaseModel):
    """Persisted application settings for Antigravity Local."""

    lmstudio_url: str = Field(default="http://localhost:1234/v1")
    ollama_url: str = Field(default="http://localhost:11434/v1")
    local_only_lock: bool = Field(default=True)
    use_lightweight_preset: bool = Field(default=True)
    require_tool_approval: bool = Field(default=False)
    gemini_api_key: str | None = Field(default=None)
    custom_endpoints: list[CustomEndpoint] = Field(default_factory=list)
    litert_model_paths: list[str] = Field(default_factory=list)
    litert_backend: Literal["cpu", "gpu", "npu"] = Field(default="gpu")
    media_output_dirs: list[str] = Field(
        default_factory=lambda: [r"D:\AI\ComfyUI_windows_portable\output"]
    )
    comfyui_url: str = Field(default="http://127.0.0.1:8188")
    comfyui_dir: str = Field(default=r"D:\AI\ComfyUI_windows_portable")
    host: str = Field(default="127.0.0.1")
    port: int = Field(default=8765)


def resolve_gemini_api_key(settings: AppSettings) -> str | None:
    """Return configured Gemini API key from settings or GEMINI_API_KEY env var."""
    key = (settings.gemini_api_key or "").strip()
    if key:
        return key
    env_key = os.environ.get("GEMINI_API_KEY", "").strip()
    return env_key or None


def get_config_dir() -> Path:
    """Return the local config directory, respecting ANTIGRAVITY_LOCAL_CONFIG_DIR."""
    override = os.environ.get("ANTIGRAVITY_LOCAL_CONFIG_DIR")
    if override:
        return Path(override).expanduser()
    return Path.home() / ".antigravity-local"


def get_settings_path() -> Path:
    """Return the path to settings.json."""
    return get_config_dir() / "settings.json"


def load_settings() -> AppSettings:
    """Load settings from disk, returning defaults if missing or unreadable."""
    path = get_settings_path()
    if not path.exists():
        return AppSettings()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return AppSettings.model_validate(data)
    except (OSError, ValueError, TypeError):
        return AppSettings()


def save_settings(settings: AppSettings) -> AppSettings:
    """Persist settings to disk and return the saved model."""
    path = get_settings_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(settings.model_dump_json(indent=2), encoding="utf-8")
    return settings
