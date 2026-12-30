"""Agent lifecycle management, privacy enforcement, and SSE streaming."""

from __future__ import annotations

import asyncio
import base64
import binascii
import contextlib
import json
import re
import shutil
import time
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from google.antigravity import (
    Agent,
    LiteRTAgentConfig,
    LocalAgentConfig,
    LocalOpenAIAgentConfig,
    types,
)
from google.antigravity.hooks import post_tool_call, pre_tool_call_decide
from google.antigravity.types import BuiltinTools, HookResult, ToolCall, ToolResult
from pydantic import BaseModel, Field

from antigravity_local.config import AppSettings, is_loopback_url, resolve_gemini_api_key
from antigravity_local.services.git_workspace import resolve_workspace_file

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


_MAX_FILE_ATTACHMENT_CHARS = 32_000
_MAX_IMAGE_BYTES = 10 * 1024 * 1024
_AT_FILE_RE = re.compile(r"(?<!\S)@([A-Za-z0-9_./\\-]+)")


class ChatAttachment(BaseModel):
    """User-supplied file or image attachment for a chat turn."""

    kind: Literal["image", "file"]
    name: str = Field(min_length=1)
    mime_type: str | None = Field(default=None)
    data_base64: str | None = Field(default=None)
    path: str | None = Field(default=None)
    content: str | None = Field(default=None)


def _read_workspace_text_snippet(target: Path, max_chars: int = _MAX_FILE_ATTACHMENT_CHARS) -> str:
    raw = target.read_bytes()
    if b"\x00" in raw[:8192]:
        return "[Binary file omitted]"
    text = raw.decode("utf-8", errors="replace")
    if len(text) > max_chars:
        return text[:max_chars] + "\n... [truncated]"
    return text


def prepare_attachments(
    message: str,
    attachments: list[ChatAttachment],
    workspace: str | None,
) -> tuple[str, list[types.Image], list[dict[str, Any]]]:
    """Validate and expand `@file` references and image attachments for a chat turn."""
    file_blocks: list[str] = []
    seen_paths: set[str] = set()
    sdk_images: list[types.Image] = []
    persisted_meta: list[dict[str, Any]] = []

    for att in attachments:
        if att.kind == "file":
            if att.path:
                if not workspace:
                    raise ValueError(
                        f"Workspace must be set to attach workspace file '{att.path}'."
                    )
                target = resolve_workspace_file(workspace, att.path)
                if not target.is_file():
                    raise ValueError(f"Workspace file not found: {att.path}")
                rel_key = att.path.replace("\\", "/")
                if rel_key not in seen_paths:
                    seen_paths.add(rel_key)
                    snippet = _read_workspace_text_snippet(target)
                    file_blocks.append(f"### File: {rel_key}\n```\n{snippet}\n```")
                persisted_meta.append(
                    {
                        "kind": "file",
                        "name": att.name,
                        "mime_type": att.mime_type or "text/plain",
                        "path": rel_key,
                    }
                )
            elif att.content is not None:
                text = att.content
                if len(text) > _MAX_FILE_ATTACHMENT_CHARS:
                    text = text[:_MAX_FILE_ATTACHMENT_CHARS] + "\n... [truncated]"
                file_blocks.append(f"### File: {att.name}\n```\n{text}\n```")
                persisted_meta.append(
                    {
                        "kind": "file",
                        "name": att.name,
                        "mime_type": att.mime_type or "text/plain",
                        "path": None,
                    }
                )
        elif att.kind == "image":
            raw_b64 = (att.data_base64 or "").strip()
            mime = (att.mime_type or "").strip().lower()
            if raw_b64.startswith("data:"):
                header, _, b64_part = raw_b64.partition(",")
                if not b64_part:
                    raise ValueError(f"Invalid data URL for image '{att.name}'.")
                if not mime and ";" in header:
                    mime = header[5:].split(";", 1)[0].strip().lower()
                raw_b64 = b64_part
            if not mime:
                mime = "image/png"
            if mime not in types.SUPPORTED_IMAGE_MIMES:
                supported = ", ".join(sorted(types.SUPPORTED_IMAGE_MIMES))
                raise ValueError(
                    f"Unsupported image MIME type '{mime}' for '{att.name}'. Supported: {supported}"
                )
            try:
                raw_bytes = base64.b64decode(raw_b64, validate=True)
            except (binascii.Error, ValueError) as exc:
                raise ValueError(f"Invalid base64 image data for '{att.name}'.") from exc
            if not raw_bytes:
                raise ValueError(f"Image '{att.name}' is empty.")
            if len(raw_bytes) > _MAX_IMAGE_BYTES:
                raise ValueError(f"Image '{att.name}' exceeds 10 MB limit.")
            sdk_images.append(
                types.Image(data=raw_bytes, mime_type=mime, description=att.name)
            )
            persisted_meta.append(
                {
                    "kind": "image",
                    "name": att.name,
                    "mime_type": mime,
                    "path": None,
                }
            )

    if workspace and message:
        for match in _AT_FILE_RE.findall(message):
            rel_candidate = match.replace("\\", "/").rstrip(".,;:!?)")
            if not rel_candidate or rel_candidate in seen_paths:
                continue
            try:
                target = resolve_workspace_file(workspace, rel_candidate)
            except ValueError:
                continue
            if target.is_file():
                seen_paths.add(rel_candidate)
                snippet = _read_workspace_text_snippet(target)
                file_blocks.append(f"### File: {rel_candidate}\n```\n{snippet}\n```")
                persisted_meta.append(
                    {
                        "kind": "file",
                        "name": target.name,
                        "mime_type": "text/plain",
                        "path": rel_candidate,
                    }
                )

    base_text = message.strip()
    if file_blocks:
        files_section = "Attached workspace files:\n\n" + "\n\n".join(file_blocks)
        augmented_text = f"{files_section}\n\n{base_text}" if base_text else files_section
    else:
        augmented_text = base_text or "Please inspect the attached image(s)."

    return augmented_text, sdk_images, persisted_meta


