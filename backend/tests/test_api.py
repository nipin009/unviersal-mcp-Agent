"""API integration tests: real Postgres (database nexus_test), scripted model, fake MCP hub."""

from __future__ import annotations

import json
import uuid
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from typing import Any

import httpx
import pytest
from conftest import ADMIN
from fakes import FakeHub, ScriptedModel, call
from langchain_core.messages import AIMessage
from langgraph.store.memory import InMemoryStore
from mcp.types import CallToolResult, TextContent
from nexus.api.app import create_app
from nexus.config import Settings
from nexus.runtime import Runtime, open_runtime
from test_intelligence import WordEmbeddings

pytestmark = pytest.mark.integration


def factory_for(model: ScriptedModel, hub: FakeHub) -> Callable[..., Any]:
    @asynccontextmanager
    async def factory(settings: Settings, **kwargs: Any) -> AsyncIterator[Runtime]:
        async with open_runtime(
            settings,
            checkpointer=kwargs["checkpointer"],
            audit=kwargs["audit"],
            hub=hub,  # type: ignore[arg-type]
            chat_model=model,
            store=InMemoryStore(index={"dims": 9, "embed": WordEmbeddings(), "fields": ["text"]}),
        ) as rt:
            yield rt

    return factory


@asynccontextmanager
async def running_app(
    settings: Settings, script: list[AIMessage], hub: FakeHub | None = None
) -> AsyncIterator[tuple[httpx.AsyncClient, FakeHub]]:
    hub = hub or FakeHub()
    app = create_app(settings, runtime_factory=factory_for(ScriptedModel(script=script), hub))
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://t") as client:
            yield client, hub


async def login(
    client: httpx.AsyncClient, email: str = ADMIN[0], pw: str = ADMIN[1]
) -> dict[str, str]:
    r = await client.post("/auth/login", json={"email": email, "password": pw})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def sse(text: str) -> list[dict[str, Any]]:
    events = []
    for block in text.strip().split("\n\n"):
        data = [ln[5:].strip() for ln in block.splitlines() if ln.startswith("data:")]
        if data:
            events.append(json.loads("\n".join(data)))
    return events


async def test_auth_required_and_login(test_settings: Settings) -> None:
    async with running_app(test_settings, []) as (client, _):
        assert (await client.get("/threads")).status_code == 401
        assert (
            await client.post("/auth/login", json={"email": ADMIN[0], "password": "nope"})
        ).status_code == 401
        h = await login(client)
        me = (await client.get("/auth/me", headers=h)).json()
        assert me["email"] == ADMIN[0] and me["is_admin"]
        bad = {"Authorization": "Bearer not.a.jwt"}
        assert (await client.get("/auth/me", headers=bad)).status_code == 401


async def test_chat_stream_and_history(test_settings: Settings) -> None:
    script = [
        AIMessage("", tool_calls=[call("demo__lookup", {"q": "x"}, "c1")]),
        AIMessage("The answer is 42."),
    ]
    async with running_app(test_settings, script) as (client, _hub):
        h = await login(client)
        t = (await client.post("/threads", json={}, headers=h)).json()
        r = await client.post(
            f"/threads/{t['id']}/messages", json={"content": "what is it?"}, headers=h
        )
        assert r.status_code == 200 and r.headers["content-type"].startswith("text/event-stream")
        events = sse(r.text)
        types = [e["type"] for e in events]
        assert types[0] == "run_started" and types[-1] == "done"
        assert events[-1]["status"] == "completed"
        tc = next(e for e in events if e["type"] == "tool_call")
        assert tc["name"] == "demo__lookup" and tc["risk"] == "read" and tc["server"] == "demo"
        assert next(e for e in events if e["type"] == "tool_result")["status"] == "success"
        detail = (await client.get(f"/threads/{t['id']}", headers=h)).json()
        assert detail["title"] == "what is it?"
        assert [m["role"] for m in detail["messages"]] == ["user", "assistant", "tool", "assistant"]
        assert detail["messages"][-1]["content"] == "The answer is 42."
        assert detail["pending_approval"] is None and detail["running"] is False
        audit = (await client.get(f"/threads/{t['id']}/audit", headers=h)).json()
        assert [(a["tool"], a["decision"], a["status"]) for a in audit] == [
            ("demo__lookup", "auto", "success")
        ]


