"""`nexus` command line: serve the API, chat in the terminal, inspect MCP tools."""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from rich.console import Console
from rich.panel import Panel
from rich.table import Table

console = Console()


def main() -> None:
    parser = argparse.ArgumentParser(prog="nexus")
    sub = parser.add_subparsers(dest="command", required=True)

    serve = sub.add_parser("serve", help="run the API server")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8000)
    serve.add_argument("--reload", action="store_true")

    chat = sub.add_parser("chat", help="chat with the agent in the terminal")
    chat.add_argument("--provider", help="override NEXUS_LLM_PROVIDER")
    chat.add_argument("--model", help="override NEXUS_LLM_MODEL")
    chat.add_argument("-m", "--message", help="send one message and exit")
    chat.add_argument("--auto-approve", action="store_true", help="approve every action (dev only)")

    sub.add_parser("tools", help="list connected MCP servers and their tools")

    ev = sub.add_parser("eval", help="run end-to-end task evals against the real stack")
    ev.add_argument("--planner", choices=["auto", "always", "off"])
    ev.add_argument("--reflect", action=argparse.BooleanOptionalAction, default=None)
    ev.add_argument("--repeat", type=int, default=1)
    ev.add_argument("--only", help="comma-separated task names")
    ev.add_argument("--json", help="write results to this file")
    ev.add_argument(
        "--model",
        help="compare another 'provider:model'; not saved to the admin page, whose runs are "
        "always the local Ollama qwen3:8b",
    )
    ev.add_argument("--run-id", help=argparse.SUPPRESS)  # set by the admin page's Run button
    ev.add_argument(
        "--selection",
        action="store_true",
        help="check tool selection only (seconds; no model calls): is each task's server shown",
    )

    args = parser.parse_args()
    if args.command == "serve":
        import uvicorn

        uvicorn.run(
            "nexus.api.app:create_app",
            factory=True,
            host=args.host,
            port=args.port,
            reload=args.reload,
        )
    elif args.command == "chat":
        asyncio.run(_chat(args))
    elif args.command == "tools":
        asyncio.run(_tools())
    elif args.command == "eval":
        asyncio.run(_eval(args))


def _setup() -> Any:
    from nexus.config import get_settings
    from nexus.observability.logging import configure_logging

    settings = get_settings()
    configure_logging("WARNING")
    return settings


@asynccontextmanager
async def _db(settings: Any) -> AsyncIterator[dict[str, Any]]:
    """OAuth grants connected in the web UI and long-term memory, if Postgres is reachable."""
    from nexus.db.migrations import migrate
    from nexus.db.pool import create_pool
    from nexus.mcp.oauth import PostgresTokenStore
    from nexus.runtime import open_memory_store

    pool = create_pool(settings.database_url)
    try:
        await pool.open(wait=True, timeout=5)
        await migrate(pool)
        resources = {
            "token_store": PostgresTokenStore(pool, settings.secret_key.get_secret_value()),
            "store": await open_memory_store(pool, settings),
        }
    except Exception as exc:
        console.print(f"[yellow]  ! database unavailable: no OAuth accounts or memory ({exc})[/]")
        resources = {}
    try:
        yield resources
    finally:
        await pool.close()


async def _tools() -> None:
    from nexus.runtime import open_runtime

    settings = _setup()
    async with _db(settings) as db, open_runtime(settings, **db) as rt:
        status = Table(title="MCP servers")
        for col in ("server", "state", "protocol", "tools", "error"):
            status.add_column(col)
        for s in rt.hub.status():
            status.add_row(
                s["name"],
                s["state"],
                s["protocol_version"] or "",
                str(s["tools"]),
                s["error"] or "",
            )
        console.print(status)
        tools = Table(title="Tools")
        for col in ("tool", "risk", "approval", "description"):
            tools.add_column(col, overflow="fold")
        for spec in rt.hub.list_tools(None):
            d = rt.policy.decide(spec)
            tools.add_row(spec.qualified_name, d.risk, d.approval, spec.description[:90])
        console.print(tools)


