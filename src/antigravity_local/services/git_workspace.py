"""Workspace browsing, recent history, file discovery, and Git diff/revert helpers."""

from __future__ import annotations

import json
import os
import string
import subprocess
import uuid
from pathlib import Path
from typing import Any

from antigravity_local.config import get_config_dir

_IGNORED_DIRS = frozenset(
    {
        ".git",
        "node_modules",
        ".venv",
        "venv",
        "__pycache__",
        ".portable",
        "dist",
        "build",
        ".pytest_cache",
        ".mypy_cache",
        ".ruff_cache",
        ".next",
        "target",
    }
)


def _recent_workspaces_path() -> Path:
    return get_config_dir() / "recent_workspaces.json"


def _load_recent_paths() -> list[str]:
    path = _recent_workspaces_path()
    if not path.exists():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, list):
            return [str(p) for p in data if isinstance(p, str) and p.strip()]
    except (OSError, ValueError, TypeError):
        return []
    return []


def _save_recent_paths(paths: list[str]) -> None:
    path = _recent_workspaces_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_name(f".{path.name}.{uuid.uuid4().hex[:8]}.tmp")
    try:
        tmp_path.write_text(json.dumps(paths, indent=2), encoding="utf-8")
        os.replace(tmp_path, path)
    finally:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)


def _format_recent_entries(paths: list[str]) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    for p in paths:
        path_obj = Path(p)
        entries.append(
            {
                "path": p,
                "name": path_obj.name or p,
                "exists": path_obj.is_dir(),
            }
        )
    return entries


def list_recent_workspaces() -> list[dict[str, Any]]:
    """Return recently used workspace directories."""
    return _format_recent_entries(_load_recent_paths())


def record_recent_workspace(path: str, max_items: int = 15) -> list[dict[str, Any]]:
    """Prepend *path* to recent workspaces, deduplicating and capping at *max_items*."""
    resolved = str(Path(path).expanduser().resolve())
    norm_target = os.path.normcase(resolved)
    existing = _load_recent_paths()
    deduped = [resolved]
    for item in existing:
        if os.path.normcase(item) != norm_target:
            deduped.append(item)
    deduped = deduped[:max_items]
    _save_recent_paths(deduped)
    return _format_recent_entries(deduped)


def remove_recent_workspace(path: str) -> list[dict[str, Any]]:
    """Remove *path* from the recent workspaces list."""
    raw = path.strip()
    norm_raw = os.path.normcase(raw)
    try:
        norm_resolved = os.path.normcase(str(Path(raw).expanduser().resolve()))
    except OSError:
        norm_resolved = norm_raw

    existing = _load_recent_paths()
    filtered = [
        item
        for item in existing
        if os.path.normcase(item) not in {norm_raw, norm_resolved}
    ]
    _save_recent_paths(filtered)
    return _format_recent_entries(filtered)


def resolve_workspace_root(workspace: str) -> Path:
    """Validate and resolve a workspace directory path."""
    raw = (workspace or "").strip()
    if not raw:
        raise ValueError("Workspace path is empty.")
    root = Path(raw).expanduser().resolve()
    if not root.exists():
        raise ValueError(f"Workspace directory does not exist: {raw}")
    if not root.is_dir():
        raise ValueError(f"Workspace path is not a directory: {raw}")
    return root


def resolve_workspace_file(workspace: str | Path, rel_path: str) -> Path:
    """Resolve *rel_path* inside *workspace* and block path traversal."""
    root = workspace.resolve() if isinstance(workspace, Path) else resolve_workspace_root(workspace)
    cleaned = (rel_path or "").strip()
    if not cleaned:
        raise ValueError("File path is empty.")
    candidate = Path(cleaned)
    if candidate.is_absolute():
        raise ValueError("Path escapes workspace root.")
    target = (root / candidate).resolve()
    if not target.is_relative_to(root) or target == root:
        raise ValueError("Path escapes workspace root.")
    return target


def _get_local_roots() -> list[dict[str, Any]]:
    roots: list[dict[str, Any]] = []
    home = Path.home()
    roots.append({"name": f"Home ({home.name or str(home)})", "path": str(home), "is_git": (home / ".git").exists()})

    if os.name == "nt":
        for letter in string.ascii_uppercase:
            drive = Path(f"{letter}:\\")
            if drive.exists():
                roots.append({"name": f"{letter}:\\", "path": str(drive), "is_git": False})
    else:
        root = Path("/")
        roots.append({"name": "/", "path": str(root), "is_git": False})
    return roots


