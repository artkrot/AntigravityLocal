# Antigravity Local

An unofficial, local-first Web UI and backend built on the official [`google-antigravity`](https://github.com/google-antigravity/antigravity-sdk-python) Python SDK.

See [`PROJECT_PLAN.md`](./PROJECT_PLAN.md) for the full architecture and design details.

## Key Features

### Model Discovery & Local Model Manager
- **Unified Model Dropdown:** Auto-discovers models from **LM Studio** (`http://localhost:1234/v1`), **Ollama** (`http://localhost:11434/v1`), **Custom OpenAI-Compatible Endpoints** (`llama.cpp`, `vLLM`, LAN servers with optional API keys), and **LiteRT** local `.task` / `.litertlm` files (`cpu` / `gpu` / `npu`).
- **In-UI Model Manager (`Models…`):** Check server status, auto-start **LM Studio** (`lms server start`) or **Ollama** (`ollama serve`), list downloaded LM Studio models, load/unload models (`lms load` / `lms unload` / `--all`), and pull Ollama models (when unlocked).
- **Dynamic Cloud Discovery (Optional):** When **Local-Only Lock** is off, queries Google's `/v1beta/models` endpoint for available Gemini models (using `GEMINI_API_KEY`) and detects authenticated **`agy` CLI** models.
- **Local-Model Optimized:** Automatically applies the SDK's `.lightweight()` preset to local OpenAI-compatible models.

### Privacy & Local-Only Lock
- **3-State Privacy Badge:** Clearly displays `Local Only — 127.0.0.1`, `Hybrid — Local + Cloud`, or `Cloud`.
- **Server-Enforced Local-Only Lock:** Enabled by default. Rejects any cloud provider, remote/non-loopback custom endpoint, or external Ollama registry pull with `403 Forbidden`.

### Hybrid Orchestration Mode
- **Multi-Role Pipelines:** Chain multiple roles (e.g., `Planner → Executor`, `Planner → Coder → Reviewer`, `Architect → Builder`) across local and cloud models.
- **Presets & Customization:** Includes built-in presets plus user-saved custom presets with per-role system prompts, timeouts, retry counts, and fallback models.
- **Plan Gate & Interactive Recovery:** Optionally pause after the Planner to review or edit the plan before execution, and recover from failed roles via Retry (with optional model override), Fallback, or Abort.

### Persistent Conversations & Multi-Turn Memory
- **Session Management:** Auto-saved local JSON conversations with search, rename, delete, and live multi-turn agent memory.
- **Edit, Regenerate & Branch:** Edit any user message and resend, regenerate assistant responses (including switching to a different model), branch conversations from any message, and export transcripts as **Markdown** or **JSON**.

### Live Tool-Call Cards & Approval Gates
- **Structured Tool Activity:** Collapsible tool cards show tool name, server/role tag, JSON arguments, output/error, and execution duration.
- **Human-in-the-Loop Approval:** Toggle **Tool Approval** to pause before shell commands, file writes, or write-capable MCP tools and approve or deny execution from the UI.

### Workspace Context, Attachments & Git Productivity
- **Folder Browser & Recent Workspaces:** Browse local directories or switch between recent workspaces; discover `SKILL.md` skills and MCP servers (`stdio` / Streamable `http`) and toggle them per session.
- **`@file` & Image/File Attachments:** Type `@` for workspace file autocomplete, click `📎`, or drag-and-drop / paste images and text files into the composer.
- **Git Changes & Diff Viewer:** Inspect modified files in the sidebar **Changes** panel, view unified diffs, and revert individual files with one click.

### Live Telemetry HUD
- **Real-Time Metrics:** Displays streaming throughput (`tok/s`), time-to-first-token (`TTFT`), context window usage bar, and per-turn cost (`Local $0.00` with estimated cloud savings vs. cloud API cost), persisted per assistant message.

### Prompting & UI Quality-of-Life
- **Per-Session Parameters (`Params`):** Configure a custom system prompt, temperature slider, and max output tokens per conversation.
- **Prompt Templates & Slash Commands (`Templates` / `/`):** Includes 6 built-in templates (`/explain`, `/review`, `/refactor`, `/tests`, `/fix`, `/summarize`) plus custom user-saved `/` commands with composer autocomplete.
- **Enhanced Markdown Rendering:** XSS-safe renderer supporting GFM tables (with alignment), ordered/unordered/task lists, blockquotes, horizontal rules, sanitized links, and local syntax highlighting in code blocks with copy buttons.
- **Theme Toggle & Keyboard Shortcuts:** Persistent Light/Dark theme (`☀` / `☾`), `Ctrl+K` quick model switcher, `Ctrl+Shift+N` new chat, and `Esc` to close modals or stop generation.

## Quick Start

### Prerequisites
- Python 3.11+ and [`uv`](https://docs.astral.sh/uv/) (or `pip`)
- At least one local model server running, such as **LM Studio** or **Ollama**

### Run on Windows (One-Click / Portable)
Double-click [`antigravity_local_start.bat`](./antigravity_local_start.bat) or run it from PowerShell:
```powershell
.\antigravity_local_start.bat
```
On first launch, `antigravity_local_start.bat` automatically bootstraps `uv`, standalone Python, and all dependencies into local `.portable/` and `.venv/` folders (pass `--reinstall` to refresh), starts the FastAPI server, and opens `http://127.0.0.1:8765` in your default browser.

### Build a Portable Distribution Zip
```powershell
powershell -ExecutionPolicy Bypass -File scripts\build_portable_package.ps1
```
This outputs `dist\AntigravityLocal-portable.zip`, which can be unzipped anywhere on Windows and launched with `antigravity_local_start.bat`.

### Run via CLI
```bash
uv sync
uv run antigravity-local --open
```

Optional flags:
- `--host 127.0.0.1`
- `--port 8765`
- `--open` (opens the Web UI in your default browser)
- `--reload` (development auto-reload)

## Configuration

Settings and user data are stored locally in `~/.antigravity-local/` (override with `ANTIGRAVITY_LOCAL_CONFIG_DIR`):
- `settings.json`:
  - `lmstudio_url` (default `http://localhost:1234/v1`)
  - `ollama_url` (default `http://localhost:11434/v1`)
  - `local_only_lock` (default `true`)
  - `use_lightweight_preset` (default `true`)
  - `require_tool_approval` (default `false`)
  - `gemini_api_key` (optional, stored locally; or set `GEMINI_API_KEY` in your environment)
  - `custom_endpoints` (list of `{id, name, base_url, api_key, enabled}` for llama.cpp, vLLM, or LAN servers)
  - `litert_model_paths` (list of local `.task` / `.litertlm` file paths)
  - `litert_backend` (`"gpu"`, `"cpu"`, or `"npu"`, default `"gpu"`)
  - `host` (default `"127.0.0.1"`) and `port` (default `8765`)
- `sessions/*.json`: Persisted conversations, messages, tool records, telemetry, and per-session parameters.
- `orchestration_presets.json`: User-saved orchestration pipelines.
- `prompt_templates.json`: User-saved `/` slash-command templates.

## Development & Testing

```bash
uv sync --extra dev
uv run pytest -v
```

## License

[MIT](./LICENSE)
