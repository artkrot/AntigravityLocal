"""Agent lifecycle management, privacy enforcement, and SSE streaming facade."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import shutil
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any, Literal

from google.antigravity import Agent, types

from antigravity_local.config import AppSettings
from antigravity_local.services.orchestration_engine import (
    PendingPlanApproval,
    PendingRoleRecovery,
    stream_orchestration_pipeline,
)
from antigravity_local.services.provider_configs import (
    DEFAULT_ORCHESTRATION_ROLES,
    LOCAL_PROVIDERS,
    ChatAttachment,
    OrchestrationConfig,
    OrchestrationRoleConfig,
    PrivacyViolationError,
    _resolve_base_url,
    build_agent_config,
    compute_privacy_mode,
    compute_turn_telemetry,
    enforce_orchestration_privacy,
    enforce_privacy,
    format_history_prompt,
    get_missing_orchestration_roles,
    prepare_attachments,
)
from antigravity_local.services.streaming_runner import (
    stream_agent_with_bridge,
    stream_agy_cli,
)
from antigravity_local.services.tool_hooks import (
    PendingApproval,
    _SessionHookBridge,
    build_session_hooks,
    requires_tool_approval,
)

__all__ = [
    "Agent",
    "AgentManager",
    "ChatAttachment",
    "DEFAULT_ORCHESTRATION_ROLES",
    "LOCAL_PROVIDERS",
    "OrchestrationConfig",
    "OrchestrationRoleConfig",
    "PendingApproval",
    "PendingPlanApproval",
    "PendingRoleRecovery",
    "PrivacyViolationError",
    "agent_manager",
    "compute_privacy_mode",
    "compute_turn_telemetry",
    "enforce_orchestration_privacy",
    "enforce_privacy",
    "format_history_prompt",
    "get_missing_orchestration_roles",
    "prepare_attachments",
    "requires_tool_approval",
]

logger = logging.getLogger(__name__)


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
        accepted_hunk_ids: list[int] | None = None,
    ) -> bool:
        """Resolve a pending tool approval request, unblocking the waiting hook."""
        pending = self._pending_approvals.pop(approval_id, None)
        if pending is None:
            return False
        if not pending.future.done():
            pending.future.set_result((approved, reason, accepted_hunk_ids))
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
        for aid in [
            aid for aid, item in self._pending_approvals.items() if item.session_id == session_id
        ]:
            pending = self._pending_approvals.pop(aid, None)
            if pending is not None and not pending.future.done():
                pending.future.set_result((False, "Session stopped.", None))

        for aid in [
            aid
            for aid, item in self._pending_plan_approvals.items()
            if item.session_id == session_id
        ]:
            pending_plan = self._pending_plan_approvals.pop(aid, None)
            if pending_plan is not None and not pending_plan.future.done():
                pending_plan.future.set_result((False, None))

        for rid in [
            rid
            for rid, item in self._pending_role_recoveries.items()
            if item.session_id == session_id
        ]:
            pending_rec = self._pending_role_recoveries.pop(rid, None)
            if pending_rec is not None and not pending_rec.future.done():
                pending_rec.future.set_result({"action": "abort"})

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
    ) -> Any:
        return build_agent_config(
            model,
            provider,
            base_url,
            settings,
            workspace=workspace,
            skills_paths=skills_paths,
            mcp_servers=mcp_servers,
            hooks=hooks,
            system_instructions=system_instructions,
            temperature=temperature,
            max_tokens=max_tokens,
        )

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
                async for chunk in stream_agy_cli(
                    prompt_text,
                    model,
                    workspace=workspace,
                    which_fn=shutil.which,
                    subprocess_exec_fn=asyncio.create_subprocess_exec,
                ):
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
                    bridge = _SessionHookBridge(workspace=workspace)
                    self._hook_bridges[session_id] = bridge
                    hooks = build_session_hooks(session_id, bridge, self._pending_approvals)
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

                chat_prompt: str | list[Any] = [prompt_text, *images] if images else prompt_text
                async for event in stream_agent_with_bridge(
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
        except Exception as exc:  # noqa: BLE001
            logger.exception("Chat stream error for session %s", session_id)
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
        images: list[types.Image] | None = None,
    ) -> AsyncIterator[dict[str, Any]]:
        """Execute assigned orchestration roles with plan gates, retries, and fallbacks."""
        async for event in stream_orchestration_pipeline(
            self,
            agent_cls=Agent,
            which_fn=shutil.which,
            subprocess_exec_fn=asyncio.create_subprocess_exec,
            session_id=session_id,
            message=message,
            orchestration=orchestration,
            settings=settings,
            workspace=workspace,
            skills_paths=skills_paths,
            mcp_servers=mcp_servers,
            history=history,
            require_tool_approval=require_tool_approval,
            images=images,
        ):
            yield event


agent_manager = AgentManager()
