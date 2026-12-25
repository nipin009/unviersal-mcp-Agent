"""Spans: one agent.run per run with LLM and TOOL children carrying OpenInference attributes."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from fakes import FakeHub, ScriptedModel, call
from langchain_core.messages import AIMessage
from langgraph.checkpoint.memory import InMemorySaver
from nexus.agent.graph import AgentConfig, build_agent
from nexus.agent.runs import RunManager
from nexus.observability import tracing
from nexus.observability.tracing import RunMetrics
from nexus.security.policy import PolicyEngine
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

EXPORTER = InMemorySpanExporter()
_provider = TracerProvider()
_provider.add_span_processor(SimpleSpanProcessor(EXPORTER))


@pytest.fixture(autouse=True)
def _tracer() -> Iterator[None]:
    tracing.use_provider(_provider)
    yield
    tracing.use_provider(None)


class Recorder:
    def __init__(self) -> None:
        self.finished: list[tuple[str, str, dict[str, Any]]] = []

    async def start(
        self, run_id: str, thread_id: str, user_id: str | None, kind: str, input: str | None = None
    ) -> None:
        self.input = input

    async def finish(self, run_id: str, status: str, metrics: dict[str, Any]) -> None:
        self.finished.append((run_id, status, metrics))


class SpyHub(FakeHub):
    async def call_tool(
        self, name: str, args: dict[str, Any], timeout: float | None = None, **kwargs: Any
    ) -> Any:
        with tracing.tool_span(name, "demo", args):
            return await super().call_tool(name, args, timeout, **kwargs)


async def test_run_produces_trace_and_metrics() -> None:
    EXPORTER.clear()
    tracing._capture_content = True
    try:
        model = ScriptedModel(
            script=[
                AIMessage("", tool_calls=[call("demo__lookup", {"q": "x"}, "c1")]),
                AIMessage("42"),
            ]
        )
        hub = SpyHub()
        agent = build_agent(model, hub, PolicyEngine(), AgentConfig(), checkpointer=InMemorySaver())  # type: ignore[arg-type]
        rec = Recorder()
        runs = RunManager(agent, hub, PolicyEngine(), run_store=rec)  # type: ignore[arg-type]
        inp = {"messages": [{"role": "user", "content": "what?"}], "steps": 0}
        events = [e async for e in runs.start(str(uuid.uuid4()), "user-1", inp)]
    finally:
        tracing._capture_content = False
    assert events[-1] == {"type": "done", "status": "completed"}
    spans = {s.name: s for s in EXPORTER.get_finished_spans()}
    root = spans["agent.run"]
    assert root.attributes["openinference.span.kind"] == "AGENT"
    assert root.attributes["user.id"] == "user-1" and root.attributes["input.value"] == "what?"
    llm = [s for s in EXPORTER.get_finished_spans() if s.name == "llm agent"]
    tool = spans["tool demo__lookup"]
    assert len(llm) == 2 and all(s.parent.span_id == root.context.span_id for s in llm)
    assert tool.parent.span_id == root.context.span_id  # context propagates into graph nodes
    assert tool.attributes["openinference.span.kind"] == "TOOL"
    assert "q" in tool.attributes["input.value"]
    ((_, status, metrics),) = rec.finished
    assert status == "completed" and metrics["llm_calls"] == 2 and metrics["tool_calls"] == 1
    assert metrics["trace_id"] == format(root.context.trace_id, "032x")


def test_metrics_handler_is_hashable() -> None:
    m = tracing.RunMetrics()
    assert len({m, tracing.RunMetrics()}) == 2


async def test_content_not_captured_by_default() -> None:
    EXPORTER.clear()
    hub = SpyHub()
    agent = build_agent(
        ScriptedModel(script=[AIMessage("hi")]),
        hub,
        PolicyEngine(),
        AgentConfig(),
        checkpointer=InMemorySaver(),
    )  # type: ignore[arg-type]
    runs = RunManager(agent, hub, PolicyEngine())  # type: ignore[arg-type]
    inp = {"messages": [{"role": "user", "content": "secret email body"}], "steps": 0}
    _ = [e async for e in runs.start(str(uuid.uuid4()), "u", inp)]
    for span in EXPORTER.get_finished_spans():
        assert "secret email body" not in str(dict(span.attributes or {}))


async def test_metrics_split_model_time_when_ollama_reports_it() -> None:

    from langchain_core.outputs import ChatGeneration, LLMResult

    m = RunMetrics()
    msg = AIMessage(
        "hi",
        response_metadata={
            "load_duration": 2_000_000_000,
            "prompt_eval_duration": 3_500_000_000,
            "eval_duration": 1_250_000_000,
        },
    )
    rid = uuid.uuid4()
    await m.on_chat_model_start({}, [[]], run_id=rid)
    await m.on_llm_end(LLMResult(generations=[[ChatGeneration(message=msg)]]), run_id=rid)
    d = m.as_dict()
    assert (d["load_ms"], d["prompt_ms"], d["gen_ms"]) == (2000, 3500, 1250)


async def test_stream_closes_even_if_recording_the_run_fails() -> None:
    class Broken(Recorder):
        async def finish(self, run_id: str, status: str, metrics: dict[str, Any]) -> None:
            raise RuntimeError("database down")

    model = ScriptedModel(script=[AIMessage("ok")])
    agent = build_agent(
        model, FakeHub(), PolicyEngine(), AgentConfig(), checkpointer=InMemorySaver()
    )  # type: ignore[arg-type]
    runs = RunManager(agent, FakeHub(), PolicyEngine(), run_store=Broken())  # type: ignore[arg-type]
    inp = {"messages": [{"role": "user", "content": "hi"}], "steps": 0}
    events = [e async for e in runs.start(str(uuid.uuid4()), "user-1", inp)]
    assert events[-1] == {"type": "done", "status": "completed"}
