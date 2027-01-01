"""Per-hunk unified diff computation and selective hunk application."""

from __future__ import annotations

import difflib
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from antigravity_local.services.checkpoints import resolve_target_in_workspace


class DiffHunk(BaseModel):
    """A single unified diff hunk with 0-based index."""

    id: int
    header: str
    old_start: int
    old_count: int
    new_start: int
    new_count: int
    lines: list[str]


def compute_hunks(old_text: str, new_text: str, path: str = "") -> list[DiffHunk]:
    """Compute structured unified diff hunks between *old_text* and *new_text*."""
    if old_text == new_text:
        return []

    old_lines = old_text.splitlines(keepends=True)
    new_lines = new_text.splitlines(keepends=True)
    groups = list(difflib.SequenceMatcher(a=old_lines, b=new_lines).get_grouped_opcodes(n=3))

    hunks: list[DiffHunk] = []
    for idx, group in enumerate(groups):
        i1, i2 = group[0][1], group[-1][2]
        j1, j2 = group[0][3], group[-1][4]
        old_start = i1 + 1 if (i2 - i1) > 0 else i1
        new_start = j1 + 1 if (j2 - j1) > 0 else j1
        old_count = i2 - i1
        new_count = j2 - j1
        header = f"@@ -{old_start},{old_count} +{new_start},{new_count} @@"
        if path:
            header = f"{header} {path}"

        lines: list[str] = []
        for tag, a1, a2, b1, b2 in group:
            if tag == "equal":
                for line in old_lines[a1:a2]:
                    lines.append(" " + line.rstrip("\r\n"))
            elif tag in {"replace", "delete"}:
                for line in old_lines[a1:a2]:
                    lines.append("-" + line.rstrip("\r\n"))
            if tag in {"replace", "insert"}:
                for line in new_lines[b1:b2]:
                    lines.append("+" + line.rstrip("\r\n"))

        hunks.append(
            DiffHunk(
                id=idx,
                header=header,
                old_start=old_start,
                old_count=old_count,
                new_start=new_start,
                new_count=new_count,
                lines=lines,
            )
        )
    return hunks


def apply_selected_hunks(
    old_text: str,
    new_text: str,
    accepted_hunk_ids: set[int],
) -> str:
    """Apply only the hunks in *accepted_hunk_ids* from *new_text* onto *old_text*."""
    if old_text == new_text or not accepted_hunk_ids:
        return old_text

    old_lines = old_text.splitlines(keepends=True)
    new_lines = new_text.splitlines(keepends=True)
    groups = list(difflib.SequenceMatcher(a=old_lines, b=new_lines).get_grouped_opcodes(n=3))

    out: list[str] = []
    old_pos = 0
    for idx, group in enumerate(groups):
        g_i1, g_i2 = group[0][1], group[-1][2]
        g_j1, g_j2 = group[0][3], group[-1][4]
        out.extend(old_lines[old_pos:g_i1])
        if idx in accepted_hunk_ids:
            out.extend(new_lines[g_j1:g_j2])
        else:
            out.extend(old_lines[g_i1:g_i2])
        old_pos = g_i2
    out.extend(old_lines[old_pos:])
    return "".join(out)


def extract_tool_target_path(args: dict[str, Any]) -> str | None:
    """Extract a file path argument from common file-tool argument shapes."""
    for key in ("Path", "path", "TargetFile", "target_file", "file_path", "filename"):
        val = args.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return None


def compute_proposed_file_content(
    tool_name: str,
    args: dict[str, Any],
    workspace: str | None,
) -> tuple[str, Path, str, str] | None:
    """Compute (rel_path, resolved_path, old_text, new_text) for a proposed file tool call."""
    if not workspace:
        return None
    norm_tool = str(tool_name).strip().lower()
    if norm_tool not in {"create_file", "write_file", "edit_file"}:
        return None

    raw_path = extract_tool_target_path(args)
    if not raw_path:
        return None
    resolved_pair = resolve_target_in_workspace(workspace, raw_path)
    if resolved_pair is None:
        return None
    resolved_path, rel_posix = resolved_pair

    old_text = (
        resolved_path.read_text(encoding="utf-8", errors="replace")
        if resolved_path.is_file()
        else ""
    )

    if norm_tool in {"create_file", "write_file"}:
        content = args.get("Content")
        if content is None:
            content = args.get("content")
        if not isinstance(content, str):
            return None
        if args.get("Append") is True and old_text:
            return rel_posix, resolved_path, old_text, old_text + content
        return rel_posix, resolved_path, old_text, content

    # edit_file: single Target/Replacement or Edits list
    new_text = old_text
    edits = args.get("Edits") or args.get("edits")
    if isinstance(edits, list) and edits:
        for item in edits:
            if not isinstance(item, dict):
                continue
            target = item.get("Target") if "Target" in item else item.get("target")
            replacement = (
                item.get("Replacement")
                if "Replacement" in item
                else item.get("replacement", "")
            )
            if isinstance(target, str) and isinstance(replacement, str) and target in new_text:
                new_text = new_text.replace(target, replacement)
        return rel_posix, resolved_path, old_text, new_text

    target = args.get("Target") if "Target" in args else args.get("target")
    replacement = (
        args.get("Replacement") if "Replacement" in args else args.get("replacement", "")
    )
    if isinstance(target, str) and isinstance(replacement, str) and target in new_text:
        new_text = new_text.replace(target, replacement)
        return rel_posix, resolved_path, old_text, new_text

    return None
