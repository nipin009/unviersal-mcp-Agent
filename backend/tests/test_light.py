"""The light server list for small hosts: our servers inside the API process."""

from __future__ import annotations

import asyncio
import logging
from collections import deque
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest
from fakes import FakeHub
from mcp.server.mcpserver import MCPServer
from nexus.agent.runs import RunManager
from nexus.config import REPO_ROOT
from nexus.llm import spare
from nexus.mcp.config import MCPConfigError, load_config, parse_config
from nexus.mcp.hub import MCPHub, result_to_text
from nexus.observability.logging import configure_logging
from nexus.security.policy import PolicyEngine


async def test_inprocess_server_and_fixed_params(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import nexus_core.maps_server as module

    server = MCPServer("t")

    @server.tool()
    def find(query: str, lane: str, limit: int = 9) -> str:
        return f"{query}|{lane}|{limit}"

    monkeypatch.setattr(module, "mcp", server)
    entry = {
        "transport": "inprocess",
        "module": "nexus_core.maps_server",
        "fixed_params": {"find": {"lane": "instant", "limit": 5}},
    }
    async with MCPHub(parse_config({"servers": {"s": entry}}, env={}), tmp_path) as hub:
        spec = hub.get_tool("s__find", None)
        assert list(spec.input_schema["properties"]) == ["query"]
        assert spec.input_schema["required"] == ["query"]
        r = await hub.call_tool("s__find", {"query": "q", "lane": "ultra"})
        assert result_to_text(r, 100) == "q|instant|5"


def test_inprocess_runs_only_our_own_modules() -> None:
    entry = {"transport": "inprocess", "module": "os"}
    with pytest.raises(MCPConfigError):
        parse_config({"servers": {"s": entry}}, env={})


def test_light_list_starts_no_processes_and_holds_no_accounts() -> None:
    servers = load_config(REPO_ROOT / "config" / "mcp_servers.light.yaml", env={})
    assert {s.name for s in servers} >= {"nexus-core", "research", "maps", "reports", "web-search"}
    assert all(s.transport != "stdio" and s.auth == "none" for s in servers)
    core = next(s for s in servers if s.name == "nexus-core")
    assert core.include_tools and not any("note" in t or "task" in t for t in core.include_tools)


async def test_requests_wait_for_the_minute_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    now, slept = 1000.0, []

    async def sleep(seconds: float) -> None:
        nonlocal now
        slept.append(seconds)
        now += seconds

    monkeypatch.setattr(spare, "_sent", deque([950.0, 970.0, 990.0]))
    monkeypatch.setattr(spare.time, "monotonic", lambda: now)
    monkeypatch.setattr(spare.asyncio, "sleep", sleep)
    await spare.wait_for_turn(0)
    await spare.wait_for_turn(4)
    assert slept == []
    await spare.wait_for_turn(3)
    assert slept == [10.0]  # the oldest of the last three leaves the minute


async def test_runs_beyond_the_limit_wait() -> None:
    running = most = 0

    class Agent:
        async def astream(self, *_: Any, **__: Any) -> AsyncIterator[Any]:
            nonlocal running, most
            running += 1
            most = max(most, running)
            await asyncio.sleep(0.01)
            running -= 1
            return
            yield

    runs = RunManager(Agent(), FakeHub(), PolicyEngine(), max_active=2)  # type: ignore[arg-type]

    async def ask(i: int) -> str:
        events = [e async for e in runs.start(f"t{i}", "u", {"messages": []})]
        return str(events[-1]["status"])

    assert await asyncio.gather(*(ask(i) for i in range(5))) == ["completed"] * 5
    assert most == 2


@pytest.mark.parametrize("json", [False, True])
def test_server_logs_show_errors_without_local_values(
    json: bool, capsys: pytest.CaptureFixture[str]
) -> None:
    root = logging.getLogger()
    before, level = root.handlers, root.level
    try:
        configure_logging(json=json)
        private = "-".join(["what", "a", "visitor", "wrote"])
        try:
            raise ValueError("it broke")
        except ValueError:
            logging.getLogger("t").exception("failed")
        err = capsys.readouterr().err
    finally:
        root.handlers, root.level = before, level
    assert "ValueError: it broke" in err and "Traceback" in err
    assert private not in err


def test_schema_notes_are_left_out_of_the_log() -> None:
    configure_logging()
    logger = logging.getLogger("langchain_google_genai._function_utils")

    def shown(text: str) -> bool:
        record = logging.LogRecord(logger.name, logging.WARNING, "", 0, text, None, None)
        return bool(logger.filter(record))

    assert not shown("Key '$defs' is not supported in schema, ignoring")
    assert shown("Only first value for 'allOf' key is supported.")
