"""Agent lifecycle management, privacy enforcement, and SSE streaming."""

from __future__ import annotations

import asyncio
import contextlib
import json
import shutil
import time
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any, Literal

from google.antigravity import Agent, LocalAgentConfig, LocalOpenAIAgentConfig
from google.antigravity.hooks import post_tool_call, pre_tool_call_decide
from google.antigravity.types import BuiltinTools, HookResult, ToolCall, ToolResult
from pydantic import BaseModel, Field

from antigravity_local.config import AppSettings, is_loopback_url, resolve_gemini_api_key

LOCAL_PROVIDERS = frozenset({"lmstudio", "ollama", "litert"})
DEFAULT_ORCHESTRATION_ROLES = ("planner", "executor")

_WRITE_OR_EXEC_TOOLS = frozenset(
    {
        BuiltinTools.RUN_COMMAND.value,
        BuiltinTools.CREATE_FILE.value,
        BuiltinTools.EDIT_FILE.value,
        BuiltinTools.RUN_WORKFLOW.value,
        "write_file",
        "delete_file",
        "remove_file",
        "execute_command",
        "bash",
        "shell",
        "powershell",
        "cmd",
        "exec",
    }
)

_READONLY_BUILTIN_TOOLS = frozenset(
    {
        BuiltinTools.VIEW_FILE.value,
        BuiltinTools.LIST_DIR.value,
        BuiltinTools.SEARCH_DIR.value,
        BuiltinTools.FIND_FILE.value,
        BuiltinTools.READ_URL_CONTENT.value,
        BuiltinTools.SEARCH_WEB.value,
        BuiltinTools.ASK_QUESTION.value,
        BuiltinTools.FINISH.value,
        BuiltinTools.SCHEDULE.value,
    }
)

_READONLY_MCP_PREFIXES = (
    "get_",
    "list_",
    "read_",
    "search_",
    "find_",
    "fetch_",
    "query_",
    "describe_",
    "inspect_",
    "check_",
    "show_",
    "view_",
    "status",
    "health",
    "count_",
    "lookup_",
    "preview_",
    "analyze_",
)

_MUTATION_TOKENS = (
    "write",
    "create",
    "edit",
    "update",
    "delete",
    "remove",
    "exec",
    "run",
    "post",
    "put",
    "patch",
    "send",
    "deploy",
    "install",
    "kill",
    "drop",
    "truncate",
    "modify",
    "save",
    "set_",
    "add_",
    "push",
    "commit",
    "merge",
    "apply",
    "reset",
    "clear",
    "cancel",
    "purge",
)

_STREAM_DONE = object()
_STREAM_ERROR = object()


def requires_tool_approval(tool_name: str, server_name: str | None = None) -> bool:
    """Return True if *tool_name* is a shell, file-write, or write-capable MCP tool."""
    name = str(tool_name).strip().lower()
    if name in _WRITE_OR_EXEC_TOOLS:
        return True
    if not server_name and name in _READONLY_BUILTIN_TOOLS:
        return False
    if name.startswith(_READONLY_MCP_PREFIXES) and not any(
        tok in name for tok in _MUTATION_TOKENS
    ):
        return False
    return True


def _sanitize_json_value(value: Any, max_str_len: int = 4000) -> Any:
    """Convert *value* into a JSON-safe structure with bounded string lengths."""
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        if len(value) > max_str_len:
            return value[:max_str_len] + "... [truncated]"
        return value
    if isinstance(value, dict):
        return {
            str(k): _sanitize_json_value(v, max_str_len=max_str_len)
            for k, v in value.items()
        }
    if isinstance(value, (list, tuple, set)):
        return [_sanitize_json_value(v, max_str_len=max_str_len) for v in value]
    text = str(value)
    if len(text) > max_str_len:
        return text[:max_str_len] + "... [truncated]"
    return text


def _stringify_tool_output(result: Any, max_len: int = 8000) -> str:
    """Format a tool result cleanly into a bounded string."""
    if isinstance(result, str):
        text = result
    else:
        try:
            text = json.dumps(result, indent=2, ensure_ascii=False, default=str)
        except (TypeError, ValueError):
            text = str(result)
    if len(text) > max_len:
        return text[:max_len] + "\n... [truncated]"
    return text


