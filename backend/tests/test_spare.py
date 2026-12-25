"""Spare requests for hosted models that hang (llm/spare.py)."""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator
from typing import Any

import pytest
from langchain_core.messages import AIMessageChunk, HumanMessage
from langchain_core.outputs import ChatGenerationChunk
from langchain_google_genai import ChatGoogleGenerativeAI
from nexus.llm import spare
from nexus.llm.spare import GeminiWithSpare, first_to_answer


@pytest.fixture(autouse=True)
def fresh_quota(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(spare, "_quiet_until", 0.0)
    spare._sent.clear()


class Attempts:
    """Each attempt waits its delay, then gives its number and "end" (or fails)."""

    def __init__(self, *delays: float, fail: tuple[int, ...] = ()) -> None:
        self.delays, self.fail = delays, fail
        self.started = 0
        self.closed: list[int] = []

    async def __call__(self) -> AsyncIterator[str]:
        n = self.started
        self.started += 1
        try:
            await asyncio.sleep(self.delays[n])
            if n in self.fail:
                raise ConnectionError(f"attempt {n}")
            yield str(n)
            yield "end"
        finally:
            self.closed.append(n)


async def run(attempts: Attempts, **kwargs: Any) -> list[str]:
    return [x async for x in first_to_answer(attempts, 0.05, **kwargs)]


async def test_prompt_answer_sends_one_request() -> None:
    a = Attempts(0.0)
    assert await run(a) == ["0", "end"] and a.started == 1


async def test_hung_request_is_overtaken_and_cancelled() -> None:
    a = Attempts(30, 30, 0.01)
    started = time.perf_counter()
    assert await run(a) == ["2", "end"]
    assert time.perf_counter() - started < 1
    assert sorted(a.closed) == [0, 1, 2]  # nothing left running


async def test_slow_first_request_still_wins_when_it_answers_first() -> None:
    a = Attempts(0.08, 30, 30)
    assert await run(a) == ["0", "end"] and a.started == 2


async def test_failures() -> None:
    a = Attempts(0.12, 0.01, fail=(1,))  # the spare fails (rate limit): the first one counts
    assert (await run(a, spares=1)) == ["0", "end"]
    a = Attempts(0.0, fail=(0,))  # fails at once: the caller sees it, no spare
    with pytest.raises(ConnectionError):
        await run(a)
    assert a.started == 1


async def test_stopping_cancels_every_attempt() -> None:
    a = Attempts(30, 30, 30)
    task = asyncio.create_task(run(a))
    await asyncio.sleep(0.2)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert sorted(a.closed) == [0, 1, 2]


async def test_gemini_answer_is_streamed_once(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = 0

    async def stream(self: Any, *args: Any, **kwargs: Any) -> AsyncIterator[ChatGenerationChunk]:
        nonlocal calls
        calls += 1
        await asyncio.sleep(30 if calls == 1 else 0)
        for word in ("Two ", "documents."):
            yield ChatGenerationChunk(message=AIMessageChunk(word))

    monkeypatch.setattr(ChatGoogleGenerativeAI, "_astream", stream)
    model = GeminiWithSpare(model="gemini-3.1-flash-lite", api_key="k", spare_after_s=0.05)
    tokens = [str(c.content) async for c in model.astream([HumanMessage("docs?")])]
    assert "".join(tokens) == "Two documents." and calls == 2


async def test_no_spares_for_a_while_after_a_rate_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = 0

    async def stream(self: Any, *args: Any, **kwargs: Any) -> AsyncIterator[ChatGenerationChunk]:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise RuntimeError("429 RESOURCE_EXHAUSTED")
        await asyncio.sleep(0.2)
        yield ChatGenerationChunk(message=AIMessageChunk("ok"))

    monkeypatch.setattr(ChatGoogleGenerativeAI, "_astream", stream)
    model = GeminiWithSpare(model="gemini-3.1-flash-lite", api_key="k", spare_after_s=0.02)
    with pytest.raises(RuntimeError):
        _ = [c async for c in model.astream([HumanMessage("a")])]
    _ = [c async for c in model.astream([HumanMessage("b")])]
    assert calls == 2  # slow, but no spare was sent


def test_a_busy_minute_leaves_the_quota_to_real_calls() -> None:
    now = time.monotonic()
    spare._sent.extend([now] * (spare.BUSY_REQUESTS - 1))
    assert spare.quota_to_spare()
    spare._sent.append(now)
    assert not spare.quota_to_spare()
    spare._sent.clear()
    spare._sent.extend([now - 61] * spare.BUSY_REQUESTS)
    assert spare.quota_to_spare()


async def test_a_spare_that_is_not_allowed_is_not_sent() -> None:
    a = Attempts(0.2)
    assert await run(a, allowed=lambda: False) == ["0", "end"] and a.started == 1
