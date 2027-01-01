# Antigravity Local — Project Plan & Architecture

This document captures the architecture decisions, API contracts, UI design, and 5-milestone implementation roadmap for **Antigravity Local**.

## Key Context & Constraints

- **Why a custom Web UI on the `google-antigravity` Python SDK:**
  - The official Antigravity Desktop App does not support custom OpenAI-compatible endpoints (such as LM Studio at `http://localhost:1234/v1` or Ollama at `http://localhost:11434/v1`) in its model selector or BYOK settings.
  - The official `google-antigravity` Python SDK provides `LocalOpenAIAgentConfig` for 100% offline/local execution against OpenAI-compatible servers, and `LocalAgentConfig` for Google Gemini (`GEMINI_API_KEY` or Vertex AI).
  - Building a local Python-backed Web UI preserves Antigravity's agent loop, `SKILL.md` skills, and MCP server ecosystem while giving users a unified model picker and strict local privacy.
- **Simultaneous Hybrid Orchestration (Local + Google Models):**
  - The core purpose of Antigravity Local is **simultaneous hybrid orchestration**: combining local models (LM Studio / Ollama / LiteRT) and Google models (Gemini API / `agy` CLI) within the same workflow—for example, using Google Gemini as the **Planner / Orchestrator** while delegating coding, file edits, or bulk tasks to a **Local model Executor / Worker** (or vice versa).
  - Whenever **Orchestration Mode** is enabled without explicit per-role model assignments, the backend and UI **must prompt the user to choose which models to use for each role** (`Planner / Orchestrator`, `Executor / Worker`, and any optional additional roles) before execution begins.
- **Google AI Pro / Subscription Note:**
  - The Python SDK does not support consumer Google AI Pro OAuth sign-in directly; cloud execution via the SDK uses `GEMINI_API_KEY` (Google AI Studio) or Google Cloud/Vertex AI.
  - As an optional enhancement, if the official `agy` CLI is installed and signed in on the user's machine, the backend can optionally detect `agy` and expose Google AI Pro models per conversation.

---

## 1. Architecture Overview

Antigravity Local is a **local-first Python web application** built on the `google-antigravity` Python SDK.

- **Backend:** FastAPI + Uvicorn serving both the REST/SSE API and the static frontend from `127.0.0.1:<port>`.
- **Agent Engine:** Wraps `google.antigravity.Agent` with provider-specific configs:
  - **LM Studio / Ollama:** `LocalOpenAIAgentConfig(model=..., base_url=...).lightweight()`
  - **LiteRT (optional on-device):** `LiteRTAgentConfig(model_path=...)`
  - **Gemini API (optional cloud):** `LocalAgentConfig(model=..., api_key=...)`
  - **`agy` CLI (optional):** Subprocess adapter if `agy` is installed and authenticated locally.
- **Frontend:** Lightweight, zero-Node-build Single Page App (ES modules + clean CSS + Markdown/code rendering) served directly by FastAPI so users only need Python (`uv` or `pip`) to run the app.
- **Local Persistence:** JSON/SQLite store in a local user data directory (e.g., `~/.antigravity-local/`) for settings, saved endpoints, and conversation history—never committed to the repo.

---

## 2. Proposed Project Structure

