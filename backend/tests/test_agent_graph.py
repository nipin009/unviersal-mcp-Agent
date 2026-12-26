from __future__ import annotations

import uuid
from dataclasses import replace
from typing import Any

import pytest
from fakes import FakeHub, ScriptedModel, call
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command
from nexus.agent.graph import AgentConfig, build_agent, is_empty_reply
from nexus.security.policy import PolicyEngine


def make(script: list[AIMessage], max_steps: int = 10) -> tuple[Any, FakeHub, dict[str, Any]]:
    hub = FakeHub()
    agent = build_agent(
        ScriptedModel(script=script, seen=[]),
        hub,  # type: ignore[arg-type]
        PolicyEngine(),
        AgentConfig(max_steps=max_steps),
        checkpointer=InMemorySaver(),
    )
    return agent, hub, {"configurable": {"thread_id": str(uuid.uuid4())}}


def turn(text: str) -> dict[str, Any]:
    return {"messages": [{"role": "user", "content": text}], "steps": 0}


def tool_msgs(state: dict[str, Any]) -> list[ToolMessage]:
    return [m for m in state["messages"] if isinstance(m, ToolMessage)]


async def test_read_tool_runs_without_approval() -> None:
    agent, hub, cfg = make(
        [
            AIMessage("", tool_calls=[call("demo__lookup", {"q": "x"}, "c1")]),
            AIMessage("answer"),
        ]
    )
    out = await agent.ainvoke(turn("go"), cfg)
    assert hub.calls == [("demo__lookup", {"q": "x"})]
    assert out["messages"][-1].content == "answer"
    assert "__interrupt__" not in out


async def test_write_tool_interrupts_then_approve() -> None:
    agent, hub, cfg = make(
        [
            AIMessage("", tool_calls=[call("demo__save", {"q": "x"}, "c1")]),
            AIMessage("saved"),
        ]
    )
    out = await agent.ainvoke(turn("save it"), cfg)
    req = out["__interrupt__"][0].value["requests"][0]
    assert req["tool"] == "demo__save" and req["risk"] == "write" and req["approval"] == "ask"
    assert hub.calls == []  # nothing executed before approval
    out = await agent.ainvoke(Command(resume={"c1": {"decision": "approve"}}), cfg)
    assert hub.calls == [("demo__save", {"q": "x"})]
    assert out["messages"][-1].content == "saved"


async def test_reject_returns_error_to_model_and_skips_call() -> None:
    agent, hub, cfg = make(
        [
            AIMessage("", tool_calls=[call("demo__wipe", {}, "c1")]),
            AIMessage("ok, not wiping"),
        ]
    )
    await agent.ainvoke(turn("wipe"), cfg)
    out = await agent.ainvoke(Command(resume={"c1": {"decision": "reject", "message": "no"}}), cfg)
    assert hub.calls == []
    msg = tool_msgs(out)[-1]
    assert msg.status == "error" and "rejected" in str(msg.content)


async def test_edit_replaces_arguments() -> None:
    agent, hub, cfg = make(
        [
            AIMessage("", tool_calls=[call("demo__save", {"q": "typo"}, "c1")]),
            AIMessage("done"),
        ]
    )
    await agent.ainvoke(turn("save"), cfg)
    await agent.ainvoke(Command(resume={"c1": {"decision": "edit", "args": {"q": "fixed"}}}), cfg)
    assert hub.calls == [("demo__save", {"q": "fixed"})]


async def test_session_approval_is_remembered_for_ask_tools() -> None:
    agent, hub, cfg = make(
        [
            AIMessage("", tool_calls=[call("demo__save", {"q": "1"}, "c1")]),
            AIMessage("one"),
            AIMessage("", tool_calls=[call("demo__save", {"q": "2"}, "c2")]),
            AIMessage("two"),
        ]
    )
    await agent.ainvoke(turn("first"), cfg)
    await agent.ainvoke(Command(resume={"c1": {"decision": "approve_session"}}), cfg)
    out = await agent.ainvoke(turn("second"), cfg)
    assert "__interrupt__" not in out
    assert [a["q"] for _, a in hub.calls] == ["1", "2"]