class OrchestrationRoleConfig(BaseModel):
    """Model assignment for a single orchestration role."""

    role: str = Field(min_length=1)
    model: str | None = Field(default=None)
    provider: str | None = Field(default=None)
    base_url: str | None = Field(default=None)


class OrchestrationConfig(BaseModel):
    """Hybrid orchestration configuration across multiple agent roles."""

    enabled: bool = Field(default=False)
    roles: list[OrchestrationRoleConfig] = Field(default_factory=list)


class PrivacyViolationError(Exception):
    """Raised when a request violates the active Local-Only Lock."""


def get_missing_orchestration_roles(orchestration: OrchestrationConfig) -> list[str]:
    """Return role names that still need a model/provider selection."""
    if not orchestration.enabled:
        return []
    if not orchestration.roles:
        return list(DEFAULT_ORCHESTRATION_ROLES)
    return [
        r.role
        for r in orchestration.roles
        if not r.model or not r.provider
    ]


def _is_entry_local(provider: str, base_url: str | None) -> bool:
    normalized = provider.strip().lower()
    if normalized not in LOCAL_PROVIDERS:
        return False
    if normalized in {"lmstudio", "ollama"}:
        return bool(base_url and is_loopback_url(base_url))
    return True


def compute_privacy_mode(
    providers: list[str],
    base_urls: list[str | None],
) -> Literal["local", "hybrid", "cloud"]:
    """Classify an execution configuration as 'local', 'hybrid', or 'cloud'."""
    if not providers:
        return "local"
    flags = [_is_entry_local(p, u) for p, u in zip(providers, base_urls, strict=False)]
    if all(flags):
        return "local"
    if not any(flags):
        return "cloud"
    return "hybrid"


def enforce_orchestration_privacy(
    settings: AppSettings,
    orchestration: OrchestrationConfig,
) -> Literal["local", "hybrid", "cloud"]:
    """Validate every assigned orchestration role against Local-Only Lock."""
    providers: list[str] = []
    base_urls: list[str | None] = []
    for role in orchestration.roles:
        if not role.provider:
            continue
        resolved = _resolve_base_url(role.provider, role.base_url, settings)
        enforce_privacy(settings, role.provider, resolved)
        providers.append(role.provider)
        base_urls.append(resolved)
    return compute_privacy_mode(providers, base_urls)


def enforce_privacy(
    settings: AppSettings,
    provider: str,
    base_url: str | None,
) -> None:
    """Validate that the target provider/URL complies with Local-Only Lock."""
    if not settings.local_only_lock:
        return
    normalized_provider = provider.strip().lower()
    if normalized_provider not in LOCAL_PROVIDERS:
        raise PrivacyViolationError(
            f"Provider '{provider}' is blocked while Local-Only Lock is enabled."
        )
    if normalized_provider in {"lmstudio", "ollama"}:
        if not base_url or not is_loopback_url(base_url):
            raise PrivacyViolationError(
                f"Non-loopback URL '{base_url}' is blocked while Local-Only Lock is enabled."
            )


def _resolve_base_url(
    provider: str,
    base_url: str | None,
    settings: AppSettings,
) -> str | None:
    if base_url:
        return base_url.rstrip("/")
    normalized = provider.strip().lower()
    if normalized == "lmstudio":
        return settings.lmstudio_url.rstrip("/")
    if normalized == "ollama":
        return settings.ollama_url.rstrip("/")
    return None


def format_history_prompt(
    history: list[dict[str, str]],
    current_message: str,
    max_turns: int = 20,
) -> str:
    """Format prior conversation turns with the current user message for replay."""
    if not history:
        return current_message
    recent = history[-max_turns:]
    lines: list[str] = ["Conversation history:"]
    for item in recent:
        role_label = "User" if item.get("role") == "user" else "Assistant"
        content = (item.get("content") or "").strip()
        if content:
            lines.append(f"{role_label}: {content}")
    lines.append("")
    lines.append(f"Current user message:\n{current_message}")
    return "\n\n".join(lines)


@dataclass
class PendingApproval:
    """In-flight human-in-the-loop tool approval request."""

    approval_id: str
    session_id: str
    call_id: str
    tool_name: str
    server_name: str | None
    args: dict[str, Any]
    future: asyncio.Future[tuple[bool, str | None]]


