"""The Nexus agent graph (LangGraph).

    START → prepare → agent ──tool calls──► tools ──► agent …
                        │ └─step limit──► limit ──► END
                        └─no tool calls─► [nudge → agent] [reflect → agent | END] END

`prepare` runs once per user turn: recalls long-term memories and, for multi-step requests,
makes a short plan. `agent` sees a token-budgeted window of the conversation (older turns are
summarized). `nudge` handles "I'll do X" replies without a tool call; `reflect` checks a
tool-using answer for completeness and can send the agent back once.

`tools` consults the policy engine; calls that need human approval pause the graph with
`interrupt()` *before anything executes* (on resume the node re-runs from the top, so no side
effect is ever duplicated). Resume with `Command(resume={tool_call_id: {...}})`, see
`ApprovalResponse`.

A server can also ask the user to confirm a call itself (MCP form elicitation, e.g. Google
before releasing mail from other senders). `tools` then records the call in `pending_inputs`
and `ask_input` pauses on the server's question (same approval channel, items with
`kind: "input"`); on resume it calls the tool again with the answer. Nothing ran on the server
before the answer, and `ask_input` does nothing before its interrupt, so resuming is safe.
"""

from __future__ import annotations

import asyncio
import json
import re
import time
import uuid
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Any, Literal, NotRequired, TypedDict
from zoneinfo import ZoneInfo

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import (
    AIMessage,
    AnyMessage,
    BaseMessage,
    HumanMessage,
    RemoveMessage,
    SystemMessage,
    ToolCall,
    ToolMessage,
)
from langchain_core.runnables import RunnableConfig
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import Checkpointer, interrupt
from mcp.types import CallToolResult

from nexus.agent.context import (
    AT_KEY,
    ContextWindow,
    Prepared,
    current_turn,
    is_user_message,
    note,
    summary_note,
    text_of,
    turn_start,
)
from nexus.agent.exfil import REASON, unapproved_address
from nexus.agent.planning import PlannerMode, looks_multistep, make_plan, reflect
from nexus.agent.prompts import build_system_prompt, build_turn_context
from nexus.agent.tool_selection import FIND_TOOLS, ToolSelector, find_tools_definition
from nexus.agent.tools import to_llm_tool
from nexus.agent.understand import (
    ANSWER_NOTE,
    Intent,
    dates_note,
    intent_note,
    parse_intent,
    query_argument,
)
from nexus.agent.understand import QUESTION as UNDERSTAND_QUESTION
from nexus.agent.visuals import visuals_note, wants_pictures
from nexus.documents.library import DocumentLibrary
from nexus.mcp.cards import cards_for
from nexus.mcp.hub import (
    SEP,
    MCPHub,
    ToolInputRequired,
    ToolNotFoundError,
    ToolSpec,
    elicit_responses,
    result_to_text,
)
from nexus.mcp.images import save_images
from nexus.mcp.local import ToolContext, tool_context
from nexus.mcp.mapview import map_for
from nexus.mcp.payments import NOTE as PAYMENT_NOTE
from nexus.mcp.payments import payment_for
from nexus.memory.store import MemoryStore
from nexus.observability.logging import get_logger
from nexus.schedules import tools as schedule_tools
from nexus.security.policy import Approval, Decision, PolicyEngine, Risk

log = get_logger(__name__)

MAX_IDENTICAL_CALLS = 2
MAX_NUDGES = 2
MAX_REFLECTIONS = 1
# "Let me check the tables…" with no tool call: the model announced work but stopped. Not
# "Let me know if you'd like me to read any of them": that closing offer after a list of found
# files drew the nudge, and the reply to it ("I have listed all the files") replaced the list.
_INTENT = re.compile(
    r"\b(i'?ll|i will|let me(?!\s+know)|let's|i am going to|i'm going to|next,? i)\b[^.?!]{0,80}?"
    r"\b(call|use|run|check|query|list|search|fetch|open|look|verify|try|create|read|inspect|"
    r"find|get)\b",
    re.IGNORECASE,
)
NUDGE = (
    "[system] You described a next step but did not call a tool. If more work is needed, call "
    "the tool now. Otherwise give your final answer."
)

# "The description doesn't say how many…": the model gave up on a picture it can look at.
_NOT_IN_TEXT = re.compile(
    r"\b(does not|doesn't|did not|didn't|do not|don't)\s+(specify|mention|provide|say|state|"
    r"show|include|describe|indicate|give)\b|\b(not|isn't|aren't)\s+(specified|mentioned|"
    r"provided|stated|described|given|included)\b|\b(cannot|can't|unable to|not possible to)\s+"
    r"(determine|tell|see|count|identify|confirm)\b",
    re.IGNORECASE,
)
ASK_IMAGE = "documents__ask_image"
LOOK_NUDGE = (
    "[system] The picture's description is only a short summary. Call documents__ask_image with "
    "the user's question: it looks at the picture itself. Then answer from what it sees."
)

AUTO_RETRIEVAL = "documents__search_auto"  # audit name of the per-message passage retrieval

# Grounding: a reply given without any tool while lookup tools (fallback_tools) were offered.
# qwen3:8b answered "pm of india" and "capital of australia" from its training data even with
# web search in view and a system prompt rule against it; the model itself is asked whether
# the request needs facts about the world (one word, as a continuation of the same prompt so
# Ollama's prompt cache covers it), and if so its answer is replaced by a lookup.
# One category word, not yes/no: asked "does it ask for facts about the world?" qwen3:8b said
# no for "capital of australia" one time in two; asked "is it only small talk, writing or a
# concept?" it said no even for "hi".
GROUND_QUESTION = (
    "[system] Classify the user's latest message with one word:\n"
    "fact - asks about a person, place, country, organisation, event, date, number, price or "
    "anything else in the real world, however well known\n"
    "chat - greetings, thanks, small talk\n"
    "writing - write, rewrite, summarise or translate text\n"
    "concept - explain a general idea, or maths, or code\n"
    "Reply with only the word."
)
GROUND_NUDGE = (
    "[system] Do not answer this from memory: your training data may be out of date or wrong. "
    "Look it up now with a search tool, then answer from the results and name the website or "
    "URL they came from (not the tool)."
)

EMPTY_NUDGE = (
    "Your last reply was empty. Answer the user's latest message now, or call the tool you "
    "need with valid arguments."
)


BROKEN_NUDGE = (
    "Your last reply was broken and the user didn't see it. Answer the user's latest message "
    "now, in plain sentences, from the results above, or call the tool you need with valid "
    "arguments."
)
_ONLY_SYNTAX = re.compile(r"[\s\[\]{}(),:;\"'`]*")


def is_empty_reply(m: AnyMessage) -> bool:
    """Nothing to read and no tool call: no text (e.g. a malformed tool call the provider
    couldn't parse), or only brackets and commas (the end of some JSON it went on writing)."""
    return (
        isinstance(m, AIMessage)
        and not m.tool_calls
        and _ONLY_SYNTAX.fullmatch(text_of(m)) is not None
    )


def is_broken_reply(m: AnyMessage) -> bool:
    """The provider says the model garbled a tool call (Gemini); the text is what is left."""
    return (
        isinstance(m, AIMessage)
        and not m.tool_calls
        and "MALFORMED" in str(m.response_metadata.get("finish_reason", "")).upper()
    )


# Receives one record per tool call (see nexus.db.audit.AuditRecord); must not raise.
AuditSink = Callable[[dict[str, Any]], Awaitable[None]]
# Receives (user id, paths of the files made for them); see nexus.db.usage.FileOwners.
FileSink = Callable[[str | None, list[str]], Awaitable[None]]


def add_stamped_messages(left: list[AnyMessage], right: Any) -> list[AnyMessage]:
    """`add_messages` that stamps messages new to the conversation with the current time."""
    known = {m.id for m in left if isinstance(m, BaseMessage)}
    merged: list[AnyMessage] = add_messages(left, right)  # type: ignore[arg-type,assignment]
    now = datetime.now(UTC).isoformat(timespec="seconds")
    for m in merged:
        if isinstance(m, BaseMessage) and m.id not in known:
            m.response_metadata.setdefault(AT_KEY, now)
    return merged


