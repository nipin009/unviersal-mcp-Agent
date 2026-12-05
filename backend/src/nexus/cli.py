"""`nexus` command line: serve the API, chat in the terminal, inspect MCP tools."""

from __future__ import annotations

import argparse
import asyncio
import json
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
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


def _setup() -> Any:
    from nexus.config import get_settings
    from nexus.observability.logging import configure_logging

    settings = get_settings()
    configure_logging("WARNING")
    return settings


@asynccontextmanager
async def _token_store(settings: Any) -> AsyncIterator[Any]:
    """Grants connected through the web UI, when the database is reachable."""
    from nexus.db.migrations import migrate
    from nexus.db.pool import create_pool
    from nexus.mcp.oauth import PostgresTokenStore

    pool = create_pool(settings.database_url)
    try:
        await pool.open(wait=True, timeout=5)
        await migrate(pool)
        yield PostgresTokenStore(pool, settings.secret_key.get_secret_value())
    except Exception as exc:
        console.print(f"[yellow]  ! OAuth tokens unavailable ({type(exc).__name__})[/]")
        yield None
    finally:
        await pool.close()


async def _tools() -> None:
    from nexus.runtime import open_runtime

    settings = _setup()
    async with _token_store(settings) as tokens, open_runtime(settings, token_store=tokens) as rt:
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
        for spec in rt.hub.list_tools():
            d = rt.policy.decide(spec)
            tools.add_row(spec.qualified_name, d.risk, d.approval, spec.description[:90])
        console.print(tools)


async def _chat(args: argparse.Namespace) -> None:
    from langgraph.checkpoint.memory import InMemorySaver

    from nexus.runtime import open_runtime

    settings = _setup()
    async with (
        _token_store(settings) as tokens,
        open_runtime(
            settings,
            checkpointer=InMemorySaver(),
            provider=args.provider,
            model=args.model,
            token_store=tokens,
        ) as rt,
    ):
        connected = [s for s in rt.hub.status() if s["state"] == "connected"]
        console.print(
            f"[bold]Nexus[/] · model [cyan]{args.provider or settings.llm_provider}:"
            f"{args.model or settings.llm_model}[/] · "
            f"{len(connected)} servers, {len(rt.hub.list_tools())} tools · /exit to quit"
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
            return
        inp = Command(resume=_ask_approval(interrupt_value, auto_approve))


def _ask_approval(value: dict[str, Any], auto_approve: bool) -> dict[str, Any]:
    answers: dict[str, Any] = {}
    for req in value.get("requests", []):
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


def _short(value: Any, limit: int = 100) -> str:
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


if __name__ == "__main__":
    main()
