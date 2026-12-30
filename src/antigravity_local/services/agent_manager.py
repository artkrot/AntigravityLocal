"""Agent lifecycle management, privacy enforcement, and SSE streaming."""

from __future__ import annotations

import asyncio
import contextlib
import shutil
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any, Literal

from google.antigravity import Agent, LocalAgentConfig, LocalOpenAIAgentConfig
from pydantic import BaseModel, Field

from antigravity_local.config import AppSettings, is_loopback_url, resolve_gemini_api_key

LOCAL_PROVIDERS = frozenset({"lmstudio", "ollama", "litert"})
DEFAULT_ORCHESTRATION_ROLES = ("planner", "executor")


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
class _LiveAgentEntry:
    """Active SDK Agent bound to a session and its configuration signature."""

    agent: Any
    signature: tuple[Any, ...]


class AgentManager:
    """Manages active agent streaming sessions, multi-turn memory, and cancellation."""

    def __init__(self) -> None:
        self._active_tasks: dict[str, asyncio.Task[Any]] = {}
        self._live_agents: dict[str, _LiveAgentEntry] = {}

    async def reset_session(self, session_id: str) -> None:
        """Close and remove any live Agent cached for *session_id*."""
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
    ) -> LocalAgentConfig | LocalOpenAIAgentConfig:
        normalized = provider.strip().lower()
        shared_kwargs: dict[str, Any] = {}
        if workspace:
            shared_kwargs["workspaces"] = [workspace]
        if skills_paths:
            shared_kwargs["skills_paths"] = skills_paths
        if mcp_servers:
            shared_kwargs["mcp_servers"] = mcp_servers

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
    ) -> AsyncIterator[dict[str, Any]]:
        """Run an Agent turn and yield structured SSE event dicts."""
        resolved_url = _resolve_base_url(provider, base_url, settings)
        enforce_privacy(settings, provider, resolved_url)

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
                if entry is not None and entry.signature == signature:
                    agent = entry.agent
                    prompt = message
                else:
                    await self.reset_session(session_id)
                    config = self._build_config(
                        model,
                        provider,
                        resolved_url,
                        settings,
                        workspace=workspace,
                        skills_paths=skills_paths,
                        mcp_servers=mcp_servers,
                    )
                    agent = Agent(config=config)
                    await agent.__aenter__()
                    self._live_agents[session_id] = _LiveAgentEntry(
                        agent=agent,
                        signature=signature,
                    )
                    prompt = format_history_prompt(prior_history, message)

                response = await agent.chat(prompt)

                thoughts = getattr(response, "thoughts", None)
                if thoughts is not None:
                    async for thought in thoughts:
                        if thought:
                            yield {"event": "thought", "data": {"text": str(thought)}}

                async for token in response:
                    if token:
                        yield {"event": "token", "data": {"text": str(token)}}

            yield {"event": "done", "data": {"session_id": session_id}}
        except asyncio.CancelledError:
            await self.reset_session(session_id)
            yield {"event": "stopped", "data": {"session_id": session_id}}
        except Exception as exc:
            await self.reset_session(session_id)
            yield {"event": "error", "data": {"message": str(exc)}}
        finally:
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
    ) -> AsyncIterator[dict[str, Any]]:
        """Execute each assigned orchestration role sequentially and stream output."""
        enforce_orchestration_privacy(settings, orchestration)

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
                    config = self._build_config(
                        role_cfg.model,
                        role_cfg.provider,
                        resolved_url,
                        settings,
                        workspace=workspace,
                        skills_paths=skills_paths,
                        mcp_servers=mcp_servers,
                    )
                    async with Agent(config=config) as agent:
                        response = await agent.chat(role_prompt)

                        thoughts = getattr(response, "thoughts", None)
                        if thoughts is not None:
                            async for thought in thoughts:
                                if thought:
                                    yield {"event": "thought", "data": {"text": str(thought)}}

                        async for token in response:
                            if token:
                                text = str(token)
                                role_chunks.append(text)
                                yield {"event": "token", "data": {"text": text}}

                previous_output = "".join(role_chunks)

            yield {"event": "done", "data": {"session_id": session_id}}
        except asyncio.CancelledError:
            yield {"event": "stopped", "data": {"session_id": session_id}}
        except Exception as exc:
            yield {"event": "error", "data": {"message": str(exc)}}
        finally:
            if self._active_tasks.get(session_id) is current_task:
                self._active_tasks.pop(session_id, None)


agent_manager = AgentManager()
