from __future__ import annotations

import json
import uuid
from datetime import date
from typing import Any

from fakes import FakeHub, ScriptedModel, call
from langchain_core.messages import AIMessage, ToolMessage
from langgraph.checkpoint.memory import InMemorySaver
from nexus.agent.graph import AgentConfig, build_agent
from nexus.agent.understand import Intent, dates_note, intent_note, parse_intent
from nexus.security.policy import PolicyEngine


def intent(**kw: object) -> AIMessage:
    data = {"kind": "fact", "meaning": "", "ambiguity": "none"}
    return AIMessage(json.dumps({**data, **kw}))


def make(script: list[AIMessage], **cfg: Any) -> tuple[Any, FakeHub, ScriptedModel, dict[str, Any]]:
    hub = FakeHub()
    hub.fallback = {"demo__lookup"}  # type: ignore[attr-defined]
    model = ScriptedModel(script=script, seen=[])
    agent = build_agent(
        model,
        hub,  # type: ignore[arg-type]
        PolicyEngine(),
        AgentConfig(understand=True, **cfg),
        checkpointer=InMemorySaver(),
    )
    return agent, hub, model, {"configurable": {"thread_id": str(uuid.uuid4())}}


def turn(text: str) -> dict[str, Any]:
    return {"messages": [{"role": "user", "content": text}], "steps": 0, "intent": None}


def test_parse_intent() -> None:
    got = parse_intent(
        'Sure: {"kind": "fact", "meaning": "Who leads the United States?", "ambiguity": '
        '"assume", "assumption": "us = United States", "question": ""}'
    )
    assert got == Intent("fact", "Who leads the United States?", "assume", "us = United States")
    short = parse_intent(
        '{"kind": "fact", "ambiguity": "assume", "meaning": "m", "note": "us = USA"}'
    )
    assert short == Intent("fact", "m", "assume", "us = USA")
    assert parse_intent("no json here") is None
    assert parse_intent('{"kind": "weird", "meaning": "x"}') is None  # unknown kind
    assert parse_intent('{"kind": "fact", "meaning": ""}') is None  # nothing understood
    # an assumption that is missing means there is none
    assert parse_intent('{"kind": "chat", "meaning": "hi", "ambiguity": "assume"}') == Intent(
        "chat", "hi"
    )


def test_missing_details_or_an_unclear_message_mean_a_question() -> None:
    meeting = parse_intent(
        '{"kind": "task", "changes": true, "meaning": "book a meeting with John",'
        ' "missing": "The date and time."}'
    )
    assert meeting is not None and meeting.needs_question()
    assert meeting.question == "Before I go ahead, could you tell me the date and time?"
    currency = parse_intent('{"kind": "task", "meaning": "convert", "missing": "Target currency."}')
    assert currency is not None
    assert currency.question == "Before I go ahead, could you tell me the target currency?"
    send = parse_intent(
        '{"kind": "task", "changes": true, "meaning": "send it",'
        ' "missing": "Which file should I send, and to whom?"}'
    )
    assert send is not None and send.question == "Which file should I send, and to whom?"
    # reading only, too: no answer built on a currency the model picked
    convert = parse_intent(
        '{"kind": "task", "changes": false, "meaning": "convert 100 US dollars",'
        ' "missing": "the target currency", "question": "Which currency should I convert to?"}'
    )
    assert convert is not None and convert.needs_question()
    assert convert.question == "Which currency should I convert to?"
    georgia = parse_intent(
        '{"kind": "fact", "ambiguity": "ask", "meaning": "population of Georgia",'
        ' "question": "The country or the US state?"}'
    )
    assert georgia is not None and georgia.needs_question() and georgia.ambiguity == "ask"
    # a shorthand with one obvious reading goes ahead and says it
    pm = parse_intent(
        '{"kind": "fact", "ambiguity": "assume", "meaning": "Who is the PM of India?",'
        ' "assumption": "pm = prime minister"}'
    )
    assert pm is not None and not pm.needs_question()
    # where the user's own file is: the search finds it
    resume = parse_intent(
        '{"kind": "task", "ambiguity": "ask", "meaning": "find the resume",'
        ' "missing": "The specific location or name of the resume file."}'
    )
    assert resume is not None and not resume.needs_question() and resume.ambiguity == "none"
    sent = parse_intent(  # unless it is about to be sent somewhere
        '{"kind": "task", "changes": true, "meaning": "send my resume",'
        ' "missing": "the name of the file and the recipient"}'
    )
    assert sent is not None and sent.needs_question()
    # nothing to ask without a question or a reason for one
    assert not Intent("task", "find my resume").needs_question()


def test_intent_note() -> None:
    assert intent_note(Intent("chat", "hi")) is None
    fact = intent_note(Intent("fact", "who leads the US", "assume", "us = United States"))
    assert fact is not None
    assert "Read as: us = United States" in fact and "web search" in fact
    assert "Start your answer with that reading" in fact