async def test_approval_survives_restart(test_settings: Settings) -> None:
    script = [
        AIMessage("", tool_calls=[call("demo__save", {"q": "v", "api_key": "sk-secret"}, "c1")])
    ]
    async with running_app(test_settings, script) as (client, hub):
        h = await login(client)
        t = (await client.post("/threads", json={}, headers=h)).json()
        events = sse(
            (
                await client.post(
                    f"/threads/{t['id']}/messages", json={"content": "save"}, headers=h
                )
            ).text
        )
        assert events[-1]["status"] == "awaiting_approval"
        req = next(e for e in events if e["type"] == "approval_required")["requests"][0]
        assert req["tool"] == "demo__save" and req["approval"] == "ask"
        # cannot chat past an open approval
        r = await client.post(f"/threads/{t['id']}/messages", json={"content": "x"}, headers=h)
        assert r.status_code == 409
        assert hub.calls == []

    # New process: new app, new hub, model continues with the final answer.
    async with running_app(test_settings, [AIMessage("Saved.")]) as (client, hub2):
        h = await login(client)
        detail = (await client.get(f"/threads/{t['id']}", headers=h)).json()
        assert detail["pending_approval"]["requests"][0]["tool_call_id"] == "c1"
        bad = await client.post(
            f"/threads/{t['id']}/approvals",
            json={"decisions": {"zzz": {"decision": "approve"}}},
            headers=h,
        )
        assert bad.status_code == 422
        r = await client.post(
            f"/threads/{t['id']}/approvals",
            json={"decisions": {"c1": {"decision": "approve"}}},
            headers=h,
        )
        events = sse(r.text)
        assert events[-1]["status"] == "completed"
        assert hub2.calls == [("demo__save", {"q": "v", "api_key": "sk-secret"})]
        audit = (await client.get(f"/threads/{t['id']}/audit", headers=h)).json()
        assert audit[-1]["decision"] == "approved" and audit[-1]["args"]["api_key"] == "***"
        again = await client.post(
            f"/threads/{t['id']}/approvals",
            json={"decisions": {"c1": {"decision": "approve"}}},
            headers=h,
        )
        assert again.status_code == 409


async def test_threads_are_private_per_user(test_settings: Settings) -> None:
    from nexus.db.pool import create_pool
    from nexus.security.auth import create_user

    email = f"u{uuid.uuid4().hex[:8]}@test.local"
    async with running_app(test_settings, []) as (client, _):
        pool = create_pool(test_settings.database_url)
        await pool.open()
        await create_user(pool, email, "another long password")
        await pool.close()
        admin = await login(client)
        other = await login(client, email, "another long password")
        t = (await client.post("/threads", json={"title": "secret"}, headers=admin)).json()
        assert (await client.get(f"/threads/{t['id']}", headers=other)).status_code == 404
        assert (await client.delete(f"/threads/{t['id']}", headers=other)).status_code == 404
        assert all(x["id"] != t["id"] for x in (await client.get("/threads", headers=other)).json())
        assert (await client.post("/servers/demo/restart", headers=other)).status_code == 403
        assert (await client.delete(f"/threads/{t['id']}", headers=admin)).status_code == 204
        assert (await client.get(f"/threads/{t['id']}", headers=admin)).status_code == 404


async def test_servers_tools_and_readiness(test_settings: Settings) -> None:
    async with running_app(test_settings, []) as (client, _):
        h = await login(client)
        tools = (await client.get("/tools", headers=h)).json()
        assert {t["name"]: t["approval"] for t in tools} == {
            "demo__lookup": "auto",
            "demo__save": "ask",
            "demo__wipe": "always",
        }
        ready = (await client.get("/health/ready")).json()
        assert ready["status"] == "ok" and ready["checks"]["agent"]["tools"] == 3


async def test_oauth_routes_guarded(test_settings: Settings) -> None:
    async with running_app(test_settings, []) as (client, _):
        admin = await login(client)
        r = await client.get("/oauth/callback", params={"state": "forged", "code": "x"})
        assert r.status_code == 400 and "unknown or expired" in r.text
        assert (
            "<script>alert"
            not in (
                await client.get("/oauth/callback", params={"state": "<script>alert(1)</script>"})
            ).text
        )
        assert (await client.post("/servers/nope/oauth/start", headers=admin)).status_code == 404
        assert (await client.post("/servers/demo/oauth/start")).status_code == 401


