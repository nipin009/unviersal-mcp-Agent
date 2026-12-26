from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest
from nexus.config import Settings
from nexus.db.migrations import migrate
from nexus.db.pool import create_pool
from nexus.eval_score import CATEGORIES, METRICS, needs, score_task, speed, summarize
from nexus.eval_store import EvalBusyError, EvalStore
from nexus.evals import TASKS, _evidence


def scored(task: str, passed: bool = True, **kw: Any) -> dict[str, float]:
    tags = next(t.tags for t in TASKS if t.name == task)
    base: dict[str, Any] = {
        "crashed": False,
        "tools": [],
        "shown": [],
        "tool_errors": 0,
        "seconds": 10.0,
    }
    return score_task(task, tags, passed=passed, **{**base, **kw})


def row(task: str, scores: dict[str, float], passed: bool = True) -> dict[str, Any]:
    return {
        "task": task,
        "scores": scores,
        "passed": passed,
        "seconds": 10.0,
        "tool_calls": 2,
        "tool_errors": 1,
    }


def test_weights_and_categories_are_complete() -> None:
    assert sum(m.weight for m in METRICS) == 100
    listed = [t for tasks in CATEGORIES.values() for t in tasks]
    assert sorted(listed) == sorted(t.name for t in TASKS)


def test_needs_are_servers() -> None:
    import yaml
    from nexus.config import REPO_ROOT

    config = yaml.safe_load((REPO_ROOT / "config/mcp_servers.yaml").read_text())
    servers = set(config["servers"]) | {"documents", "schedules"}
    for t in TASKS:
        assert {s for g in needs(t.name, t.tags) for s in g} <= servers, t.name


def test_task_scores() -> None:
    s = scored(
        "status_note",
        passed=False,
        tools=["postgres__execute_sql", "postgres__execute_sql"],
        shown=["postgres__execute_sql", "nexus-core__save_note"],
        tool_errors=1,
        seconds=55,
    )
    assert s == {
        "correctness": 0.0,
        "speed": 0.5,
        "tool_choice": 0.5,  # never called nexus-core
        "retrieval": 1.0,
        "reliability": 0.5,
    }
    # either server may do it
    assert scored("calc_interest", tools=["analysis__run_python"])["tool_choice"] == 1
    # asking back: no tool expected, so no tool metrics
    assert scored("asks_place") == {"understanding": 1.0, "speed": 1.0}
    assert scored("weather", passed=False, crashed=True)["speed"] == 0
    assert (speed(5), speed(90), speed(500)) == (1, 0, 0)


def test_summary_weights_verdict_and_missing_metrics() -> None:
    perfect = {m.key: 1.0 for m in METRICS}
    good = summarize([row("weather", perfect)], full=True)
    assert good["overall"] == 1 and good["verdict"] == "pass"
    # one metric under its minimum fails the run even when the overall score is high
    slow = summarize([row("weather", {**perfect, "speed": 0.5})], full=True)
    assert slow["overall"] == 0.95 and slow["verdict"] == "fail"
    # unmeasured: its weight goes to the others, and a full run can't pass without it
    partial = {k: v for k, v in perfect.items() if k != "groundedness"}
    assert summarize([row("weather", partial)], full=True)["verdict"] == "fail"
    some = summarize([row("weather", {"correctness": 0.0, "speed": 1.0}, False)], full=False)
    assert some["overall"] == 0.25 and some["verdict"] is None
    assert some["categories"] == [
        {"name": "Live data", "passed": 0, "total": 1, "seconds_p50": 10.0}
    ]
    assert summarize([], full=False)["overall"] is None


def test_performance_and_pass_range() -> None:
    timed = {**row("weather", {}), "timing": {"gen_ms": 2000, "output_tokens": 80, "llm_calls": 3}}
    old = {**row("currency", {}), "seconds": 30.0}  # from before timings were saved
    summary = summarize([timed, old], full=False)
    perf = summary["performance"]
    assert (perf["p50_s"], perf["max_s"], perf["tool_errors"]) == (20.0, 30.0, 2)
    assert perf["model"]["tokens_per_s"] == 40 and perf["model"]["llm_calls"] == 3
    assert summarize([old], full=False)["performance"]["model"] is None
    low, high = summary["pass_range"]
    assert 0.3 < low < 0.4 and high == 1.0  # 2 of 2 proves little


async def test_judges_ask_one_question_per_metric() -> None:
    from types import SimpleNamespace

    from nexus.eval_score import RUBRICS, Rating, judge_quality

    asked: list[str] = []

    async def reply(prompt: str) -> Rating:
        asked.append(prompt)
        return Rating(reason="r", rating="medium")

    model: Any = SimpleNamespace(
        with_structured_output=lambda schema: SimpleNamespace(ainvoke=reply)
    )
    for metric in RUBRICS:
        assert await judge_quality(model, metric, "why?", "because") == (0.5, "r")
    assert all("why?" in p and "because" in p for p in asked) and len(set(asked)) == 3
    judged = {m.key for m in METRICS if "judge" in m.method}
    assert judged == {*RUBRICS, "groundedness"} and all(
        m.judge_check for m in METRICS if m.key in judged
    )


