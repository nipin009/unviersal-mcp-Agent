"""Don't wait for a hosted model's request that hangs: send a spare one.

About one Gemini request in four gave no first token for 3 to 12 seconds, whatever the size of the
prompt, while the same request sent at that moment was answered in half a second. A message takes
two to five model calls, so most messages met at least one. When nothing has arrived after a
moment a second request goes out (then a third), the first to answer is used, and the others are
cancelled. Nothing is sent twice when the model answers promptly."""

from __future__ import annotations

import asyncio
import contextlib
import time
from collections import deque
from collections.abc import AsyncIterator, Callable
from typing import Any

from langchain_core.callbacks import AsyncCallbackManagerForLLMRun
from langchain_core.messages import BaseMessage
from langchain_core.outputs import ChatGenerationChunk
from langchain_google_genai import ChatGoogleGenerativeAI

from nexus.observability.logging import get_logger

log = get_logger(__name__)

MAX_SPARES = 2
# Google's free plan allows 15 requests a minute; past this many in the last minute the rest is
# kept for real calls.
BUSY_REQUESTS = 10
QUIET_S = 60.0  # no spares for this long after a rate limit (Google counts per minute)
_END = object()  # an attempt that finished without producing anything


async def first_to_answer[T](
    start: Callable[[], AsyncIterator[T]],
    after_s: float,
    spares: int = MAX_SPARES,
    allowed: Callable[[], bool] = lambda: True,
) -> AsyncIterator[T]:
    """The items of `start()`; while no item has come, another `start()` every `after_s`
    seconds, and the attempt whose first item comes first wins. An attempt that fails is
    forgotten while another is still running."""
    streams: dict[asyncio.Task[Any], AsyncIterator[T]] = {}

    def attempt() -> None:
        stream = start()

        async def first() -> Any:
            return await anext(stream, _END)

        streams[asyncio.create_task(first())] = stream

    async def drop(task: asyncio.Task[Any]) -> None:
        stream = streams.pop(task)
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await task
        with contextlib.suppress(Exception):
            await stream.aclose()  # type: ignore[attr-defined]

    winner: AsyncIterator[T] | None = None
    try:
        attempt()
        while winner is None:
            running = [t for t in streams if not t.done()]
            done, _ = await asyncio.wait(
                running,
                timeout=after_s if spares > 0 else None,
                return_when=asyncio.FIRST_COMPLETED,
            )
            if not done:
                spares = spares - 1 if allowed() else -1
                if spares < 0:
                    continue
                log.info("llm_spare_request", waited_s=after_s, running=len(running) + 1)
                attempt()
                continue
            good = next((t for t in done if t.exception() is None), None)
            if good is None:
                if len(done) == len(running):  # nothing left to wait for
                    raise next(iter(done)).exception() or RuntimeError("no answer")
                continue
            item = good.result()
            winner = streams.pop(good)
            for task in list(streams):
                await drop(task)
            if item is not _END:
                yield item
        async for item in winner:
            yield item
    finally:
        for task in list(streams):
            await drop(task)
        if winner is not None:
            with contextlib.suppress(Exception):
                await winner.aclose()  # type: ignore[attr-defined]


_quiet_until = 0.0  # time.monotonic(); all Gemini models share the key's quota
_sent: deque[float] = deque(maxlen=1000)  # when the latest requests went out


def quota_to_spare() -> bool:
    now = time.monotonic()
    busy = len(_sent) >= BUSY_REQUESTS and now - _sent[-BUSY_REQUESTS] < 60
    return now >= _quiet_until and not busy


async def wait_for_turn(per_minute: int) -> None:
    """Return when another request keeps within `per_minute` (0: at once)."""
    while per_minute > 0 and len(_sent) >= per_minute:
        wait = 60 - (time.monotonic() - _sent[-per_minute])
        if wait <= 0:
            return
        log.info("llm_waiting_for_quota", seconds=round(wait, 1))
        await asyncio.sleep(wait)


class GeminiWithSpare(ChatGoogleGenerativeAI):
    """Gemini, with spare requests when a streamed answer (all of the agent's calls) hangs."""

    spare_after_s: float = 0.0  # 0: never
    requests_per_minute: int = 0  # 0: no limit

    async def _astream(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: AsyncCallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> AsyncIterator[ChatGenerationChunk]:
        parent = super()._astream

        async def start() -> AsyncIterator[ChatGenerationChunk]:
            global _quiet_until
            _sent.append(time.monotonic())
            try:
                # Without the run manager: it would report the tokens of every attempt.
                async for chunk in parent(messages, stop, None, **kwargs):
                    yield chunk
            except Exception as exc:
                if "RESOURCE_EXHAUSTED" in str(exc):
                    _quiet_until = time.monotonic() + QUIET_S
                raise

        await wait_for_turn(self.requests_per_minute)
        spares = MAX_SPARES if self.spare_after_s > 0 else 0
        async for chunk in first_to_answer(start, self.spare_after_s, spares, quota_to_spare):
            if run_manager:
                await run_manager.on_llm_new_token(chunk.text, chunk=chunk)
            yield chunk