async def test_write_alongside_read_is_deferred() -> None:
    """A write requested in the same step as a read would use data the model hasn't seen."""
    agent, hub, cfg = make(
        [
            AIMessage(
                "",
                tool_calls=[call("demo__lookup", {"q": "r"}, "c1"), call("demo__wipe", {}, "c2")],
            ),
            AIMessage("done"),
        ]
    )
    out = await agent.ainvoke(turn("both"), cfg)
    assert "__interrupt__" not in out  # nothing to approve: the write was not attempted
    assert hub.calls == [("demo__lookup", {"q": "r"})]
    deferred = next(m for m in tool_msgs(out) if m.tool_call_id == "c2")
    assert deferred.status == "error" and "Wait for those results" in str(deferred.content)


async def test_batch_of_writes_runs_only_after_approval() -> None:
    agent, hub, cfg = make(
        [
            AIMessage(
                "",
                tool_calls=[call("demo__save", {"v": 1}, "c1"), call("demo__wipe", {}, "c2")],
            ),
            AIMessage("done"),
        ]
    )
    out = await agent.ainvoke(turn("both"), cfg)
    assert len(out["__interrupt__"][0].value["requests"]) == 2
    assert hub.calls == []  # nothing runs before the decision, so a re-run never duplicates
    await agent.ainvoke(
        Command(resume={"c1": {"decision": "approve"}, "c2": {"decision": "reject"}}), cfg
    )
    assert hub.calls == [("demo__save", {"v": 1})]


async def test_unknown_tool_reported_to_model() -> None:
    agent, _hub, cfg = make(
        [
            AIMessage("", tool_calls=[call("nope__tool", {}, "c1")]),
            AIMessage("sorry"),
        ]
    )
    out = await agent.ainvoke(turn("x"), cfg)
    assert "Unknown tool" in str(tool_msgs(out)[0].content)


@pytest.mark.parametrize("written", ["demo:lookup", "demo.lookup", "demo/lookup"])
async def test_misspelled_tool_name_is_corrected(written: str) -> None:
    script = [AIMessage("", tool_calls=[call(written, {"q": "x"}, "c1")]), AIMessage("done")]
    agent, hub, cfg = make(script)
    out = await agent.ainvoke(turn("x"), cfg)
    assert hub.calls == [("demo__lookup", {"q": "x"})]
    assert tool_msgs(out)[0].name == "demo__lookup"  # the privacy checks go by this name


async def test_duplicate_call_guard() -> None:
    same = {"q": "same"}
    agent, hub, cfg = make(
        [AIMessage("", tool_calls=[call("demo__lookup", same, f"c{i}")]) for i in range(4)]
        + [AIMessage("stop")]
    )
    out = await agent.ainvoke(turn("loop"), cfg)
    assert len(hub.calls) == 2
    assert "already made this exact call" in str(tool_msgs(out)[-1].content)


async def test_step_limit_closes_open_tool_calls() -> None:
    agent, _hub, cfg = make(
        [
            AIMessage("", tool_calls=[call("demo__lookup", {"q": str(i)}, f"c{i}")])
            for i in range(10)
        ],
        max_steps=3,
    )
    out = await agent.ainvoke(turn("forever"), cfg)
    last_ai = out["messages"][-1]
    assert isinstance(last_ai, AIMessage) and "stopped after 3 steps" in str(last_ai.content)
    ids = {c["id"] for m in out["messages"] if isinstance(m, AIMessage) for c in m.tool_calls}
    assert ids == {m.tool_call_id for m in tool_msgs(out)}  # every call answered


async def test_empty_reply_is_retried_and_removed() -> None:
    agent, _hub, cfg = make([AIMessage("", id="empty-1"), AIMessage("The answer is 7.")])
    out = await agent.ainvoke(turn("what is it?"), cfg)
    ais = [m for m in out["messages"] if isinstance(m, AIMessage)]
    assert [str(m.content) for m in ais] == ["The answer is 7."]  # blank reply dropped


async def test_persistent_empty_reply_gives_an_explanation() -> None:
    agent, _hub, cfg = make([AIMessage("", id=f"e{i}") for i in range(3)])
    out = await agent.ainvoke(turn("what is it?"), cfg)
    ais = [m for m in out["messages"] if isinstance(m, AIMessage)]
    assert len(ais) == 1 and "empty or broken" in str(ais[0].content)


