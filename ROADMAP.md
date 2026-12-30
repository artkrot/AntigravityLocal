# Antigravity Local — Feature Roadmap

> **Workflow Rule:** Each feature section below is scoped for its own dedicated implementation session. **As soon as implementation starts on a feature, remove it from this file.**

---

## 2. Live Tool-Call Activity Cards & Approval Gates
- **Lifecycle Hook Streaming (`src/antigravity_local/services/agent_manager.py`):** Wire SDK `pre_tool` and `post_tool` hooks to emit `tool_start` and `tool_end` SSE events.
- **Collapsible Tool Cards (`src/antigravity_local/static/js/chat.js`):** Render compact, collapsible cards showing tool name, arguments, output, and execution duration.
- **Human-in-the-Loop Approval Gate:** Add an optional safety toggle to pause and request user approval before executing shell commands, file writes, or write-capable MCP tools.

## 3. Smarter Hybrid Orchestration
- **Plan → Approve → Execute Gate:** Pause after the **Planner** role finishes so the user can review, edit, or approve the plan before handing off to the local **Executor**.
- **Custom Roles & Presets:** Support adding/removing roles (e.g., *Planner → Coder → Reviewer*), configuring custom per-role system prompts, and saving 1-click orchestration presets.
- **Automatic Retry & Fallback:** Provide 1-click retry or automatic fallback to another configured model/role when a local model fails tool-calling or times out.

## 4. Workspace & Context Productivity
- **Recent Workspaces & Folder Browser (`src/antigravity_local/api/workspace.py`, `src/antigravity_local/static/index.html`):** Track recently used workspaces in a dropdown and add a server-side directory picker endpoint.
- **File & Image Attachments (`@file`):** Support drag-and-drop or clipboard image paste for multimodal models, plus `@filename` autocomplete to inject workspace files into prompts.
- **Workspace Git Diff Viewer:** Display files modified by the agent in the active workspace with an inline diff view and one-click revert.

## 5. Deeper Local Model Control & Telemetry
- **Model Load/Unload & Provider Controls (`src/antigravity_local/services/lmstudio_control.py`):** Add `lms load` / `lms unload` controls, Ollama auto-start and model pulling, custom OpenAI-compatible endpoints (llama.cpp, vLLM, LAN servers), and LiteRT support.
- **Live Telemetry HUD:** Display tokens/sec, time-to-first-token (TTFT), context window usage bar, and estimated cloud vs. local (`$0`) cost per turn.
- **Dynamic Gemini Model Discovery (`src/antigravity_local/services/discovery.py`):** Query Google's `/models` endpoint when Local-Only Lock is off instead of using hardcoded Gemini model IDs.

## 6. Prompting & UI Quality-of-Life
- **Per-Session Parameters & Templates:** Add a system prompt editor, temperature/max-tokens controls, and reusable prompt templates / slash commands.
- **Enhanced Markdown Rendering (`src/antigravity_local/static/js/chat.js`):** Support tables, ordered/unordered lists, links, blockquotes, and syntax highlighting in code blocks.
- **Theme & Keyboard Shortcuts:** Add a light/dark theme toggle and keyboard shortcuts (e.g., `Ctrl+K` quick model switcher, `Esc` to stop generation).