def browse_directory(path: str | None = None, show_hidden: bool = False) -> dict[str, Any]:
    """List subdirectories of *path* (or local roots/drives when omitted)."""
    roots = _get_local_roots()
    raw = (path or "").strip()

    if not raw:
        if os.name == "nt":
            return {
                "current_path": None,
                "parent_path": None,
                "is_git": False,
                "entries": roots,
                "roots": roots,
            }
        raw = str(Path.home())

    target = Path(raw).expanduser().resolve()
    if not target.exists():
        raise ValueError(f"Directory does not exist: {raw}")
    if not target.is_dir():
        raise ValueError(f"Path is not a directory: {raw}")

    try:
        children = list(target.iterdir())
    except PermissionError as exc:
        raise PermissionError(f"Permission denied reading directory: {target}") from exc

    entries: list[dict[str, Any]] = []
    for child in children:
        if not show_hidden and child.name.startswith("."):
            continue
        try:
            if not child.is_dir():
                continue
            is_git = (child / ".git").exists()
        except (PermissionError, OSError):
            continue
        entries.append(
            {
                "name": child.name,
                "path": str(child),
                "is_git": is_git,
            }
        )

    entries.sort(key=lambda item: item["name"].lower())

    if target.parent != target:
        parent_path: str | None = str(target.parent)
    elif os.name == "nt":
        parent_path = ""
    else:
        parent_path = None

    return {
        "current_path": str(target),
        "parent_path": parent_path,
        "is_git": (target / ".git").exists(),
        "entries": entries,
        "roots": roots,
    }


def list_workspace_files(
    workspace: str,
    query: str = "",
    limit: int = 50,
    max_depth: int = 6,
    max_scan: int = 2500,
) -> list[dict[str, Any]]:
    """Recursively list files inside *workspace* for `@file` autocomplete."""
    root = resolve_workspace_root(workspace)
    q = (query or "").strip().lower().replace("\\", "/")
    effective_limit = max(1, min(limit, 200))

    matches: list[tuple[int, int, str, dict[str, Any]]] = []
    scanned = 0

    for dirpath, dirnames, filenames in os.walk(root):
        current = Path(dirpath)
        rel_dir = current.relative_to(root)
        depth = len(rel_dir.parts)

        # Prune ignored or overly deep directories in-place.
        if depth >= max_depth:
            dirnames[:] = []
        else:
            dirnames[:] = [
                d
                for d in dirnames
                if d not in _IGNORED_DIRS and not d.startswith(".")
            ]

        for fname in filenames:
            scanned += 1
            if scanned > max_scan:
                break
            file_path = current / fname
            rel_posix = file_path.relative_to(root).as_posix()
            rel_lower = rel_posix.lower()
            name_lower = fname.lower()

            if q and q not in rel_lower:
                continue

            if q and name_lower.startswith(q):
                rank = 0
            elif q and q in name_lower:
                rank = 1
            else:
                rank = 2

            try:
                size = file_path.stat().st_size
            except OSError:
                size = 0

            matches.append(
                (
                    rank,
                    len(rel_posix),
                    rel_lower,
                    {"path": rel_posix, "name": fname, "size": size},
                )
            )

        if scanned > max_scan:
            break

    matches.sort(key=lambda item: (item[0], item[1], item[2]))
    return [item[3] for item in matches[:effective_limit]]


def _run_git(root: Path, args: list[str], *, check: bool = False) -> subprocess.CompletedProcess[str]:
    cmd = ["git", "-c", "core.quotepath=false", *args]
    proc = subprocess.run(
        cmd,
        cwd=str(root),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=15,
    )
    if check and proc.returncode != 0:
        msg = (proc.stderr or proc.stdout or f"git exited with code {proc.returncode}").strip()
        raise RuntimeError(msg)
    return proc


def is_git_repo(workspace: Path) -> bool:
    """Return True if *workspace* is inside a Git working tree."""
    try:
        proc = _run_git(workspace, ["rev-parse", "--is-inside-work-tree"])
        return proc.returncode == 0 and proc.stdout.strip().lower() == "true"
    except (OSError, subprocess.SubprocessError):
        return False


def _map_porcelain_status(xy: str) -> str:
    if xy == "??":
        return "??"
    if "D" in xy:
        return "D"
    if "R" in xy:
        return "R"
    if "A" in xy:
        return "A"
    return "M"


def _parse_numstat(output: str) -> dict[str, tuple[int, int]]:
    stats: dict[str, tuple[int, int]] = {}
    for line in output.splitlines():
        parts = line.split("\t", 2)
        if len(parts) != 3:
            continue
        add_raw, del_raw, path_raw = parts
        add_val = int(add_raw) if add_raw.isdigit() else 0
        del_val = int(del_raw) if del_raw.isdigit() else 0
        prev_add, prev_del = stats.get(path_raw, (0, 0))
        stats[path_raw] = (prev_add + add_val, prev_del + del_val)
    return stats


