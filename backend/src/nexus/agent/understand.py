"""Understanding a message before acting on it.

One short model call per user message, asked as a continuation of the conversation's own
prompt (so a local model's prompt cache covers everything before it), returns what the user
means:

- kind: fact | task | chat | writing | concept. A fact is looked up, never answered from the
  model's training data.
- meaning: the request rewritten to stand alone (abbreviations spelled out, follow-ups filled
  in from the conversation). Tool selection ranks tools against it: "pm of us" matched the
  clock tools ("pm" as the hour) and "of u.s." matched nothing.
- ambiguity: none | assume | ask. "assume" answers the most likely reading and says which;
  "ask" replies with one clarifying question and acts on nothing.

A reply that does not parse leaves the turn as it would be without this step.
"""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass
from typing import Any

KINDS = ("fact", "task", "chat", "writing", "concept")
AMBIGUITY = ("none", "assume", "ask")

# Short keys, empty fields left out: each output token costs qwen3:8b ~50 ms.
QUESTION = """[system] Before answering, work out what the user's latest message means, \
in the context of the conversation. Reply with only one line of JSON, leaving out empty fields:
{"kind": "...", "changes": false, "ambiguity": "...", "meaning": "...", "assumption": "...", \
"missing": "...", "question": "..."}

kind, one of:
- fact: asks about people, who holds an office or title, places, countries, organisations, \
events, dates, figures or anything else in the world, however well known. Not the user's own \
data: questions about their documents, files, accounts or databases are task
- task: asks you to do something with a tool, or asks about the user's own data (uploaded \
documents, files, email, calendar, databases), weather, the time, calculations, running \
code, reminders
- chat: greetings, thanks, small talk
- writing: write, rewrite, summarise or translate a text
- concept: explain a general idea, or maths, or code
changes: true if doing it would send, book, buy, pay, post, delete or change something \
(a message, an event, a file, an account); false if it only reads, finds or looks up.
ambiguity, one of:
- none: one clear reading
- assume: several readings, but one is clearly the most likely: take it
- ask: the readings lead to different actions and a wrong guess would be costly or could not \
be undone (deleting, sending, paying)
meaning: the user's request rewritten as one complete request that makes sense on its own \
(spell out abbreviations, fill in what a short follow-up refers to from the conversation). \
It is the user's request, not your answer and not a question to the user.
assumption: for assume, the reading you took, in a few words.
missing: for a task, the details needed to do it that neither the message nor the \
conversation gives and that you must not guess (which file, which person or address, \
which place, which date or time, which account or service). Not what a tool can find out \
(where a file is, a fact to look up): searching is part of the task. Leave it out when \
nothing is.
question: when ambiguity is ask or something is missing, one short, friendly question to \
the user that names what you need, e.g. "Which file should I send, and to whom?"."""


@dataclass(frozen=True)
class Intent:
    kind: str
    meaning: str
    ambiguity: str = "none"
    assumption: str = ""
    question: str = ""
    missing: str = ""
    changes: str = ""  # "true" when doing it would send, book, delete, pay or change something

    def needs_question(self) -> bool:
        """Ask instead of acting: a costly guess, or a missing detail for something that
        changes the world. qwen3:8b also named details a search finds ("find my resume":
        "the exact location"; "how many folders on desktop": "the exact path"), so for
        requests that only read, a missing detail is assumed and said instead."""
        # Read-only requests are never asked about: qwen3:8b also said "ask" for "according to
        # the transcript of <url>, what is the singer never gonna do?" (to confirm the video).
        return (
            bool(self.question)
            and self.changes == "true"
            and (self.ambiguity == "ask" or bool(self.missing))
        )

    def to_state(self) -> dict[str, str]:
        return asdict(self)

    @classmethod
    def from_state(cls, data: dict[str, Any] | None) -> Intent | None:
        if not data:
            return None
        try:
            return cls(**{k: str(data.get(k) or "") for k in asdict(cls("fact", ""))})
        except TypeError:
            return None