class AgentState(TypedDict):
    messages: Annotated[list[AnyMessage], add_stamped_messages]
    steps: NotRequired[int]
    session_approvals: NotRequired[list[str]]  # tools the user approved for this thread
    discovered_tools: NotRequired[list[str]]  # found via find_tools during the current turn
    nudges: NotRequired[int]  # continuation nudges used in the current turn
    grounded: NotRequired[bool]  # the tool-less answer was checked this turn (see GROUND_)
    reflections: NotRequired[int]  # self-checks used in the current turn
    plan: NotRequired[str | None]  # plan for the current turn
    memories: NotRequired[list[str]]  # long-term memories recalled for the current turn
    documents: NotRequired[list[str]]  # descriptions of documents attached to the conversation
    doc_passages: NotRequired[list[str]]  # passages retrieved for the current user message
    summary: NotRequired[str | None]  # running summary of messages[:summary_upto]
    summary_upto: NotRequired[int]
    turn_context: NotRequired[str | None]  # per-turn note (clock, memories, passages)
    intent: NotRequired[dict[str, str] | None]  # what the current message means (understand.py)
    shown_tools: NotRequired[list[str]]  # tools bound on the last model call, in order
    pending_inputs: NotRequired[list[dict[str, Any]]]  # calls waiting for the user's answer


class ApprovalResponse(TypedDict, total=False):
    decision: Literal["approve", "approve_session", "reject", "edit"]
    args: dict[str, Any]  # replacement arguments when decision == "edit"
    message: str  # optional reason, shown to the model on reject
    # kind "input" requests: input key -> {"action": "accept"|"decline", "content": {...}}
    inputs: dict[str, dict[str, Any]]


def input_request_item(pending: dict[str, Any]) -> dict[str, Any]:
    """The approval-card item for a call the server wants confirmed (MCP form elicitation)."""
    prompts = []
    for key, req in (pending.get("requests") or {}).items():
        params = req.get("params") or {}
        if req.get("method") != "elicitation/create":
            continue
        prompts.append(
            {
                "key": key,
                "mode": params.get("mode") or "form",
                "message": str(params.get("message") or ""),
                "schema": params.get("requestedSchema"),
                "url": params.get("url"),
            }
        )
    return {
        "tool_call_id": pending["tool_call_id"],
        "tool": pending["name"],
        "server": pending.get("server"),
        "title": pending.get("title"),
        "args": pending.get("args") or {},
        "kind": "input",
        "risk": pending.get("risk"),
        "approval": "ask",
        "reason": "the server asks you to confirm",
        "prompts": prompts,
    }


def input_answers(pending: dict[str, Any], resp: ApprovalResponse) -> dict[str, dict[str, Any]]:
    """The user's answers for each of the server's input requests; unanswered ones decline."""
    given = {} if resp.get("decision") == "reject" else (resp.get("inputs") or {})
    answers: dict[str, dict[str, Any]] = {}
    for key, req in (pending.get("requests") or {}).items():
        if req.get("method") != "elicitation/create":
            continue  # sampling / roots: not offered by this client
        a = given.get(key)
        answers[key] = a if isinstance(a, dict) else {"action": "decline"}
    return answers


@dataclass
class AgentConfig:
    max_steps: int = 15
    timezone: str = "UTC"
    tool_result_max_chars: int = 30_000
    # Local models read prompts at a few hundred tokens/s: a 30k-character result (a web page,
    # an email thread) costs them 20-40 s to read, so they get a smaller share of each result.
    tool_result_max_chars_local: int = 8_000
    planner: PlannerMode = "off"
    reflect: bool = False
    ground: bool = True  # answers about the world must come from lookup tools (GROUND_)
    understand: bool = False  # work out what each message means first (understand.py; runtime: on)
    context_budget_tokens: int = 0  # 0 = send the whole conversation
    recall_k: int = 5
    doc_passages_k: int = 4  # passages auto-retrieved per message from attached documents
    doc_pictures_max: int = 3  # attached pictures whose description is added to every message
    # After a reply: summarize once the conversation exceeds this share of the budget, and
    # have a local model read the conversation ahead of the next message (see after_turn).
    summarize_after_turn_at: float = 0.75
    prewarm: bool = True
    # Keep earlier turns' tools bound (up to this many) so the prompt prefix stays identical
    # and the model server can reuse its cache of the conversation. 0 = select afresh each call.
    sticky_tools_max: int = 24
    # Where images that tools return are saved for the chat to show (None: not saved).
    workspace_dir: Path | None = None
    private_model: str | None = None  # see Settings.private_model


def _result_text(
    result: CallToolResult, cap: int, workspace: Path | None, tool: str
) -> tuple[str, dict[str, Any]]:
    """The result as text for the model, and what the chat shows besides the answer (kept in
    the ToolMessage artifact): images the tool returned, a pending UPI payment (QR card),
    result cards with photos and a map."""
    images = save_images(result, workspace) if workspace is not None else []
    text = result_to_text(result, cap, images_shown=bool(images))
    payment = cards = map_ = None
    if not result.is_error:
        structured: Any = result.structured_content
        if structured is None:  # some servers send the JSON envelope as text only
            try:
                structured = json.loads(result_to_text(result, 200_000))
            except ValueError:
                structured = None
        payment = payment_for(structured, workspace)
        if payment is not None:
            text = f"{text}\n{PAYMENT_NOTE}"
        server = tool.split("__", 1)[0]
        cards = cards_for(server, structured)
        map_ = map_for(server, structured)
    return text, {"images": images, "payment": payment, "cards": cards, "map": map_}


def made_files(result: CallToolResult, shown: dict[str, Any], tool: str) -> list[str]:
    """Paths (under the workspace) of the files a call made: images it returned, a payment's
    QR code, and what the reports server wrote."""
    paths = [*shown["images"], (shown["payment"] or {}).get("qr")]
    if tool.split("__", 1)[0] == "reports" and not result.is_error:
        data: Any = result.structured_content
        if data is None:
            try:
                data = json.loads(result_to_text(result, 200_000))
            except ValueError:
                data = None
        if isinstance(data, dict):
            paths.append(data.get("path"))
    return [p for p in paths if isinstance(p, str)]


@dataclass
class _Planned:
    call: ToolCall
    spec: ToolSpec | None
    decision: Decision | None
    error: str | None = None
    meta: bool = False  # handled by the agent itself (find_tools), not an MCP server


def with_context(messages: list[AnyMessage], context: str) -> list[AnyMessage]:
    """Insert the per-turn context note right after the message that started the turn.

    Everything before it (system prompt, tools, earlier turns) is then identical from one turn
    to the next, so the model server can reuse its cache of it."""
    start = turn_start(messages)
    at = start + 1 if messages and is_user_message(messages[start]) else 0
    return [*messages[:at], note(context), *messages[at:]]


def _is_ollama(model: Any) -> bool:
    return type(model).__name__ == "ChatOllama"


def fix_tool_names(message: AIMessage, offered: set[str]) -> None:
    """Gemini sometimes writes "calendar:list_events" for calendar__list_events: put the real
    name in instead of answering "unknown tool", which cost two more model calls."""
    for c in message.tool_calls:
        if c["name"] not in offered:
            name = re.sub(r"[:./]", SEP, c["name"], count=1)
            if name in offered:
                c["name"] = name


def has_own_data(messages: Sequence[AnyMessage], hub: MCPHub) -> bool:
    """Whether a tool has read the user's own data in these messages."""
    return any(
        isinstance(m, ToolMessage) and m.status != "error" and hub.reads_own_data(m.name or "")
        for m in messages
    )


def _line_ended(messages: list[AnyMessage]) -> list[AnyMessage]:
    """A user-side message ending on a bare word gets a newline. Ollama's Qwen3 template appends
    " /no_think" to the last user message; glued to a final name ("…my repo jevjarvis /no_think")
    the model reads it as part of the name and passes "jevjarvis/no_think" as an argument. A
    message ending like a sentence is left as is: small models are sensitive to any change in
    the prompt (a newline after every question measurably changed qwen3:8b's SQL)."""
    out: list[AnyMessage] = []
    for m in messages:
        if isinstance(m, HumanMessage) and isinstance(m.content, str):
            tail = m.content.rstrip()[-1:]
            if tail and tail not in ".?!" and not m.content.endswith("\n"):
                m = m.model_copy(update={"content": m.content + "\n"})
        out.append(m)
    return out


