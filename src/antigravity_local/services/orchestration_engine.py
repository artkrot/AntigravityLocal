"""Multi-role orchestration pipeline with plan gates, retries, and fallbacks."""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from google.antigravity import types

from antigravity_local.config import AppSettings
from antigravity_local.services.provider_configs import (
    OrchestrationConfig,
    OrchestrationRoleConfig,
    PrivacyViolationError,
    _resolve_base_url,
    build_agent_config,
    compute_turn_telemetry,
    enforce_orchestration_privacy,
    enforce_privacy,
    format_history_prompt,
)
from antigravity_local.services.streaming_runner import stream_agent_with_bridge, stream_agy_cli
from antigravity_local.services.tool_hooks import _SessionHookBridge, build_session_hooks

if TYPE_CHECKING:
    from antigravity_local.services.agent_manager import AgentManager

logger = logging.getLogger(__name__)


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


async def _stream_single_role_attempt(
    *,
    manager: AgentManager,
    agent_cls: Any,
    which_fn: Callable[[str], str | None],
    subprocess_exec_fn: Callable[..., Any],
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
            async for chunk in stream_agy_cli(
                agy_prompt,
                model,
                workspace=workspace,
                which_fn=which_fn,
                subprocess_exec_fn=subprocess_exec_fn,
            ):
                if chunk:
                    yield {"event": "token", "data": {"text": chunk}}
        else:
            bridge = _SessionHookBridge(workspace=workspace)
            hooks = build_session_hooks(session_id, bridge, manager._pending_approvals)
            config = build_agent_config(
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
            chat_prompt: str | list[Any] = [role_prompt, *images] if images else role_prompt
            async with agent_cls(config=config) as agent:
                async for event in stream_agent_with_bridge(
                    agent,
                    chat_prompt,
                    bridge,
                    require_approval=effective_approval,
                    role=role_cfg.role,
                ):
                    yield event


async def stream_orchestration_pipeline(
    manager: AgentManager,
    *,
    agent_cls: Any,
    which_fn: Callable[[str], str | None],
    subprocess_exec_fn: Callable[..., Any],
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
        manager._active_tasks[session_id] = current_task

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
                    async for event in _stream_single_role_attempt(
                        manager=manager,
                        agent_cls=agent_cls,
                        which_fn=which_fn,
                        subprocess_exec_fn=subprocess_exec_fn,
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
                    last_base_url = _resolve_base_url(current_provider, current_base_url, settings)
                    break
                except asyncio.CancelledError:
                    raise
                except PrivacyViolationError:
                    raise
                except Exception as exc:  # noqa: BLE001
                    reason = str(exc).strip() or type(exc).__name__
                    logger.warning(
                        "Orchestration role '%s' failed (%s:%s): %s",
                        role_cfg.role,
                        current_provider,
                        current_model,
                        reason,
                    )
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
                    if orchestration.auto_fallback and not used_fallback and has_fallback:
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
                        manager._pending_role_recoveries[recovery_id] = PendingRoleRecovery(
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
                            manager._pending_role_recoveries.pop(recovery_id, None)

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
                manager._pending_plan_approvals[approval_id] = PendingPlanApproval(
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
                    manager._pending_plan_approvals.pop(approval_id, None)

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
    except Exception as exc:  # noqa: BLE001
        logger.exception("Orchestration pipeline error for session %s", session_id)
        yield {"event": "error", "data": {"message": str(exc)}}
    finally:
        manager.cancel_session_approvals(session_id)
        if manager._active_tasks.get(session_id) is current_task:
            manager._active_tasks.pop(session_id, None)
