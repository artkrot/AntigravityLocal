"""Automatic context window compaction and per-workspace project memory."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from antigravity_local.services.provider_configs import (
    _estimate_tokens,
    _infer_context_window,
)

_MEMORY_ROOT_FILES = (
    "AGENTS.md",
    "CLAUDE.md",
    ".antigravity/rules.md",
    ".cursorrules",
)
_MEMORY_RULE_DIRS = (
    ".antigravity/rules",
    ".agents/rules",
)
_PATH_HINT_RE = re.compile(r"[A-Za-z0-9_./\\-]+\.[A-Za-z0-9]{1,8}")


def compact_conversation_history(
    history: list[dict[str, str]],
    *,
    model: str = "local",
    context_window: int | None = None,
    threshold_ratio: float = 0.72,
    keep_recent: int = 6,
    force: bool = False,
) -> tuple[list[dict[str, str]], dict[str, Any] | None]:
    """Compact older conversation turns when estimated tokens exceed the context budget."""
    if not history or len(history) <= keep_recent:
        return history, None

    total_tokens = sum(_estimate_tokens(item.get("content") or "") for item in history)
    budget = max(1, int(_infer_context_window(model, context_window) * threshold_ratio))
    if not force and total_tokens <= budget:
        return history, None

    older = history[:-keep_recent]
    recent = history[-keep_recent:]

    user_points: list[str] = []
    assistant_points: list[str] = []
    referenced_files: list[str] = []
    seen_files: set[str] = set()

    for turn in older:
        content = (turn.get("content") or "").strip()
        if not content:
            continue
        for match in _PATH_HINT_RE.findall(content):
            cleaned = match.replace("\\", "/")
            if cleaned not in seen_files and len(referenced_files) < 12:
                seen_files.add(cleaned)
                referenced_files.append(cleaned)
        snippet = " ".join(content.split())
        if len(snippet) > 180:
            snippet = snippet[:180] + "..."
        if turn.get("role") == "user":
            user_points.append(f"- {snippet}")
        else:
            assistant_points.append(f"- {snippet}")

    summary_lines = [
        f"[Compacted conversation summary — {len(older)} earlier turn(s) condensed]",
    ]
    if user_points:
        summary_lines.append("Earlier user requests:\n" + "\n".join(user_points[:8]))
    if assistant_points:
        summary_lines.append("Earlier assistant outcomes:\n" + "\n".join(assistant_points[:8]))
    if referenced_files:
        summary_lines.append("Referenced files: " + ", ".join(referenced_files))

    summary_text = "\n\n".join(summary_lines)
    if len(summary_text) > 2400:
        summary_text = summary_text[:2400] + "\n... [truncated]"

    compacted_history = [{"role": "assistant", "content": summary_text}, *recent]
    compacted_tokens = sum(_estimate_tokens(item.get("content") or "") for item in compacted_history)
    meta = {
        "compacted": True,
        "original_turns": len(history),
        "condensed_turns": len(older),
        "kept_recent": len(recent),
        "original_tokens": total_tokens,
        "compacted_tokens": compacted_tokens,
    }
    return compacted_history, meta


def load_workspace_memory(
    workspace: str | None,
    max_chars: int = 16_000,
) -> dict[str, Any]:
    """Load per-workspace project memory files (AGENTS.md, rules, etc.)."""
    if not workspace or not workspace.strip():
        return {"sources": [], "combined_text": ""}

    ws_root = Path(workspace).expanduser().resolve()
    if not ws_root.is_dir():
        return {"sources": [], "combined_text": ""}

    candidates: list[Path] = []
    seen: set[Path] = set()

    for rel in _MEMORY_ROOT_FILES:
        p = (ws_root / rel).resolve()
        if p.is_file() and p.is_relative_to(ws_root) and p not in seen:
            seen.add(p)
            candidates.append(p)

    for rel_dir in _MEMORY_RULE_DIRS:
        d = (ws_root / rel_dir).resolve()
        if d.is_dir() and d.is_relative_to(ws_root):
            for md_file in sorted(d.glob("*.md")):
                resolved_md = md_file.resolve()
                if resolved_md.is_file() and resolved_md.is_relative_to(ws_root) and resolved_md not in seen:
                    seen.add(resolved_md)
                    candidates.append(resolved_md)

    sources: list[dict[str, Any]] = []
    blocks: list[str] = []
    remaining = max_chars

    for path in candidates:
        if remaining <= 0:
            break
        try:
            text = path.read_text(encoding="utf-8", errors="replace").strip()
        except OSError:
            continue
        if not text:
            continue
        if len(text) > remaining:
            text = text[:remaining] + "\n... [truncated]"
        rel_posix = path.relative_to(ws_root).as_posix()
        sources.append({"path": rel_posix, "chars": len(text)})
        blocks.append(f"## Project Memory: {rel_posix}\n{text}")
        remaining -= len(text)

    return {
        "sources": sources,
        "combined_text": "\n\n".join(blocks),
    }
