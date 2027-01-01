# Antigravity Local — Implemented Features

> **Workflow Rule:** When a feature from [`ROADMAP.md`](./ROADMAP.md) is finished, remove it from `ROADMAP.md` and add an entry here (newest at the top of the "Log" section) with the date, a short description, and the commit/branch. Keep the "Feature Areas" summary in sync.

---

## Log (newest first)

| Date | Release | Feature | Commit |
|---|---|---|---|
| 2027-01-01 | 0.2.0+ | SQLite session storage & search: SQLite + FTS5 full-text search, automatic legacy JSON migration, session pinning/folders/tags, paginated transcript API and lazy-loading UI | `feat/sqlite-session-storage-search` |
| 2027-01-01 | 0.2.0+ | Context compaction & project memory: automatic context-window compaction + manual `/compact`, per-workspace `AGENTS.md`/rules auto-loading, and local workspace RAG via LM Studio/Ollama embeddings with lexical fallback | `feat/context-compaction-project-memory` |
| 2027-01-01 | 0.2.0+ | Checkpoints, undo & diff review: pre-edit file snapshots with one-click rollback, per-hunk unified diff preview and selective hunk apply in tool approvals and workspace API | `feat/checkpoints-undo-diff-review` |
| 2027-01-01 | 0.2.0+ | Code quality, CI & maintainability: modularized `agent_manager` and `app.js` ES modules, narrowed exception handlers + logging, added `ruff`, `mypy`, `.pre-commit-config.yaml`, GitHub Actions CI, `CHANGELOG.md`, updated `PROJECT_PLAN.md` | `feat/code-quality-ci-maintainability` |
| 2027-01-01 | 0.2.0+ | Localhost security hardening: TrustedHost/Origin checks, per-launch bearer token, OS keyring/Credential Manager secret store, sanitized settings API, tool approval default on, `--allow-non-loopback` CLI guard, portable build exclusions | `feat/localhost-security-hardening` |
| 2027-01-01 | 0.2.0+ | Performance: UI and event-loop optimizations; fixes for skills/MCP filtering, pinning, alphabetical sorting | `25a90d4` |
| 2026-12-30 | 0.2.0 | Inline media previews, SSE heartbeats, skill/MCP capability bundles, ComfyUI quick-start | `0f4a15a` |
| 2026-12-30 | 0.2.0 | In-UI help guide and README feature documentation; version bump to 0.2.0 | `5887241`, `b16c847` |
| 2026-12-30 | 0.2.0 | Per-session parameters, prompt templates and slash commands, enhanced markdown, theme toggle, keyboard shortcuts | `85fad33` |
| 2026-12-30 | 0.2.0 | Local model controls, custom/LiteRT providers, dynamic Gemini discovery, telemetry HUD | `d207523` |
| 2026-12-30 | 0.1.x | Workspace browser, `@file` and image attachments, git diff viewer | feat/workspace-context-productivity |
| 2026-12-30 | 0.1.x | Smarter hybrid orchestration: plan gate, custom roles/presets, retry/fallback | feat/smarter-hybrid-orchestration |
| 2026-12-30 | 0.1.x | Live tool-call activity cards and approval gates | — |
| 2026-12-30 | 0.1.x | Persistent conversations and multi-turn agent memory | — |
| 2026-12-30 | 0.1.x | Portable installer, LM Studio auto-start, Auth Help UI, live `agy` CLI model discovery/execution | — |
| 2026-12-30 | 0.1.x | Milestone 5: CLI `--open` flag, MIT license, release README | — |
| 2026-12-30 | 0.1.x | Milestone 4: optional Gemini cloud, `agy` CLI detection, hybrid orchestration, Windows launcher | — |
| 2026-12-30 | 0.1.x | Milestone 3: workspace validation, `SKILL.md` discovery, MCP server toggles | — |
| 2026-12-30 | 0.1.x | Milestone 2: Web UI, 3-state privacy badge, orchestration model picker | — |
| 2026-12-30 | 0.1.x | Milestone 1: core backend, local discovery, privacy lock, hybrid orchestration | — |

---

## Feature Areas

