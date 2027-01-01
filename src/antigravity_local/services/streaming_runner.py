"""Streaming runners for `agy` CLI subprocesses and SDK Agent turns."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import shutil
from collections.abc import AsyncIterator, Callable
from typing import Any

from antigravity_local.services.tool_hooks import _SessionHookBridge

logger = logging.getLogger(__name__)

_STREAM_DONE = object()
_STREAM_ERROR = object()


async def stream_agy_cli(
    message: str,
    model: str,
    workspace: str | None = None,
    *,
    which_fn: Callable[[str], str | None] = shutil.which,
    subprocess_exec_fn: Callable[..., Any] = asyncio.create_subprocess_exec,
) -> AsyncIterator[str]:
    """Run a prompt via the authenticated `agy` CLI and yield output chunks."""
    agy_exe = which_fn("agy")
    if not agy_exe:
        raise RuntimeError("agy CLI not found on PATH.")

    cmd = [agy_exe, "-p", message, "--model", model]
    if workspace:
        cmd.extend(["--add-dir", workspace])

    proc = await subprocess_exec_fn(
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
                stderr_text = (await proc.stderr.read()).decode(
                    "utf-8", errors="replace"
                ).strip()
            raise RuntimeError(stderr_text or f"agy exited with code {proc.returncode}")
    except asyncio.CancelledError:
        if proc.returncode is None:
            proc.terminate()
            try:
                await asyncio.wait_for(proc.wait(), timeout=2.0)
            except (TimeoutError, ProcessLookupError, OSError) as exc:
                logger.debug("Terminating agy process failed, killing: %s", exc)
                proc.kill()
        raise


async def stream_agent_with_bridge(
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
        except Exception as exc:  # noqa: BLE001
            logger.exception("Agent stream producer failed (role=%s)", role)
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
        with contextlib.suppress(asyncio.CancelledError):
            await producer
        bridge.queue = None