async def test_a_needed_question_is_asked_and_nothing_is_done() -> None:
    agent, hub, model, cfg = make(
        [
            intent(
                kind="task",
                changes=True,
                meaning="Send the file",
                ambiguity="ask",
                question="Which file?",
            )
        ]
    )
    out = await agent.ainvoke(turn("send it to him"), cfg)
    assert out["messages"][-1].content == "Which file?"
    assert hub.calls == []
    assert len(model.seen) == 1  # only the understanding call


async def test_an_unclear_question_that_only_reads_is_asked_about_too() -> None:
    """ "population of georgia": a fact, so normally searched first; unclear, so asked."""
    agent, hub, model, cfg = make(
        [
            intent(
                kind="fact",
                meaning="What is the population of Georgia?",
                ambiguity="ask",
                question="Do you mean the country Georgia or the US state?",
            )
        ]
    )
    out = await agent.ainvoke(turn("population of georgia"), cfg)
    assert out["messages"][-1].content == "Do you mean the country Georgia or the US state?"
    assert hub.calls == []  # no search on a guessed reading
    assert len(model.seen) == 1


async def test_a_fact_no_tool_covers_is_searched_first_for_its_meaning() -> None:
    """ "pm of us": the search runs before the model answers, on the meaning (not the words),
    and the answer is asked for right after the results."""
    from fakes import _spec
    from mcp.types import ToolAnnotations
    from nexus.agent.tool_selection import ToolSelector
    from nexus.agent.understand import ANSWER_NOTE

    hub = FakeHub()
    hub.fallback = {"demo__lookup"}  # type: ignore[attr-defined]
    clock = _spec("demo", "clock", ToolAnnotations(read_only_hint=True))
    hub._tools[clock.qualified_name] = clock
    model = ScriptedModel(
        script=[
            intent(meaning="Who is the President of the United States?"),
            AIMessage("The US has no Prime Minister; the President is X (example.org)."),
        ],
        seen=[],
    )
    agent = build_agent(
        model,
        hub,  # type: ignore[arg-type]
        PolicyEngine(),
        AgentConfig(understand=True),
        checkpointer=InMemorySaver(),
        selector=ToolSelector(embeddings=None, threshold=100, pinned=["demo__clock"]),
    )
    out = await agent.ainvoke(turn("pm of us"), {"configurable": {"thread_id": "t"}})
    assert hub.calls == [("demo__lookup", {"q": "Who is the President of the United States?"})]
    assert out["messages"][-1].content.startswith("The US has no Prime Minister")
    assert model.seen[-1][-1].content == ANSWER_NOTE  # last thing the model read


async def test_a_fact_a_specific_tool_covers_is_left_to_the_model() -> None:
    from nexus.agent.tool_selection import ToolSelector

    hub = FakeHub()
    hub.fallback = {"demo__lookup"}  # type: ignore[attr-defined]
    model = ScriptedModel(
        script=[
            intent(meaning="save the demo note"),  # demo__save matches by name
            AIMessage("Done."),
        ],
        seen=[],
    )
    agent = build_agent(
        model,
        hub,  # type: ignore[arg-type]
        PolicyEngine(),
        AgentConfig(understand=True, ground=False),
        checkpointer=InMemorySaver(),
        selector=ToolSelector(embeddings=None, threshold=100),
    )
    await agent.ainvoke(turn("save it"), {"configurable": {"thread_id": "t"}})
    assert hub.calls == []


async def test_the_meaning_is_what_tools_are_chosen_for() -> None:
    from fakes import _spec
    from mcp.types import ToolAnnotations
    from nexus.agent.tool_selection import ToolSelector

    hub = FakeHub()
    read = ToolAnnotations(read_only_hint=True)
    extra = [_spec("filler", f"tool_{i}", read) for i in range(10)]
    extra.append(_spec("web", "search", read))
    hub._tools.update({s.qualified_name: s for s in extra})
    model = ScriptedModel(
        script=[intent(kind="task", meaning="web search for the weather"), AIMessage("ok")],
        seen=[],
    )
    agent = build_agent(
        model,
        hub,  # type: ignore[arg-type]
        PolicyEngine(),
        AgentConfig(understand=True),
        checkpointer=InMemorySaver(),
        selector=ToolSelector(embeddings=None, top_k=2, threshold=5),
    )
    await agent.ainvoke(turn("and then?"), {"configurable": {"thread_id": "t"}})
    assert "web__search" in model.bound[-1]  # chosen for the meaning, not for "and then?"


async def test_an_unparsable_understanding_changes_nothing() -> None:
    agent, _hub, _model, cfg = make(
        [
            AIMessage("I think the user wants..."),
            AIMessage("", tool_calls=[call("demo__lookup", {"q": "x"}, "c1")]),
            AIMessage("done"),
        ]
    )
    out = await agent.ainvoke(turn("look up x"), cfg)
    assert out["messages"][-1].content == "done"
    assert [m.name for m in out["messages"] if isinstance(m, ToolMessage)] == ["demo__lookup"]