async def _chat(args: argparse.Namespace) -> None:
    from langgraph.checkpoint.memory import InMemorySaver

    from nexus.runtime import open_runtime

    settings = _setup()
    async with (
        _db(settings) as db,
        open_runtime(
            settings,
            checkpointer=InMemorySaver(),
            provider=args.provider,
            model=args.model,
            **db,
        ) as rt,
    ):
        connected = [s for s in rt.hub.status() if s["state"] == "connected"]
        console.print(
            f"[bold]Hugo[/] · model [cyan]{args.provider or settings.llm_provider}:"
            f"{args.model or settings.llm_model}[/] · "
            f"{len(connected)} servers, {len(rt.hub.list_tools(None))} tools · /exit to quit"
        )
        for s in rt.hub.status():
            if s["state"] != "connected":
                console.print(f"[yellow]  ! {s['name']}: {s['state']} {s['error'] or ''}[/]")
        thread = {"configurable": {"thread_id": str(uuid.uuid4())}}
        if args.message:
            await _run_turn(rt, rt.new_turn(args.message), thread, args.auto_approve)
            return
        while True:
            try:
                text = console.input("\n[bold green]you >[/] ").strip()
            except (EOFError, KeyboardInterrupt):
                break
            if text in ("/exit", "/quit"):
                break
            if text:
                await _run_turn(rt, rt.new_turn(text), thread, args.auto_approve)


async def _run_turn(rt: Any, inp: Any, thread: dict[str, Any], auto_approve: bool) -> None:
    from langchain_core.messages import AIMessageChunk, ToolMessage
    from langgraph.types import Command

    while True:
        interrupt_value: Any = None
        streaming = False
        async for mode, chunk in rt.agent.astream(inp, thread, stream_mode=["messages", "updates"]):
            if mode == "messages":
                msg, _meta = chunk
                if isinstance(msg, AIMessageChunk) and isinstance(msg.content, str) and msg.content:
                    if not streaming:
                        console.print("[bold blue]nexus >[/] ", end="")
                        streaming = True
                    console.print(msg.content, end="", markup=False, highlight=False)
            elif mode == "updates":
                for node, update in chunk.items():
                    if node == "__interrupt__":
                        interrupt_value = update[0].value
                    elif node == "agent" and update:
                        for m in update.get("messages", []):
                            for c in getattr(m, "tool_calls", []):
                                if streaming:
                                    console.print()
                                    streaming = False
                                console.print(
                                    f"[dim]→ {c['name']}({_short(c['args'])})[/]", highlight=False
                                )
                    elif node == "tools" and update:
                        for m in update.get("messages", []):
                            if isinstance(m, ToolMessage):
                                color = "red" if m.status == "error" else "dim"
                                console.print(
                                    f"[{color}]  ← {m.name}: {_short(m.content, 160)}[/]",
                                    highlight=False,
                                )
        if streaming:
            console.print()
        if interrupt_value is None:
            rt.after_turn(None, thread["configurable"]["thread_id"])  # memory, in background
            return
        inp = Command(resume=_ask_approval(interrupt_value, auto_approve))


def _ask_approval(value: dict[str, Any], auto_approve: bool) -> dict[str, Any]:
    answers: dict[str, Any] = {}
    for req in value.get("requests", []):
        if req.get("kind") == "input":
            answers[req["tool_call_id"]] = _ask_input(req, auto_approve)
            continue
        body = json.dumps(req["args"], indent=2, ensure_ascii=False)
        console.print(
            Panel(
                f"[bold]{req['tool']}[/]  risk=[yellow]{req.get('risk')}[/]  ({req.get('reason')})"
                f"\n{body}",
                title="Approval required",
                border_style="yellow",
            )
        )
        if auto_approve:
            answers[req["tool_call_id"]] = {"decision": "approve"}
            console.print("[dim]auto-approved[/]")
            continue
        options = "[y]es / [s]ession / [n]o" if req.get("approval") == "ask" else "[y]es / [n]o"
        choice = console.input(f"Approve? {options} > ").strip().lower()
        if choice.startswith("s") and req.get("approval") == "ask":
            answers[req["tool_call_id"]] = {"decision": "approve_session"}
        elif choice.startswith("y"):
            answers[req["tool_call_id"]] = {"decision": "approve"}
        else:
            reason = console.input("Reason (optional) > ").strip()
            answers[req["tool_call_id"]] = {"decision": "reject", "message": reason}
    return answers


def _ask_input(req: dict[str, Any], auto_approve: bool) -> dict[str, Any]:
    """The server's own confirmation request: show its message and choices. Never answered
    automatically (--yes declines), since the server asks the person, not the agent."""
    inputs: dict[str, Any] = {}
    for prompt in req.get("prompts", []):
        console.print(
            Panel(prompt["message"], title=f"{req.get('server')} asks", border_style="yellow")
        )
        props = (prompt.get("schema") or {}).get("properties") or {}
        field = next(iter(props.items()), None) if len(props) == 1 else None
        values = list(field[1].get("enum") or []) if field else []
        labels = list(field[1].get("enumNames") or values) if field else []
        choices = list(zip(values, labels, strict=False))
        if auto_approve or prompt.get("mode") != "form" or not choices or field is None:
            console.print("[dim]declined (answer it in the web app)[/]")
            inputs[prompt["key"]] = {"action": "decline"}
            continue
        for i, (_, label) in enumerate(choices, 1):
            console.print(f"  {i}. {label}")
        pick = console.input("Choice number (empty = decline) > ").strip()
        if pick.isdigit() and 1 <= int(pick) <= len(choices):
            value = choices[int(pick) - 1][0]
            inputs[prompt["key"]] = {"action": "accept", "content": {field[0]: value}}
        else:
            inputs[prompt["key"]] = {"action": "decline"}
    return {"decision": "approve", "inputs": inputs}