class OrchestrationRoleConfig(BaseModel):
    """Model assignment and behavior settings for a single orchestration role."""

    role: str = Field(min_length=1)
    model: str | None = Field(default=None)
    provider: str | None = Field(default=None)
    base_url: str | None = Field(default=None)
    system_prompt: str | None = Field(default=None)
    timeout_seconds: float | None = Field(default=None, gt=0)
    max_retries: int | None = Field(default=None, ge=0, le=5)
    fallback_model: str | None = Field(default=None)
    fallback_provider: str | None = Field(default=None)
    fallback_base_url: str | None = Field(default=None)


class OrchestrationConfig(BaseModel):
    """Hybrid orchestration configuration across multiple agent roles."""

    enabled: bool = Field(default=False)
    roles: list[OrchestrationRoleConfig] = Field(default_factory=list)
    plan_approval_gate: bool = Field(default=False)
    auto_fallback: bool = Field(default=True)
    default_timeout_seconds: float = Field(default=120.0, gt=0)
    default_max_retries: int = Field(default=1, ge=0, le=5)
    interactive_recovery: bool = Field(default=False)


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
    if normalized == "litert":
        return True
    if normalized in {"lmstudio", "ollama", "custom"} or normalized.startswith("custom:"):
        return bool(base_url and is_loopback_url(base_url))
    return False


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
    """Validate every assigned orchestration role and fallback against Local-Only Lock."""
    providers: list[str] = []
    base_urls: list[str | None] = []
    for role in orchestration.roles:
        if role.provider:
            resolved = _resolve_base_url(role.provider, role.base_url, settings)
            enforce_privacy(settings, role.provider, resolved)
            providers.append(role.provider)
            base_urls.append(resolved)
        if role.fallback_provider:
            fallback_resolved = _resolve_base_url(
                role.fallback_provider, role.fallback_base_url, settings
            )
            enforce_privacy(settings, role.fallback_provider, fallback_resolved)
            providers.append(role.fallback_provider)
            base_urls.append(fallback_resolved)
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
    is_custom = normalized_provider == "custom" or normalized_provider.startswith("custom:")
    if normalized_provider not in LOCAL_PROVIDERS and not is_custom:
        raise PrivacyViolationError(
            f"Provider '{provider}' is blocked while Local-Only Lock is enabled."
        )
    if normalized_provider in {"lmstudio", "ollama"} or is_custom:
        if not base_url or not is_loopback_url(base_url):
            raise PrivacyViolationError(
                f"Non-loopback URL '{base_url}' is blocked while Local-Only Lock is enabled."
            )