async def test_leftover_brackets_are_not_an_answer() -> None:
    # Gemini, after a tool result cut in the middle of its JSON
    agent, _hub, cfg = make([AIMessage("]\n}", id="b1"), AIMessage("You have two documents.")])
    out = await agent.ainvoke(turn("name the google docs I have"), cfg)
    ais = [m for m in out["messages"] if isinstance(m, AIMessage)]
    assert [str(m.content) for m in ais] == ["You have two documents."]


async def test_reply_the_provider_calls_malformed_is_retried_then_explained() -> None:
    broken = {"finish_reason": "MALFORMED_FUNCTION_CALL"}
    script = [AIMessage("print(x", id=f"m{i}", response_metadata=dict(broken)) for i in range(3)]
    agent, _hub, cfg = make([script[0], AIMessage("All good.")])
    out = await agent.ainvoke(turn("hi"), cfg)
    assert [str(m.content) for m in out["messages"] if isinstance(m, AIMessage)] == ["All good."]

    agent, _hub, cfg = make(script)
    out = await agent.ainvoke(turn("hi"), cfg)
    ais = [m for m in out["messages"] if isinstance(m, AIMessage)]
    assert len(ais) == 1 and "couldn't produce an answer" in str(ais[0].content)


def test_real_short_answers_are_not_broken() -> None:
    for text in ("7", "Yes.", "👍", "[1]", "{x}", "-5", "नमस्ते"):
        assert not is_empty_reply(AIMessage(text))
    for text in ("", " \n", "]}", "```\n```", '"}]'):
        assert is_empty_reply(AIMessage(text))


# ------------------------------------------------- server-side confirmation (form elicitation)


async def test_server_confirmation_pauses_then_repeats_call_with_answer() -> None:
    agent, hub, cfg = make(
        [
            AIMessage(
                "",
                tool_calls=[
                    call("demo__lookup", {"q": "mail"}, "c1"),
                    call("demo__lookup", {"q": "other"}, "c2"),
                ],
            ),
            AIMessage("here are your emails"),
        ]
    )
    hub.asks["demo__lookup"] = 1  # the first call needs the user's confirmation
    out = await agent.ainvoke(turn("show my emails"), cfg)
    [req] = out["__interrupt__"][0].value["requests"]
    assert req["kind"] == "input" and req["tool_call_id"] in ("c1", "c2")
    [prompt] = req["prompts"]
    assert prompt["key"] == "approval_choice" and prompt["mode"] == "form"
    assert "external items" in prompt["message"]
    assert prompt["schema"]["properties"]["approval_choice"]["enumNames"][1] == (
        "Always allow this tool"
    )
    assert len(hub.calls) == 1  # the other call already ran, and is not repeated on resume

    answer = {"action": "accept", "content": {"approval_choice": "ALLOW_ONCE"}}
    out = await agent.ainvoke(
        Command(
            resume={
                req["tool_call_id"]: {"decision": "approve", "inputs": {"approval_choice": answer}}
            }
        ),
        cfg,
    )
    assert len(hub.calls) == 2
    [(name, answers, state)] = hub.answers
    assert name == "demo__lookup" and state == "state-0"
    assert answers["approval_choice"] == answer
    assert {m.tool_call_id for m in tool_msgs(out)} == {"c1", "c2"}
    assert out["messages"][-1].content == "here are your emails"
    assert not out.get("pending_inputs")


async def test_server_confirmation_rejected_declines() -> None:
    agent, hub, cfg = make(
        [AIMessage("", tool_calls=[call("demo__lookup", {"q": "mail"}, "c1")]), AIMessage("ok")]
    )
    hub.asks["demo__lookup"] = 1
    await agent.ainvoke(turn("show my emails"), cfg)
    out = await agent.ainvoke(Command(resume={"c1": {"decision": "reject"}}), cfg)
    [(_, answers, _)] = hub.answers
    assert answers == {"approval_choice": {"action": "decline"}}
    assert out["messages"][-1].content == "ok"