@dataclass
class _SessionHookBridge:
    """Mutable per-turn bridge connecting SDK hooks to the active SSE queue."""

    queue: asyncio.Queue[Any] | None = None
    require_approval: bool = False
    role: str | None = None
    start_times: dict[str, float] = field(default_factory=dict)
    pending_ids_by_name: dict[str, list[str]] = field(default_factory=dict)

    def emit(self, event_dict: dict[str, Any]) -> None:
        if self.queue is not None:
            self.queue.put_nowait(event_dict)

    def record_start(self, call_id: str, tool_name: str) -> None:
        self.start_times[call_id] = time.monotonic()
        self.pending_ids_by_name.setdefault(tool_name, []).append(call_id)

    def _resolve_call_id(self, result_id: str | None, tool_name: str) -> str:
        if result_id and result_id in self.start_times:
            bucket = self.pending_ids_by_name.get(tool_name)
            if bucket and result_id in bucket:
                bucket.remove(result_id)
            return result_id
        bucket = self.pending_ids_by_name.get(tool_name)
        if bucket:
            return bucket.pop(0)
        return result_id or uuid.uuid4().hex[:12]

    def finish_call(self, result_id: str | None, tool_name: str) -> tuple[str, int | None]:
        call_id = self._resolve_call_id(result_id, tool_name)
        started = self.start_times.pop(call_id, None)
        duration_ms = int(round((time.monotonic() - started) * 1000)) if started is not None else None
        return call_id, duration_ms

    def pop_duration_ms(self, call_id: str, tool_name: str) -> int | None:
        _, duration_ms = self.finish_call(call_id, tool_name)
        return duration_ms


@dataclass
class _LiveAgentEntry:
    """Active SDK Agent bound to a session and its configuration signature."""

    agent: Any
    signature: tuple[Any, ...]


