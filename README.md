# Antigravity Local

An unofficial, local-first Web UI and backend built on the official [`google-antigravity`](https://github.com/google-antigravity/antigravity-sdk-python) Python SDK.

See [`PROJECT_PLAN.md`](./PROJECT_PLAN.md) for the full architecture and design details.

## Key Features

- **Unified Model Dropdown:** Auto-discovers locally loaded models from **LM Studio** (`http://localhost:1234/v1`) and **Ollama** (`http://localhost:11434/v1`), with optional support for **Google Gemini** (`GEMINI_API_KEY`) and local **`agy` CLI** detection when unlocked.
- **Hybrid Orchestration Mode:** Switch between **Single Model** and **Orchestration Mode** to combine local and Google models in the same workflow (e.g., Gemini as Planner + LM Studio/Ollama as Executor). Whenever Orchestration Mode is enabled without assigned role models, the UI and backend prompt you to choose which model powers each role before running.
- **3-State Privacy Badge & Server-Enforced Local-Only Lock:** Displays `Local Only — 127.0.0.1`, `Hybrid — Local + Cloud`, or `Cloud`. When **Local-Only Lock** is enabled (default), the backend rejects any cloud provider or non-loopback URL with `403 Forbidden`.
- **Workspace, `SKILL.md` & MCP Integration:** Select a local workspace folder, discover `SKILL.md` skills and MCP servers (`stdio` / Streamable `http`), and toggle them per session.
- **Local-Model Optimized:** Automatically applies the SDK's `.lightweight()` preset to local OpenAI-compatible models.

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

Settings are stored locally in `~/.antigravity-local/settings.json` (override the directory with `ANTIGRAVITY_LOCAL_CONFIG_DIR`):
- `lmstudio_url` (default `http://localhost:1234/v1`)
- `ollama_url` (default `http://localhost:11434/v1`)
- `local_only_lock` (default `true`)
- `use_lightweight_preset` (default `true`)
- `gemini_api_key` (optional, stored locally; or set `GEMINI_API_KEY` in your environment)

## Development & Testing

```bash
uv sync --extra dev
uv run pytest -v
```

## License

[MIT](./LICENSE)