async def test_server_asks_again_pauses_again() -> None:
    agent, hub, cfg = make(
        [AIMessage("", tool_calls=[call("demo__lookup", {"q": "mail"}, "c1")]), AIMessage("ok")]
    )
    hub.asks["demo__lookup"] = 2
    await agent.ainvoke(turn("show my emails"), cfg)
    yes = {
        "decision": "approve",
        "inputs": {
            "approval_choice": {"action": "accept", "content": {"approval_choice": "ALLOW_ONCE"}}
        },
    }
    out = await agent.ainvoke(Command(resume={"c1": yes}), cfg)
    assert out["__interrupt__"][0].value["requests"][0]["kind"] == "input"
    assert hub.calls == []
    out = await agent.ainvoke(Command(resume={"c1": yes}), cfg)
    assert hub.calls == [("demo__lookup", {"q": "mail"})]
    assert [s for _, _, s in hub.answers] == ["state-0", "state-1"]
    assert out["messages"][-1].content == "ok"


async def test_tools_blocked_by_policy_are_not_offered() -> None:
    from nexus.security.policy import PolicyConfig, Rule

    model = ScriptedModel(script=[AIMessage("hi")], seen=[])
    agent = build_agent(
        model,
        FakeHub(),  # type: ignore[arg-type]
        PolicyEngine(PolicyConfig(rules=[Rule(server="demo", tool="wipe", approval="deny")])),
        AgentConfig(),
        checkpointer=InMemorySaver(),
    )
    await agent.ainvoke(turn("hello"), {"configurable": {"thread_id": "t"}})
    assert model.bound and "demo__wipe" not in model.bound[-1]
    assert "demo__lookup" in model.bound[-1]


async def test_user_messages_reach_the_model_line_ended() -> None:
    """Ollama's Qwen3 template appends " /no_think" to the last user message."""
    cfg = {"configurable": {"thread_id": "line-ended"}}
    scripted = ScriptedModel(script=[AIMessage("ok")], seen=[])
    agent = build_agent(
        scripted,
        FakeHub(),  # type: ignore[arg-type]
        PolicyEngine(),
        AgentConfig(),
        checkpointer=InMemorySaver(),
    )
    await agent.ainvoke(turn("issues in my repo jevjarvis"), cfg)
    sent = [m for m in scripted.seen[0] if m.type == "human"]
    assert sent and all(str(m.content).endswith("\n") for m in sent)
    # a message that ends like a sentence is sent unchanged
    from nexus.agent.graph import _line_ended

    asked = HumanMessage("Which categories sold most?")
    assert _line_ended([asked])[0].content == "Which categories sold most?"
    state = await agent.aget_state(cfg)
    assert state.values["messages"][0].content == "issues in my repo jevjarvis"  # stored as typed


def test_reports_not_offered_for_text_files() -> None:
    from nexus.agent.graph import unwanted_servers

    assert unwanted_servers("write a short report to the file eval/products.md") == {"reports"}
    assert unwanted_servers("Save it as a Markdown summary") == {"reports"}
    assert unwanted_servers("Chart the totals per region from eval/sales.csv") == set()
    assert unwanted_servers("Turn notes.md into a PDF report") == set()
    assert unwanted_servers("Plot sales.csv and describe it in summary.md") == set()
    assert unwanted_servers("make a Word document summarising the meeting") == set()


def test_laptop_files_not_offered_for_uploaded_files() -> None:
    from nexus.agent.graph import unwanted_servers

    assert unwanted_servers("In my uploaded handbook, what is the meal allowance?") == {"laptop"}
    assert unwanted_servers("what does the attached PDF say about refunds?") == {"laptop"}
    assert unwanted_servers("find my car insurance PDF on my laptop") == {"filesystem"}


def test_workspace_files_not_offered_for_the_users_folders() -> None:
    from nexus.agent.graph import unwanted_servers

    assert unwanted_servers("how many folders we have on desktop") == {"filesystem"}
    assert unwanted_servers("list my Downloads folder") == {"filesystem"}
    assert unwanted_servers("copy the invoice from my downloads into the workspace") == set()
    assert unwanted_servers("list the files in the workspace") == set()


def test_requests_about_the_users_computer_see_the_laptop_tools() -> None:
    from nexus.agent.graph import wants_laptop_files

    assert wants_laptop_files("search my downloads for the acme invoice from march")
    assert wants_laptop_files("is there a resume on my laptop?")
    assert wants_laptop_files("find the tax PDF in my Documents")
    assert wants_laptop_files("how many folders we have on desktop")
    assert wants_laptop_files("what is in the Desktop folder?")
    assert not wants_laptop_files("install the desktop app")


