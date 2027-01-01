"""Local workspace RAG indexing and retrieval via local embeddings with lexical fallback."""

from __future__ import annotations

import hashlib
import json
import logging
import math
import os
import re
from pathlib import Path
from typing import Any

import httpx
from pydantic import BaseModel

from antigravity_local.config import AppSettings, get_config_dir, is_loopback_url

logger = logging.getLogger(__name__)

_SKIP_DIRS = frozenset({".git", "node_modules", ".venv", "__pycache__", "dist", ".portable"})
_TEXT_EXTS = frozenset(
    {
        ".py",
        ".js",
        ".ts",
        ".tsx",
        ".jsx",
        ".md",
        ".txt",
        ".json",
        ".yaml",
        ".yml",
        ".toml",
        ".html",
        ".css",
        ".sql",
        ".sh",
        ".ps1",
        ".rs",
        ".go",
        ".java",
        ".c",
        ".cpp",
        ".h",
    }
)
_MAX_FILE_BYTES = 256 * 1024
_TOKEN_RE = re.compile(r"[A-Za-z0-9]{2,}")


class RagChunk(BaseModel):
    """A line-numbered text chunk from a workspace file."""

    path: str
    start_line: int
    end_line: int
    text: str
    embedding: list[float] | None = None


def _rag_index_path(workspace: str) -> Path:
    resolved = str(Path(workspace).expanduser().resolve())
    digest = hashlib.sha256(resolved.encode("utf-8")).hexdigest()[:16]
    return get_config_dir() / "rag_index" / f"{digest}.json"


def chunk_workspace_files(
    workspace: str,
    *,
    max_files: int = 200,
    chunk_chars: int = 1200,
    overlap: int = 150,
) -> list[RagChunk]:
    """Walk text/code files in *workspace* and split them into overlapping chunks."""
    ws_root = Path(workspace).expanduser().resolve()
    if not ws_root.is_dir():
        raise ValueError(f"Workspace directory not found: {workspace}")

    chunks: list[RagChunk] = []
    file_count = 0

    for root, dirs, files in os.walk(ws_root):
        dirs[:] = sorted(d for d in dirs if d not in _SKIP_DIRS and not d.startswith("."))
        for fname in sorted(files):
            if file_count >= max_files:
                return chunks
            fpath = Path(root) / fname
            if fpath.suffix.lower() not in _TEXT_EXTS:
                continue
            try:
                resolved = fpath.resolve()
                if not resolved.is_relative_to(ws_root):
                    continue
                if resolved.stat().st_size > _MAX_FILE_BYTES:
                    continue
                raw = resolved.read_bytes()
                if b"\x00" in raw[:4096]:
                    continue
                text = raw.decode("utf-8", errors="replace")
            except OSError:
                continue

            if not text.strip():
                continue
            file_count += 1
            rel_posix = resolved.relative_to(ws_root).as_posix()
            lines = text.splitlines()
            buf: list[str] = []
            buf_chars = 0
            start_line = 1

            for line_no, line in enumerate(lines, start=1):
                buf.append(line)
                buf_chars += len(line) + 1
                if buf_chars >= chunk_chars:
                    chunks.append(
                        RagChunk(
                            path=rel_posix,
                            start_line=start_line,
                            end_line=line_no,
                            text="\n".join(buf),
                        )
                    )
                    # Keep a small line overlap for continuity
                    overlap_lines: list[str] = []
                    overlap_chars = 0
                    for prev in reversed(buf):
                        if overlap_chars + len(prev) > overlap:
                            break
                        overlap_lines.insert(0, prev)
                        overlap_chars += len(prev) + 1
                    buf = overlap_lines
                    buf_chars = overlap_chars
                    start_line = max(1, line_no - len(buf) + 1)

            if buf:
                chunks.append(
                    RagChunk(
                        path=rel_posix,
                        start_line=start_line,
                        end_line=len(lines),
                        text="\n".join(buf),
                    )
                )

    return chunks


def _resolve_embedding_endpoint(
    provider: str,
    settings: AppSettings,
    embedding_model: str | None,
) -> tuple[str, str]:
    norm = provider.strip().lower()
    if norm == "ollama":
        base_url = settings.ollama_url.rstrip("/")
        model = (embedding_model or "nomic-embed-text").strip()
    else:
        base_url = settings.lmstudio_url.rstrip("/")
        model = (embedding_model or "text-embedding-nomic-embed-text-v1.5").strip()

    if settings.local_only_lock and not is_loopback_url(base_url):
        raise PermissionError(
            f"Non-loopback embedding URL '{base_url}' blocked by Local-Only Lock."
        )
    return base_url, model