def _short(value: Any, limit: int = 100) -> str:
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


if __name__ == "__main__":
    main()


async def _eval_selection(settings: Any, only: list[str] | None) -> None:
    from nexus.evals import check_selection

    results = await check_selection(settings, only)
    table = Table(title="tool selection · first model call")
    for col in ("task", "pass", "tools", "missing servers", "shown (failures only)"):
        table.add_column(col, overflow="fold")
    for r in results:
        table.add_row(
            r["task"],
            "✅" if r["passed"] else "❌",
            str(len(r["shown"])),
            ", ".join(r["missing"]),
            "" if r["passed"] else ", ".join(r["shown"]),
        )
    console.print(table)
    passed = sum(r["passed"] for r in results)
    console.print(f"[bold]{passed}/{len(results)} selections include the needed servers[/]")
    if passed < len(results):
        raise SystemExit(1)


async def _eval(args: argparse.Namespace) -> None:
    from nexus.db.migrations import migrate
    from nexus.db.pool import create_pool
    from nexus.eval_score import EVAL_MODEL
    from nexus.eval_store import EvalBusyError, EvalStore
    from nexus.evals import TASKS, run_evals
    from nexus.llm.factory import create_chat_model

    settings = _setup()
    overrides: dict[str, Any] = {
        "memory_enabled": False,  # evals must not depend on memories
        "llm_provider": "ollama",
        "llm_model": EVAL_MODEL,
        "llm_warmup": True,
        "private_model": "",  # the model being tested answers everything
    }
    if args.planner:
        overrides["agent_planner"] = args.planner
    if args.reflect is not None:
        overrides["agent_reflect"] = args.reflect
    if args.model:
        from nexus.llm.catalog import parse_model_id

        overrides["llm_provider"], overrides["llm_model"] = parse_model_id(args.model)
    settings = settings.model_copy(update=overrides)
    only = args.only.split(",") if args.only else None
    if unknown := set(only or ()) - {t.name for t in TASKS}:
        raise SystemExit(f"unknown tasks: {', '.join(sorted(unknown))}")
    if args.selection:
        await _eval_selection(settings, only)
        return
    judge_model = create_chat_model(settings, provider="ollama", model=EVAL_MODEL, temperature=0)
    names = [t.name for t in TASKS if not only or t.name in only]
    # Experiments (another model, planner or reflection setting) stay out of the history.
    if args.model or args.planner or args.reflect is not None:
        results = await run_evals(settings, only, args.repeat, judge_model=judge_model)
    else:
        pool = create_pool(settings.database_url, max_size=3)
        await pool.open()
        try:
            store = EvalStore(pool)
            if not (run_id := args.run_id):
                await migrate(pool)
                run_id = await store.start(
                    model=EVAL_MODEL,
                    source="cli",
                    tasks=names,
                    repeat=args.repeat,
                    full=len(names) == len(TASKS),
                )
            results = await _recorded_eval(store, run_id, settings, only, args.repeat, judge_model)
        except EvalBusyError as exc:
            raise SystemExit(f"{exc}; stop it on the admin page or wait") from exc
        finally:
            await pool.close()
    _print_eval(args, settings, results, full=len(names) == len(TASKS))


async def _recorded_eval(
    store: Any, run_id: str, settings: Any, only: list[str] | None, repeat: int, judge_model: Any
) -> list[dict[str, Any]]:
    from nexus.eval_score import summarize
    from nexus.evals import TASKS, Progress, run_evals

    class Saved(Progress):
        async def phase(self, text: str) -> None:
            await store.phase(run_id, text)

        async def result(self, result: dict[str, Any]) -> None:
            await store.add(run_id, result)

        async def judged(self, result: dict[str, Any]) -> None:
            await store.judged(run_id, result)

    loaded = await _loaded_models(settings.ollama_base_url)
    await store.setup(run_id, await _eval_setup(settings))
    try:
        async with store.watching(run_id):
            results = await run_evals(
                settings, only, repeat, judge_model=judge_model, progress=Saved()
            )
        full = not only or len(set(only)) == len(TASKS)
        await store.finish(run_id, "completed", summarize(results, full=full))
        return results
    except asyncio.CancelledError:
        await store.finish(run_id, "stopped", error="stopped by the user")
        raise SystemExit("eval stopped") from None
    except Exception as exc:
        await store.finish(run_id, "failed", error=f"{type(exc).__name__}: {exc}"[:500])
        raise
    finally:
        await _unload_models(settings.ollama_base_url, keep=loaded)