def test_requests_to_change_a_file_are_for_the_users_computer() -> None:
    from nexus.agent.graph import unwanted_servers, wants_laptop_files

    for request in [
        "create a file called todo.txt on my desktop",
        "add milk to ~/Documents/list.txt",
        "change the port in config.yaml to 9000",
        "edit the file notes.md and fix the typos",
    ]:
        assert wants_laptop_files(request), request
        assert "filesystem" in unwanted_servers(request)
    for request in [
        "write a report to the file eval/products.md in my workspace",
        "update the README file in my github repo",
        "update my calendar event tomorrow",
        "open https://example.com/Users/x",
    ]:
        assert "filesystem" not in unwanted_servers(request), request


def test_a_follow_up_is_judged_by_what_it_means() -> None:
    from nexus.agent.graph import in_full, unwanted_servers

    asked = "can you do what I asked for now, creating a folder and all"
    meaning = "Create a folder named NIP on the Desktop with a text file in it"
    assert "filesystem" not in unwanted_servers(in_full(asked, ""))
    assert "filesystem" in unwanted_servers(in_full(asked, meaning))
    assert in_full("save it in my workspace", meaning) == "save it in my workspace"


def test_laptop_writing_is_not_offered_for_the_workspace() -> None:
    from nexus.agent.graph import LAPTOP_WRITE_TOOLS, unwanted_tools

    assert (
        unwanted_tools("write a report to eval/products.md in my workspace") == LAPTOP_WRITE_TOOLS
    )
    assert not unwanted_tools("copy notes.txt from the workspace to my desktop")
    assert not unwanted_tools("create a file on my desktop")


def test_every_change_to_the_users_files_is_asked_for() -> None:
    from mcp.types import ToolAnnotations
    from nexus.config import REPO_ROOT
    from nexus.mcp.hub import ToolSpec
    from nexus.security.policy import Approval

    policy = PolicyEngine.from_file(REPO_ROOT / "config" / "policy.yaml")

    def approval(name: str) -> Approval:
        note = ToolAnnotations(read_only_hint=True)  # the rule decides, not what a tool claims
        spec = ToolSpec("laptop", name, f"laptop__{name}", "", {}, note)
        return policy.decide(spec).approval

    assert approval("read_file") == Approval.AUTO
    for name in ("create_file", "create_folder", "edit_file", "a_later_tool"):
        assert approval(name) == Approval.ALWAYS


def test_requests_to_find_a_file_see_the_laptop_tools() -> None:
    from nexus.agent.graph import unwanted_servers, wants_laptop_files

    assert wants_laptop_files("where is the docker-compose file of Jarvis project?")
    assert wants_laptop_files("do I have any notebook files?")
    assert wants_laptop_files("find the file named main.ipynb")
    assert wants_laptop_files("where did I save my resume")
    assert wants_laptop_files("look for invoices from march")
    assert wants_laptop_files("where did I keep the Docker installer?")
    assert wants_laptop_files("where do I keep my tax stuff")
    assert not wants_laptop_files("Find the research paper 'Attention Is All You Need'")
    assert not wants_laptop_files("find the budget spreadsheet in my Google Drive")
    assert not wants_laptop_files("search my email for the invoice pdf")
    assert not wants_laptop_files("find the README file in the nexus github repo")
    assert not wants_laptop_files("what time is it in Tokyo?")
    assert unwanted_servers("find the file named main.ipynb") == {"filesystem"}
    assert not wants_laptop_files("search the web for laptop reviews")
    assert not wants_laptop_files("In my uploaded handbook, find the travel policy")