def get_git_status(workspace: str) -> dict[str, Any]:
    """Return Git branch and changed files with line stats for *workspace*."""
    root = resolve_workspace_root(workspace)
    if not is_git_repo(root):
        return {"is_git_repo": False, "branch": None, "files": []}

    branch_proc = _run_git(root, ["rev-parse", "--abbrev-ref", "HEAD"])
    branch = branch_proc.stdout.strip() if branch_proc.returncode == 0 else "HEAD"
    if not branch:
        branch = "HEAD"

    status_proc = _run_git(root, ["status", "--porcelain=v1", "-uall"], check=True)
    unstaged_stats = _parse_numstat(_run_git(root, ["diff", "--numstat"]).stdout)
    staged_stats = _parse_numstat(_run_git(root, ["diff", "--cached", "--numstat"]).stdout)

    files: list[dict[str, Any]] = []
    for line in status_proc.stdout.splitlines():
        if len(line) < 4:
            continue
        xy = line[:2]
        raw_path = line[3:].strip()
        if " -> " in raw_path:
            raw_path = raw_path.split(" -> ", 1)[1].strip()
        if raw_path.startswith('"') and raw_path.endswith('"'):
            raw_path = raw_path[1:-1]

        status_code = _map_porcelain_status(xy)
        x_flag = xy[0]
        staged = x_flag not in {" ", "?"}
        u_add, u_del = unstaged_stats.get(raw_path, (0, 0))
        s_add, s_del = staged_stats.get(raw_path, (0, 0))
        files.append(
            {
                "path": raw_path,
                "status": status_code,
                "staged": staged,
                "additions": u_add + s_add,
                "deletions": u_del + s_del,
            }
        )

    return {"is_git_repo": True, "branch": branch, "files": files}


def _file_status_code(root: Path, rel_path: str) -> str:
    proc = _run_git(root, ["status", "--porcelain=v1", "--", rel_path])
    for line in proc.stdout.splitlines():
        if len(line) >= 3:
            return _map_porcelain_status(line[:2])
    return "M"


def get_git_file_diff(
    workspace: str,
    rel_path: str,
    max_chars: int = 120_000,
) -> dict[str, Any]:
    """Return a unified diff for *rel_path* inside *workspace*."""
    root = resolve_workspace_root(workspace)
    target = resolve_workspace_file(root, rel_path)
    if not is_git_repo(root):
        raise ValueError("Workspace is not a Git repository.")

    rel_posix = target.relative_to(root).as_posix()
    status_code = _file_status_code(root, rel_posix)

    if status_code == "??" and target.is_file():
        raw_bytes = target.read_bytes()
        if b"\x00" in raw_bytes[:8192]:
            return {
                "path": rel_posix,
                "status": status_code,
                "diff": "",
                "is_binary": True,
                "truncated": False,
            }
        text = raw_bytes.decode("utf-8", errors="replace")
        lines = text.splitlines()
        body = "\n".join(f"+{line}" for line in lines)
        diff_text = (
            f"--- /dev/null\n"
            f"+++ b/{rel_posix}\n"
            f"@@ -0,0 +1,{len(lines)} @@\n"
            f"{body}"
        )
        truncated = len(diff_text) > max_chars
        if truncated:
            diff_text = diff_text[:max_chars] + "\n... [diff truncated]"
        return {
            "path": rel_posix,
            "status": status_code,
            "diff": diff_text,
            "is_binary": False,
            "truncated": truncated,
        }

    diff_proc = _run_git(root, ["diff", "HEAD", "--", rel_posix])
    if diff_proc.returncode != 0:
        diff_proc = _run_git(root, ["diff", "--cached", "--", rel_posix])
        if diff_proc.returncode != 0 or not diff_proc.stdout.strip():
            diff_proc = _run_git(root, ["diff", "--", rel_posix])

    diff_text = diff_proc.stdout or ""
    if not diff_text.strip():
        unstaged = _run_git(root, ["diff", "--", rel_posix]).stdout or ""
        staged = _run_git(root, ["diff", "--cached", "--", rel_posix]).stdout or ""
        diff_text = unstaged or staged

    is_binary = "Binary files " in diff_text and " differ" in diff_text
    if is_binary:
        diff_text = ""

    truncated = len(diff_text) > max_chars
    if truncated:
        diff_text = diff_text[:max_chars] + "\n... [diff truncated]"

    return {
        "path": rel_posix,
        "status": status_code,
        "diff": diff_text,
        "is_binary": is_binary,
        "truncated": truncated,
    }


def revert_git_file(workspace: str, rel_path: str) -> dict[str, Any]:
    """Revert a modified, staged, or untracked file inside *workspace*."""
    root = resolve_workspace_root(workspace)
    target = resolve_workspace_file(root, rel_path)
    if not is_git_repo(root):
        raise ValueError("Workspace is not a Git repository.")

    rel_posix = target.relative_to(root).as_posix()
    proc = _run_git(root, ["status", "--porcelain=v1", "--", rel_posix])
    xy = ""
    for line in proc.stdout.splitlines():
        if len(line) >= 3:
            xy = line[:2]
            break

    if xy == "??":
        target.unlink(missing_ok=True)
        return {"reverted": True, "path": rel_posix}

    if xy.startswith("A"):
        reset_proc = _run_git(root, ["reset", "HEAD", "--", rel_posix])
        if reset_proc.returncode != 0:
            _run_git(root, ["rm", "--cached", "-f", "--", rel_posix], check=True)
        target.unlink(missing_ok=True)
        return {"reverted": True, "path": rel_posix}

    _run_git(root, ["checkout", "HEAD", "--", rel_posix], check=True)
    return {"reverted": True, "path": rel_posix}