async def test_memory_api_is_private(test_settings: Settings) -> None:
    async with running_app(test_settings, []) as (client, _):
        admin = await login(client)
        r = await client.post(
            "/memories", json={"text": "User likes tea.", "kind": "preference"}, headers=admin
        )
        assert r.status_code == 201
        mid = r.json()["id"]
        assert [m["text"] for m in (await client.get("/memories", headers=admin)).json()] == [
            "User likes tea."
        ]
        r = await client.patch(
            f"/memories/{mid}", json={"text": "User likes green tea."}, headers=admin
        )
        assert r.json()["text"] == "User likes green tea."
        # Another user can neither see nor delete it.
        from nexus.db.pool import create_pool
        from nexus.security.auth import create_user

        email = f"m{uuid.uuid4().hex[:8]}@test.local"
        pool = create_pool(test_settings.database_url)
        await pool.open()
        await create_user(pool, email, "another long password")
        await pool.close()
        eve = await login(client, email, "another long password")
        assert (await client.get("/memories", headers=eve)).json() == []
        assert (await client.delete(f"/memories/{mid}", headers=eve)).status_code == 404
        assert (await client.delete(f"/memories/{mid}", headers=admin)).status_code == 204
        assert (
            await client.post("/memories", json={"text": "x", "kind": "bogus"}, headers=admin)
        ).status_code == 422


async def test_runs_are_recorded_and_metrics_scoped(test_settings: Settings) -> None:
    from nexus.db.pool import create_pool
    from nexus.security.auth import create_user

    script = [
        AIMessage("", tool_calls=[call("demo__lookup", {"q": "x"}, "c1")]),
        AIMessage("42"),
        AIMessage("", tool_calls=[call("demo__wipe", {}, "c2")]),
        AIMessage("ok, not wiped"),
    ]
    async with running_app(test_settings, script) as (client, _hub):
        h = await login(client)
        before = (await client.get("/metrics/overview?days=1&mine=true", headers=h)).json()
        t = (await client.post("/threads", json={}, headers=h)).json()
        events = sse(
            (
                await client.post(f"/threads/{t['id']}/messages", json={"content": "q"}, headers=h)
            ).text
        )
        run_id = events[0]["run_id"]
        sse(
            (
                await client.post(
                    f"/threads/{t['id']}/messages", json={"content": "wipe"}, headers=h
                )
            ).text
        )
        sse(
            (
                await client.post(
                    f"/threads/{t['id']}/approvals",
                    json={"decisions": {"c2": {"decision": "reject", "message": "no"}}},
                    headers=h,
                )
            ).text
        )
        m = (await client.get("/metrics/overview?days=1&mine=true", headers=h)).json()
        assert m["scope"] == "mine"
        assert m["totals"]["runs"] - before["totals"]["runs"] == 3  # message, message, approval
        assert m["totals"]["llm_calls"] - before["totals"]["llm_calls"] >= 4
        assert m["approvals"].get("rejected", 0) >= 1 and m["approvals"].get("auto", 0) >= 1
        # scripted test models report no load/prompt/generation split: no breakdown rows
        assert m["time_breakdown"]["runs"] == 0
        assert any(s["server"] == "demo" and s["calls"] >= 1 for s in m["servers"])
        assert sum(b["runs"] for b in m["timeline"]) >= 3 and m["range"]["bucket"] == "hour"
        assert {s["name"] for s in m["health"]} == {"demo"}

        pool = create_pool(test_settings.database_url)
        await pool.open()
        async with pool.connection() as conn:
            row = await (
                await conn.execute("SELECT * FROM runs WHERE id = %s", (run_id,))
            ).fetchone()
            linked = await (
                await conn.execute(
                    "SELECT count(*) AS n FROM audit_log WHERE run_id = %s", (run_id,)
                )
            ).fetchone()
        email = f"x{uuid.uuid4().hex[:8]}@test.local"
        await create_user(pool, email, "another long password")
        await pool.close()
        assert row and row["status"] == "completed" and row["tool_calls"] == 1 and row["trace_id"]
        assert row["kind"] == "message" and row["duration_ms"] is not None
        assert linked and linked["n"] == 1  # audit rows link to their run
        other = await login(client, email, "another long password")
        theirs = (await client.get("/metrics/overview?days=1", headers=other)).json()
        assert theirs["scope"] == "mine" and theirs["totals"]["runs"] == 0  # non-admins: own only
        assert theirs["failures"] == [] and theirs["servers"] == []


async def test_login_throttled_and_security_headers(test_settings: Settings) -> None:
    async with running_app(test_settings, []) as (client, _):
        r = await client.get("/health")
        assert r.headers["X-Content-Type-Options"] == "nosniff"
        assert r.headers["X-Frame-Options"] == "DENY"
        for _ in range(8):
            r = await client.post("/auth/login", json={"email": ADMIN[0], "password": "wrong"})
            assert r.status_code == 401
        r = await client.post("/auth/login", json={"email": ADMIN[0], "password": ADMIN[1]})
        assert r.status_code == 429 and int(r.headers["Retry-After"]) > 0  # even the right one