# Arguments that name a place. qwen3:8b fills them in when the user named none: "weather
# tomorrow" -> weather(location="Mumbai") from the time zone, even with the tool description
# saying to ask. A place must come from the conversation (the user's words, tool results,
# memories or files), else the call isn't run and the model is told to ask.
PLACE_ARGS = {"location", "city", "place", "origin", "destination", "address", "near"}
_WORD = re.compile(r"[^\W\d_]{3,}")


def unnamed_place(args: dict[str, Any], state: Any) -> str | None:
    """The first place argument that appears nowhere in what the user or the tools said."""
    places = [(k, v) for k, v in args.items() if k.lower() in PLACE_ARGS and isinstance(v, str)]
    if not places:
        return None
    said = [
        str(m.content)
        for m in state["messages"]
        if isinstance(m, HumanMessage | ToolMessage) and not str(m.content).startswith("[system]")
    ]
    text = " ".join([*said, *(state.get("memories") or []), *(state.get("documents") or [])])
    known = {w.lower() for w in _WORD.findall(text)}
    for key, value in places:
        words = {w.lower() for w in _WORD.findall(value.partition(",")[0])}
        if words and not words & known:  # coordinates and the like have no words
            return (
                f"Not run: the user has not named {value!r} as the {key}. Don't choose a place "
                f"for them: ask which {key} they mean, in one short question."
            )
    return None


# Calendar tools take local times plus an optional `timeZone`. Gemini turned "tomorrow at 4 PM" in
# India into 2026-12-27T16:00:00Z, i.e. 21:30 there, although the tool says "no trailing Z". The
# time isn't corrected here: 10:30Z may be the right hour, converted, so only the model can redo it.
_UTC_TIME = re.compile(r"T\d{2}:\d{2}.*(?:Z|[+-]00:?00)$", re.IGNORECASE)
_UTC_ZONES = {"utc", "gmt", "z", "etc/utc", "etc/gmt"}
_SAYS_UTC = re.compile(r"\b(?:utc|gmt|zulu)\b", re.IGNORECASE)


def utc_times(
    args: dict[str, Any], schema: dict[str, Any], timezone: str, state: Any
) -> str | None:
    """What to tell the model when a calendar call has its times in UTC, or None."""
    known = schema.get("properties") or {}
    if "startTime" not in known or "timeZone" not in known:
        return None
    # Google's REST API has start: {dateTime, timeZone}; these tools have startTime.
    nested = [k for k in ("start", "end") if k in args and k not in known]
    in_utc = [
        k for k in ("startTime", "endTime") if _UTC_TIME.search(str(args.get(k) or "").strip())
    ]
    said_utc = any(
        _SAYS_UTC.search(str(m.content)) for m in state["messages"] if is_user_message(m)
    )
    zone = str(args.get("timeZone") or "").strip().lower()
    utc_zone = zone in _UTC_ZONES and timezone.lower() not in _UTC_ZONES and not said_utc
    if not (nested or in_utc or utc_zone):
        return None
    names = f"This tool has no argument named {' or '.join(nested)}. " if nested else ""
    return (
        f"Not run: the times must be local, not UTC. {names}Call it again with two text "
        "arguments, startTime and endTime: the time the user said, without Z or an offset, e.g. "
        '"startTime": "2026-04-30T16:00:00" for 4 PM. Leave '
        "timeZone out unless the user named a time zone; then give its IANA name. The user's own "
        f"time zone is {timezone}."
    )


def attached_file_tools(state: Any) -> set[str]:
    """With files attached, their tools stay in view whatever the message's words: "how many
    people are there?" matches no file tool, yet is about the attached photo."""
    docs = state.get("documents") or []
    if not docs:
        return set()
    names = {"documents__search", "documents__read_pages"}
    if any(d.endswith("(picture)") for d in docs):
        names.add(ASK_IMAGE)
    return names


# A request for a Markdown or plain-text file. The reports server makes only PNG charts and
# Word, PDF or Excel files, yet qwen3:8b chose it for "write a short markdown report ... to
# eval/products.md" (write_document with format "md"; hiding that, write_spreadsheet to
# "products.md.xlsx"; report_file eval 0/3, 3/3 without the reports server), so its tools are not
# offered then, unless the request also asks for a chart or one of its formats.
_TEXT_FILE = re.compile(r"\.(?:md|markdown|txt)\b|\bmarkdown\b|\bplain[- ]text\b", re.IGNORECASE)
_REPORTS_OUTPUT = re.compile(
    r"\b(?:pdf|docx?|word|xlsx|excel|spreadsheet|chart|graph|plot|png)\b", re.IGNORECASE
)
REPORTS_SERVER = "reports"
# A question about an uploaded or attached file is for the documents tools. The laptop tools
# ("find documents, PDFs ... on the user's computer") look just as relevant, and with both in
# view qwen3:8b announced a search without calling either (pdf_lookup eval 0/3; 2/2 without).
_UPLOADED = re.compile(r"\b(?:upload(?:ed|s)?|attach(?:ed|ment|ments)?)\b", re.IGNORECASE)
LAPTOP_SERVER = "laptop"
UPLOADED_TOOLS = {"documents__search", "documents__read_pages"}


# A request about the user's own files on this computer ("search my downloads for ...", "on
# my laptop"). The laptop tools ranked 33rd for "search my downloads for the acme invoice"
# (web-search and GitHub tools score on the word "search"), and qwen3:8b then searched Google
# Drive; so these requests always see them.
_ON_COMPUTER = re.compile(
    r"\bmy\s+(?:downloads?|documents|desktop|laptop|computer|mac|macbook|pc|hard\s*drive)\b"
    r"|\b(?:on|in|from)\s+(?:this|my|the)\s+(?:laptop|computer|mac|macbook|pc)\b"
    r"|\b(?:on|in|from)\s+(?:the\s+)?(?:desktop|downloads)\b"
    r"|\b(?:downloads?|desktop|documents)\s+folders?\b",
    re.IGNORECASE,
)
# "where is the docker-compose file of Jarvis project?" named no folder and went to GitHub
# search; "do I have any notebook files?" got an empty reply. A request to find a file is for
# the user's computer unless it names another place.
_FILE_WORDS = (
    r"files?|folders?|pdfs?|docs?|documents?|notebooks?|spreadsheets?|presentations?|slides"
    r"|photos?|pictures?|images?|screenshots?|videos?|resumes?|cvs?|invoices?|receipts?"
    r"|zips?|installers?|[\w-]+\.(?:pdf|docx?|xlsx?|pptx?|csv|txt|md|ipynb|py|json|ya?ml|png|jpe?g|heic"
    r"|zip|dmg|mp[34]|mov)"
)
_FIND_FILE = re.compile(
    r"\b(?:find|locate|search(?:\s+for)?|look\s+for|where(?:'s|\s+is|\s+are|\s+did\s+i)"
    r"|do\s+i\s+have)\b[^.?!]*?\b(?:" + _FILE_WORDS + r")\b"
    r"|\bwhere\s+(?:did|do)\s+i\s+(?:keep|save|put|store|download)",
    re.IGNORECASE,
)
_ELSEWHERE = re.compile(
    r"\b(?:web|internet|online|google|drive|gmail|e-?mails?|inbox|notion|github|repos?"
    r"|repository|workspace|arxiv|wikipedia|youtube|database)\b|https?://",
    re.IGNORECASE,
)
LAPTOP_TOOLS = {"laptop__find_files", "laptop__read_file", "laptop__list_folder"}
LAPTOP_WRITE_TOOLS = {"laptop__create_file", "laptop__create_folder", "laptop__edit_file"}
# A path ("~/Desktop/x.txt", "/Users/me/...") and a change to a file that names no other place
# ("change the port in config.yaml") are about the user's computer too.
_OWN_PATH = re.compile(r"(?:^|[\s\"'`(])(?:~/|/Users/|/home/)")
_EDIT = r"\b(?:edit|modify|change|update|fix|rewrite|append|replace|correct)\b"
_EDIT_FILE = re.compile(
    _EDIT + r"[^?!]*?(?:\bfiles?\b"
    r"|\b[\w-]+\.(?:txt|md|csv|json|ya?ml|toml|ini|py|js|tsx?|html|css|sh)\b)",
    re.IGNORECASE,
)
_WRITES = re.compile(
    _EDIT + r"|\b(?:create|make|write|save|add|put|insert|remove|delete|new)\b", re.IGNORECASE
)
# With the workspace filesystem tools also in view, qwen3:8b answered "how many folders we have
# on desktop" by listing the workspace (filesystem__list_directory) and said it had no access to
# the desktop. They are hidden for such requests unless the workspace is meant.
_WORKSPACE = re.compile(r"\bworkspace\b", re.IGNORECASE)
FILESYSTEM_SERVER = "filesystem"