async def _fetch_embeddings(
    texts: list[str],
    *,
    base_url: str,
    model: str,
    client: httpx.AsyncClient,
) -> list[list[float]] | None:
    if not texts:
        return []
    try:
        resp = await client.post(
            f"{base_url}/embeddings",
            json={"model": model, "input": texts},
            timeout=10.0,
        )
        resp.raise_for_status()
        payload = resp.json()
        data = payload.get("data")
        if not isinstance(data, list) or len(data) != len(texts):
            return None
        vectors: list[list[float]] = []
        for item in sorted(data, key=lambda x: x.get("index", 0)):
            emb = item.get("embedding")
            if not isinstance(emb, list) or not emb:
                return None
            vectors.append([float(v) for v in emb])
        return vectors
    except (httpx.HTTPError, ValueError, TypeError, OSError, TimeoutError) as exc:
        logger.debug("Local embeddings unavailable at %s: %s", base_url, exc)
        return None


def _cosine_similarity(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b, strict=False))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0.0 or nb == 0.0:
        return 0.0
    return dot / (na * nb)


def _lexical_score(query: str, text: str) -> float:
    q_tokens = set(_TOKEN_RE.findall(query.lower()))
    if not q_tokens:
        return 0.0
    t_tokens = _TOKEN_RE.findall(text.lower())
    if not t_tokens:
        return 0.0
    t_set = set(t_tokens)
    overlap = len(q_tokens & t_set)
    if overlap == 0:
        return 0.0
    return overlap / math.sqrt(len(q_tokens) * len(t_set))


async def index_workspace_rag(
    workspace: str,
    settings: AppSettings,
    *,
    provider: str = "lmstudio",
    embedding_model: str | None = None,
    client: httpx.AsyncClient | None = None,
) -> dict[str, Any]:
    """Index workspace files using local embeddings (falling back to lexical chunks)."""
    base_url, model = _resolve_embedding_endpoint(provider, settings, embedding_model)
    chunks = chunk_workspace_files(workspace)
    backend = "lexical_fallback"

    owns_client = client is None
    http = client or httpx.AsyncClient()
    try:
        if chunks:
            batch_size = 32
            all_vecs: list[list[float]] = []
            failed = False
            for start in range(0, len(chunks), batch_size):
                batch_texts = [c.text for c in chunks[start : start + batch_size]]
                vecs = await _fetch_embeddings(
                    batch_texts,
                    base_url=base_url,
                    model=model,
                    client=http,
                )
                if vecs is None:
                    failed = True
                    break
                all_vecs.extend(vecs)
            if not failed and len(all_vecs) == len(chunks):
                for chunk, vec in zip(chunks, all_vecs, strict=True):
                    chunk.embedding = vec
                backend = "embeddings"
    finally:
        if owns_client:
            await http.aclose()

    idx_path = _rag_index_path(workspace)
    idx_path.parent.mkdir(parents=True, exist_ok=True)
    idx_path.write_text(
        json.dumps(
            {
                "workspace": str(Path(workspace).expanduser().resolve()),
                "provider": provider,
                "embedding_model": model,
                "backend": backend,
                "chunks": [c.model_dump() for c in chunks],
            }
        ),
        encoding="utf-8",
    )
    return {
        "workspace": str(Path(workspace).expanduser().resolve()),
        "total_chunks": len(chunks),
        "backend": backend,
        "embedding_model": model,
    }


async def query_workspace_rag(
    workspace: str,
    query: str,
    settings: AppSettings,
    *,
    top_k: int = 5,
    provider: str = "lmstudio",
    embedding_model: str | None = None,
    client: httpx.AsyncClient | None = None,
) -> dict[str, Any]:
    """Query the local workspace RAG index (auto-indexing if needed)."""
    base_url, model = _resolve_embedding_endpoint(provider, settings, embedding_model)
    idx_path = _rag_index_path(workspace)
    if not idx_path.exists():
        await index_workspace_rag(
            workspace,
            settings,
            provider=provider,
            embedding_model=embedding_model,
            client=client,
        )

    raw = json.loads(idx_path.read_text(encoding="utf-8"))
    chunks = [RagChunk.model_validate(c) for c in raw.get("chunks", [])]
    if not chunks:
        return {"results": [], "backend": "lexical_fallback", "total_chunks": 0}

    backend = "lexical_fallback"
    query_vec: list[float] | None = None
    has_chunk_embeddings = all(c.embedding is not None for c in chunks)

    if has_chunk_embeddings:
        owns_client = client is None
        http = client or httpx.AsyncClient()
        try:
            vecs = await _fetch_embeddings(
                [query],
                base_url=base_url,
                model=model,
                client=http,
            )
            if vecs and len(vecs) == 1:
                query_vec = vecs[0]
                backend = "embeddings"
        finally:
            if owns_client:
                await http.aclose()

    scored: list[tuple[float, RagChunk]] = []
    for c in chunks:
        if query_vec is not None and c.embedding is not None:
            score = _cosine_similarity(query_vec, c.embedding)
        else:
            score = _lexical_score(query, c.text)
        if score > 0:
            scored.append((score, c))

    scored.sort(key=lambda item: item[0], reverse=True)
    results = [
        {
            "path": c.path,
            "start_line": c.start_line,
            "end_line": c.end_line,
            "score": round(score, 4),
            "text": c.text,
        }
        for score, c in scored[:top_k]
    ]
    return {
        "results": results,
        "backend": backend,
        "total_chunks": len(chunks),
    }
