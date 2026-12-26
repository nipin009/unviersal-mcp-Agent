"""Choosing the chat model per conversation: catalog, availability, routing."""

from __future__ import annotations

from typing import Any

import pytest
from fakes import FakeHub, ScriptedModel, call
from langchain_core.messages import AIMessage, HumanMessage
from langgraph.checkpoint.memory import InMemorySaver
from nexus.agent.graph import AgentConfig, build_agent
from nexus.config import Settings
from nexus.llm import catalog, factory
from nexus.llm.catalog import ModelRegistry, model_options, parse_model_id
from nexus.security.policy import PolicyEngine


def _settings(**kw: Any) -> Settings:
    return Settings(
        llm_provider="ollama",
        llm_model="qwen3:8b",
        llm_alternatives=["ollama:qwen3:8b", "google_genai:gemini-3.1-flash-lite", "bogus"],
        **kw,
    )


def test_parse_model_id_keeps_colons_in_the_model_name() -> None:
    assert parse_model_id("ollama:qwen3:8b") == ("ollama", "qwen3:8b")
    with pytest.raises(ValueError):
        parse_model_id("nope:model")
    with pytest.raises(ValueError):
        parse_model_id("ollama")


def test_gemini_is_offered_only_with_an_api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(factory, "api_key", lambda provider: None)
    monkeypatch.setattr(catalog, "api_key", lambda provider: None)
    opts = {o.id: o for o in model_options(_settings())}
    assert list(opts) == ["ollama:qwen3:8b", "google_genai:gemini-3.1-flash-lite"]  # bogus dropped
    local, gemini = opts["ollama:qwen3:8b"], opts["google_genai:gemini-3.1-flash-lite"]
    assert local.default and local.local and local.available
    assert not gemini.available and "GOOGLE_API_KEY" in (gemini.reason or "")
    registry = ModelRegistry(_settings(), ScriptedModel(script=[]))
    with pytest.raises(ValueError, match="GOOGLE_API_KEY"):
        registry.check("google_genai:gemini-3.1-flash-lite")
    with pytest.raises(ValueError, match="unknown"):
        registry.check("openai:gpt-x")
    assert registry.check(None) == registry.check("ollama:qwen3:8b") == "ollama:qwen3:8b"

    monkeypatch.setattr(catalog, "api_key", lambda provider: "k")
    assert registry.check("google_genai:gemini-3.1-flash-lite").startswith("google_genai:")


def test_gemini_model_is_built_with_the_key_and_default_temperature(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(factory, "api_key", lambda provider: "test-key")
    chat = factory.create_chat_model(
        _settings(), provider="google_genai", model="gemini-3.1-flash-lite"
    )
    assert type(chat).__name__ == "GeminiWithSpare"
    assert chat.google_api_key.get_secret_value() == "test-key"  # type: ignore[attr-defined]
    # A stalled request is retried once after the timeout instead of being waited on.
    assert chat.timeout == _settings().llm_timeout_s == 10.0  # type: ignore[attr-defined]
    assert chat.max_retries == 2  # type: ignore[attr-defined]  # attempts, i.e. one retry
    monkeypatch.setattr(factory, "api_key", lambda provider: None)
    with pytest.raises(factory.LLMConfigError, match="GOOGLE_API_KEY"):
        factory.create_chat_model(
            _settings(), provider="google_genai", model="gemini-3.1-flash-lite"
        )


async def test_each_run_uses_the_model_it_asks_for() -> None:
    local = ScriptedModel(script=[AIMessage("from local"), AIMessage("local again")])
    other = ScriptedModel(script=[AIMessage("from gemini")])
    registry = ModelRegistry(_settings(), local, factory=lambda s, p, m: other)
    agent = build_agent(
        local,
        FakeHub(),
        PolicyEngine(),
        checkpointer=InMemorySaver(),
        models=registry.get,  # type: ignore[arg-type]
    )
    cfg: dict[str, Any] = {"configurable": {"thread_id": "t1"}}
    out = await agent.ainvoke({"messages": [HumanMessage("hi")]}, cfg)
    assert out["messages"][-1].content == "from local"
    cfg["configurable"]["model"] = "google_genai:gemini-3.1-flash-lite"
    out = await agent.ainvoke({"messages": [HumanMessage("switch")]}, cfg)
    assert out["messages"][-1].content == "from gemini"
    # the switched-to model sees the whole conversation, including the other model's reply
    assert [str(m.content) for m in other.seen[0][1:]] == ["hi\n", "from local", "switch\n"]
    cfg["configurable"]["model"] = None
    out = await agent.ainvoke({"messages": [HumanMessage("back")]}, cfg)
    assert out["messages"][-1].content == "local again"


def test_ollama_calls_have_a_time_limit() -> None:
    chat = factory.create_chat_model(_settings(), provider="ollama", model="qwen3:8b")
    assert chat.client_kwargs == {"timeout": 180.0}  # type: ignore[attr-defined]


@pytest.mark.parametrize("private_model", ["ollama:local", None])
async def test_own_data_moves_a_conversation_to_the_private_model(
    private_model: str | None,
) -> None:
    hosted = ScriptedModel(
        script=[
            AIMessage("", tool_calls=[call("demo__lookup", {"q": "mail"}, "c1")]),
            AIMessage("hosted answer"),
            AIMessage("hosted again"),
        ]
    )
    local = ScriptedModel(script=[AIMessage("local answer"), AIMessage("local again")])
    hub = FakeHub()
    hub.private = {"demo__lookup"}
    agent = build_agent(
        hosted,
        hub,  # type: ignore[arg-type]
        PolicyEngine(),
        AgentConfig(private_model=private_model, understand=False, ground=False),
        checkpointer=InMemorySaver(),
        models=lambda name: local if name == "ollama:local" else hosted,
    )
    cfg: Any = {"configurable": {"thread_id": "t", "user_id": "u"}}
    first = await agent.ainvoke({"messages": [HumanMessage("my mail?")]}, cfg)
    second = await agent.ainvoke({"messages": [HumanMessage("and today?")]}, cfg)
    answers = [first["messages"][-1].content, second["messages"][-1].content]
    sent = [str(m.content) for seen in hosted.seen for m in seen]
    if private_model:
        assert answers == ["local answer", "local again"]
        assert not any("demo__lookup ok" in text for text in sent)
    else:
        assert answers == ["hosted answer", "hosted again"]


async def test_public_data_stays_with_the_chosen_model() -> None:
    hosted = ScriptedModel(
        script=[
            AIMessage("", tool_calls=[call("demo__lookup", {"q": "news"}, "c1")]),
            AIMessage("hosted answer"),
        ]
    )
    agent = build_agent(
        hosted,
        FakeHub(),  # type: ignore[arg-type]
        PolicyEngine(),
        AgentConfig(private_model="ollama:local", understand=False, ground=False),
        models=lambda name: ScriptedModel(script=[AIMessage("local answer")]),
    )
    out = await agent.ainvoke({"messages": [HumanMessage("news?")]})
    assert out["messages"][-1].content == "hosted answer"