def wants_laptop_files(request: str) -> bool:
    if _UPLOADED.search(request):
        return False
    if _ON_COMPUTER.search(request) or _OWN_PATH.search(request):
        return True
    about_a_file = _FIND_FILE.search(request) or _EDIT_FILE.search(request)
    return bool(about_a_file) and not _ELSEWHERE.search(request)


def in_full(request: str, meaning: str) -> str:
    """The request, with what it means when only that says it is about the user's computer: "can
    you do what I asked for now" was about a folder on the Desktop, and got the workspace's
    tools, which can't write there."""
    if _WORKSPACE.search(request) or not _ON_COMPUTER.search(meaning):
        return request
    return request if wants_laptop_files(request) else f"{request}\n{meaning}"


def unwanted_tools(request: str) -> set[str]:
    """The laptop tools that write, for a request about the workspace only: they can't write
    there, and their mere presence moved the ranking enough for qwen3:8b to print a report
    instead of saving it (report_file eval 0/3; 2/2 without them)."""
    if _WORKSPACE.search(request) and not wants_laptop_files(request):
        return LAPTOP_WRITE_TOOLS
    return set()


def unwanted_servers(request: str) -> set[str]:
    """Servers whose tools would mislead the model for this request (see _TEXT_FILE,
    _UPLOADED and _WORKSPACE)."""
    out: set[str] = set()
    if _TEXT_FILE.search(request) and not _REPORTS_OUTPUT.search(request):
        out.add(REPORTS_SERVER)
    if _UPLOADED.search(request):
        out.add(LAPTOP_SERVER)
    if wants_laptop_files(request) and not _WORKSPACE.search(request):
        out.add(FILESYSTEM_SERVER)
    return out


def gave_up_on_picture(state: Any) -> bool:
    """The reply says the picture's description doesn't cover the question, though a picture
    is attached and the model hasn't looked at it this turn."""
    last = state["messages"][-1]
    text = last.content if isinstance(last.content, str) else ""
    if not any(d.endswith("(picture)") for d in state.get("documents") or []):
        return False
    turn = current_turn(state["messages"])
    if any(c["name"] == ASK_IMAGE for m in turn if isinstance(m, AIMessage) for c in m.tool_calls):
        return False
    return bool(_NOT_IN_TEXT.search(text))


def announces_unfinished_work(message: AIMessage) -> bool:
    """True when a reply ends by promising an action instead of performing it."""
    text = message.content if isinstance(message.content, str) else ""
    tail = text.strip()[-400:]
    if not tail or tail.endswith("?"):  # a question to the user is a legitimate stop
        return False
    return bool(_INTENT.search(tail))


def _turn_query(turn: list[AnyMessage]) -> str:
    """What the current turn is about: the user's request plus the latest assistant text."""
    parts = [str(turn[0].content)] if turn else []
    for m in reversed(turn[1:]):
        if isinstance(m, AIMessage) and isinstance(m.content, str) and m.content.strip():
            parts.append(m.content)
            break
    return "\n".join(parts)[:3000]


def _ms(started: float) -> int:
    return round((time.perf_counter() - started) * 1000)


def _call_key(name: str, args: dict[str, Any]) -> str:
    return name + json.dumps(args, sort_keys=True, default=str)


def _doc_line(d: Any) -> str:
    if d.status == "ready":
        from nexus.documents.tools import _size

        return f"{d.filename} ({_size(d)})"
    state = "still processing" if d.status == "processing" else f"failed: {d.error or ''}"
    return f"{d.filename} ({state})"