class AgentManager:
    """Manages active agent streaming sessions, multi-turn memory, and cancellation."""

    def __init__(self) -> None:
        self._active_tasks: dict[str, asyncio.Task[Any]] = {}
        self._live_agents: dict[str, _LiveAgentEntry] = {}
        self._pending_approvals: dict[str, PendingApproval] = {}
        self._hook_bridges: dict[str, _SessionHookBridge] = {}

    def resolve_tool_approval(
        self,
        approval_id: str,
        approved: bool,
        reason: str | None = None,
    ) -> bool:
        """Resolve a pending tool approval request, unblocking the waiting hook."""
        pending = self._pending_approvals.pop(approval_id, None)
        if pending is None:
            return False
        if not pending.future.done():
            pending.future.set_result((approved, reason))
        return True

    def cancel_session_approvals(self, session_id: str) -> None:
        """Deny and clean up any pending approvals belonging to *session_id*."""
        to_cancel = [
            aid
            for aid, item in self._pending_approvals.items()
            if item.session_id == session_id
        ]
        for aid in to_cancel:
            pending = self._pending_approvals.pop(aid, None)
            if pending is not None and not pending.future.done():
                pending.future.set_result((False, "Session stopped."))

    def _build_session_hooks(
        self,
        session_id: str,
        bridge: _SessionHookBridge,
    ) -> list[Any]:
        """Create SDK pre-tool and post-tool hooks bound to *bridge*."""

        @pre_tool_call_decide
        async def _on_pre_tool(tool_call: ToolCall) -> HookResult:
            tool_name = str(tool_call.name)
            server_name = tool_call.server_name
            call_id = tool_call.id or uuid.uuid4().hex[:12]
            args = _sanitize_json_value(tool_call.args or {})
            if not isinstance(args, dict):
                args = {"value": args}

            bridge.record_start(call_id, tool_name)
            needs_approval = bridge.require_approval and requires_tool_approval(
                tool_name, server_name
            )
            bridge.emit(
                {
                    "event": "tool_start",
                    "data": {
                        "call_id": call_id,
                        "name": tool_name,
                        "server_name": server_name,
                        "args": args,
                        "role": bridge.role,
                        "approval_required": needs_approval,
                    },
                }
            )

            if needs_approval:
                approval_id = uuid.uuid4().hex[:12]
                loop = asyncio.get_running_loop()
                fut: asyncio.Future[tuple[bool, str | None]] = loop.create_future()
                self._pending_approvals[approval_id] = PendingApproval(
                    approval_id=approval_id,
                    session_id=session_id,
                    call_id=call_id,
                    tool_name=tool_name,
                    server_name=server_name,
                    args=args,
                    future=fut,
                )
                bridge.emit(
                    {
                        "event": "tool_approval_required",
                        "data": {
                            "approval_id": approval_id,
                            "call_id": call_id,
                            "name": tool_name,
                            "server_name": server_name,
                            "args": args,
                            "role": bridge.role,
                        },
                    }
                )
                try:
                    approved, reason = await fut
                finally:
                    self._pending_approvals.pop(approval_id, None)

                bridge.emit(
                    {
                        "event": "tool_approval_resolved",
                        "data": {
                            "approval_id": approval_id,
                            "call_id": call_id,
                            "name": tool_name,
                            "approved": approved,
                            "reason": reason,
                        },
                    }
                )
                if not approved:
                    deny_reason = reason or "Denied by user."
                    bridge.pop_duration_ms(call_id, tool_name)
                    bridge.emit(
                        {
                            "event": "tool_end",
                            "data": {
                                "call_id": call_id,
                                "name": tool_name,
                                "server_name": server_name,
                                "output": None,
                                "error": deny_reason,
                                "status": "denied",
                                "duration_ms": None,
                                "role": bridge.role,
                            },
                        }
                    )
                    return HookResult(
                        allow=False,
                        message=reason or "Tool execution denied by user.",
                    )

                bridge.start_times[call_id] = time.monotonic()

            return HookResult(allow=True)

        @post_tool_call
        async def _on_post_tool(tool_result: ToolResult) -> None:
            tool_name = str(tool_result.name)
            call_id, duration_ms = bridge.finish_call(tool_result.id, tool_name)
            error = tool_result.error
            output = (
                _stringify_tool_output(tool_result.result)
                if tool_result.result is not None
                else None
            )
            status = "error" if error else "completed"
            bridge.emit(
                {
                    "event": "tool_end",
                    "data": {
                        "call_id": call_id,
                        "name": tool_name,
                        "server_name": tool_result.server_name,
                        "output": output,
                        "error": error,
                        "status": status,
                        "duration_ms": duration_ms,
                        "role": bridge.role,
                    },
                }
            )

        return [_on_pre_tool, _on_post_tool]

    async def reset_session(self, session_id: str) -> None:
        """Close and remove any live Agent cached for *session_id*."""
        self.cancel_session_approvals(session_id)
        self._hook_bridges.pop(session_id, None)
        entry = self._live_agents.pop(session_id, None)
        if entry is not None:
            with contextlib.suppress(Exception):
                await entry.agent.__aexit__(None, None, None)

    async def close_all(self) -> None:
        """Close all cached live Agent instances (called on app shutdown)."""
        for sid in list(self._live_agents.keys()):
            await self.reset_session(sid)

    def stop(self, session_id: str) -> bool:
        """Cancel an active streaming task for *session_id*, if any."""
        self.cancel_session_approvals(session_id)
        task = self._active_tasks.get(session_id)
        if task is not None and not task.done():
            task.cancel()
            return True
        return False

    def _build_config(
        self,
        model: str,
        provider: str,
        base_url: str | None,
        settings: AppSettings,
        workspace: str | None = None,
        skills_paths: list[str] | None = None,
        mcp_servers: list[Any] | None = None,
        hooks: list[Any] | None = None,
    ) -> LocalAgentConfig | LocalOpenAIAgentConfig:
        normalized = provider.strip().lower()
        shared_kwargs: dict[str, Any] = {}
        if workspace:
            shared_kwargs["workspaces"] = [workspace]
        if skills_paths:
            shared_kwargs["skills_paths"] = skills_paths
        if mcp_servers:
            shared_kwargs["mcp_servers"] = mcp_servers
        if hooks:
            shared_kwargs["hooks"] = hooks

        if normalized == "gemini":
            api_key = resolve_gemini_api_key(settings)
            if not api_key:
                raise ValueError("GEMINI_API_KEY is not configured in settings or environment.")
            return LocalAgentConfig(
                model=model,
                api_key=api_key,
                **shared_kwargs,
            )

        if normalized not in {"lmstudio", "ollama"}:
            raise ValueError(f"Unsupported provider: '{provider}'")

        config = LocalOpenAIAgentConfig(
            model=model,
            base_url=base_url,
            **shared_kwargs,
        )
        if settings.use_lightweight_preset:
            config = config.lightweight()
        return config

    async def _stream_agy(
        self,
        message: str,
        model: str,
        workspace: str | None = None,
    ) -> AsyncIterator[str]:
        """Run a prompt via the authenticated `agy` CLI and yield output chunks."""
        agy_exe = shutil.which("agy")
        if not agy_exe:
            raise RuntimeError("agy CLI not found on PATH.")

        cmd = [agy_exe, "-p", message, "--model", model]
        if workspace:
            cmd.extend(["--add-dir", workspace])

        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            assert proc.stdout is not None
            while True:
                chunk = await proc.stdout.read(256)
                if not chunk:
                    break
                yield chunk.decode("utf-8", errors="replace")

            await proc.wait()
            if proc.returncode != 0:
                stderr_text = ""
                if proc.stderr is not None:
                    stderr_text = (await proc.stderr.read()).decode("utf-8", errors="replace").strip()
                raise RuntimeError(stderr_text or f"agy exited with code {proc.returncode}")
        except asyncio.CancelledError:
            if proc.returncode is None:
                proc.terminate()
                try:
                    await asyncio.wait_for(proc.wait(), timeout=2.0)
                except Exception:
                    proc.kill()
            raise

    async def _stream_agent_with_bridge(
        self,
        agent: Any,
        prompt: str,
        bridge: _SessionHookBridge,
        *,
        require_approval: bool,
        role: str | None = None,
    ) -> AsyncIterator[dict[str, Any]]:
        """Multiplex Agent response tokens/thoughts and hook events over a single queue."""
        queue: asyncio.Queue[Any] = asyncio.Queue()
        bridge.queue = queue
        bridge.require_approval = require_approval
        bridge.role = role
        bridge.start_times.clear()
        bridge.pending_ids_by_name.clear()

        async def _produce() -> None:
            try:
                response = await agent.chat(prompt)

                thoughts = getattr(response, "thoughts", None)
                if thoughts is not None:
                    async for thought in thoughts:
                        if thought:
                            await queue.put({"event": "thought", "data": {"text": str(thought)}})

                async for token in response:
                    if token:
                        await queue.put({"event": "token", "data": {"text": str(token)}})
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                await queue.put((_STREAM_ERROR, exc))
            else:
                await queue.put(_STREAM_DONE)

        producer = asyncio.create_task(_produce())
        try:
            while True:
                item = await queue.get()
                if item is _STREAM_DONE:
                    break
                if isinstance(item, tuple) and len(item) == 2 and item[0] is _STREAM_ERROR:
                    raise item[1]
                yield item
        finally:
            if not producer.done():
                producer.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await producer
            bridge.queue = None

    async def stream_chat(
        self,
        session_id: str,
        message: str,
        model: str,
        provider: str,
        base_url: str | None,
        settings: AppSettings,
        workspace: str | None = None,
        skills_paths: list[str] | None = None,
        mcp_servers: list[Any] | None = None,
        history: list[dict[str, str]] | None = None,
        mcp_server_names: list[str] | None = None,
        require_tool_approval: bool | None = None,
    ) -> AsyncIterator[dict[str, Any]]:
        """Run an Agent turn and yield structured SSE event dicts."""
        resolved_url = _resolve_base_url(provider, base_url, settings)
        enforce_privacy(settings, provider, resolved_url)

        effective_approval = (
            settings.require_tool_approval
            if require_tool_approval is None
            else require_tool_approval
        )

        current_task = asyncio.current_task()
        if current_task is not None:
            self._active_tasks[session_id] = current_task

        prior_history = history or []
        try:
            if provider.strip().lower() == "agy":
                prompt = format_history_prompt(prior_history, message)
                async for chunk in self._stream_agy(prompt, model, workspace=workspace):
                    if chunk:
                        yield {"event": "token", "data": {"text": chunk}}
            else:
                signature = (
                    provider.strip().lower(),
                    model,
                    resolved_url,
                    workspace,
                    tuple(sorted(skills_paths or ())),
                    tuple(sorted(mcp_server_names or ())),
                    settings.use_lightweight_preset,
                )
                entry = self._live_agents.get(session_id)
                bridge = self._hook_bridges.get(session_id)
                if entry is not None and entry.signature == signature and bridge is not None:
                    agent = entry.agent
                    prompt = message
                else:
                    await self.reset_session(session_id)
                    bridge = _SessionHookBridge()
                    self._hook_bridges[session_id] = bridge
                    hooks = self._build_session_hooks(session_id, bridge)
                    config = self._build_config(
                        model,
                        provider,
                        resolved_url,
                        settings,
                        workspace=workspace,
                        skills_paths=skills_paths,
                        mcp_servers=mcp_servers,
                        hooks=hooks,
                    )
                    agent = Agent(config=config)
                    await agent.__aenter__()
                    self._live_agents[session_id] = _LiveAgentEntry(
                        agent=agent,
                        signature=signature,
                    )
                    prompt = format_history_prompt(prior_history, message)

                async for event in self._stream_agent_with_bridge(
                    agent,
                    prompt,
                    bridge,
                    require_approval=effective_approval,
                ):
                    yield event

            yield {"event": "done", "data": {"session_id": session_id}}
        except asyncio.CancelledError:
            await self.reset_session(session_id)
            yield {"event": "stopped", "data": {"session_id": session_id}}
        except Exception as exc:
            await self.reset_session(session_id)
            yield {"event": "error", "data": {"message": str(exc)}}
        finally:
            self.cancel_session_approvals(session_id)
            if self._active_tasks.get(session_id) is current_task:
                self._active_tasks.pop(session_id, None)

    async def stream_orchestration(
        self,
        session_id: str,
        message: str,
        orchestration: OrchestrationConfig,
        settings: AppSettings,
        workspace: str | None = None,
        skills_paths: list[str] | None = None,
        mcp_servers: list[Any] | None = None,
        history: list[dict[str, str]] | None = None,
        require_tool_approval: bool | None = None,
    ) -> AsyncIterator[dict[str, Any]]:
        """Execute each assigned orchestration role sequentially and stream output."""
        enforce_orchestration_privacy(settings, orchestration)

        effective_approval = (
            settings.require_tool_approval
            if require_tool_approval is None
            else require_tool_approval
        )

        current_task = asyncio.current_task()
        if current_task is not None:
            self._active_tasks[session_id] = current_task

        prior_history = history or []
        previous_output = ""
        try:
            for idx, role_cfg in enumerate(orchestration.roles):
                if not role_cfg.model or not role_cfg.provider:
                    continue
                resolved_url = _resolve_base_url(role_cfg.provider, role_cfg.base_url, settings)
                header = f"\n\n### [{role_cfg.role.title()} — {role_cfg.provider}:{role_cfg.model}]\n"
                yield {"event": "token", "data": {"text": header}}

                if idx == 0:
                    role_prompt = format_history_prompt(prior_history, message)
                elif previous_output:
                    role_prompt = (
                        f"User request:\n{format_history_prompt(prior_history, message)}\n\n"
                        f"Previous role ({orchestration.roles[idx - 1].role}) output:\n{previous_output}\n\n"
                        f"Continue as {role_cfg.role}."
                    )
                else:
                    role_prompt = format_history_prompt(prior_history, message)

                role_chunks: list[str] = []
                if role_cfg.provider.strip().lower() == "agy":
                    async for chunk in self._stream_agy(
                        role_prompt,
                        role_cfg.model,
                        workspace=workspace,
                    ):
                        if chunk:
                            role_chunks.append(chunk)
                            yield {"event": "token", "data": {"text": chunk}}
                else:
                    bridge = _SessionHookBridge()
                    hooks = self._build_session_hooks(session_id, bridge)
                    config = self._build_config(
                        role_cfg.model,
                        role_cfg.provider,
                        resolved_url,
                        settings,
                        workspace=workspace,
                        skills_paths=skills_paths,
                        mcp_servers=mcp_servers,
                        hooks=hooks,
                    )
                    async with Agent(config=config) as agent:
                        async for event in self._stream_agent_with_bridge(
                            agent,
                            role_prompt,
                            bridge,
                            require_approval=effective_approval,
                            role=role_cfg.role,
                        ):
                            if event["event"] == "token":
                                role_chunks.append(event["data"].get("text", ""))
                            yield event

                previous_output = "".join(role_chunks)

            yield {"event": "done", "data": {"session_id": session_id}}
        except asyncio.CancelledError:
            yield {"event": "stopped", "data": {"session_id": session_id}}
        except Exception as exc:
            yield {"event": "error", "data": {"message": str(exc)}}
        finally:
            self.cancel_session_approvals(session_id)
            if self._active_tasks.get(session_id) is current_task:
                self._active_tasks.pop(session_id, None)


agent_manager = AgentManager()