async def _eval_setup(settings: Any) -> dict[str, Any]:
    """What a run's scores depend on, so that two runs can be compared."""
    import platform
    import subprocess

    import httpx

    from nexus import __version__
    from nexus.config import REPO_ROOT

    def git(*args: str) -> str:
        cmd = ["git", "-C", str(REPO_ROOT), *args]
        done = subprocess.run(cmd, capture_output=True, text=True, check=False)  # noqa: S603
        return done.stdout.strip()

    model: dict[str, Any] = {}
    ollama = None
    with contextlib.suppress(httpx.HTTPError, KeyError, ValueError, StopIteration):
        async with httpx.AsyncClient(timeout=5, base_url=settings.ollama_base_url) as client:
            ollama = (await client.get("/api/version")).json()["version"]
            tags = (await client.get("/api/tags")).json()["models"]
            model = next(m for m in tags if m["name"] == settings.llm_model)
    return {
        "commit": await asyncio.to_thread(git, "rev-parse", "--short", "HEAD"),
        "uncommitted_changes": bool(await asyncio.to_thread(git, "status", "--porcelain")),
        "hugo": __version__,
        "ollama": ollama,
        "model_digest": str(model.get("digest", ""))[:12],
        "quantization": (model.get("details") or {}).get("quantization_level"),
        "context_tokens": settings.ollama_num_ctx,
        "temperature": settings.llm_temperature,
        "embedding_model": settings.embedding_model,
        "planner": settings.agent_planner,
        "self_check": settings.agent_reflect,
        "machine": f"{platform.system()} {platform.release()} {platform.machine()}",
    }


async def _loaded_models(base_url: str) -> set[str]:
    import httpx

    try:
        async with httpx.AsyncClient(timeout=5) as client:
            return {m["name"] for m in (await client.get(f"{base_url}/api/ps")).json()["models"]}
    except (httpx.HTTPError, KeyError, ValueError):
        return set()


async def _unload_models(base_url: str, keep: set[str]) -> None:
    """Free the memory of the models the eval loaded; those in use before it stay."""
    import httpx

    async with httpx.AsyncClient(timeout=10) as client:
        for name in await _loaded_models(base_url) - keep:
            with contextlib.suppress(httpx.HTTPError):
                await client.post(f"{base_url}/api/generate", json={"model": name, "keep_alive": 0})


def _print_eval(
    args: argparse.Namespace, settings: Any, results: list[dict[str, Any]], *, full: bool
) -> None:
    from nexus.eval_score import summarize

    table = Table(
        title=f"evals · planner={settings.agent_planner} reflect={settings.agent_reflect} "
        f"model={settings.llm_provider}:{settings.llm_model}"
    )
    for col in ("task", "run", "pass", "steps", "tools", "errors", "sec", "failures"):
        table.add_column(col, overflow="fold")
    for r in results:
        table.add_row(
            r["task"],
            str(r["run"]),
            "✅" if r["passed"] else "❌",
            str(r["steps"]),
            str(r["tool_calls"]),
            str(r["tool_errors"]),
            str(r["seconds"]),
            "; ".join(r["failures"])[:120],
        )
    console.print(table)
    passed = sum(r["passed"] for r in results)
    secs = sum(r["seconds"] for r in results)
    console.print(f"[bold]{passed}/{len(results)} passed[/] · {secs:.0f}s total")
    summary = summarize(results, full=full)
    scores = Table(title="scores")
    for col in ("metric", "weight", "score", "required", "tasks"):
        scores.add_column(col)
    for m in summary["metrics"]:
        scores.add_row(
            m["name"],
            f"{m['weight']}%",
            "not measured" if m["score"] is None else f"{m['score']:.1%}",
            f"{m['required']:.0%}",
            str(m["tasks"]),
        )
    console.print(scores)
    if summary["overall"] is not None:
        verdict = f" · {summary['verdict']}" if summary["verdict"] else " · partial run"
        console.print(f"[bold]overall {summary['overall']:.1%}{verdict}[/]")
    if args.json:
        Path(args.json).write_text(json.dumps(results, indent=2, default=str))
