"""A server that fails to connect (a rate limit, a short outage) is retried in the background."""

from __future__ import annotations

import asyncio
from pathlib import Path

from nexus.mcp.config import ServerConfig
from nexus.mcp.hub import ServerConnection


class Flaky(ServerConnection):
    """Fails the first `fail` connects, then connects."""

    fail = 2
    attempts = 0

    async def _supervise(self) -> None:
        self.attempts += 1
        if self.attempts <= self.fail:
            self.state, self.error = "failed", "MCPError: 429 Too Many Requests"
        else:
            self.state = "connected"
        self._ready.set()
        if self.state == "connected":
            await self._stop.wait()


def conn(tmp_path: Path, delays: tuple[float, ...]) -> Flaky:
    cfg = ServerConfig(name="flaky", transport="http", url="https://example.invalid/mcp")
    c = Flaky(cfg, tmp_path)
    c.retry_delays = delays
    return c


async def test_failed_connect_is_retried_until_it_works(tmp_path: Path) -> None:
    c = conn(tmp_path, (0.01, 0.01, 0.01))
    await c.start()
    assert c.state == "failed"  # first attempt
    for _ in range(100):
        if c.is_connected:
            break
        await asyncio.sleep(0.01)
    assert c.is_connected and c.attempts == 3
    await c.stop()
    assert c.state == "stopped"


async def test_retries_give_up_and_stop_cancels_them(tmp_path: Path) -> None:
    c = conn(tmp_path, (0.01,))
    c.fail = 99
    await c.start()
    await asyncio.sleep(0.1)
    assert c.state == "failed" and c.attempts == 2  # one retry, then it stays failed
    c2 = conn(tmp_path, (60.0,))
    c2.fail = 99
    await c2.start()
    assert c2._retry is not None and not c2._retry.done()
    await c2.stop()  # cancels the pending retry
    assert c2._retry is None and c2.attempts == 1
