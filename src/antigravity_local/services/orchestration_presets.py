"""Persistence and built-in templates for hybrid orchestration presets."""

from __future__ import annotations

import json
import uuid

from pydantic import BaseModel, Field

from antigravity_local.config import get_config_dir
from antigravity_local.services.agent_manager import OrchestrationRoleConfig


class OrchestrationPreset(BaseModel):
    """Saved multi-role orchestration pipeline template."""

    id: str = Field(default_factory=lambda: uuid.uuid4().hex[:12])
    name: str = Field(min_length=1, max_length=100)
    description: str = Field(default="")
    builtin: bool = Field(default=False)
    plan_approval_gate: bool = Field(default=False)
    auto_fallback: bool = Field(default=True)
    default_timeout_seconds: float = Field(default=120.0, gt=0)
    default_max_retries: int = Field(default=1, ge=0, le=5)
    roles: list[OrchestrationRoleConfig] = Field(default_factory=list)


BUILTIN_PRESETS: tuple[OrchestrationPreset, ...] = (
    OrchestrationPreset(
        id="builtin-plan-execute",
        name="Plan → Execute",
        description="Planner drafts a numbered plan and pauses for review before Executor runs.",
        builtin=True,
        plan_approval_gate=True,
        auto_fallback=True,
        roles=[
            OrchestrationRoleConfig(
                role="planner",
                system_prompt=(
                    "You are the Planner. Analyze the request and produce a clear, "
                    "numbered implementation plan without modifying files."
                ),
            ),
            OrchestrationRoleConfig(
                role="executor",
                system_prompt=(
                    "You are the Executor. Implement the approved plan carefully "
                    "and verify your changes."
                ),
            ),
        ],
    ),
    OrchestrationPreset(
        id="builtin-plan-code-review",
        name="Planner → Coder → Reviewer",
        description="Three-stage pipeline with a plan gate, implementation, and final review.",
        builtin=True,
        plan_approval_gate=True,
        auto_fallback=True,
        roles=[
            OrchestrationRoleConfig(
                role="planner",
                system_prompt=(
                    "You are the Planner. Break the task into concrete, ordered steps "
                    "and identify affected files without editing them."
                ),
            ),
            OrchestrationRoleConfig(
                role="coder",
                system_prompt=(
                    "You are the Coder. Implement the approved plan cleanly, "
                    "keeping changes minimal and well-tested."
                ),
            ),
            OrchestrationRoleConfig(
                role="reviewer",
                system_prompt=(
                    "You are the Reviewer. Inspect the implementation for correctness, "
                    "edge cases, and regressions, and summarize any remaining issues."
                ),
            ),
        ],
    ),
    OrchestrationPreset(
        id="builtin-fast-dual",
        name="Fast Dual (No Gate)",
        description="Architect designs and Builder implements immediately without pausing.",
        builtin=True,
        plan_approval_gate=False,
        auto_fallback=True,
        roles=[
            OrchestrationRoleConfig(
                role="architect",
                system_prompt=(
                    "You are the Architect. Outline the design, interfaces, and key constraints."
                ),
            ),
            OrchestrationRoleConfig(
                role="builder",
                system_prompt=(
                    "You are the Builder. Implement the design directly and report the results."
                ),
            ),
        ],
    ),
)

_BUILTIN_IDS = frozenset(p.id for p in BUILTIN_PRESETS)


def _get_presets_path():
    return get_config_dir() / "orchestration_presets.json"


def _load_user_presets() -> list[OrchestrationPreset]:
    path = _get_presets_path()
    if not path.exists():
        return []
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return []
    if not isinstance(raw, list):
        return []
    presets: list[OrchestrationPreset] = []
    for item in raw:
        try:
            preset = OrchestrationPreset.model_validate(item)
        except ValueError:
            continue
        preset.builtin = False
        presets.append(preset)
    return presets


def _write_user_presets(presets: list[OrchestrationPreset]) -> None:
    path = _get_presets_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = [p.model_dump() for p in presets]
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")


def list_presets() -> list[OrchestrationPreset]:
    """Return built-in presets followed by user-saved presets."""
    return [p.model_copy(deep=True) for p in BUILTIN_PRESETS] + _load_user_presets()


def get_preset(preset_id: str) -> OrchestrationPreset | None:
    """Return a single preset by ID, or None if not found."""
    for preset in list_presets():
        if preset.id == preset_id:
            return preset
    return None


def save_preset(preset: OrchestrationPreset) -> OrchestrationPreset:
    """Save or update a user orchestration preset."""
    if preset.id in _BUILTIN_IDS or preset.id.startswith("builtin-"):
        raise ValueError(f"Cannot overwrite built-in preset '{preset.id}'.")

    saved = preset.model_copy(update={"builtin": False})
    user_presets = _load_user_presets()
    for idx, existing in enumerate(user_presets):
        if existing.id == saved.id:
            user_presets[idx] = saved
            break
    else:
        user_presets.append(saved)

    _write_user_presets(user_presets)
    return saved


def delete_preset(preset_id: str) -> bool:
    """Delete a user-saved preset; raise ValueError for built-in presets."""
    if preset_id in _BUILTIN_IDS or preset_id.startswith("builtin-"):
        raise ValueError(f"Cannot delete built-in preset '{preset_id}'.")

    user_presets = _load_user_presets()
    remaining = [p for p in user_presets if p.id != preset_id]
    if len(remaining) == len(user_presets):
        return False
    _write_user_presets(remaining)
    return True