```text
AntigravityLocal/
├── pyproject.toml                  # Project metadata, dependencies, CLI entrypoint
├── README.md
├── PROJECT_PLAN.md
├── src/
│   └── antigravity_local/
│       ├── __init__.py
│       ├── __main__.py             # CLI launcher (`python -m antigravity_local` / `antigravity-local`)
│       ├── app.py                  # FastAPI app factory, TrustedHost/Origin/Bearer auth, static mounting
│       ├── config.py               # Settings model, local config persistence, Local-Only lock
│       ├── api/
│       │   ├── models.py           # GET /api/models, POST /api/models/refresh, server/model controls
│       │   ├── chat.py             # POST /api/chat/stream (SSE), stop, approvals, orchestration, templates
│       │   ├── sessions.py         # CRUD, truncate, branch, and export for conversations
│       │   ├── workspace.py        # Workspace browser, git diff/revert, media serving, capabilities & bundles
│       │   └── settings.py         # Sanitized settings endpoints (secrets masked, never returned)
│       ├── services/
│       │   ├── agent_manager.py        # Facade for agent lifecycle, streaming, hooks & cancellation
│       │   ├── provider_configs.py     # Provider config builders, privacy lock, attachments, telemetry
│       │   ├── tool_hooks.py           # Tool approval classification, output sanitization, SDK hook bridge
│       │   ├── orchestration_engine.py # Multi-role pipeline, plan gates, retries, fallbacks, recovery
│       │   ├── streaming_runner.py     # Single-turn SDK Agent & agy CLI streaming runners
│       │   ├── secret_store.py         # OS keyring / Windows Credential Manager / restricted secrets.json
│       │   ├── discovery.py            # Async probing of LM Studio, Ollama, Gemini, custom, LiteRT, agy
│       │   ├── session_store.py        # JSON session persistence, summary cache, Markdown/JSON export
│       │   ├── skills_loader.py        # Scans SKILL.md directories & parses frontmatter
│       │   ├── mcp_loader.py           # Reads MCP server configs into McpStdioServer / McpStreamableHttpServer
│       │   ├── git_workspace.py        # Workspace path resolution, git status/diff/revert
│       │   ├── lmstudio_control.py     # LM Studio & Ollama status/start/load/unload/pull
│       │   ├── comfyui_control.py      # ComfyUI status & quick-start control
│       │   ├── capability_bundles.py   # Built-in & custom Skills + MCP capability bundles
│       │   ├── orchestration_presets.py# Built-in & custom multi-role orchestration presets
│       │   └── prompt_templates.py     # Built-in & custom slash prompt templates
│       └── static/
│           ├── index.html          # Main SPA shell (per-launch API token injected on serve)
│           ├── styles.css          # Dark/light theme, privacy badges, chat & tool cards
│           └── js/
│               ├── app.js                  # Entrypoint, chat streaming, event wiring
│               ├── api.js                  # Authenticated REST + SSE stream client
│               ├── chat.js                 # Markdown rendering, collapsible thoughts & tool-call cards
│               ├── state.js                # Shared state, DOM refs, privacy badge helpers
│               ├── models_panel.js         # Model selector, Model Manager modal, quick switcher
│               ├── orchestration_panel.js  # Multi-role modal, presets, mode switching
│               ├── sessions_panel.js       # Conversation list, search, load, rename, params
│               ├── workspace_panel.js      # Folder browser, git diff, capabilities, attachments
│               └── settings_panel.js       # Settings modal, theme toggle, slash templates
└── tests/
    └── test_*.py                   # API, discovery, security, orchestration, sessions, hooks, workspace

---

## 3. Core Backend Design

### A. Model Discovery Service (`services/discovery.py`)
Queries configured providers concurrently (with short timeouts, e.g. `1.5s`) and returns a normalized list grouped by provider:
1. **Local — LM Studio:** `GET http://localhost:1234/v1/models`
2. **Local — Ollama:** `GET http://localhost:11434/v1/models` (or `/api/tags` fallback)
3. **Cloud — Gemini API** *(only if `GEMINI_API_KEY` is configured and Local-Only Lock is OFF)*
4. **Optional — `agy` CLI** *(only if `agy` is detected on `PATH` and Local-Only Lock is OFF)*

Each model entry includes: `{ id, display_name, provider, base_url, is_local: bool }`.

### B. Server-Side Privacy Enforcement (`config.py` + `agent_manager.py`)
- The **Local-Only Lock** is enforced on the **backend**, not just in the UI:
  - When enabled, any single-model or orchestration chat request targeting a non-local model or non-loopback `base_url` is rejected with `403 Forbidden`.
  - Cloud providers are hidden/disabled in `/api/models` and no outbound discovery calls are made.
  - Built-in web tools are disabled while Local-Only Lock is active.
- **3-State Privacy Classification (`compute_privacy_mode`):**
  - `local`: All active models/roles run on loopback local providers (`lmstudio`, `ollama`, `litert`).
  - `hybrid`: Mix of local models and Google/cloud models (e.g., Gemini Planner + LM Studio Executor).
  - `cloud`: All active models/roles run on Google/cloud providers.

### C. Hybrid Orchestration & Interactive Model Selection (`agent_manager.py` + `api/chat.py`)
- **Orchestration Config:** `OrchestrationConfig(enabled, roles=[OrchestrationRoleConfig(role, model, provider, base_url)])` with default roles `("planner", "executor")`.
- **Mandatory Model-Selection Gate:**
  - `POST /api/chat/orchestration/validate` and `POST /api/chat/stream` check `get_missing_orchestration_roles(orchestration)` when `orchestration.enabled` is `True`.
  - If any role is missing a `model` or `provider`, the backend returns `{"status": "model_selection_required", "missing_roles": [...], "available_models": [...], "providers": [...], "local_only_lock": ...}` (or an SSE `model_selection_required` event) so the UI prompts the user to select models per role before running.
  - Once all roles are assigned, the backend validates every role against `local_only_lock`, computes the effective `privacy_mode` (`local`, `hybrid`, or `cloud`), and routes each role to `LocalOpenAIAgentConfig(...).lightweight()` (local) or `LocalAgentConfig(...)` / `agy` CLI (Google).