async def test_document_writer_not_offered_for_a_markdown_file() -> None:
    from fakes import _spec
    from mcp.types import ToolAnnotations
    from nexus.agent.tool_selection import ToolSelector

    hub = FakeHub()
    ann = ToolAnnotations(read_only_hint=False, destructive_hint=False)
    extra = [_spec("reports", "write_document", ann), _spec("filesystem", "write_file", ann)]
    extra += [_spec("filler", f"tool_{i}", ann) for i in range(10)]
    hub._tools.update({s.qualified_name: s for s in extra})
    model = ScriptedModel(script=[AIMessage("ok"), AIMessage("ok")], seen=[])
    agent = build_agent(
        model,
        hub,  # type: ignore[arg-type]
        PolicyEngine(),
        AgentConfig(),
        checkpointer=InMemorySaver(),
        selector=ToolSelector(embeddings=None, top_k=4, threshold=5),
    )
    await agent.ainvoke(
        turn("write document report to the file notes/report.md"),
        {"configurable": {"thread_id": str(uuid.uuid4())}},
    )
    assert "reports__write_document" not in model.bound[-1]
    assert "filesystem__write_file" in model.bound[-1]

    await agent.ainvoke(
        turn("write document report as a PDF"), {"configurable": {"thread_id": str(uuid.uuid4())}}
    )
    assert "reports__write_document" in model.bound[-1]


async def test_a_question_about_uploaded_files_sees_the_documents_tools() -> None:
    from fakes import _spec
    from mcp.types import ToolAnnotations
    from nexus.agent.tool_selection import ToolSelector

    hub = FakeHub()
    ann = ToolAnnotations(read_only_hint=True)
    extra = [_spec("documents", "search", ann), _spec("documents", "read_pages", ann)]
    extra += [_spec("filler", f"meal_allowance_{i}", ann) for i in range(10)]
    hub._tools.update({s.qualified_name: s for s in extra})
    model = ScriptedModel(script=[AIMessage("ok")], seen=[])
    agent = build_agent(
        model,
        hub,  # type: ignore[arg-type]
        PolicyEngine(),
        AgentConfig(),
        checkpointer=InMemorySaver(),
        selector=ToolSelector(embeddings=None, top_k=4, threshold=5),
    )
    await agent.ainvoke(
        turn("In my uploaded handbook, what is the meal allowance?"),
        {"configurable": {"thread_id": str(uuid.uuid4())}},
    )
    assert {"documents__search", "documents__read_pages"} <= set(model.bound[-1])


async def test_answer_about_the_world_from_memory_is_replaced_by_a_lookup() -> None:
    agent, hub, cfg = make(
        [
            AIMessage("The capital of Australia is Canberra."),  # from memory
            AIMessage("fact"),  # the check: a question about the world
            AIMessage("", tool_calls=[call("demo__lookup", {"q": "capital of australia"}, "c1")]),
            AIMessage("Canberra (source: lookup)."),
        ]
    )
    hub.fallback = {"demo__lookup"}  # type: ignore[attr-defined]
    out = await agent.ainvoke(turn("capital of australia"), cfg)
    answers = [m.content for m in out["messages"] if isinstance(m, AIMessage) and m.content]
    assert answers == ["Canberra (source: lookup)."]  # the answer from memory is gone
    assert [m.name for m in tool_msgs(out)] == ["demo__lookup"]


async def test_conversation_is_not_sent_to_a_lookup() -> None:
    agent, hub, cfg = make([AIMessage("You're welcome!"), AIMessage("chat")])
    hub.fallback = {"demo__lookup"}  # type: ignore[attr-defined]
    out = await agent.ainvoke(turn("thanks!"), cfg)
    assert out["messages"][-1].content == "You're welcome!"
    assert tool_msgs(out) == []
    # without lookup tools in view there is nothing to check
    agent, _, cfg = make([AIMessage("You're welcome!")])
    out = await agent.ainvoke(turn("thanks!"), cfg)
    assert out["messages"][-1].content == "You're welcome!"


def test_a_place_must_come_from_the_conversation() -> None:
    from nexus.agent.graph import unnamed_place

    asked = {"messages": [HumanMessage("weather tomorrow")]}
    assert unnamed_place({"location": "Mumbai", "days": 1}, asked)
    assert unnamed_place({"location": "your location"}, asked)
    named = {"messages": [HumanMessage("weather in pune tomorrow")]}
    assert unnamed_place({"location": "Pune, India"}, named) is None
    remembered = {"messages": [HumanMessage("weather tomorrow")], "memories": ["Lives in Pune"]}
    assert unnamed_place({"location": "Pune"}, remembered) is None
    found = {
        "messages": [
            HumanMessage("directions to the nearest pharmacy"),
            ToolMessage("Apollo Pharmacy, FC Road", tool_call_id="1"),
        ]
    }
    assert unnamed_place({"destination": "Apollo Pharmacy, FC Road"}, found) is None
    assert unnamed_place({"query": "Mumbai"}, asked) is None  # not a place argument
    assert unnamed_place({"location": "18.52, 73.85"}, asked) is None  # coordinates