def build_agent(
    model: BaseChatModel,
    hub: MCPHub,
    policy: PolicyEngine,
    config: AgentConfig | None = None,
    checkpointer: Checkpointer = None,
    audit: AuditSink | None = None,
    selector: ToolSelector | None = None,
    memory: MemoryStore | None = None,
    documents: DocumentLibrary | None = None,
    models: Callable[[str | None], BaseChatModel] | None = None,
    files: FileSink | None = None,
) -> CompiledStateGraph[AgentState, None, AgentState, AgentState]:
    """`models` resolves the model a run asks for (configurable "model", "provider:model");
    without it, or when a run names none, `model` is used. `files` is told which report files
    were made for which user."""
    cfg = config or AgentConfig()

    def chat_model(config: RunnableConfig, messages: Sequence[AnyMessage] = ()) -> BaseChatModel:
        """The conversation's model; the private one once a tool has read the user's own data
        (see Settings.private_model). It stays private: those results remain in the messages."""
        name = config.get("configurable", {}).get("model")
        chosen = models(name) if (models is not None and name) else model
        if models is None or not cfg.private_model or _is_ollama(chosen):
            return chosen
        return models(cfg.private_model) if has_own_data(messages, hub) else chosen

    async def record_files(
        result: CallToolResult, shown: dict[str, Any], tool: str, configurable: dict[str, Any]
    ) -> None:
        if files is None or not (paths := made_files(result, shown, tool)):
            return
        try:
            await files(configurable.get("user_id"), paths)
        except Exception as exc:  # the file then opens for the admin only
            log.warning("file_owner_not_recorded", error=str(exc)[:200])

    def result_cap(config: RunnableConfig, messages: list[AnyMessage], tool: str) -> int:
        """How much of this tool's result the model gets (less for a local model)."""
        result = ToolMessage("", tool_call_id="", name=tool)
        if _is_ollama(chat_model(config, [*messages, result])):
            return min(cfg.tool_result_max_chars, cfg.tool_result_max_chars_local)
        return cfg.tool_result_max_chars

    window = ContextWindow(model, cfg.context_budget_tokens) if cfg.context_budget_tokens else None

    def usable_specs(config: RunnableConfig) -> list[ToolSpec]:
        # Read live, so servers added at runtime are usable; hide accounts of other users, and
        # tools the policy blocks (offering them only wastes the model's attention).
        user_id = config.get("configurable", {}).get("user_id")
        return [
            s
            for s in hub.list_tools(user_id)
            if hub.allows(s, user_id) and policy.decide(s).approval != Approval.DENY
        ]

    async def visible_tools(
        state: AgentState, config: RunnableConfig
    ) -> tuple[list[ToolSpec], bool]:
        specs = usable_specs(config)
        if selector is None or not selector.active(specs):
            return specs, False
        turn = current_turn(state["messages"])
        used = {c["name"] for m in turn if isinstance(m, AIMessage) for c in m.tool_calls}
        keep = used | set(state.get("discovered_tools", [])) | attached_file_tools(state)
        request = str(turn[0].content) if turn else ""
        if schedule_tools.wants_schedule(request):
            keep.add(schedule_tools.CREATE)
        intent = Intent.from_state(state.get("intent"))
        about = in_full(request, intent.meaning if intent is not None else "")
        if wants_laptop_files(about):
            keep |= LAPTOP_TOOLS
            if _WRITES.search(about):
                keep |= LAPTOP_WRITE_TOOLS
        if _UPLOADED.search(request):
            # "In my uploaded handbook, what is ...": the documents tools ranked 11th-18th of
            # 140 and fell out of the list (qwen3:8b then searched its notes; pdf_lookup 0/4)
            keep |= UPLOADED_TOOLS
        drop = unwanted_servers(about)
        hidden = unwanted_tools(about)
        specs = [
            s
            for s in specs
            if (s.server not in drop and s.qualified_name not in hidden) or s.qualified_name in used
        ]
        query = _turn_query(turn)
        alt = None
        if intent is not None and intent.meaning.strip() != request.strip():
            alt = f"{intent.meaning}\n{query}"
        chosen = await selector.select(
            specs,
            query,
            keep,
            hub.server_descriptions(),
            hub.core_tools(),
            shown=state.get("shown_tools") or [],
            sticky_max=cfg.sticky_tools_max,
            fallback=hub.fallback_tools(),
            force_fallback=wants_pictures(f"{request}\n{intent.meaning if intent else ''}")
            or (intent is not None and intent.kind == "fact"),
            alt_query=alt,
        )
        return chosen, True

    # ------------------------------------------------------------------ nodes
    async def prepare(state: AgentState, config: RunnableConfig) -> dict[str, Any]:
        """Once per user turn: recall memories, maybe plan. Never fails the run."""
        request = str(current_turn(state["messages"])[0].content) if state["messages"] else ""
        out: dict[str, Any] = {
            "plan": None,
            "memories": [],
            "reflections": 0,
            "grounded": False,
            "intent": None,
            "documents": [],
            "doc_passages": [],
        }
        if documents is not None and (tid := config.get("configurable", {}).get("thread_id")):
            try:
                uid = config.get("configurable", {}).get("user_id")
                attached = await documents.catalog(uid, str(tid))
                out["documents"] = [_doc_line(d) for d in attached]
                ready = [d.id for d in attached if d.status == "ready"]
                if ready and request:
                    # Retrieve for every message: small models often skip the search tool and
                    # then wrongly claim the document doesn't cover something.
                    started = time.perf_counter()
                    hits = await documents.search(uid, request, ready, k=cfg.doc_passages_k)
                    out["doc_passages"] = [f"[{h.cite}]\n{h.text}" for h in hits]
                    # Attached pictures are always in view (their description and text are
                    # short): "what's in this photo?" matches no passage by its words.
                    cited = {h.document_id for h in hits}
                    pictures = [
                        d
                        for d in attached
                        if d.kind == "image" and d.status == "ready" and d.id not in cited
                    ]
                    for d in pictures[: cfg.doc_pictures_max]:
                        for _, text in await documents.read_pages(uid, d.id, 1, 1):
                            out["doc_passages"].insert(0, f"[{d.filename}]\n{text}")
                    if audit is not None:  # visible in the activity views like a tool call
                        configurable = config.get("configurable", {})
                        await audit(
                            {
                                "user_id": uid,
                                "thread_id": str(tid),
                                "tool_call_id": f"auto-{uuid.uuid4()}",
                                "server": "documents",
                                "tool": AUTO_RETRIEVAL,
                                "risk": "read",
                                "decision": "auto",
                                "status": "success",
                                "duration_ms": _ms(started),
                                "args": {"query": request[:300], "found": [h.cite for h in hits]},
                                "error": None,
                                "run_id": configurable.get("run_id"),
                            }
                        )
            except Exception as exc:
                log.warning("documents_lookup_failed", error=str(exc)[:200])
        if memory is not None and request:
            try:
                user_id = config.get("configurable", {}).get("user_id")
                found = await memory.recall(user_id, request, k=cfg.recall_k)
                out["memories"] = [m.text for m in found]
            except Exception as exc:
                log.warning("memory_recall_failed", error=str(exc)[:200])
        if cfg.planner == "always" or (cfg.planner == "auto" and looks_multistep(request)):
            try:
                specs, _ = await visible_tools(state, config)
                names = [f"{s.qualified_name}: {s.description[:80]}" for s in specs]
                out["plan"] = await make_plan(chat_model(config, state["messages"]), request, names)
                log.info("plan_made", steps=(out["plan"] or "").count("\n") + 1)
            except Exception as exc:
                log.warning("planner_failed", error=str(exc)[:200])
        out["turn_context"] = build_turn_context(
            memories=out["memories"],
            plan=out["plan"],
            documents=out["documents"],
            doc_passages=out["doc_passages"],
            guidance="\n\n".join(p for p in (dates(request), visuals_note(request)) if p) or None,
        )
        return out

    def dates(request: str) -> str | None:
        return dates_note(request, datetime.now(ZoneInfo(cfg.timezone)).date())

    async def understand(state: AgentState, config: RunnableConfig) -> dict[str, Any]:
        """Once per user turn, before the first model call: what the message means (see
        understand.py). Asked with the tools of the previous call when there was one, so the
        prompt starts as the last one did (prompt cache); never fails the run."""
        turn = current_turn(state["messages"])
        if not cfg.understand or not turn or not str(turn[0].content).strip():
            return {}
        started = time.perf_counter()
        try:
            available = {s.qualified_name: s for s in usable_specs(config)}
            shown = [available[n] for n in state.get("shown_tools") or [] if n in available]
            # With the previous call's tools the prompt starts as the last one did (cached).
            # Without one (first message) no tools at all: the answer's own call picks them
            # from the meaning, so reading a tool list here would be paid twice (measured:
            # 6-20 s for the first message with the raw request's tools, ~4 s on follow-ups).
            specs = shown
            partial = (
                bool(shown) and selector is not None and selector.active(list(available.values()))
            )
            base = chat_model(config, state["messages"])
            prepared = Prepared(state["messages"], state.get("summary"), {})
            if window is not None:
                prepared = await window.prepare(dict(state), base)
            # Without tools, the servers' descriptions still say what can be looked up or done.
            tool_defs, messages = compose(
                specs,
                partial,
                prepared,
                state.get("turn_context"),
                all_servers=not specs,
                config=config,
            )
            llm = base.bind_tools(tool_defs) if tool_defs else base
            reply = await llm.ainvoke(_line_ended([*messages, note(UNDERSTAND_QUESTION)]), config)
            intent = parse_intent(text_of(reply))
        except Exception as exc:
            log.warning("understand_failed", error=str(exc)[:200])
            return {}
        log.info(
            "understood",
            ms=_ms(started),
            kind=intent.kind if intent else None,
            ambiguity=intent.ambiguity if intent else None,
            missing=intent.missing[:60] if intent else None,
            changes=bool(intent.changes) if intent else None,
            meaning=intent.meaning[:120] if intent else None,
        )
        if intent is None:
            return {}
        out: dict[str, Any] = {"intent": intent.to_state()}
        if intent.needs_question():
            out["messages"] = [AIMessage(intent.question)]
            return out
        # With the meaning: "its posters" or "show me" name what to show only there.
        asked = f"{turn[0].content}\n{intent.meaning}"
        notes = (dates(asked), intent_note(intent), visuals_note(asked))
        guidance = "\n\n".join(p for p in notes if p)
        if guidance:
            out["turn_context"] = build_turn_context(
                memories=state.get("memories"),
                plan=state.get("plan"),
                documents=state.get("documents"),
                doc_passages=state.get("doc_passages"),
                guidance=guidance,
            )
        # A plain lookup would find pages; for pictures the model searches images itself.
        look_up = intent.kind == "fact" and not wants_pictures(asked)
        if look_up and cfg.ground and (call := await lookup_call(intent, config)):
            out["messages"] = [AIMessage("", tool_calls=[call])]
        return out

    async def lookup_call(intent: Intent, config: RunnableConfig) -> dict[str, Any] | None:
        """A search for a fact no specific tool covers, run before the model answers: asked
        to look facts up, qwen3:8b answered most from memory first (a second answer after
        the grounding check, 5-10 s), and searched the user's words ("who is the king of the
        usa" -> "currently Joe Biden") rather than the meaning."""
        name = hub.lookup_tool()
        available = {s.qualified_name: s for s in usable_specs(config)}
        if name is None or name not in available:
            return None
        if selector is not None:
            ranked = await selector.rank_scored(
                list(available.values()), intent.meaning, hub.server_descriptions()
            )
            specific = selector.clear_matches(ranked) - hub.fallback_tools() - set(selector.pinned)
            if specific:  # e.g. the demo store's database: the model picks among them
                return None
        arg = query_argument(available[name].input_schema)
        if arg is None:
            return None
        return {
            "name": name,
            "args": {arg: intent.meaning},
            "id": f"lookup_{uuid.uuid4().hex[:12]}",
            "type": "tool_call",
        }

    def after_understand(state: AgentState) -> Literal["agent", "tools", "__end__"]:
        last = state["messages"][-1]
        if isinstance(last, AIMessage):
            return "tools" if last.tool_calls else "__end__"
        return "agent"

    def compose(
        specs: list[ToolSpec],
        partial: bool,
        prepared: Prepared,
        context: str | None,
        all_servers: bool = False,
        *,
        config: RunnableConfig,
    ) -> tuple[list[dict[str, Any]], list[AnyMessage]]:
        """Tool definitions and messages for a model call. The order is chosen for a local
        model server's prompt cache, which reuses the longest unchanged start of the prompt:
        system prompt and tools (stable within a conversation), the running summary, the
        conversation, and only then what is new for this message."""
        tool_defs = [to_llm_tool(s) for s in specs]
        if partial:
            tool_defs.append(find_tools_definition())
        servers = {s.server for s in specs}
        user_id = config.get("configurable", {}).get("user_id")
        system = SystemMessage(
            build_system_prompt(
                {
                    k: v
                    for k, v in hub.server_instructions(user_id).items()
                    if all_servers or k in servers
                },
                timezone=cfg.timezone,
                partial_tools=partial,
                not_connected=hub.not_connected(user_id),
            )
        )
        head: list[AnyMessage] = [system]
        if prepared.summary:
            head.append(summary_note(prepared.summary))
        history = with_context(prepared.messages, context) if context else prepared.messages
        return tool_defs, [*head, *history]

    async def agent(state: AgentState, config: RunnableConfig) -> dict[str, Any]:
        steps = state.get("steps", 0)
        specs, partial = await visible_tools(state, config)
        base = chat_model(config, state["messages"])
        prepared = (
            await window.prepare(dict(state), base)
            if window
            else Prepared(state["messages"], state.get("summary"), {})
        )
        tool_defs, messages = compose(
            specs, partial, prepared, state.get("turn_context"), config=config
        )
        llm = base.bind_tools(tool_defs) if tool_defs else base
        intent = Intent.from_state(state.get("intent"))
        if (
            intent is not None
            and intent.kind == "fact"
            and isinstance(state["messages"][-1], ToolMessage)
        ):
            messages.append(note(ANSWER_NOTE))
        if steps >= cfg.max_steps - 1:
            messages.append(
                note(
                    "[system] Step budget almost exhausted. Do not call more tools; answer now "
                    "with what you have and say what remains undone."
                )
            )
        response = await llm.ainvoke(_line_ended(messages), config)
        if isinstance(response, AIMessage):
            fix_tool_names(response, {s.qualified_name for s in specs})
        return {
            "messages": [response],
            "steps": steps + 1,
            "shown_tools": [s.qualified_name for s in specs],
            **prepared.updates,
        }

    async def tools(state: AgentState, config: RunnableConfig) -> dict[str, Any]:
        configurable = config.get("configurable", {})
        # Who is calling, for in-process tool sets (inherited by the call tasks below).
        tool_context.set(ToolContext(configurable.get("user_id"), configurable.get("thread_id")))
        last = state["messages"][-1]
        assert isinstance(last, AIMessage)
        session_ok = set(state.get("session_approvals", []))

        # Count identical calls earlier in this turn (excluding the current AI message).
        seen: dict[str, int] = {}
        for m in current_turn(state["messages"][:-1]):
            if isinstance(m, AIMessage):
                for c in m.tool_calls:
                    k = _call_key(c["name"], c["args"])
                    seen[k] = seen.get(k, 0) + 1

        planned: list[_Planned] = []
        for call in last.tool_calls:
            if call["name"] == FIND_TOOLS and selector is not None:
                planned.append(_Planned(call, None, None, meta=True))
                continue
            try:
                uid = configurable.get("user_id")
                spec = hub.get_tool(call["name"], uid)
                if not hub.allows(spec, uid):
                    raise ToolNotFoundError(call["name"])
            except ToolNotFoundError:
                planned.append(_Planned(call, None, None, f"Unknown tool {call['name']!r}."))
                continue
            decision = policy.decide(spec)
            if decision.approval == Approval.AUTO and unapproved_address(
                call["args"], state["messages"], hub.holds_private_data, state.get("doc_passages")
            ):
                decision = Decision(Risk.EXTERNAL_COMM, Approval.ALWAYS, REASON)
            if decision.approval == Approval.DENY:
                planned.append(
                    _Planned(call, spec, decision, f"Blocked by policy: {decision.reason}.")
                )
            elif guess := unnamed_place(call["args"], state):
                planned.append(_Planned(call, spec, decision, guess))
            elif wrong := utc_times(call["args"], spec.input_schema, cfg.timezone, state):
                planned.append(_Planned(call, spec, decision, wrong))
            elif seen.get(_call_key(call["name"], call["args"]), 0) >= MAX_IDENTICAL_CALLS:
                planned.append(
                    _Planned(
                        call,
                        spec,
                        decision,
                        "You already made this exact call in this turn. Use the earlier result "
                        "or change the arguments.",
                    )
                )
            else:
                planned.append(_Planned(call, spec, decision))

        # A write issued in the same step as reads usually depends on their results, which the
        # model hasn't seen yet (it then writes placeholders). Hold the write back.
        def is_read(p: _Planned) -> bool:
            return p.decision is not None and p.decision.risk == Risk.READ

        reads = [p for p in planned if p.spec and not p.error and is_read(p)]
        if reads:
            for p in planned:
                if p.spec and not p.error and not is_read(p):
                    p.error = (
                        "Not executed: this action was requested in the same step as "
                        f"{', '.join(r.call['name'] for r in reads)}. Wait for those results, "
                        "then call it again with arguments based on them."
                    )

        def needs_human(p: _Planned) -> bool:
            if p.error or p.decision is None or not p.decision.needs_approval:
                return False
            return not (p.decision.approval == Approval.ASK and p.call["name"] in session_ok)

        pending = [p for p in planned if needs_human(p)]
        responses: dict[str, ApprovalResponse] = {}
        if pending:
            raw = interrupt(
                {
                    "type": "approval_request",
                    "requests": [
                        {
                            "tool_call_id": p.call["id"],
                            "tool": p.call["name"],
                            "server": p.spec.server if p.spec else None,
                            "title": p.spec.title if p.spec else None,
                            "args": p.call["args"],
                            **(p.decision.as_dict() if p.decision else {}),
                        }
                        for p in pending
                    ],
                }
            )
            responses = raw if isinstance(raw, dict) else {}

        new_session_ok = set(session_ok)
        discovered = set(state.get("discovered_tools", []))

        async def find_tools(p: _Planned) -> ToolMessage:
            assert selector is not None
            query = str(p.call["args"].get("query", ""))
            uid = configurable.get("user_id")
            usable = [s for s in hub.list_tools(uid) if hub.allows(s, uid)]
            ranked = (await selector.rank(usable, query, hub.server_descriptions()))[:8]
            discovered.update(s.qualified_name for s in ranked)
            lines = [f"- {s.qualified_name}: {s.description[:160]}" for s in ranked]
            return ToolMessage(
                "These tools are now available:\n" + "\n".join(lines),
                tool_call_id=p.call["id"] or "",
                name=FIND_TOOLS,
            )

        waiting: list[dict[str, Any]] = []  # calls the server wants the user to confirm

        async def run(p: _Planned) -> ToolMessage | None:
            call_id = p.call["id"] or ""
            name = p.call["name"]
            args = p.call["args"]
            label = "auto"
            if p.meta:
                return await find_tools(p)
            if p.error:
                msg = ToolMessage(p.error, tool_call_id=call_id, name=name, status="error")
                blocked = p.decision is not None and p.decision.approval == Approval.DENY
                await _audit(p, args, "blocked" if blocked else "auto", "skipped", None, p.error)
                return msg
            if needs_human(p):
                resp = responses.get(call_id, {})
                choice = resp.get("decision", "reject")
                if choice == "reject":
                    note = resp.get("message") or "no reason given"
                    await _audit(p, args, "rejected", "skipped", None, note)
                    return ToolMessage(
                        f"The user rejected this action ({note}). Do not retry it.",
                        tool_call_id=call_id,
                        name=name,
                        status="error",
                    )
                label = "approved"
                if choice == "edit" and isinstance(resp.get("args"), dict):
                    args, label = resp["args"], "edited"
                if choice == "approve_session":
                    new_session_ok.add(name)
                    label = "approved_session"
            elif p.decision is not None and p.decision.needs_approval:
                label = "approved_session"  # covered by an earlier session approval
            started = time.perf_counter()
            try:
                result = await hub.call_tool(name, args, user_id=configurable.get("user_id"))
            except ToolInputRequired as need:
                await _audit(p, args, label, "input_required", _ms(started), None)
                waiting.append(
                    {
                        "tool_call_id": call_id,
                        "name": name,
                        "args": args,
                        "server": p.spec.server if p.spec else None,
                        "title": p.spec.title if p.spec else None,
                        "risk": p.decision.risk.value if p.decision else None,
                        "request_state": need.request_state,
                        "requests": need.requests,
                    }
                )
                return None
            except Exception as exc:
                err = f"{type(exc).__name__}: {exc}"
                await _audit(p, args, label, "error", _ms(started), err)
                return ToolMessage(
                    f"Tool call failed: {err}", tool_call_id=call_id, name=name, status="error"
                )
            text, shown = _result_text(
                result, result_cap(config, state["messages"], name), cfg.workspace_dir, name
            )
            await record_files(result, shown, name, configurable)
            await _audit(
                p,
                args,
                label,
                "error" if result.is_error else "success",
                _ms(started),
                text[:500] if result.is_error else None,
                text,
            )
            return ToolMessage(
                text,
                tool_call_id=call_id,
                name=name,
                status="error" if result.is_error else "success",
                artifact={"structured": result.structured_content, "args": args, **shown},
            )

        async def _audit(
            p: _Planned,
            args: dict[str, Any],
            decision: str,
            status: str,
            duration_ms: int | None,
            error: str | None,
            result: str | None = None,
        ) -> None:
            if audit is None:
                return
            await audit(
                {
                    "user_id": configurable.get("user_id"),
                    "thread_id": configurable.get("thread_id"),
                    "tool_call_id": p.call["id"] or "",
                    "server": p.spec.server if p.spec else None,
                    "tool": p.call["name"],
                    "risk": p.decision.risk.value if p.decision else None,
                    "decision": decision,
                    "status": status,
                    "duration_ms": duration_ms,
                    "args": args,
                    "error": error,
                    "run_id": configurable.get("run_id"),
                    "private": p.spec is not None and hub.holds_private_data(p.call["name"]),
                    "result": result,
                }
            )

        messages = await asyncio.gather(*(run(p) for p in planned))
        return {
            "messages": [m for m in messages if m is not None],
            "session_approvals": sorted(new_session_ok),
            "discovered_tools": sorted(discovered),
            "pending_inputs": waiting,
        }

    async def ask_input(state: AgentState, config: RunnableConfig) -> dict[str, Any]:
        """Pause on the server's own confirmation request, then repeat the call with the answer."""
        configurable = config.get("configurable", {})
        tool_context.set(ToolContext(configurable.get("user_id"), configurable.get("thread_id")))
        pending = state.get("pending_inputs") or []
        raw = interrupt(
            {"type": "approval_request", "requests": [input_request_item(p) for p in pending]}
        )
        responses: dict[str, ApprovalResponse] = raw if isinstance(raw, dict) else {}
        still: list[dict[str, Any]] = []

        async def resolve(p: dict[str, Any]) -> ToolMessage | None:
            call_id, name, args = p["tool_call_id"], p["name"], p.get("args") or {}
            answers = input_answers(p, responses.get(call_id, {}))
            choice = ", ".join(
                str(next(iter((a.get("content") or {}).values()), a.get("action")))
                for a in answers.values()
            )
            started = time.perf_counter()
            status, error = "success", None
            message: ToolMessage | None
            try:
                result = await hub.call_tool(
                    name,
                    args,
                    user_id=configurable.get("user_id"),
                    input_responses=elicit_responses(answers),
                    request_state=p.get("request_state"),
                )
            except ToolInputRequired as need:  # another question (or the answer was refused)
                still.append({**p, "request_state": need.request_state, "requests": need.requests})
                status = "input_required"
                message = None
            except Exception as exc:
                status, error = "error", f"{type(exc).__name__}: {exc}"
                message = ToolMessage(
                    f"Tool call failed: {error}", tool_call_id=call_id, name=name, status="error"
                )
            else:
                text, shown = _result_text(
                    result, result_cap(config, state["messages"], name), cfg.workspace_dir, name
                )
                await record_files(result, shown, name, configurable)
                if result.is_error:
                    status, error = "error", text[:500]
                message = ToolMessage(
                    text,
                    tool_call_id=call_id,
                    name=name,
                    status="error" if result.is_error else "success",
                    artifact={"structured": result.structured_content, "args": args, **shown},
                )
            if audit is not None:
                await audit(
                    {
                        "user_id": configurable.get("user_id"),
                        "thread_id": configurable.get("thread_id"),
                        "tool_call_id": call_id,
                        "server": p.get("server"),
                        "tool": name,
                        "risk": p.get("risk"),
                        "decision": f"server asked: {choice}"[:120],
                        "status": status,
                        "duration_ms": _ms(started),
                        "args": args,
                        "error": error,
                        "run_id": configurable.get("run_id"),
                    }
                )
            return message

        results = await asyncio.gather(*(resolve(p) for p in pending))
        return {"messages": [m for m in results if m is not None], "pending_inputs": still}

    async def limit(state: AgentState) -> dict[str, Any]:
        last = state["messages"][-1]
        assert isinstance(last, AIMessage)
        skipped = [
            ToolMessage(
                "Skipped: step limit reached.",
                tool_call_id=c["id"] or "",
                name=c["name"],
                status="error",
            )
            for c in last.tool_calls
        ]
        final = AIMessage(
            f"I stopped after {cfg.max_steps} steps without finishing. Here is where things "
            "stand; tell me how you'd like to continue."
        )
        return {"messages": [*skipped, final]}

    async def nudge(state: AgentState) -> dict[str, Any]:
        last = state["messages"][-1]
        if (is_empty_reply(last) or is_broken_reply(last)) and last.id:
            log.info("empty_reply_retry", broken=is_broken_reply(last))
            # Drop it (it would show as a blank or garbled answer) and ask again.
            return {
                "messages": [
                    RemoveMessage(id=last.id),
                    note(BROKEN_NUDGE if text_of(last).strip() else EMPTY_NUDGE),
                ],
                "nudges": state.get("nudges", 0) + 1,
            }
        if gave_up_on_picture(state) and last.id:
            log.info("picture_not_looked_at")
            # Drop the give-up answer: the conversation keeps only the answer after looking.
            return {
                "messages": [RemoveMessage(id=last.id), note(LOOK_NUDGE)],
                "nudges": state.get("nudges", 0) + 1,
            }
        return {"messages": [note(NUDGE)], "nudges": state.get("nudges", 0) + 1}

    def wants_grounding(state: AgentState) -> bool:
        """A final answer this turn made without looking anything up, while lookup tools were
        offered. With an understood message, only a fact needs it, and the always-offered
        (pinned) tools don't count as looking up: "pm of us" was answered with the time."""
        if not cfg.ground or state.get("grounded"):
            return False
        if not set(state.get("shown_tools") or []) & hub.fallback_tools():
            return False
        turn = current_turn(state["messages"])
        used = {c["name"] for m in turn if isinstance(m, AIMessage) for c in m.tool_calls}
        intent = Intent.from_state(state.get("intent"))
        if intent is None:
            return not used
        pinned = set(selector.pinned) if selector is not None else set()
        return intent.kind in ("fact", "task") and used <= pinned

    async def ground(state: AgentState, config: RunnableConfig) -> dict[str, Any]:
        """Ask the model whether the request is about the world; if so, look it up. An
        understood message already says so (see wants_grounding): no question needed."""
        last = state["messages"][-1]
        intent = Intent.from_state(state.get("intent"))
        if intent is not None and last.id:
            # An always-offered tool (the clock) counts when it fits the meaning: "what time
            # is it in Tokyo?" was sent on to a web search after time_now had answered it.
            used = {
                c["name"]
                for m in current_turn(state["messages"])
                if isinstance(m, AIMessage)
                for c in m.tool_calls
            }
            if used and selector is not None:
                fits = selector.clear_matches(
                    await selector.rank_scored(usable_specs(config), intent.meaning)
                )
                if used & fits:
                    log.info("ground_check", about_world=True, answer="tool fits")
                    return {"grounded": True}
            log.info("ground_check", about_world=True, answer="understood")
            return {"grounded": True, "messages": [RemoveMessage(id=last.id), note(GROUND_NUDGE)]}
        names = state.get("shown_tools") or []
        available = {s.qualified_name: s for s in usable_specs(config)}
        specs = [available[n] for n in names if n in available]
        partial = selector is not None and selector.active(list(available.values()))
        base = chat_model(config, state["messages"])
        # Asked without the answer: after "...based on general knowledge and does not require a
        # tool call", qwen3:8b judged "capital of australia" not to be about the world.
        earlier = state["messages"][:-1]
        before: dict[str, Any] = {**state, "messages": earlier}
        prepared = Prepared(earlier, state.get("summary"), {})
        if window is not None:
            prepared = await window.prepare(before, base)
        tool_defs, messages = compose(
            specs, partial, prepared, state.get("turn_context"), config=config
        )
        llm = base.bind_tools(tool_defs) if tool_defs else base
        try:
            reply = await llm.ainvoke(_line_ended([*messages, note(GROUND_QUESTION)]), config)
        except Exception as exc:
            log.warning("ground_check_failed", error=str(exc)[:200])
            return {"grounded": True}
        answer = text_of(reply).strip().lower()
        about_world = bool(getattr(reply, "tool_calls", None)) or answer.startswith("fact")
        log.info("ground_check", about_world=about_world, answer=answer[:20])
        if not about_world or not last.id:
            return {"grounded": True}
        return {"grounded": True, "messages": [RemoveMessage(id=last.id), note(GROUND_NUDGE)]}

    def after_ground(state: AgentState) -> Literal["agent", "__end__"]:
        return "agent" if isinstance(state["messages"][-1], HumanMessage) else "__end__"

    async def give_up(state: AgentState) -> dict[str, Any]:
        last = state["messages"][-1]
        reply = AIMessage(
            "Sorry, I couldn't produce an answer to that (the model's reply was empty or broken). "
            "Please ask again in other words, or choose another model under the message box."
        )
        return {"messages": [RemoveMessage(id=last.id), reply] if last.id else [reply]}

    async def check(state: AgentState, config: RunnableConfig) -> dict[str, Any]:
        """Reflection: is the answer complete? If not, send the agent back once."""
        used = state.get("reflections", 0) + 1
        try:
            verdict = await reflect(
                chat_model(config, state["messages"]), current_turn(state["messages"])
            )
        except Exception as exc:
            log.warning("reflect_failed", error=str(exc)[:200])
            return {"reflections": used}
        log.info("reflected", complete=verdict.complete)
        if verdict.complete or not verdict.missing.strip():
            return {"reflections": used}
        return {
            "reflections": used,
            "messages": [
                note(
                    "[system] A review of your answer found this gap: "
                    f"{verdict.missing.strip()[:500]}\nIf it is real, continue working (call tools "
                    "if needed) and then give the complete final answer. If the answer was "
                    "already complete, repeat it briefly."
                )
            ],
        }

    # ------------------------------------------------------------------ edges
    def route(
        state: AgentState,
    ) -> Literal["tools", "limit", "nudge", "give_up", "reflect", "ground", "__end__"]:
        last = state["messages"][-1]
        steps = state.get("steps", 0)
        if isinstance(last, AIMessage) and last.tool_calls:
            return "limit" if steps >= cfg.max_steps else "tools"
        if not isinstance(last, AIMessage) or steps >= cfg.max_steps - 1:
            return "__end__"
        if state.get("nudges", 0) < MAX_NUDGES and (
            is_empty_reply(last)
            or is_broken_reply(last)
            or announces_unfinished_work(last)
            or gave_up_on_picture(state)
        ):
            return "nudge"
        if is_empty_reply(last) or is_broken_reply(last):
            return "give_up"
        if wants_grounding(state):
            return "ground"
        if (
            cfg.reflect
            and state.get("reflections", 0) < MAX_REFLECTIONS
            and any(isinstance(m, ToolMessage) for m in current_turn(state["messages"]))
        ):
            return "reflect"
        return "__end__"

    def after_tools(state: AgentState) -> Literal["ask_input", "agent"]:
        return "ask_input" if state.get("pending_inputs") else "agent"

    def after_reflect(state: AgentState) -> Literal["agent", "__end__"]:
        return "agent" if isinstance(state["messages"][-1], HumanMessage) else "__end__"

    async def compact(state: AgentState) -> dict[str, Any]:
        """Never routed to: `after_turn` records its summary as this node's update, so the
        finished conversation stays finished (its only edge leads to the end)."""
        return {}

    async def after_turn(config: RunnableConfig) -> None:
        """Work done while the user reads the answer, so the next message starts sooner.

        1. Summarize older turns once the conversation nears the budget (instead of making the
           next message wait for it).
        2. With a local Ollama model: have it read the conversation as the next message will
           send it (same system prompt, tools, summary and history), so the next call finds
           it all in the prompt cache and reads only the new message. Cancelled when the user
           sends a message first."""
        snapshot = await compiled.aget_state(config)
        if snapshot.next or not snapshot.values.get("messages"):
            return  # waiting for an approval, or empty
        state = dict(snapshot.values)
        base = chat_model(config, state["messages"])
        prepared = Prepared(state["messages"], state.get("summary"), {})
        if window is not None:
            prepared = await window.prepare(state, base, at=cfg.summarize_after_turn_at)
            if prepared.updates:
                await compiled.aupdate_state(config, prepared.updates, as_node="compact")
        if not cfg.prewarm or not _is_ollama(base):
            return
        names = state.get("shown_tools") or []
        usable = usable_specs(config)
        by_name = {s.qualified_name: s for s in usable}
        specs = [by_name[n] for n in names if n in by_name]
        partial = selector is not None and selector.active(usable)
        tool_defs, messages = compose(specs, partial, prepared, None, config=config)
        # A stand-in for the next message: Ollama's template marks the last user message, so
        # the real conversation must not end on one here.
        messages.append(HumanMessage("…"))
        quiet = base.model_copy(update={"num_predict": 1})
        llm = quiet.bind_tools(tool_defs) if tool_defs else quiet
        started = time.perf_counter()
        await llm.ainvoke(_line_ended(messages))
        log.info("prompt_prewarmed", ms=_ms(started), tools=len(tool_defs), messages=len(messages))

    graph = StateGraph(AgentState)
    graph.add_node("prepare", prepare)
    graph.add_node("agent", agent)
    graph.add_node("tools", tools)
    graph.add_node("ask_input", ask_input)
    graph.add_node("limit", limit)
    graph.add_node("nudge", nudge)
    graph.add_node("give_up", give_up)
    graph.add_node("reflect", check)
    graph.add_node("ground", ground)
    graph.add_node("compact", compact)
    graph.add_edge(START, "prepare")
    graph.add_node("understand", understand)
    graph.add_edge("prepare", "understand")
    graph.add_conditional_edges("understand", after_understand)
    graph.add_conditional_edges("agent", route)
    graph.add_conditional_edges("tools", after_tools)
    graph.add_conditional_edges("ask_input", after_tools)
    graph.add_edge("limit", END)
    graph.add_edge("nudge", "agent")
    graph.add_edge("give_up", END)
    graph.add_conditional_edges("reflect", after_reflect)
    graph.add_conditional_edges("ground", after_ground)
    graph.add_edge("compact", END)
    compiled = graph.compile(checkpointer=checkpointer, name="nexus")
    compiled.nexus_after_turn = after_turn  # type: ignore[attr-defined]
    # For `nexus eval --selection`: the tools a state's next model call would be shown.
    compiled.nexus_visible_tools = visible_tools  # type: ignore[attr-defined]
    return compiled