def _resolve_custom_endpoint(provider: str, settings: AppSettings):
    normalized = provider.strip().lower()
    if not normalized.startswith("custom:"):
        return None
    ep_id = provider.split(":", 1)[1]
    for ep in settings.custom_endpoints:
        if ep.id == ep_id:
            return ep
    return None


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
    ep = _resolve_custom_endpoint(provider, settings)
    if ep is not None:
        return ep.base_url.rstrip("/")
    return None


def _resolve_custom_api_key(provider: str, settings: AppSettings) -> str | None:
    ep = _resolve_custom_endpoint(provider, settings)
    if ep is not None and ep.api_key and ep.api_key.strip():
        return ep.api_key.strip()
    return None


def _estimate_tokens(text: str) -> int:
    if not text:
        return 0
    return max(1, len(text) // 4)


def _infer_context_window(model: str, context_window: int | None = None) -> int:
    if context_window and context_window > 0:
        return context_window
    lower = (model or "").lower()
    if "gemini" in lower:
        return 1_048_576
    if any(tok in lower for tok in ("llama3", "llama-3", "qwen2.5", "qwen3", "gemma4", "mistral")):
        return 128_000
    return 32_768


def _gemini_pricing_per_million(model: str) -> tuple[float, float]:
    lower = (model or "").lower()
    if "flash-lite" in lower:
        return 0.075, 0.30
    if "flash" in lower:
        return 0.15, 0.60
    return 1.25, 10.00


def compute_turn_telemetry(
    *,
    provider: str,
    model: str,
    base_url: str | None,
    prompt_text: str,
    output_text: str,
    thought_text: str,
    t_start: float,
    t_first_token: float | None,
    t_end: float,
    usage_metadata: Any = None,
    context_window: int | None = None,
) -> dict[str, Any]:
    """Compute per-turn latency, throughput, context usage, and cost telemetry."""
    prompt_tokens = getattr(usage_metadata, "prompt_token_count", None) if usage_metadata else None
    candidates_tokens = (
        getattr(usage_metadata, "candidates_token_count", None) if usage_metadata else None
    )
    thoughts_tokens = getattr(usage_metadata, "thoughts_token_count", None) if usage_metadata else None
    total_tokens_meta = getattr(usage_metadata, "total_token_count", None) if usage_metadata else None

    estimated = False
    if prompt_tokens is None:
        prompt_tokens = _estimate_tokens(prompt_text)
        estimated = True
    if candidates_tokens is None:
        candidates_tokens = _estimate_tokens(output_text)
        estimated = True
    if thoughts_tokens is None:
        thoughts_tokens = _estimate_tokens(thought_text) if thought_text else 0

    output_tokens = int(candidates_tokens) + int(thoughts_tokens or 0)
    total_tokens = (
        int(total_tokens_meta)
        if total_tokens_meta is not None
        else int(prompt_tokens) + output_tokens
    )

    total_ms = max(1, int(round((t_end - t_start) * 1000)))
    ttft_ms = (
        max(0, int(round((t_first_token - t_start) * 1000)))
        if t_first_token is not None
        else None
    )
    gen_start = t_first_token if t_first_token is not None else t_start
    gen_seconds = max(t_end - gen_start, 0.001)
    tokens_per_sec = round(output_tokens / gen_seconds, 1) if output_tokens > 0 else 0.0

    ctx_win = _infer_context_window(model, context_window)
    context_used_pct = min(100.0, round((total_tokens / max(ctx_win, 1)) * 100.0, 1))

    is_local = _is_entry_local(provider, base_url)
    in_price, out_price = _gemini_pricing_per_million(model)
    cloud_equiv = round(
        (prompt_tokens / 1_000_000.0) * 1.25 + (output_tokens / 1_000_000.0) * 10.00,
        6,
    )
    estimated_cost = (
        0.0
        if is_local
        else round(
            (prompt_tokens / 1_000_000.0) * in_price
            + (output_tokens / 1_000_000.0) * out_price,
            6,
        )
    )

    return {
        "provider": provider,
        "model": model,
        "is_local": is_local,
        "ttft_ms": ttft_ms,
        "total_ms": total_ms,
        "tokens_per_sec": tokens_per_sec,
        "prompt_tokens": int(prompt_tokens),
        "output_tokens": output_tokens,
        "total_tokens": total_tokens,
        "estimated_tokens": estimated,
        "context_window": ctx_win,
        "context_used_pct": context_used_pct,
        "estimated_cost_usd": estimated_cost,
        "cloud_equivalent_cost_usd": cloud_equiv,
    }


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
class PendingPlanApproval:
    """In-flight plan-approval gate between Planner and subsequent roles."""

    approval_id: str
    session_id: str
    role: str
    next_role: str
    plan_text: str
    future: asyncio.Future[tuple[bool, str | None]]


@dataclass
class PendingRoleRecovery:
    """In-flight interactive error recovery prompt for a failed orchestration role."""

    recovery_id: str
    session_id: str
    role: str
    role_index: int
    future: asyncio.Future[dict[str, Any]]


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
        self._pending_plan_approvals: dict[str, PendingPlanApproval] = {}
        self._pending_role_recoveries: dict[str, PendingRoleRecovery] = {}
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

    def resolve_plan_approval(
        self,
        approval_id: str,
        *,
        approved: bool,
        edited_plan: str | None = None,
    ) -> bool:
        """Resolve a pending plan approval gate, unblocking orchestration."""
        pending = self._pending_plan_approvals.pop(approval_id, None)
        if pending is None:
            return False
        if not pending.future.done():
            pending.future.set_result((approved, edited_plan))
        return True

    def resolve_role_recovery(
        self,
        recovery_id: str,
        *,
        action: Literal["retry", "fallback", "abort"],
        model: str | None = None,
        provider: str | None = None,
        base_url: str | None = None,
    ) -> bool:
        """Resolve a pending interactive role recovery prompt."""
        pending = self._pending_role_recoveries.pop(recovery_id, None)
        if pending is None:
            return False
        if not pending.future.done():
            pending.future.set_result(
                {
                    "action": action,
                    "model": model,
                    "provider": provider,
                    "base_url": base_url,
                }
            )
        return True

    def cancel_session_approvals(self, session_id: str) -> None:
        """Deny and clean up any pending approvals or recoveries belonging to *session_id*."""
        to_cancel = [
            aid
            for aid, item in self._pending_approvals.items()
            if item.session_id == session_id
        ]
        for aid in to_cancel:
            pending = self._pending_approvals.pop(aid, None)
            if pending is not None and not pending.future.done():
                pending.future.set_result((False, "Session stopped."))

        plan_ids = [
            aid
            for aid, item in self._pending_plan_approvals.items()
            if item.session_id == session_id
        ]
        for aid in plan_ids:
            pending_plan = self._pending_plan_approvals.pop(aid, None)
            if pending_plan is not None and not pending_plan.future.done():
                pending_plan.future.set_result((False, None))

        recovery_ids = [
            rid
            for rid, item in self._pending_role_recoveries.items()
            if item.session_id == session_id
        ]
        for rid in recovery_ids:
            pending_rec = self._pending_role_recoveries.pop(rid, None)
            if pending_rec is not None and not pending_rec.future.done():
                pending_rec.future.set_result({"action": "abort"})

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
        task = self._active_tasks.get(session_id)
        if task is not None and not task.done():
            task.cancel()
            return True
        self.cancel_session_approvals(session_id)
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
        system_instructions: str | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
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
        if system_instructions and system_instructions.strip():
            shared_kwargs["system_instructions"] = system_instructions.strip()
        if max_tokens is not None and max_tokens > 0:
            shared_kwargs["budget_config"] = types.BudgetConfig(
                max_output_tokens=max_tokens
            )
        env_overrides: dict[str, str] = {}
        if temperature is not None:
            env_overrides["ANTIGRAVITY_TEMPERATURE"] = str(temperature)

        if normalized == "gemini":
            api_key = resolve_gemini_api_key(settings)
            if not api_key:
                raise ValueError("GEMINI_API_KEY is not configured in settings or environment.")
            if env_overrides:
                shared_kwargs["env"] = env_overrides
            return LocalAgentConfig(
                model=model,
                api_key=api_key,
                **shared_kwargs,
            )

        if normalized == "litert":
            if env_overrides:
                shared_kwargs["env"] = env_overrides
            return LiteRTAgentConfig(
                model_path=model,
                backend=settings.litert_backend,
                **shared_kwargs,
            )

        is_custom = normalized == "custom" or normalized.startswith("custom:")
        if normalized not in {"lmstudio", "ollama"} and not is_custom:
            raise ValueError(f"Unsupported provider: '{provider}'")

        if is_custom:
            custom_key = _resolve_custom_api_key(provider, settings)
            if custom_key:
                env_overrides["OPENAI_API_KEY"] = custom_key
        if env_overrides:
            shared_kwargs["env"] = env_overrides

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
        prompt: str | list[Any],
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

                usage = getattr(response, "usage_metadata", None)
                if usage is not None:
                    await queue.put({"event": "_usage", "data": {"usage_metadata": usage}})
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
        images: list[types.Image] | None = None,
        system_prompt: str | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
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
        t_start = time.monotonic()
        t_first_token: float | None = None
        output_chunks: list[str] = []
        thought_chunks: list[str] = []
        usage_metadata: Any = None
        prompt_for_telemetry = format_history_prompt(prior_history, message)
        try:
            if provider.strip().lower() == "agy":
                prompt_text = prompt_for_telemetry
                if system_prompt and system_prompt.strip():
                    prompt_text = f"System instructions:\n{system_prompt.strip()}\n\n{prompt_text}"
                if images:
                    prompt_text += f"\n\n[{len(images)} image attachment(s) omitted in agy CLI mode]"
                async for chunk in self._stream_agy(prompt_text, model, workspace=workspace):
                    if chunk:
                        if t_first_token is None:
                            t_first_token = time.monotonic()
                        output_chunks.append(chunk)
                        yield {"event": "token", "data": {"text": chunk}}
            else:
                clean_sys = (system_prompt or "").strip() or None
                signature = (
                    provider.strip().lower(),
                    model,
                    resolved_url,
                    workspace,
                    tuple(sorted(skills_paths or ())),
                    tuple(sorted(mcp_server_names or ())),
                    settings.use_lightweight_preset,
                    settings.litert_backend,
                    clean_sys,
                    temperature,
                    max_tokens,
                )
                entry = self._live_agents.get(session_id)
                bridge = self._hook_bridges.get(session_id)
                if entry is not None and entry.signature == signature and bridge is not None:
                    agent = entry.agent
                    prompt_text = message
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
                        system_instructions=clean_sys,
                        temperature=temperature,
                        max_tokens=max_tokens,
                    )
                    agent = Agent(config=config)
                    await agent.__aenter__()
                    self._live_agents[session_id] = _LiveAgentEntry(
                        agent=agent,
                        signature=signature,
                    )
                    prompt_text = prompt_for_telemetry

                chat_prompt: str | list[Any] = (
                    [prompt_text, *images] if images else prompt_text
                )
                async for event in self._stream_agent_with_bridge(
                    agent,
                    chat_prompt,
                    bridge,
                    require_approval=effective_approval,
                ):
                    ev_name = event["event"]
                    if ev_name == "_usage":
                        usage_metadata = event["data"].get("usage_metadata")
                        continue
                    if ev_name == "token":
                        if t_first_token is None:
                            t_first_token = time.monotonic()
                        output_chunks.append(event["data"].get("text", ""))
                    elif ev_name == "thought":
                        if t_first_token is None:
                            t_first_token = time.monotonic()
                        thought_chunks.append(event["data"].get("text", ""))
                    yield event

            telemetry = compute_turn_telemetry(
                provider=provider,
                model=model,
                base_url=resolved_url,
                prompt_text=prompt_for_telemetry,
                output_text="".join(output_chunks),
                thought_text="".join(thought_chunks),
                t_start=t_start,
                t_first_token=t_first_token,
                t_end=time.monotonic(),
                usage_metadata=usage_metadata,
            )
            yield {"event": "telemetry", "data": telemetry}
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

    async def _stream_single_role_attempt(
        self,
        *,
        session_id: str,
        role_cfg: OrchestrationRoleConfig,
        role_prompt: str,
        model: str,
        provider: str,
        base_url: str | None,
        settings: AppSettings,
        workspace: str | None,
        skills_paths: list[str] | None,
        mcp_servers: list[Any] | None,
        effective_approval: bool,
        timeout_seconds: float,
        images: list[types.Image] | None = None,
    ) -> AsyncIterator[dict[str, Any]]:
        """Execute one timed attempt for an orchestration role."""
        resolved_url = _resolve_base_url(provider, base_url, settings)
        enforce_privacy(settings, provider, resolved_url)

        async with asyncio.timeout(timeout_seconds):
            if provider.strip().lower() == "agy":
                agy_prompt = role_prompt
                if role_cfg.system_prompt and role_cfg.system_prompt.strip():
                    agy_prompt = (
                        f"System instructions:\n{role_cfg.system_prompt.strip()}\n\n"
                        f"{role_prompt}"
                    )
                if images:
                    agy_prompt += f"\n\n[{len(images)} image attachment(s) omitted in agy CLI mode]"
                async for chunk in self._stream_agy(
                    agy_prompt,
                    model,
                    workspace=workspace,
                ):
                    if chunk:
                        yield {"event": "token", "data": {"text": chunk}}
            else:
                bridge = _SessionHookBridge()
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
                    system_instructions=role_cfg.system_prompt,
                )
                chat_prompt: str | list[Any] = (
                    [role_prompt, *images] if images else role_prompt
                )
                async with Agent(config=config) as agent:
                    async for event in self._stream_agent_with_bridge(
                        agent,
                        chat_prompt,
                        bridge,
                        require_approval=effective_approval,
                        role=role_cfg.role,
                    ):
                        yield event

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
        images: list[types.Image] | None = None,
    ) -> AsyncIterator[dict[str, Any]]:
        """Execute assigned orchestration roles with plan gates, retries, and fallbacks."""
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
        active_roles = [r for r in orchestration.roles if r.model and r.provider]
        plan_gate_index: int | None = None
        if orchestration.plan_approval_gate and len(active_roles) > 1:
            planner_idx = next(
                (
                    i
                    for i, r in enumerate(active_roles[:-1])
                    if r.role.strip().lower() == "planner"
                ),
                None,
            )
            plan_gate_index = planner_idx if planner_idx is not None else 0

        previous_output = ""
        orch_t_start = time.monotonic()
        orch_first_token: float | None = None
        orch_output_chunks: list[str] = []
        orch_thought_chunks: list[str] = []
        last_model = ""
        last_provider = ""
        last_base_url: str | None = None
        try:
            for idx, role_cfg in enumerate(active_roles):
                assert role_cfg.model is not None and role_cfg.provider is not None

                if idx == 0:
                    role_prompt = format_history_prompt(prior_history, message)
                elif previous_output:
                    role_prompt = (
                        f"User request:\n{format_history_prompt(prior_history, message)}\n\n"
                        f"Previous role ({active_roles[idx - 1].role}) output:\n{previous_output}\n\n"
                        f"Continue as {role_cfg.role}."
                    )
                else:
                    role_prompt = format_history_prompt(prior_history, message)

                timeout_s = (
                    role_cfg.timeout_seconds
                    if role_cfg.timeout_seconds is not None
                    else orchestration.default_timeout_seconds
                )
                max_retries = (
                    role_cfg.max_retries
                    if role_cfg.max_retries is not None
                    else orchestration.default_max_retries
                )

                current_model = role_cfg.model
                current_provider = role_cfg.provider
                current_base_url = role_cfg.base_url
                used_fallback = False
                attempt = 0

                yield {
                    "event": "role_start",
                    "data": {
                        "role": role_cfg.role,
                        "role_index": idx,
                        "model": current_model,
                        "provider": current_provider,
                    },
                }
                header = f"\n\n### [{role_cfg.role.title()} — {current_provider}:{current_model}]\n"
                yield {"event": "token", "data": {"text": header}}

                role_chunks: list[str] = []
                while True:
                    role_chunks = []
                    try:
                        async for event in self._stream_single_role_attempt(
                            session_id=session_id,
                            role_cfg=role_cfg,
                            role_prompt=role_prompt,
                            model=current_model,
                            provider=current_provider,
                            base_url=current_base_url,
                            settings=settings,
                            workspace=workspace,
                            skills_paths=skills_paths,
                            mcp_servers=mcp_servers,
                            effective_approval=effective_approval,
                            timeout_seconds=timeout_s,
                            images=images if idx == 0 else None,
                        ):
                            if event["event"] == "_usage":
                                continue
                            if event["event"] == "token":
                                if orch_first_token is None:
                                    orch_first_token = time.monotonic()
                                txt = event["data"].get("text", "")
                                role_chunks.append(txt)
                                orch_output_chunks.append(txt)
                            elif event["event"] == "thought":
                                if orch_first_token is None:
                                    orch_first_token = time.monotonic()
                                orch_thought_chunks.append(event["data"].get("text", ""))
                            yield event
                        last_model = current_model
                        last_provider = current_provider
                        last_base_url = _resolve_base_url(
                            current_provider, current_base_url, settings
                        )
                        break
                    except asyncio.CancelledError:
                        raise
                    except PrivacyViolationError:
                        raise
                    except Exception as exc:
                        reason = str(exc).strip() or type(exc).__name__
                        if attempt < max_retries:
                            attempt += 1
                            yield {
                                "event": "role_retry",
                                "data": {
                                    "role": role_cfg.role,
                                    "role_index": idx,
                                    "attempt": attempt,
                                    "max_retries": max_retries,
                                    "model": current_model,
                                    "provider": current_provider,
                                    "reason": reason,
                                },
                            }
                            continue

                        has_fallback = bool(
                            role_cfg.fallback_model and role_cfg.fallback_provider
                        )
                        if (
                            orchestration.auto_fallback
                            and not used_fallback
                            and has_fallback
                        ):
                            prev_model = current_model
                            prev_provider = current_provider
                            used_fallback = True
                            attempt = 0
                            current_model = role_cfg.fallback_model  # type: ignore[assignment]
                            current_provider = role_cfg.fallback_provider  # type: ignore[assignment]
                            current_base_url = role_cfg.fallback_base_url
                            yield {
                                "event": "role_fallback",
                                "data": {
                                    "role": role_cfg.role,
                                    "role_index": idx,
                                    "from_model": prev_model,
                                    "from_provider": prev_provider,
                                    "to_model": current_model,
                                    "to_provider": current_provider,
                                    "reason": reason,
                                },
                            }
                            fallback_header = (
                                f"\n\n#### [Fallback {role_cfg.role.title()} — "
                                f"{current_provider}:{current_model}]\n"
                            )
                            yield {"event": "token", "data": {"text": fallback_header}}
                            continue

                        if orchestration.interactive_recovery:
                            recovery_id = uuid.uuid4().hex[:12]
                            loop = asyncio.get_running_loop()
                            rec_fut: asyncio.Future[dict[str, Any]] = loop.create_future()
                            self._pending_role_recoveries[recovery_id] = PendingRoleRecovery(
                                recovery_id=recovery_id,
                                session_id=session_id,
                                role=role_cfg.role,
                                role_index=idx,
                                future=rec_fut,
                            )
                            yield {
                                "event": "role_error_recovery_required",
                                "data": {
                                    "recovery_id": recovery_id,
                                    "role": role_cfg.role,
                                    "role_index": idx,
                                    "model": current_model,
                                    "provider": current_provider,
                                    "error": reason,
                                    "has_fallback": has_fallback and not used_fallback,
                                },
                            }
                            try:
                                decision = await rec_fut
                            finally:
                                self._pending_role_recoveries.pop(recovery_id, None)

                            action = decision.get("action", "abort")
                            yield {
                                "event": "role_error_recovery_resolved",
                                "data": {
                                    "recovery_id": recovery_id,
                                    "role": role_cfg.role,
                                    "role_index": idx,
                                    "action": action,
                                    "model": decision.get("model") or current_model,
                                    "provider": decision.get("provider") or current_provider,
                                },
                            }

                            if action == "abort":
                                yield {
                                    "event": "stopped",
                                    "data": {
                                        "session_id": session_id,
                                        "reason": f"Aborted after role '{role_cfg.role}' failed.",
                                    },
                                }
                                return

                            if action == "fallback" and has_fallback:
                                used_fallback = True
                                attempt = 0
                                current_model = role_cfg.fallback_model  # type: ignore[assignment]
                                current_provider = role_cfg.fallback_provider  # type: ignore[assignment]
                                current_base_url = role_cfg.fallback_base_url
                                yield {
                                    "event": "token",
                                    "data": {
                                        "text": (
                                            f"\n\n#### [Fallback {role_cfg.role.title()} — "
                                            f"{current_provider}:{current_model}]\n"
                                        )
                                    },
                                }
                                continue

                            if action == "retry":
                                attempt = 0
                                if decision.get("model") and decision.get("provider"):
                                    current_model = str(decision["model"])
                                    current_provider = str(decision["provider"])
                                    current_base_url = decision.get("base_url")
                                    yield {
                                        "event": "token",
                                        "data": {
                                            "text": (
                                                f"\n\n#### [Retry {role_cfg.role.title()} — "
                                                f"{current_provider}:{current_model}]\n"
                                            )
                                        },
                                    }
                                continue

                        raise

                yield {
                    "event": "role_end",
                    "data": {
                        "role": role_cfg.role,
                        "role_index": idx,
                        "model": current_model,
                        "provider": current_provider,
                    },
                }

                previous_output = "".join(role_chunks)

                if plan_gate_index is not None and idx == plan_gate_index:
                    approval_id = uuid.uuid4().hex[:12]
                    next_role_name = active_roles[idx + 1].role
                    loop = asyncio.get_running_loop()
                    plan_fut: asyncio.Future[tuple[bool, str | None]] = loop.create_future()
                    self._pending_plan_approvals[approval_id] = PendingPlanApproval(
                        approval_id=approval_id,
                        session_id=session_id,
                        role=role_cfg.role,
                        next_role=next_role_name,
                        plan_text=previous_output,
                        future=plan_fut,
                    )
                    yield {
                        "event": "plan_approval_required",
                        "data": {
                            "approval_id": approval_id,
                            "role": role_cfg.role,
                            "next_role": next_role_name,
                            "plan": previous_output,
                        },
                    }
                    try:
                        approved, edited_plan = await plan_fut
                    finally:
                        self._pending_plan_approvals.pop(approval_id, None)

                    was_edited = edited_plan is not None and edited_plan != previous_output
                    yield {
                        "event": "plan_approval_resolved",
                        "data": {
                            "approval_id": approval_id,
                            "role": role_cfg.role,
                            "next_role": next_role_name,
                            "approved": approved,
                            "edited": was_edited,
                        },
                    }
                    if not approved:
                        yield {
                            "event": "stopped",
                            "data": {
                                "session_id": session_id,
                                "reason": "Plan rejected by user.",
                            },
                        }
                        return
                    if edited_plan is not None and edited_plan.strip():
                        previous_output = edited_plan

            if active_roles and last_provider:
                telemetry = compute_turn_telemetry(
                    provider=last_provider,
                    model=last_model,
                    base_url=last_base_url,
                    prompt_text=format_history_prompt(prior_history, message),
                    output_text="".join(orch_output_chunks),
                    thought_text="".join(orch_thought_chunks),
                    t_start=orch_t_start,
                    t_first_token=orch_first_token,
                    t_end=time.monotonic(),
                )
                yield {"event": "telemetry", "data": telemetry}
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
