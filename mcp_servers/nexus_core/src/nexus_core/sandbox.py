"""Run model-written Python in Monty, Pydantic's sandboxed Python interpreter.

Code runs in a separate worker process with no network, no environment variables and no
filesystem except the workspace, mounted read-only at its real path (so the same paths work
here as in the filesystem tools). Each call gets a fresh session with memory and time limits;
a crashed or exhausted worker is replaced by the pool.

Monty implements a subset of Python 3.14 with its own standard library: math, statistics,
decimal, datetime, json, csv, re, random, itertools, collections, functools, ... but no
third-party packages (no numpy or pandas).
"""

from __future__ import annotations

from contextlib import AsyncExitStack
from pathlib import Path
from typing import Any

import anyio
from pydantic_monty import (
    AsyncMonty,
    MontyCrashedError,
    MontyError,
    MontyRuntimeError,
    MontySyntaxError,
    MountDir,
)

MAX_OUTPUT = 20_000
MAX_RESULT = 5_000


class SandboxError(Exception):
    """The code failed; the message is the error and traceback for the model."""


class Sandbox:
    def __init__(
        self,
        workspace: Path | None,
        max_memory_mb: int = 256,
        max_seconds: float = 10.0,
    ) -> None:
        self.workspace = workspace.resolve() if workspace else None
        self.max_memory = max_memory_mb * 1_000_000
        self.max_seconds = max_seconds
        self._stack: AsyncExitStack | None = None
        self._pool: AsyncMonty | None = None
        self._lock = anyio.Lock()

    async def _get_pool(self) -> AsyncMonty:
        async with self._lock:
            if self._pool is None:
                stack = AsyncExitStack()
                # request_timeout is the host-side backstop: it kills a worker the in-sandbox
                # time limit cannot interrupt.
                self._pool = await stack.enter_async_context(
                    AsyncMonty(request_timeout=self.max_seconds + 15, max_processes=2)
                )
                self._stack = stack
            return self._pool

    async def close(self) -> None:
        if self._stack is not None:
            await self._stack.aclose()
            self._stack = self._pool = None

    async def run(self, code: str) -> dict[str, Any]:
        pool = await self._get_pool()
        out = _Output(MAX_OUTPUT)
        limits = {"max_memory": self.max_memory, "max_feed_duration_secs": self.max_seconds}
        async with AsyncExitStack() as stack:
            kwargs: dict[str, Any] = {"print_callback": out}
            if self.workspace is not None and self.workspace.is_dir():
                kwargs["mount"] = stack.enter_context(
                    MountDir(
                        host_path=str(self.workspace),
                        virtual_path=str(self.workspace),
                        mode="read-only",
                    )
                )
            session = await stack.enter_async_context(pool.checkout(limits=limits))  # type: ignore[arg-type]
            try:
                value = await session.feed_run(code, **kwargs)
            except MontySyntaxError as exc:
                raise SandboxError(_tail(exc.display())) from exc
            except MontyRuntimeError as exc:
                raise SandboxError(_with_output(_tail(exc.display()), out)) from exc
            except MontyCrashedError as exc:
                raise SandboxError(
                    _with_output(f"the sandbox stopped the code: {exc}", out)
                ) from exc
            except MontyError as exc:
                raise SandboxError(_with_output(f"{type(exc).__name__}: {exc}", out)) from exc
        return {
            "result": None if value is None else repr(value)[:MAX_RESULT],
            "output": out.text,
            "output_truncated": out.truncated,
        }


class _Output:
    """Collects printed text up to a cap and drops the rest (instead of failing the run)."""

    def __init__(self, limit: int) -> None:
        self.limit, self.parts, self.size, self.truncated = limit, [], 0, False

    parts: list[str]

    def __call__(self, stream: str, text: str) -> None:
        room = self.limit - self.size
        if room <= 0:
            self.truncated = True
            return
        if len(text) > room:
            text, self.truncated = text[:room], True
        self.parts.append(text)
        self.size += len(text)

    @property
    def text(self) -> str:
        return "".join(self.parts)


def _tail(text: str, limit: int = 3000) -> str:
    return text if len(text) <= limit else "...\n" + text[-limit:]


def _with_output(error: str, out: _Output) -> str:
    printed = out.text[-2000:]
    return f"{error}\n\nOutput before the error:\n{printed}" if printed else error
