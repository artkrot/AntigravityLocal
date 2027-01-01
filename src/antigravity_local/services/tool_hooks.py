"""SDK tool-call hooks, approval classification, and output sanitization."""

from __future__ import annotations

import asyncio
import json
import time
import uuid
from dataclasses import dataclass, field
from typing import Any

from google.antigravity.hooks import post_tool_call, pre_tool_call_decide
from google.antigravity.types import BuiltinTools, HookResult, ToolCall, ToolResult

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
        duration_ms = (
            int(round((time.monotonic() - started) * 1000)) if started is not None else None
        )
        return call_id, duration_ms

    def pop_duration_ms(self, call_id: str, tool_name: str) -> int | None:
        _, duration_ms = self.finish_call(call_id, tool_name)
        return duration_ms


def build_session_hooks(
    session_id: str,
    bridge: _SessionHookBridge,
    pending_approvals: dict[str, PendingApproval],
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
            pending_approvals[approval_id] = PendingApproval(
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
                pending_approvals.pop(approval_id, None)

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
