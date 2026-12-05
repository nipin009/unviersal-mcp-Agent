"""OpenTelemetry tracing + per-run metrics.

One trace per agent run:

    agent.run (AGENT)
      ├─ llm <node> (LLM)          one per model call: agent step, summary, plan, reflection, memory
      ├─ tool <server>__<tool> (TOOL)
      └─ ...

Spans carry OpenInference attributes (`openinference.span.kind`, `llm.*`, `tool.*`), so LLM-aware
viewers such as Arize Phoenix render them natively; any OTLP backend (Jaeger, Grafana Tempo,
Langfuse) also works. Export is enabled only when NEXUS_OTEL_ENDPOINT is set. Prompt/tool
content is attached only with NEXUS_OTEL_CAPTURE_CONTENT=true (it may contain emails, files...).

Independently of export, `RunMetrics` (a LangChain callback) counts LLM calls, latency and tokens
for the run, which the run manager stores in the `runs` table for the built-in dashboard.
"""

from __future__ import annotations

import json
import time
from contextlib import AbstractContextManager, nullcontext
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

from langchain_core.callbacks import AsyncCallbackHandler
from langchain_core.outputs import LLMResult
from opentelemetry import trace
from opentelemetry.trace import Span, Status, StatusCode

from nexus import __version__
from nexus.observability.logging import get_logger

log = get_logger(__name__)

TRACER_NAME = "nexus"
_capture_content = False
_configured = False
# Explicit provider (tests); otherwise the global one, which OTel lets a process set only once.
_provider: trace.TracerProvider | None = None


def parse_headers(raw: str | None) -> dict[str, str]:
    pairs = (p.split("=", 1) for p in (raw or "").split(",") if "=" in p)
    return {k.strip(): v.strip() for k, v in pairs if k.strip()}


def configure_tracing(
    endpoint: str | None,
    service_name: str = "nexus",
    capture_content: bool = False,
    headers: str | None = None,
) -> bool:
    """Install the global tracer provider. Returns True when spans are exported."""
    global _capture_content, _configured
    _capture_content = capture_content
    if _configured or not endpoint:
        return bool(_configured and endpoint)
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor

    provider = TracerProvider(
        resource=Resource.create(
            {
                "service.name": service_name,
                "service.version": __version__,
                # Phoenix groups traces by project.
                "openinference.project.name": service_name,
            }
        )
    )
    provider.add_span_processor(
        BatchSpanProcessor(OTLPSpanExporter(endpoint=endpoint, headers=parse_headers(headers)))
    )
    trace.set_tracer_provider(provider)
    _configured = True
    log.info("tracing_enabled", endpoint=endpoint, capture_content=capture_content)
    return True


def shutdown_tracing() -> None:
    provider = trace.get_tracer_provider()
    shutdown = getattr(provider, "shutdown", None)
    if callable(shutdown):
        shutdown()


def use_provider(provider: trace.TracerProvider | None) -> None:
    global _provider
    _provider = provider


def tracer() -> trace.Tracer:
    return (_provider or trace.get_tracer_provider()).get_tracer(TRACER_NAME, __version__)


def content(value: Any, limit: int = 8000) -> str | None:
    """Span content attribute, only when content capture is on."""
    if not _capture_content:
        return None
    text = value if isinstance(value, str) else json.dumps(value, default=str, ensure_ascii=False)
    return text[:limit]


def set_attrs(span: Span, attrs: dict[str, Any]) -> None:
    for k, v in attrs.items():
        if v is not None:
            span.set_attribute(k, v)


def tool_span(name: str, server: str, arguments: dict[str, Any]) -> AbstractContextManager[Span]:
    span = tracer().start_as_current_span(f"tool {name}")
    return _Decorated(
        span,
        {
            "openinference.span.kind": "TOOL",
            "tool.name": name,
            "nexus.server": server,
            "input.value": content(arguments),
        },
    )


class _Decorated(AbstractContextManager[Span]):
    def __init__(self, cm: AbstractContextManager[Span], attrs: dict[str, Any]) -> None:
        self._cm, self._attrs = cm, attrs

    def __enter__(self) -> Span:
        span = self._cm.__enter__()
        set_attrs(span, self._attrs)
        return span

    def __exit__(self, *exc: Any) -> bool | None:
        return self._cm.__exit__(*exc)


# --------------------------------------------------------------------------- run metrics
@dataclass
class _LLMCall:
    started: float
    node: str
    span: Span | None