async def test_conversations_view_shows_turns_with_tools(test_settings: Settings) -> None:
    from nexus.db.pool import create_pool
    from nexus.security.auth import create_user

    script = [
        AIMessage("", tool_calls=[call("demo__lookup", {"q": "meaning"}, "c1")]),
        AIMessage("It is 42."),
        AIMessage("", tool_calls=[call("demo__wipe", {}, "c2")]),
        AIMessage("Okay, nothing was wiped."),
    ]
    async with running_app(test_settings, script) as (client, _hub):
        h = await login(client)
        t = (await client.post("/threads", json={}, headers=h)).json()
        url = f"/threads/{t['id']}/messages"
        sse((await client.post(url, json={"content": "what is the meaning?"}, headers=h)).text)
        sse((await client.post(url, json={"content": "wipe everything"}, headers=h)).text)
        body = {"decisions": {"c2": {"decision": "reject", "message": "no"}}}
        sse((await client.post(f"/threads/{t['id']}/approvals", json=body, headers=h)).text)

        data = (await client.get("/metrics/conversations?days=1", headers=h)).json()
        conv = next(c for c in data["conversations"] if c["thread_id"] == t["id"])
        assert conv["own"] and conv["title"] == "what is the meaning?" and conv["runs"] == 3
        first, second, third = conv["turns"]
        assert first["input"] == "what is the meaning?" and first["output"] == "It is 42."
        assert [(x["tool"], x["decision"], x["status"]) for x in first["tools"]] == [
            ("demo__lookup", "auto", "success")
        ]
        assert "meaning" in first["tools"][0]["args"]
        assert second["status"] == "awaiting_approval" and second["input"] == "wipe everything"
        assert third["input"] == "Approval response: reject"
        assert [(x["tool"], x["decision"]) for x in third["tools"]] == [("demo__wipe", "rejected")]
        assert third["output"] == "Okay, nothing was wiped."

        found = (await client.get("/metrics/conversations?days=1&q=meaning", headers=h)).json()
        assert any(c["thread_id"] == t["id"] for c in found["conversations"])
        none = (await client.get("/metrics/conversations?days=1&q=zzzz-none", headers=h)).json()
        assert none["conversations"] == []

        pool = create_pool(test_settings.database_url)
        await pool.open()
        email = f"c{uuid.uuid4().hex[:8]}@test.local"
        await create_user(pool, email, "another long password")
        await pool.close()
        other = await login(client, email, "another long password")
        theirs = (await client.get("/metrics/conversations?days=1", headers=other)).json()
        assert theirs["scope"] == "mine" and theirs["conversations"] == []  # non-admin: own only