def test_evidence_pairs_calls_with_results() -> None:
    from langchain_core.messages import AIMessage, ToolMessage

    call = {"name": "a__b", "args": {"q": "é"}, "id": "1"}
    messages = [AIMessage("", tool_calls=[call]), ToolMessage("42", tool_call_id="1", name="a__b")]
    assert _evidence(messages) == ['a__b {"q": "é"}\n-> success: 42']


@pytest.mark.integration
async def test_store(test_settings: Settings) -> None:
    pool = create_pool(test_settings.database_url)
    await pool.open()
    try:
        await migrate(pool)
        store = EvalStore(pool)
        start: dict[str, Any] = {
            "model": "qwen3:8b",
            "source": "cli",
            "tasks": ["weather"],
            "repeat": 1,
            "full": False,
        }
        first = await store.start(**start)
        with pytest.raises(EvalBusyError):
            await store.start(**start)
        result = {
            **row("weather", {"speed": 1.0}),
            "run": 1,
            "request": "?",
            "failures": [],
            "steps": 1,
            "tool_calls": 1,
            "tool_errors": 0,
            "answer": "a\x00b",
            "trace": ["CALL \x00"],
            "reasons": {},
            "timing": {"gen_ms": 1000, "output_tokens": 40},
        }
        await store.add(first, result)
        await store.judged(first, {**result, "reasons": {"tone": "ok"}, "scores": {"tone": 1}})
        saved = (await store.results(first))[0]
        assert saved["answer"] == "ab" and saved["scores"] == {"tone": 1}
        assert saved["reasons"] == {"tone": "ok"} and saved["timing"]["gen_ms"] == 1000
        await store.setup(first, {"commit": "abc"})
        assert await store.full_run_before(first) is None and await store.trend() == []

        # a stop request cancels the work
        assert await store.request_stop(first)
        with pytest.raises(asyncio.CancelledError):
            async with store.watching(first):
                await asyncio.sleep(10)
        asyncio.current_task().uncancel()  # type: ignore[union-attr]
        await store.finish(first, "stopped")
        assert not await store.request_stop(first)

        # a run that no longer reports frees the slot
        dead = await store.start(**start)
        async with pool.connection() as conn:
            await conn.execute(
                "UPDATE eval_runs SET heartbeat_at = now() - interval '5 minutes' WHERE id = %s",
                (dead,),
            )
        third = await store.start(**start)
        await store.finish(third, "completed", summarize([result], full=False))
        whole = await store.start(**{**start, "full": True})
        await store.finish(whole, "completed", summarize([result], full=True))
        [point] = await store.trend()  # only the full run
        assert point["id"] == whole and point["scores"]["speed"] == 1
        runs = {str(r["id"]): r for r in await store.runs()}
        assert runs[dead]["status"] == "interrupted"
        assert runs[third]["summary"]["passed"] == 1
        assert runs[first]["done"] == 1 and runs[first]["planned"] == 1
    finally:
        await pool.close()


@pytest.mark.integration
def test_reset_without_a_notes_table(test_settings: Settings, tmp_path: Path) -> None:
    from nexus.evals import _reset_side_effects

    # a new database: nexus-core hasn't saved a note yet
    _reset_side_effects(test_settings.model_copy(update={"workspace_dir": tmp_path}))


@pytest.mark.integration
async def test_routes_are_admin_only(
    test_settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    from nexus.api import eval_routes
    from nexus.security.auth import create_user
    from test_api import login, running_app

    launched: list[list[str]] = []
    monkeypatch.setattr(eval_routes, "launch", lambda settings, args: launched.append(args))

    async def no_blocker(request: Any) -> None:
        return None

    monkeypatch.setattr(eval_routes, "_blocker", no_blocker)
    async with running_app(test_settings, []) as (client, _):
        pool = create_pool(test_settings.database_url)
        await pool.open()
        await create_user(pool, "evals-guest@test.local", "a long enough password")
        await pool.close()
        guest = await login(client, "evals-guest@test.local", "a long enough password")
        assert (await client.get("/evals", headers=guest)).status_code == 403
        assert (await client.post("/evals/runs", headers=guest, json={})).status_code == 403
        assert not launched

        h = await login(client)
        r = await client.post("/evals/runs", headers=h, json={"category": "Planning"})
        assert r.status_code == 202, r.text
        run = r.json()["id"]
        assert launched[0][:3] == ["eval", "--run-id", run]
        assert launched[0][-1] == "schedule,reminder"
        assert (await client.post("/evals/runs", headers=h, json={})).status_code == 409
        page = (await client.get("/evals", headers=h)).json()
        assert page["model"] == "qwen3:8b" and page["runs"][0]["planned"] == 2
        assert (await client.get(f"/evals/runs/{run}", headers=h)).json()["results"] == []
        assert (await client.post(f"/evals/runs/{run}/stop", headers=h)).status_code == 202
        await_finish = create_pool(test_settings.database_url)
        await await_finish.open()
        await EvalStore(await_finish).finish(run, "stopped")
        await await_finish.close()
