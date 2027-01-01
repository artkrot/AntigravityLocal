"""Provider configuration, privacy enforcement, attachments, and turn telemetry."""

from __future__ import annotations

import base64
import binascii
import re
from pathlib import Path
from typing import Any, Literal

from google.antigravity import (
    LiteRTAgentConfig,
    LocalAgentConfig,
    LocalOpenAIAgentConfig,
    types,
)
from pydantic import BaseModel, Field

from antigravity_local.config import AppSettings, is_loopback_url, resolve_gemini_api_key
from antigravity_local.services.git_workspace import resolve_workspace_file

LOCAL_PROVIDERS = frozenset({"lmstudio", "ollama", "litert"})
DEFAULT_ORCHESTRATION_ROLES = ("planner", "executor")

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


def _read_workspace_text_snippet(
    target: Path,
    max_chars: int = _MAX_FILE_ATTACHMENT_CHARS,
) -> str:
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


def get_missing_orchestration_roles(orchestration: OrchestrationConfig) -> list[str]:
    """Return role names that still need a model/provider selection."""
    if not orchestration.enabled:
        return []
    if not orchestration.roles:
        return list(DEFAULT_ORCHESTRATION_ROLES)
    return [r.role for r in orchestration.roles if not r.model or not r.provider]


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
    thoughts_tokens = (
        getattr(usage_metadata, "thoughts_token_count", None) if usage_metadata else None
    )
    total_tokens_meta = (
        getattr(usage_metadata, "total_token_count", None) if usage_metadata else None
    )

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


def build_agent_config(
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
) -> LocalAgentConfig | LocalOpenAIAgentConfig | LiteRTAgentConfig:
    """Construct the provider-specific SDK AgentConfig."""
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
        shared_kwargs["budget_config"] = types.BudgetConfig(max_output_tokens=max_tokens)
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