### Models & Providers
- Unified model dropdown: LM Studio, Ollama, custom OpenAI-compatible endpoints (llama.cpp, vLLM, LAN), LiteRT (`.task` / `.litertlm`; cpu/gpu/npu).
- In-UI Model Manager: server status, auto-start LM Studio/Ollama, load/unload LM Studio models, pull Ollama models.
- Optional cloud: dynamic Gemini model discovery (`GEMINI_API_KEY`) and authenticated `agy` CLI models.
- SDK `.lightweight()` preset applied to local models.

### Privacy & Security
- 3-state privacy badge (Local Only / Hybrid / Cloud).
- Server-enforced Local-Only Lock (default on): rejects cloud providers, non-loopback endpoints, external Ollama pulls with `403`.
- Localhost hardening: `TrustedHostMiddleware` + `Origin`/`Sec-Fetch-Site` checks, per-launch API bearer token injected into `/` (`no-store`), and CLI `--allow-non-loopback` opt-in guard.
- Secret storage via OS keyring / Windows Credential Manager (or restricted `secrets.json` for portable/isolated configs); settings API masks secrets and never returns plaintext keys.
- Portable zip build script explicitly excludes `.portable/`, `.venv/`, `.env`, `secrets.json`, `settings.json`, and key files.

### Hybrid Orchestration
- Multi-role pipelines across local and cloud models; built-in and custom presets with per-role prompts, timeouts, retries, fallback models.
- Plan gate (review/edit plan) and interactive recovery (retry with model override, fallback, abort).

### Conversations
- SQLite + FTS5 session storage (`sessions.db` with WAL mode) and automatic legacy JSON migration; fast full-text search, pinning, folders, and tags.
- Paginated transcript endpoint (`GET /api/sessions/{id}/messages`) and lazy-loading "Load earlier messages" UI for long conversations.
- Edit and resend, regenerate (optionally with another model), branch from any message, export as Markdown/JSON.

### Tools & Safety
- Live tool-call cards (name, server/role, arguments, output/error, duration).
- Tool Approval toggle: approve/deny shell commands, file writes, write-capable MCP tools.

### Workspace & Git
- Folder browser, recent workspaces, `SKILL.md` and MCP discovery/toggles, capability bundles.
- `@file` autocomplete, file/image attachments (click, drag-drop, paste), inline media previews.
- Git Changes panel with unified diffs and per-file revert.
- Pre-edit file checkpoints (`services/checkpoints.py`) with sidebar one-click Undo rollback and checkpoint diff view.
- Per-hunk unified diff review (`services/diff_review.py`) in tool approval cards and workspace API, allowing selective accept/reject of individual hunks before writes are applied.
- ComfyUI quick-start control.

### Telemetry
- Live tok/s, TTFT, context usage bar, per-turn cost (local `$0.00` vs. estimated cloud cost), persisted per message.

### Prompting & UI
- Per-session system prompt, temperature, max tokens.
- Automatic context compaction when conversation history nears the context window, plus manual **Compact** endpoint/button.
- Per-workspace project memory (`AGENTS.md`, `CLAUDE.md`, `.antigravity/rules/*.md`) loaded automatically into chat turns, plus local workspace RAG (`services/workspace_rag.py`) using LM Studio / Ollama embeddings with lexical fallback.
- 6 built-in slash templates plus custom saved templates with autocomplete.
- XSS-safe markdown (GFM tables, lists, task lists, blockquotes, syntax highlighting, copy buttons).
- Light/dark theme; `Ctrl+K`, `Ctrl+Shift+N`, `Esc` shortcuts; SSE heartbeats; performance optimizations.

### Packaging & CI
- One-click portable launcher (`antigravity_local_start.bat`, bootstraps `uv`/Python), portable zip build script, CLI (`antigravity-local --open/--host/--port/--reload`).
- `ruff`, `mypy`, and `.pre-commit-config.yaml` configured; GitHub Actions CI runs lint, type-check, pytest (Linux + Windows), and portable Windows build verification; `CHANGELOG.md` and `PROJECT_PLAN.md` kept up to date.