CALENDAR = {"properties": {"summary": {}, "startTime": {}, "endTime": {}, "timeZone": {}}}


def test_calendar_times_in_utc_are_sent_back_to_the_model() -> None:
    from nexus.agent.graph import utc_times

    def check(args: dict[str, Any], said: str = "meeting tomorrow at 4 PM") -> str | None:
        return utc_times(args, CALENDAR, "Asia/Kolkata", {"messages": [HumanMessage(said)]})

    note = check({"startTime": "2026-12-27T16:00:00Z", "endTime": "2026-12-27T16:30:00Z"})
    assert note and "Asia/Kolkata" in note
    assert check({"startTime": "2026-12-27T16:00:00+00:00"})
    assert check({"startTime": "2026-12-27T16:00:00", "endTime": "2026-12-27T16:30:00.000Z"})
    assert check({"start": {"dateTime": "2026-12-27T16:00:00"}})  # not this tool's arguments
    # UTC as the zone: only when the user said so, and still without the Z
    in_utc = {"startTime": "2026-12-27T16:00:00", "timeZone": "UTC"}
    assert check(in_utc)
    assert check(in_utc, "meeting tomorrow at 16:00 UTC") is None
    # right as they are
    assert check({"startTime": "2026-12-27T16:00:00", "endTime": "2026-12-27T16:30:00"}) is None
    assert check({"startTime": "2026-12-27T16:00:00", "timeZone": "Asia/Kolkata"}) is None
    assert check({"startTime": "2026-12-27T16:00:00", "timeZone": "Europe/London"}) is None
    assert check({"startTime": "2026-12-27T16:00:00+05:30"}) is None
    assert check({"summary": "a new title"}) is None
    # other tools may take UTC times
    anything = {"messages": [HumanMessage("x")]}
    other = {"properties": {"startTime": {}}}
    assert utc_times({"startTime": "2026-12-27T16:00:00Z"}, other, "Asia/Kolkata", anything) is None


async def test_a_meeting_is_never_offered_at_the_wrong_hour() -> None:
    """In India, 4 PM became 16:00Z, which is 21:30 there: the card must show 16:00 local."""
    utc = {
        "summary": "Review",
        "start": {"dateTime": "2026-12-27T16:00:00Z"},
        "end": {"dateTime": "2026-12-27T16:30:00Z"},
    }
    local = {
        "summary": "Review",
        "startTime": "2026-12-27T16:00:00",
        "endTime": "2026-12-27T16:30:00",
    }
    agent, hub, cfg = make(
        [
            AIMessage("", tool_calls=[call("demo__save", utc, "c1")]),
            AIMessage("", tool_calls=[call("demo__save", local, "c2")]),
            AIMessage("Scheduled."),
        ]
    )
    hub._tools["demo__save"] = replace(hub._tools["demo__save"], input_schema=CALENDAR)
    out = await agent.ainvoke(turn("schedule a review tomorrow at 4 PM"), cfg)
    assert "must be local" in tool_msgs(out)[0].content
    (request,) = out["__interrupt__"][0].value["requests"]
    assert request["tool_call_id"] == "c2" and request["args"] == local
    assert hub.calls == []
    await agent.ainvoke(Command(resume={"c2": {"decision": "approve"}}), cfg)
    assert hub.calls == [("demo__save", local)]


async def test_a_guessed_place_is_not_looked_up() -> None:
    agent, hub, cfg = make(
        [
            AIMessage("", tool_calls=[call("demo__lookup", {"location": "Mumbai"}, "c1")]),
            AIMessage("Which city should I check?"),
        ]
    )
    out = await agent.ainvoke(turn("weather tomorrow"), cfg)
    assert hub.calls == []
    assert "ask which location" in str(tool_msgs(out)[0].content)
    assert out["messages"][-1].content == "Which city should I check?"