def parse_intent(text: str) -> Intent | None:
    """The JSON object in the model's reply, checked; None when unusable."""
    match = re.search(r"\{.*\}", text, re.DOTALL)
    if not match:
        return None
    try:
        data = json.loads(match.group(0))
    except json.JSONDecodeError:
        return None
    if not isinstance(data, dict):
        return None
    kind = str(data.get("kind", "")).strip().lower()
    meaning = str(data.get("meaning") or "").strip()
    if kind not in KINDS or not meaning:
        return None
    ambiguity = str(data.get("ambiguity", "none")).strip().lower()
    if ambiguity not in AMBIGUITY:
        ambiguity = "none"
    note = str(data.get("note") or "").strip()
    assumption = str(data.get("assumption") or (note if ambiguity == "assume" else "")).strip()
    question = str(data.get("question") or (note if ambiguity == "ask" else "")).strip()
    missing = str(data.get("missing") or "").strip()
    if missing.lower() in ("none", "nothing", "n/a"):
        missing = ""
    changes = "true" if str(data.get("changes")).strip().lower() == "true" else ""
    if ambiguity == "assume" and not assumption:
        ambiguity = "none"
    if not question and (ambiguity == "ask" or (changes and missing)):
        # qwen3:8b often names what is missing but leaves the question out, then goes ahead
        # ("book a meeting with John" -> a web search for how to book a meeting)
        if missing.endswith("?"):
            question = missing
        else:
            need = missing.rstrip(". ") or "a little more about what you want"
            question = f"Before I go ahead, I need to know: {need[0].lower() + need[1:]}."
    if not changes and ambiguity == "ask":
        # a read-only request: go ahead on the most likely reading instead of asking
        ambiguity = "assume" if assumption else "none"
    # A read-only request with something missing just goes ahead (the tools often find it):
    # turned into an assumption note ("not given: the specific file or section"), it left
    # qwen3:8b with an empty reply after one failed document search (pdf_lookup 0/3).
    return Intent(
        kind, meaning[:500], ambiguity, assumption[:200], question[:300], missing[:200], changes
    )


# Repeated right after the lookup's results, where a small model reads it: placed only before
# them (in the note after the user's message), no answer cited a website or offered a next step.
ANSWER_NOTE = (
    "[system] Answer from these results now. If they show the question rests on something "
    "untrue, say so first. Answer every part of the question briefly, name the website or URL "
    "the facts came from (not the tool), and end with one short offer of a useful next step."
)


def query_argument(schema: dict[str, Any]) -> str | None:
    """The argument of a search tool that takes the query: its first required string
    parameter, else its first string parameter."""
    props = schema.get("properties") or {}
    strings = [k for k, v in props.items() if isinstance(v, dict) and v.get("type") == "string"]
    required = [str(k) for k in schema.get("required") or [] if k in strings]
    found = required or [str(k) for k in strings]
    return found[0] if found else None


def intent_note(intent: Intent | None) -> str | None:
    """Guidance for the answer, added to the note after the user's message."""
    if intent is None:
        return None
    parts = []
    # Only for facts (answered after a lookup): for tasks the assumption is mostly trivial and
    # the model took the note for the answer ("The image contains a cafe receipt ...") or
    # stopped after restating it ("Taking the demo store database into account, I will ...").
    if intent.ambiguity == "assume" and intent.kind == "fact":
        parts.append(
            f"# How the message was read\nRead as: {intent.assumption}. Start your answer "
            'with that reading in a few words (e.g. "Taking Georgia as the country, ...").'
        )
    if intent.kind == "fact":
        parts.append(
            "# Facts\nThis asks about facts. Get them with a tool before answering: the tool "
            "that holds this information (a database, document or service you were given) if "
            "there is one, otherwise a web search. Answer from the results, not from memory.\n"
            "Your answer:\n"
            "- If the results show the question rests on something untrue (an office, person "
            "or event that doesn't exist), say so first, then give what is true.\n"
            "- Answer every part of the question, briefly.\n"
            "- Name the website or URL the facts came from (not the tool).\n"
            "- End with one short offer of a useful next step."
        )
    return "\n\n".join(parts) or None