@dataclass(eq=False)  # callback managers keep handlers in sets: must stay hashable
class RunMetrics(AsyncCallbackHandler):
    """Collects LLM call counts, latency and tokens for one run, and emits LLM spans."""

    parent: Span | None = None
    llm_calls: int = 0
    llm_ms: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    model: str | None = None
    # Where model time went, when the provider reports it (Ollama): loading the model, reading
    # the prompt, writing the answer. Milliseconds, summed over the run's calls.
    load_ms: int = 0
    prompt_ms: int = 0
    gen_ms: int = 0
    _open: dict[UUID, _LLMCall] = field(default_factory=dict)

    def __post_init__(self) -> None:
        super().__init__()

    async def on_chat_model_start(
        self,
        serialized: dict[str, Any],
        messages: list[list[Any]],
        *,
        run_id: UUID,
        parent_run_id: UUID | None = None,
        tags: list[str] | None = None,
        metadata: dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> None:
        meta = metadata or {}
        node = str(meta.get("langgraph_node") or "llm")
        model = meta.get("ls_model_name") or (serialized.get("kwargs") or {}).get("model")
        if model:
            self.model = str(model)
        span = None
        if self.parent is not None:
            ctx = trace.set_span_in_context(self.parent)
            span = tracer().start_span(f"llm {node}", context=ctx)
            set_attrs(
                span,
                {
                    "openinference.span.kind": "LLM",
                    "llm.model_name": self.model,
                    "llm.provider": meta.get("ls_provider"),
                    "nexus.node": node,
                    "nexus.helper": "nostream" in (tags or []),
                    "input.value": content(
                        [
                            {"role": getattr(m, "type", "?"), "content": getattr(m, "content", "")}
                            for m in (messages[0] if messages else [])
                        ]
                    ),
                },
            )
        self._open[run_id] = _LLMCall(time.perf_counter(), node, span)

    async def on_llm_end(self, response: LLMResult, *, run_id: UUID, **kwargs: Any) -> None:
        call = self._open.pop(run_id, None)
        if call is None:
            return
        ms = round((time.perf_counter() - call.started) * 1000)
        self.llm_calls += 1
        self.llm_ms += ms
        usage = _usage(response)
        self.input_tokens += usage[0]
        self.output_tokens += usage[1]
        phases = _phases(response)
        self.load_ms += phases[0]
        self.prompt_ms += phases[1]
        self.gen_ms += phases[2]
        if call.span is not None:
            set_attrs(
                call.span,
                {
                    "llm.token_count.prompt": usage[0],
                    "llm.token_count.completion": usage[1],
                    "llm.token_count.total": usage[0] + usage[1],
                    "output.value": content(_output_text(response)),
                },
            )
            call.span.end()

    async def on_llm_error(self, error: BaseException, *, run_id: UUID, **kwargs: Any) -> None:
        call = self._open.pop(run_id, None)
        if call is None:
            return
        self.llm_calls += 1
        self.llm_ms += round((time.perf_counter() - call.started) * 1000)
        if call.span is not None:
            call.span.record_exception(error)
            call.span.set_status(Status(StatusCode.ERROR, str(error)[:200]))
            call.span.end()

    def as_dict(self) -> dict[str, Any]:
        return {
            "model": self.model,
            "llm_calls": self.llm_calls,
            "llm_ms": self.llm_ms,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "load_ms": self.load_ms,
            "prompt_ms": self.prompt_ms,
            "gen_ms": self.gen_ms,
        }


def _usage(response: LLMResult) -> tuple[int, int]:
    for gens in response.generations:
        for g in gens:
            meta = getattr(getattr(g, "message", None), "usage_metadata", None)
            if meta:
                return int(meta.get("input_tokens", 0)), int(meta.get("output_tokens", 0))
    return 0, 0


def _phases(response: LLMResult) -> tuple[int, int, int]:
    """(load, prompt, generation) ms from Ollama's response metadata; zeros elsewhere."""
    for gens in response.generations:
        for g in gens:
            meta = getattr(getattr(g, "message", None), "response_metadata", None) or {}
            if "eval_duration" in meta or "prompt_eval_duration" in meta:
                return tuple(  # type: ignore[return-value]
                    round(int(meta.get(k) or 0) / 1e6)
                    for k in ("load_duration", "prompt_eval_duration", "eval_duration")
                )
    return 0, 0, 0


def _output_text(response: LLMResult) -> dict[str, Any]:
    g = response.generations[0][0] if response.generations and response.generations[0] else None
    msg = getattr(g, "message", None)
    return {
        "content": getattr(msg, "content", getattr(g, "text", "")),
        "tool_calls": [
            {"name": c["name"], "args": c["args"]} for c in getattr(msg, "tool_calls", None) or []
        ],
    }


def run_span(name: str, attrs: dict[str, Any]) -> AbstractContextManager[Span]:
    return _Decorated(tracer().start_as_current_span(name), attrs)


def maybe(cm: AbstractContextManager[Any] | None) -> AbstractContextManager[Any]:
    return cm if cm is not None else nullcontext()
