# Antigravity Local — Feature Roadmap

## Feature Development Workflow
Each feature section below is scoped for its own dedicated implementation session. Follow these steps for every feature:

1. **Create Branch** — Ensure `master` is clean and up to date, then create a feature branch (`git checkout -b feat/<feature-slug>`).
2. **Implement Feature** — Build the scoped feature cleanly, keeping changes focused on the roadmap item.
3. **Code Review** — Review the full diff (`git diff master...HEAD`) for bugs, security/edge cases, code quality, and adherence to project conventions; address any findings.
4. **Test** — Run the test suite (`uv run pytest -v`) and any relevant manual/smoke checks; verify all tests pass with no regressions.
5. **Update Roadmaps** — Remove the completed feature section from `ROADMAP.md` and record it in [`ROADMAP_IMPLEMENTED.md`](./ROADMAP_IMPLEMENTED.md).
6. **Commit & Merge** — Commit all changes on the feature branch, switch back to `master`, and merge the feature branch into `master`.
7. **Delete Implemented Branch** — Delete the merged feature branch (`git branch -d feat/<feature-slug>`).

Suggested order: 1 → 2 → 3 → 4 → 5, then the rest by preference.

---

## 1. Localhost Security Hardening (Priority)
- Add `TrustedHostMiddleware` and an Origin/Host check (blocks DNS rebinding and cross-origin calls to `127.0.0.1`).
- Add a per-launch bearer token for the API; refuse non-loopback `--host` unless explicitly opted in.
- Store `gemini_api_key` and custom endpoint `api_key` values in the OS keyring (Windows Credential Manager), or at least mask them in API responses and restrict file permissions.
- Never return secrets from the settings API.
- Consider enabling Tool Approval by default (at least for shell and write tools).
- Verify `build_portable_package.ps1` never bundles `.portable/` user data.

## 2. Code Quality, CI & Maintainability
- Split `agent_manager.py` (~1,500 lines) into provider configs, orchestration, tool hooks, and streaming modules.
- Split `app.js` (~2,800 lines) into ES modules per panel (models, sessions, workspace, orchestration, settings).
- Narrow broad `except Exception` blocks (`agent_manager`, `discovery`, `models`) and log errors.
- Add `ruff`, `mypy`/pyright, and a pre-commit config.
- Add GitHub Actions CI (Windows + Linux): pytest, lint, portable build.
- Fix mojibake in README and other docs (read and write as UTF-8); update `PROJECT_PLAN.md`; add a `CHANGELOG.md`.

## 3. Checkpoints, Undo & Diff Review
- Snapshot files before each agent edit, with one-click rollback (git stash or shadow copies).
- Per-hunk accept/reject of file writes before they are applied.

## 4. Context Compaction & Project Memory
- Automatic summarization/compaction when the context window fills up.
- Per-workspace project memory files (`AGENTS.md` / rules) loaded automatically.
- RAG over workspace files using local embedding models (LM Studio / Ollama).

## 5. SQLite Session Storage & Search
- Migrate sessions from per-file JSON to SQLite with FTS5 (fast full-text search, atomic writes, migration path). If JSON stays, write atomically and add an index.
- Paginate and lazy-load very long transcripts in the UI.
- Session tags, folders, and pinning.

## 6. Testing Improvements
- Frontend tests: Playwright smoke tests, plus unit tests for the XSS-sensitive markdown sanitizer.
- Path-traversal tests for `workspace.py` (symlinks, Windows junctions).

## 7. Agent Workflow Features
- Background/scheduled tasks and resuming runs after a server restart.
- Side-by-side model comparison (one prompt, two models).
- Auto-routing: small model for easy turns, escalate to a larger model.

## 8. Model Tools
- Benchmarking view: tok/s and TTFT history charts per model (from existing telemetry).
- Vision/image attachments for multimodal local models; voice input/output.

## 9. MCP & Skills Management
- MCP server manager UI: add, remove, test, view logs, per-session toggles.
- Skills browser with SKILL.md preview/editor and marketplace import.

## 10. UX & Onboarding
- Usage/cost dashboard; export/import of all sessions.
- Onboarding checks for LM Studio, Ollama, and `agy`; in-app diagnostics page.
- LAN/mobile access mode (token-protected) and PWA install.

## 11. Packaging & Distribution
- System tray launcher and auto-update check for the portable build.
- Docker image and optional single-file executable (PyInstaller).