### D. Agent Runner & Streaming Protocol (`services/agent_manager.py`)
- Creates/reuses an `Agent` per active session with:
  - `workspaces=[selected_workspace]`
  - `skills_paths=[enabled_skill_dirs]`
  - `mcp_servers=[enabled_mcp_configs]`
  - Lifecycle hooks to capture tool calls (`pre_tool` / `post_tool`) and stream them to the UI.
- **SSE Event Stream (`POST /api/chat/stream`):**
  - `thought` — streamed chunks from `response.thoughts`
  - `token` — streamed text chunks from `async for token in response`
  - `tool_start` / `tool_end` — tool name, arguments summary, and result status
  - `done` — final metadata (usage/timing if available)
  - `error` — structured error message
- **Cancellation (`POST /api/chat/stop`):** Cancels the active turn/stream cleanly.

---

## 4. Frontend Design (`static/`)

- **Top Bar:**
  - **Mode Toggle:** Switch between **Single Model** and **Orchestration Mode** (multi-role local + Google execution).
  - **Unified Model Dropdown** (in Single Model mode) grouped by provider (*LM Studio*, *Ollama*, *Gemini API*, *`agy` CLI*) with a manual refresh button.
  - **Orchestration Model-Selection Modal:** Automatically opens whenever **Orchestration Mode** is activated (or when the backend returns `model_selection_required`) so the user explicitly chooses which model powers **Planner / Orchestrator**, **Executor / Worker**, and any additional roles—allowing simultaneous Local + Google model selection.
  - **3-State Privacy Badge:** High-contrast green `Local Only — 127.0.0.1` badge, blue/purple `Hybrid — Local + Cloud` badge, or amber `Cloud` badge.
  - **Local-Only Lock Toggle:** Instant switch that locks the session (and all orchestration roles) to local models only.
- **Left Sidebar:**
  - New Chat button + saved conversation list.
  - **Workspace Selector:** Active directory path input/picker.
  - **Skills & MCP Panel:** Toggle discovered `SKILL.md` skills and configured MCP servers on/off per session.
  - **Settings Modal:** Custom LM Studio/Ollama URLs, optional `GEMINI_API_KEY` (stored locally), and `.lightweight()` preset toggle.
- **Main Chat Area:**
  - Streaming Markdown responses with syntax-highlighted code blocks and copy buttons.
  - Collapsible **Thinking / Reasoning** accordion per assistant message.
  - Compact **Tool Call** activity cards showing tool name, args, and output.
  - Prompt input with **Send / Stop** button.

---

## 5. Implementation Roadmap

1. **Milestone 1 — Core Backend & Local Model Streaming**
   - Initialize `pyproject.toml` (`google-antigravity`, `fastapi`, `uvicorn`, `httpx`, `pydantic`).
   - Implement `discovery.py` (LM Studio + Ollama), `config.py`, and `agent_manager.py` with `LocalOpenAIAgentConfig(...).lightweight()`.
   - Expose `/api/models`, `/api/chat/stream` (SSE), `/api/chat/stop`, `/api/settings`, and `/health`.
   - *Verify:* `pytest` unit tests + live `curl`/SSE smoke test against a running local model.
2. **Milestone 2 — Web UI, Privacy Badge, Orchestration Picker & Local-Only Lock**
   - Build the SPA (`index.html`, `styles.css`, `js/*`) served by FastAPI.
   - Wire unified model dropdown, **Single vs. Orchestration Mode** toggle, interactive **per-role model selection modal** (prompting the user to pick models for Planner & Executor when Orchestration Mode is enabled), streaming Markdown, collapsible thoughts, 3-state privacy badge (`Local` / `Hybrid` / `Cloud`), and server-enforced Local-Only Lock.
   - *Verify:* Launch in browser, switch between local models, verify Orchestration Mode prompts for role model selection, and verify `403` rejection when Local-Only Lock blocks cloud calls.
3. **Milestone 3 — Workspace, Skills & MCP Integration**
   - Add workspace selection, `SKILL.md` discovery (`skills_paths`), and MCP server config loading (`McpStdioServer` / `McpStreamableHttpServer`) with UI toggles and live tool-call cards.
   - *Verify:* Agent reads a file in the selected workspace and lists/uses an enabled skill or MCP tool.
4. **Milestone 4 — Optional Cloud (`GEMINI_API_KEY`), `agy` CLI & Live Hybrid Orchestration**
   - Add local settings storage for `GEMINI_API_KEY` (`LocalAgentConfig`), optional `agy` CLI detection/adapter, and end-to-end hybrid orchestration (e.g., Google Gemini Planner + Local LM Studio/Ollama Executor running simultaneously).
   - *Verify:* Switching between local, hybrid, and cloud updates the privacy badge and respects Local-Only Lock.
5. **Milestone 5 — Polish & GitHub Release**
   - Add CLI entrypoint (`uv run antigravity-local`), `--port` / `--open` flags, tests, screenshots, license, and updated `README.md`.