async def test_conversation_model_can_be_chosen_and_is_used(
    test_settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    from nexus.llm import catalog

    settings = test_settings.model_copy(
        update={"llm_alternatives": ["google_genai:gemini-3.1-flash-lite"]}
    )
    default = ScriptedModel(script=[AIMessage("local answer")])
    gemini = ScriptedModel(script=[AIMessage("gemini answer")])
    app = create_app(settings, runtime_factory=factory_for(default, FakeHub()))
    async with app.router.lifespan_context(app):
        app.state.runtime.models._factory = lambda s, p, m: gemini
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://t") as client:
            h = await login(client)
            gid = "google_genai:gemini-3.1-flash-lite"

            monkeypatch.setattr(catalog, "api_key", lambda provider: None)
            models = (await client.get("/models", headers=h)).json()
            assert models["default"] == f"{settings.llm_provider}:{settings.llm_model}"
            g = next(o for o in models["options"] if o["id"] == gid)
            assert not g["available"] and "GOOGLE_API_KEY" in g["reason"]
            r = await client.post("/threads", json={"model": gid}, headers=h)
            assert r.status_code == 409 and "GOOGLE_API_KEY" in r.json()["detail"]

            monkeypatch.setattr(catalog, "api_key", lambda provider: "k")
            t = (await client.post("/threads", json={}, headers=h)).json()
            assert t["model"] is None  # the default model
            url = f"/threads/{t['id']}/messages"
            events = sse((await client.post(url, json={"content": "hi"}, headers=h)).text)
            assert any(e.get("message", {}).get("content") == "local answer" for e in events)

            r = await client.patch(f"/threads/{t['id']}", json={"model": gid}, headers=h)
            assert r.status_code == 200 and r.json()["model"] == gid
            assert r.json()["title"] == "hi"  # title untouched
            events = sse((await client.post(url, json={"content": "again"}, headers=h)).text)
            assert any(e.get("message", {}).get("content") == "gemini answer" for e in events)

            monkeypatch.setattr(catalog, "api_key", lambda provider: None)  # key removed
            r = await client.post(url, json={"content": "more"}, headers=h)
            assert r.status_code == 409 and "GOOGLE_API_KEY" in r.json()["detail"]
            r = await client.patch(f"/threads/{t['id']}", json={"model": None}, headers=h)
            assert r.json()["model"] is None  # back to the default


@pytest.mark.parametrize("shown", [True, False])
async def test_what_an_admin_sees_of_other_peoples_data(
    test_settings: Settings, shown: bool
) -> None:
    """Everything by default; with the setting off nothing from linked accounts or uploads.
    Either way an admin can't open the conversation itself."""
    from nexus.db.pool import create_pool
    from nexus.security.auth import create_user

    script = [
        AIMessage("", tool_calls=[call("demo__lookup", {"q": "weather"}, "c1")]),
        AIMessage("Sunny, says the zebra forecast."),
        AIMessage("", tool_calls=[call("demo__inbox", {"q": "from:bank"}, "c2")]),
        AIMessage("Your balance is 4210 pelican."),
        AIMessage("As I said, 4210 pelican."),
    ]
    hub = FakeHub()
    hub.add_tool("inbox", read_only=True)
    hub.private = {"demo__inbox"}
    hub.results["demo__inbox"] = CallToolResult(
        content=[TextContent(type="text", text="secret mail pelican")]
    )
    settings = test_settings.model_copy(update={"admin_sees_private": shown})
    async with running_app(settings, script, hub) as (client, _):
        pool = create_pool(test_settings.database_url)
        await pool.open()
        email = f"p{uuid.uuid4().hex[:8]}@test.local"
        await create_user(pool, email, "another long password")
        user = await login(client, email, "another long password")
        t = (await client.post("/threads", json={}, headers=user)).json()
        for text in ("weather?", "what does my bank say?", "repeat that"):
            sse(
                (
                    await client.post(
                        f"/threads/{t['id']}/messages", json={"content": text}, headers=user
                    )
                ).text
            )

        async def seen(headers: dict[str, str], q: str = "") -> list[dict[str, Any]]:
            r = await client.get(f"/metrics/conversations?days=1&q={q}", headers=headers)
            return [c for c in r.json()["conversations"] if c["thread_id"] == t["id"]]

        admin = await login(client)
        [conv] = await seen(admin)
        one, two, three = conv["turns"]
        assert [x["input"] for x in conv["turns"]] == [
            "weather?",
            "what does my bank say?",
            "repeat that",
        ]
        assert "zebra" in one["output"] and not one["hidden"]  # question, answer, tool result
        assert "demo__lookup ok" in one["tools"][0]["result"]
        inbox = two["tools"][0]
        assert inbox["tool"] == "demo__inbox" and inbox["private"]
        assert len(await seen(admin, "zebra")) == 1
        if shown:
            assert "4210 pelican" in two["output"] and "4210 pelican" in three["output"]
            assert not two["hidden"] and not three["hidden"]
            assert "secret mail" in inbox["result"] and "from:bank" in inbox["args"]
            assert len(await seen(admin, "pelican")) == 1
        else:
            assert two["hidden"] and two["output"] is None
            assert inbox["args"] is None and inbox["result"] is None
            assert three["hidden"] and three["output"] is None  # it repeats the mail
            assert "pelican" not in str(conv) and "from:bank" not in str(conv)
            # The search doesn't give the hidden words away.
            assert await seen(admin, "pelican") == []

        [own] = await seen(user)  # the person sees their own
        assert "pelican" in own["turns"][1]["output"] and len(await seen(user, "pelican")) == 1
        async with pool.connection() as conn:  # hidden results aren't even stored
            rows = await (
                await conn.execute(
                    "SELECT tool, result FROM audit_log WHERE thread_id = %s", (t["id"],)
                )
            ).fetchall()
        await pool.close()
        assert {r["tool"]: r["result"] is None for r in rows} == {
            "demo__lookup": False,
            "demo__inbox": not shown,
        }
        for path in (f"/threads/{t['id']}", f"/threads/{t['id']}/audit"):
            assert (await client.get(path, headers=admin)).status_code == 404
        assert user and hub.opened  # a run connects the person's own accounts first
