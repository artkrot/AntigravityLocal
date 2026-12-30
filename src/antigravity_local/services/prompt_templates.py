"""Persistence and built-in slash-command prompt templates."""

from __future__ import annotations

import json
import uuid

from pydantic import BaseModel, Field, field_validator

from antigravity_local.config import get_config_dir


class PromptTemplate(BaseModel):
    """Reusable prompt template / slash command."""

    id: str = Field(default_factory=lambda: uuid.uuid4().hex[:12])
    name: str = Field(min_length=1, max_length=80)
    command: str = Field(min_length=1, max_length=40)
    description: str = Field(default="")
    content: str = Field(min_length=1)
    builtin: bool = Field(default=False)

    @field_validator("command")
    @classmethod
    def _normalize_command(cls, value: str) -> str:
        cleaned = value.strip().lstrip("/").lower()
        if not cleaned or any(ch.isspace() for ch in cleaned):
            raise ValueError("command must be a single non-empty token without spaces.")
        return cleaned


BUILTIN_TEMPLATES: tuple[PromptTemplate, ...] = (
    PromptTemplate(
        id="builtin-explain",
        name="Explain Code",
        command="explain",
        description="Explain how the selected code or file works step by step.",
        content="Explain how the following works clearly and concisely, covering inputs, outputs, and key edge cases:\n\n",
        builtin=True,
    ),
    PromptTemplate(
        id="builtin-review",
        name="Code Review",
        command="review",
        description="Review changes for bugs, security issues, and maintainability.",
        content="Perform a thorough code review of the following. Focus on correctness, edge cases, security, and maintainability:\n\n",
        builtin=True,
    ),
    PromptTemplate(
        id="builtin-refactor",
        name="Refactor",
        command="refactor",
        description="Suggest or apply clean refactoring without changing behavior.",
        content="Refactor the following code to improve clarity and modularity while preserving existing behavior:\n\n",
        builtin=True,
    ),
    PromptTemplate(
        id="builtin-tests",
        name="Write Tests",
        command="tests",
        description="Generate unit tests covering happy paths and edge cases.",
        content="Write comprehensive unit tests for the following, covering happy paths, boundary conditions, and error cases:\n\n",
        builtin=True,
    ),
    PromptTemplate(
        id="builtin-fix",
        name="Debug & Fix",
        command="fix",
        description="Diagnose a bug or stack trace and propose a minimal fix.",
        content="Diagnose the root cause of this issue and provide a minimal, well-verified fix:\n\n",
        builtin=True,
    ),
    PromptTemplate(
        id="builtin-summarize",
        name="Summarize",
        command="summarize",
        description="Summarize text, diffs, or logs into concise bullet points.",
        content="Summarize the following into concise, actionable bullet points:\n\n",
        builtin=True,
    ),
)

_BUILTIN_IDS = frozenset(t.id for t in BUILTIN_TEMPLATES)


def _get_templates_path():
    return get_config_dir() / "prompt_templates.json"


def _load_user_templates() -> list[PromptTemplate]:
    path = _get_templates_path()
    if not path.exists():
        return []
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return []
    if not isinstance(raw, list):
        return []
    templates: list[PromptTemplate] = []
    for item in raw:
        try:
            tpl = PromptTemplate.model_validate(item)
        except ValueError:
            continue
        tpl.builtin = False
        templates.append(tpl)
    return templates


def _write_user_templates(templates: list[PromptTemplate]) -> None:
    path = _get_templates_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps([t.model_dump() for t in templates], indent=2),
        encoding="utf-8",
    )


def list_templates() -> list[PromptTemplate]:
    """Return built-in prompt templates followed by user-saved templates."""
    return [t.model_copy(deep=True) for t in BUILTIN_TEMPLATES] + _load_user_templates()


def save_template(template: PromptTemplate) -> PromptTemplate:
    """Save or update a user prompt template."""
    if template.id in _BUILTIN_IDS or template.id.startswith("builtin-"):
        raise ValueError(f"Cannot overwrite built-in template '{template.id}'.")

    saved = template.model_copy(update={"builtin": False})
    user_templates = _load_user_templates()
    for idx, existing in enumerate(user_templates):
        if existing.id == saved.id:
            user_templates[idx] = saved
            break
    else:
        user_templates.append(saved)

    _write_user_templates(user_templates)
    return saved


def delete_template(template_id: str) -> bool:
    """Delete a user-saved template; raise ValueError for built-in templates."""
    if template_id in _BUILTIN_IDS or template_id.startswith("builtin-"):
        raise ValueError(f"Cannot delete built-in template '{template_id}'.")

    user_templates = _load_user_templates()
    remaining = [t for t in user_templates if t.id != template_id]
    if len(remaining) == len(user_templates):
        return False
    _write_user_templates(remaining)
    return True
