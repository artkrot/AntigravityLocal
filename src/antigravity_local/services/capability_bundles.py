"""Persistence and built-in presets for Skill + MCP capability bundles."""

from __future__ import annotations

import json
import uuid

from pydantic import BaseModel, Field

from antigravity_local.config import get_config_dir


class CapabilityBundle(BaseModel):
    """Saved 1-click bundle of skills and MCP servers."""

    id: str = Field(default_factory=lambda: uuid.uuid4().hex[:12])
    name: str = Field(min_length=1, max_length=100)
    description: str = Field(default="")
    builtin: bool = Field(default=False)
    skills: list[str] = Field(default_factory=list)
    mcp_servers: list[str] = Field(default_factory=list)


BUILTIN_BUNDLES: tuple[CapabilityBundle, ...] = (
    CapabilityBundle(
        id="builtin-comfyui-video",
        name="ComfyUI Video",
        description="Video generation and FFmpeg assembly with the ComfyUI MCP server.",
        builtin=True,
        skills=[
            "wan_video",
            "ltx_video",
            "hunyuan_video",
            "Long_video",
            "video-assembly",
            "ffmpeg-skill",
        ],
        mcp_servers=["comfyui"],
    ),
    CapabilityBundle(
        id="builtin-audio",
        name="Audio & Music",
        description="Music, SFX, voice, and audio processing with ComfyUI and FFmpeg.",
        builtin=True,
        skills=[
            "Stable_audio",
            "Yue_Audio",
            "mini_max_audio",
            "comfyui-voice-pipeline",
            "ffmpeg-skill",
        ],
        mcp_servers=["comfyui"],
    ),
    CapabilityBundle(
        id="builtin-3d-modeling",
        name="3D Modeling",
        description="Blender, FreeCAD, ComfyUI 3D, and OrcaSlicer skills and MCP tools.",
        builtin=True,
        skills=[
            "blender",
            "blender-ai",
            "trellis2_3d",
            "hunyuan3d",
            "triposplat_3d",
            "Orca_Mcp",
        ],
        mcp_servers=["blender", "freecad", "comfyui", "orca-mcp"],
    ),
    CapabilityBundle(
        id="builtin-coding-web",
        name="Coding & Web",
        description="Web debugging and accessibility skills.",
        builtin=True,
        skills=["chrome-devtools", "a11y-debugging"],
        mcp_servers=[],
    ),
)

_BUILTIN_IDS = frozenset(b.id for b in BUILTIN_BUNDLES)


def _get_bundles_path():
    return get_config_dir() / "capability_bundles.json"


def _load_user_bundles() -> list[CapabilityBundle]:
    path = _get_bundles_path()
    if not path.exists():
        return []
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return []
    if not isinstance(raw, list):
        return []
    bundles: list[CapabilityBundle] = []
    for item in raw:
        try:
            bundle = CapabilityBundle.model_validate(item)
        except ValueError:
            continue
        bundle.builtin = False
        bundles.append(bundle)
    return bundles


def _write_user_bundles(bundles: list[CapabilityBundle]) -> None:
    path = _get_bundles_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = [b.model_dump() for b in bundles]
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")


def list_bundles() -> list[CapabilityBundle]:
    """Return built-in bundles followed by user-saved bundles."""
    return [b.model_copy(deep=True) for b in BUILTIN_BUNDLES] + _load_user_bundles()


def save_bundle(bundle: CapabilityBundle) -> CapabilityBundle:
    """Save or update a user capability bundle."""
    if bundle.id in _BUILTIN_IDS or bundle.id.startswith("builtin-"):
        raise ValueError(f"Cannot overwrite built-in bundle '{bundle.id}'.")

    saved = bundle.model_copy(update={"builtin": False})
    user_bundles = _load_user_bundles()
    for idx, existing in enumerate(user_bundles):
        if existing.id == saved.id:
            user_bundles[idx] = saved
            break
    else:
        user_bundles.append(saved)

    _write_user_bundles(user_bundles)
    return saved


def delete_bundle(bundle_id: str) -> bool:
    """Delete a user-saved bundle; raise ValueError for built-in bundles."""
    if bundle_id in _BUILTIN_IDS or bundle_id.startswith("builtin-"):
        raise ValueError(f"Cannot delete built-in bundle '{bundle_id}'.")

    user_bundles = _load_user_bundles()
    remaining = [b for b in user_bundles if b.id != bundle_id]
    if len(remaining) == len(user_bundles):
        return False
    _write_user_bundles(remaining)
    return True
