"""Discovery and frontmatter parsing for Antigravity SKILL.md files."""

from __future__ import annotations

import os
from pathlib import Path

import yaml
from pydantic import BaseModel


class SkillInfo(BaseModel):
    """Normalized metadata for a discovered Agent Skill."""

    name: str
    description: str = ""
    path: str


def default_skill_roots(workspace: str | None = None) -> list[Path]:
    """Return filesystem roots to scan for SKILL.md folders."""
    override = os.environ.get("ANTIGRAVITY_LOCAL_SKILLS_DIR")
    if override:
        return [Path(p).expanduser() for p in override.split(os.pathsep) if p.strip()]

    home = Path.home()
    roots = [
        home / ".gemini" / "config" / "skills",
        home / ".agents" / "skills",
    ]
    if workspace:
        ws = Path(workspace).expanduser()
        roots.extend([ws / ".agents" / "skills", ws / ".gemini" / "skills"])
    return roots


def _parse_skill_frontmatter(skill_md: Path, fallback_name: str) -> tuple[str, str]:
    """Extract name and description from YAML frontmatter safely."""
    try:
        content = skill_md.read_text(encoding="utf-8")
    except OSError:
        return fallback_name, ""

    if not content.startswith("---"):
        return fallback_name, ""

    parts = content.split("---", 2)
    if len(parts) < 3:
        return fallback_name, ""

    try:
        meta = yaml.safe_load(parts[1])
    except yaml.YAMLError:
        return fallback_name, ""

    if not isinstance(meta, dict):
        return fallback_name, ""

    name = str(meta.get("name") or fallback_name).strip() or fallback_name
    description = str(meta.get("description") or "").strip()
    return name, description


def discover_skills(
    workspace: str | None = None,
    roots: list[Path] | None = None,
) -> list[SkillInfo]:
    """Scan skill roots for folders containing SKILL.md and return sorted SkillInfo."""
    scan_roots = roots if roots is not None else default_skill_roots(workspace)
    seen_paths: set[str] = set()
    skills: list[SkillInfo] = []

    for root in scan_roots:
        if not root.exists() or not root.is_dir():
            continue

        candidates: list[Path] = []
        direct_skill = root / "SKILL.md"
        if direct_skill.is_file():
            candidates.append(root)

        try:
            for entry in root.iterdir():
                if entry.is_dir() and (entry / "SKILL.md").is_file():
                    candidates.append(entry)
        except OSError:
            continue

        for skill_dir in candidates:
            resolved = str(skill_dir.resolve())
            if resolved in seen_paths:
                continue
            seen_paths.add(resolved)
            name, description = _parse_skill_frontmatter(
                skill_dir / "SKILL.md",
                fallback_name=skill_dir.name,
            )
            skills.append(SkillInfo(name=name, description=description, path=resolved))

    skills.sort(key=lambda s: s.name.lower())
    return skills
