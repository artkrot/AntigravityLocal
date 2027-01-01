# Changelog

All notable changes to **Antigravity Local** will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added
- **Localhost Security Hardening:**
  - Added `TrustedHostMiddleware`, `Origin` / `Sec-Fetch-Site` checks, and per-launch API bearer token authentication (`app.py`, `api.js`).
  - Added `--allow-non-loopback` CLI guard refusing non-loopback `--host` bindings without explicit opt-in (`__main__.py`).
  - Added OS keyring / Windows Credential Manager / restricted `secrets.json` storage (`services/secret_store.py`) and sanitized settings API responses (`api/settings.py`).
  - Enabled `require_tool_approval` by default and added post-staging secret/user-data checks to `scripts/build_portable_package.ps1`.
- **SQLite Session Storage & Search:**
  - Migrated session persistence to SQLite + FTS5 (`sessions.db`, WAL mode) with automatic idempotent migration from legacy `.json` session files (`services/session_store.py`).
  - Added session pinning, folders, and tags with filtered listing (`GET /api/sessions?folder=...&tag=...&pinned_only=true`) and UI controls.
  - Added transcript pagination (`GET /api/sessions/{id}/messages`) and lazy-loading "Load earlier messages" UI for long conversations.
- **Context Compaction & Project Memory:**
  - Added automatic context-window compaction (`services/context_memory.py`, `context_compacted` SSE event) and manual `POST /api/sessions/{id}/compact` endpoint + UI button.
  - Added automatic per-workspace project memory loading (`AGENTS.md`, `CLAUDE.md`, `.antigravity/rules/*.md`).
  - Added local workspace RAG (`services/workspace_rag.py`, `/api/workspace/rag/index`, `/api/workspace/rag/query`) using LM Studio / Ollama `/embeddings` with Local-Only Lock enforcement and lexical fallback.
- **Checkpoints, Undo & Diff Review:**
  - Added pre-edit file snapshot checkpoints with one-click Undo rollback and diff inspection (`services/checkpoints.py`, `/api/workspace/checkpoints/*`, sidebar Checkpoints panel).
  - Added per-hunk unified diff review and selective hunk application (`services/diff_review.py`, `/api/workspace/diff-review/*`, interactive hunk checkboxes in tool approval cards).
- **Code Quality, CI & Maintainability:**
  - Split `services/agent_manager.py` into `provider_configs.py`, `tool_hooks.py`, `orchestration_engine.py`, and `streaming_runner.py`.
  - Split `static/js/app.js` into modular ES panels (`state.js`, `models_panel.js`, `orchestration_panel.js`, `sessions_panel.js`, `workspace_panel.js`, `settings_panel.js`).
  - Narrowed broad `except Exception` handlers in `services/discovery.py` and `api/models.py` with structured `logging`.
  - Added `ruff`, `mypy`, `.pre-commit-config.yaml`, and GitHub Actions CI (`.github/workflows/ci.yml` for Linux + Windows tests, lint, type-check, and portable build).

## [0.2.0] — 2026-12-30

### Added
- Inline media previews, SSE heartbeats, skill/MCP capability bundles, and ComfyUI quick-start control.
- Per-session parameters (system prompt, temperature, max tokens), prompt templates & slash commands, light/dark theme toggle, and keyboard shortcuts (`Ctrl+K`, `Ctrl+Shift+N`, `Esc`).
- In-UI Model Manager (LM Studio & Ollama start/load/unload/pull), custom OpenAI-compatible endpoints, LiteRT support, dynamic Gemini model discovery, and live telemetry HUD (tok/s, TTFT, context bar, cost).
- In-UI Help guide and expanded README documentation.

## [0.1.0] — 2026-12-30

### Added
- Local-first FastAPI + Web UI on the `google-antigravity` Python SDK with Local-Only Lock and 3-state privacy badge.
- Simultaneous hybrid multi-role orchestration across local and cloud models with plan approval gates, retries, fallbacks, and interactive recovery.
- Persistent JSON conversations with search, edit/resend, regenerate, branch, and Markdown/JSON export.
- Workspace browser, `@file` autocomplete, file/image attachments, git diff viewer & revert, `SKILL.md` / MCP server toggles, live tool-call cards, and human-in-the-loop tool approvals.
- One-click portable Windows launcher (`antigravity_local_start.bat`) and portable zip builder (`scripts/build_portable_package.ps1`).