async def test_an_always_offered_tool_that_fits_the_meaning_is_enough() -> None:
    """ "what time is it in Tokyo?" answered with the clock is not sent on to a search."""
    from fakes import _spec
    from mcp.types import ToolAnnotations
    from nexus.agent.tool_selection import ToolSelector

    hub = FakeHub()
    hub.fallback = {"demo__lookup"}  # type: ignore[attr-defined]
    clock = _spec("demo", "clock", ToolAnnotations(read_only_hint=True))
    hub._tools[clock.qualified_name] = clock
    model = ScriptedModel(
        script=[
            intent(meaning="What is the current time on the clock in Tokyo?"),
            AIMessage("", tool_calls=[call("demo__clock", {"q": "Asia/Tokyo"}, "c0")]),
            AIMessage("It is 11 pm in Tokyo."),
        ],
        seen=[],
    )
    agent = build_agent(
        model,
        hub,  # type: ignore[arg-type]
        PolicyEngine(),
        AgentConfig(understand=True),
        checkpointer=InMemorySaver(),
        selector=ToolSelector(embeddings=None, threshold=100, pinned=["demo__clock"]),
    )
    out = await agent.ainvoke(turn("time in tokyo"), {"configurable": {"thread_id": "t"}})
    assert out["messages"][-1].content == "It is 11 pm in Tokyo."


async def test_a_task_missing_a_detail_is_asked_about() -> None:
    agent, hub, _model, cfg = make(
        [
            intent(
                kind="task",
                changes=True,  # type: ignore[arg-type]
                meaning="Book the meeting room for tomorrow",
                missing="which room",
                question="Which room should I book?",
            )
        ]
    )
    out = await agent.ainvoke(turn("book it for tomorrow"), cfg)
    assert out["messages"][-1].content == "Which room should I book?"
    assert hub.calls == []


def test_an_assumption_is_only_stated_for_facts() -> None:
    task = Intent("task", "total on the receipt", "assume", "the image is a receipt")
    assert intent_note(task) is None


def _flight(meaning: str, missing: str) -> Intent:
    intent = parse_intent(json.dumps({"kind": "task", "meaning": meaning, "missing": missing}))
    assert intent is not None
    return intent


def test_a_flight_search_with_route_and_day_is_not_questioned() -> None:
    route = "Find the cheapest flight from Delhi to Mumbai "
    # what qwen3:8b called missing
    for day, missing in [
        ("on 15 January", "Passenger details, return date, class preference, and budget"),
        ("on January 15", "Passenger details and return date if needed"),
        ("next Friday", "Specific date for next Friday"),
        ("on 24/01/2027", "Travel class or airline preference."),
    ]:
        assert not _flight(route + day, missing).needs_question()


def test_a_flight_search_still_asks_for_what_it_needs() -> None:
    assert _flight("Find flights to Dubai", "Departure city, travel dates").needs_question()
    assert _flight("Find flights from Delhi to Dubai", "Travel dates").needs_question()
    send = "Email Raj the flights from Delhi to Mumbai on 15 January"
    assert _flight(send, "Raj's email address").needs_question()
    assert _flight(send, "Travel class, Raj's email address").needs_question()
    assert _flight("Book a meeting with John on Friday", "The time").needs_question()


def test_dates_note() -> None:
    friday = date(2026, 12, 25)
    assert dates_note("flights next Friday", friday) == "# Dates\nNext Friday is 2027-01-01."
    assert dates_note("am I free this friday?", friday) == "# Dates\nThis Friday is 2026-12-25."
    note = dates_note("move it from next Tuesday to next Wednesday", friday)
    assert note == "# Dates\nNext Tuesday is 2026-12-29. Next Wednesday is 2026-12-30."
    assert dates_note("what did I do last Friday?", friday) is None
    assert dates_note("every Friday at 9", friday) is None


def test_dates_note_a_day_without_a_year() -> None:
    today = date(2026, 12, 25)
    note = "# Dates\n15 January is 2027-01-15."
    assert dates_note("cheapest flight Delhi to Mumbai on 15 January", today) == note
    assert dates_note("fly there on jan 15th", today) == note
    assert dates_note("flights on 30 December", today) is None  # this year: nothing to add
    assert dates_note("flights on 15 January 2028", today) is None
    assert dates_note("flights on 31 February", today) is None
    assert dates_note("what did I spend on 15 January?", today) is None  # looks back


def test_a_missing_account_is_not_asked_for() -> None:
    reply = '{"kind": "task", "meaning": "List my meetings tomorrow", "missing": "calendar access"}'
    intent = parse_intent(reply)
    assert intent is not None and not intent.needs_question()
