# Antigravity Local

An unofficial, local-first Web UI built on top of the official [`google-antigravity`](https://github.com/google-antigravity/antigravity-sdk-python) Python SDK.

> **Status:** Initial repository setup — MVP planned. See [`PROJECT_PLAN.md`](./PROJECT_PLAN.md) for the full architecture and implementation roadmap.

## Goals

- **Unified Model Dropdown:** Auto-discovers locally loaded models from **LM Studio** (`http://localhost:1234/v1`) and **Ollama** (`http://localhost:11434/v1`), with optional support for **Google Gemini** via a `GEMINI_API_KEY` or local `agy` CLI detection for Google AI Pro users.
- **100% Local Privacy Mode:** When a local model is selected, prompts and workspace context stay strictly on `127.0.0.1` and never leave your machine—with a clear privacy badge and a **Local-Only** lock toggle that blocks all cloud calls.
- **Real Antigravity Agent Capabilities:** Select a local workspace folder, load existing Antigravity `SKILL.md` skills and MCP servers, and stream responses, thinking/reasoning, and tool-call activity in real time.
- **Local-Model Optimized:** Automatically applies the SDK's `.lightweight()` preset to local models so smaller context windows (7B–32B+) run reliably.
- **Zero-Friction Setup:** Clone, install with `uv` or `pip`, and launch locally in your browser.
