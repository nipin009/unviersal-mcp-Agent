"""Understanding a message before acting on it.

One short model call per user message, asked as a continuation of the conversation's own
prompt (so a local model's prompt cache covers everything before it), returns what the user
means:

- kind: fact | task | chat | writing | concept. A fact is looked up, never answered from the
  model's training data.
- meaning: the request rewritten to stand alone (abbreviations spelled out, follow-ups filled
  in from the conversation). Tool selection ranks tools against it: "pm of us" matched the
  clock tools ("pm" as the hour) and "of u.s." matched nothing.
- ambiguity: none | assume | ask. "assume" is for a shorthand with one obvious meaning and
  says the reading; "ask" replies with one clarifying question and acts on nothing.
- missing: details only the user can give (a place, a date, which one of several). The user
  gets a question instead of an answer built on a value the model picked.

A reply that does not parse leaves the turn as it would be without this step.
"""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass
from datetime import date, timedelta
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
- assume: only a shorthand with one obvious meaning (an abbreviation, a short follow-up the \
conversation explains): anyone asking would want the same answer
- ask: the message can reasonably mean different things that need different answers or \
actions (which Georgia, which match, which account), or it is too vague to act on. Not when \
a tool settles it: a question that may rest on something untrue ("pm of us": look it up, the \
US has a president) or the user's own file or item ("find my resume": search for it)
meaning: the user's request rewritten as one complete request that makes sense on its own \
(spell out abbreviations, fill in what a short follow-up refers to from the conversation). \
It is the user's request, not your answer and not a question to the user.
assumption: for assume, the reading you took, in a few words.
missing: the details needed to answer or do it that neither the message nor the \
conversation gives and that only the user can tell you (which place, which date or time, \
which person or address, which file or item of several, an amount, a currency, a budget). \
If you would have to pick a value yourself (a city, a currency, a date, a default), it is \
missing: don't pick one. Not what a tool can find out (where a file is, what a folder holds, \
a fact to look up): searching is part of the task. Leave it out when nothing is.
question: when ambiguity is ask or something is missing, one short, friendly question to \
the user that names what you need, e.g. "Which file should I send, and to whom?"."""


# A missing detail that is only where the user's own file or folder is, or its name.
_FILE_WHEREABOUTS = re.compile(
    r"\b(?:location|path|where|name|called)\b.*\b(?:file|document|folder|directory|resume|cv)s?\b"
    r"|\b(?:file|document|folder|directory|resume|cv)s?\b.*\b(?:location|path|name)\b",
    re.IGNORECASE,
)
# An account that isn't connected is not a detail to ask for ("could you tell me the calendar
# access?"): the answer itself says where to connect it.
_ACCESS = re.compile(
    r"\b(?:access|permissions?|connect(?:ed|ion)?|sign(?:ed)?[- ]?in|log[- ]?in|credentials"
    r"|authori[sz]\w*)\b",
    re.IGNORECASE,
)
# A flight search that already names both places and a day. qwen3:8b then still asked for "the
# passenger details, return date, class preference, and budget", or "the specific date for next
# Friday"; telling it in the prompt that these are optional made it ask for more of them.
_FLIGHT_ROUTE = re.compile(r"\b(?:flights?|air ?fares?|fly)\b.*\bfrom\s+\w.*\bto\s+\w", re.I | re.S)
_DAY_NAMES = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
_DAY_GIVEN = re.compile(
    r"\b(?:today|tonight|tomorrow|" + "|".join(_DAY_NAMES) + r"|\d{1,2}[/.-]\d{1,2}|\d{4}-\d\d-\d\d"
    r"|\d{1,2}(?:st|nd|rd|th)?\s+(?:of\s+)?(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*"
    r"|(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\s+\d{1,2})\b",
    re.IGNORECASE,
)
_FLIGHT_EXTRA = re.compile(
    r"\b(?:passengers?|travell?ers?|adults|return|round|one-way|class|cabin|airlines?|budget"
    r"|dates?|days?|times?|preferences?|specifics|details)\b",
    re.IGNORECASE,
)


def _only_flight_extras(meaning: str, missing: str) -> bool:
    """Whether everything `missing` is optional for this flight search. Anything else in it
    (an email address to send the result to) still needs asking."""
    if not (_FLIGHT_ROUTE.search(meaning) and _DAY_GIVEN.search(meaning)):
        return False
    parts = [p for p in re.split(r",|;|\band\b|\bor\b", missing) if p.strip(" .?")]
    return bool(parts) and all(_FLIGHT_EXTRA.search(p) for p in parts)


_COMING_DAY = re.compile(
    rf"\b(this|next|coming|upcoming)\s+({'|'.join(_DAY_NAMES)})\b", re.IGNORECASE
)


_MONTHS = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]
_DAY_MONTH = re.compile(
    rf"\b(\d{{1,2}})(?:st|nd|rd|th)?\s+(?:of\s+)?({'|'.join(_MONTHS)})[a-z]*\b(?!,?\s+\d{{4}})"
    rf"|\b({'|'.join(_MONTHS)})[a-z]*\s+(\d{{1,2}})(?:st|nd|rd|th)?\b(?!,?\s+\d{{4}})",
    re.IGNORECASE,
)
_AHEAD = re.compile(r"\b(?:flights?|fly|air ?fares?|book|remind)\b", re.IGNORECASE)


def _next_year_days(request: str, today: date) -> list[str]:
    """Days given without a year that fall next year, for requests that look ahead: in December
    qwen3:8b searched flights "on 15 January" in the January already gone."""
    lines = []
    for d1, m1, m2, d2 in _DAY_MONTH.findall(request) if _AHEAD.search(request) else []:
        month = _MONTHS.index((m1 or m2).lower()) + 1
        try:
            if date(today.year, month, int(d1 or d2)) < today:
                day = date(today.year + 1, month, int(d1 or d2))
                lines.append(f"{day.day} {day:%B} is {day:%Y-%m-%d}.")
        except ValueError:  # 31 February, or 29 February of another year
            continue
    return list(dict.fromkeys(lines))


def dates_note(request: str, today: date) -> str | None:
    """The dates of "next Friday" and the like. The system prompt gives only today's date, and
    qwen3:8b counts badly from it: on Friday 25 December it searched flights for "next Friday"
    on the 25th, or asked whether that was the 28th."""
    lines = []
    for word, name in dict.fromkeys(
        (w.lower(), d.lower()) for w, d in _COMING_DAY.findall(request)
    ):
        ahead = (_DAY_NAMES.index(name) - today.weekday()) % 7
        if ahead == 0 and word != "this":
            ahead = 7
        day = today + timedelta(days=ahead)
        lines.append(f"{word.capitalize()} {name.capitalize()} is {day:%Y-%m-%d}.")
    lines += _next_year_days(request, today)
    return "# Dates\n" + " ".join(lines) if lines else None


_DETERMINERS = ("the ", "a ", "an ", "which ", "what ", "where ", "when ", "who ", "how ", "your ")


def _need(missing: str) -> str:
    """A missing detail as the object of "could you tell me ...": "Target currency." ->
    "the target currency"."""
    need = missing.strip().rstrip(".?! ")
    if not need:
        return "a little more about what you want"
    need = need[0].lower() + need[1:]
    return need if need.startswith(_DETERMINERS) else f"the {need}"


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
        """Ask instead of acting when the message is unclear or a detail only the user knows
        is missing, whether the request changes something or only reads: an answer built on a
        guessed city, currency or reading is not what the user asked for."""
        return bool(self.question) and (self.ambiguity == "ask" or bool(self.missing))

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
    if not changes and _FILE_WHEREABOUTS.search(missing or question):
        # where the user's own file is, or what it is called, is what the search finds:
        # qwen3:8b asked "the specific location or name of the resume file" for "find my resume"
        missing = question = ""
        if ambiguity == "ask":
            ambiguity = "none"
    if _ACCESS.search(missing) or _only_flight_extras(meaning, missing):
        missing = question = ""
        if ambiguity == "ask":
            ambiguity = "none"
    if ambiguity == "assume" and not assumption:
        ambiguity = "none"
    if not question and (ambiguity == "ask" or missing):
        # qwen3:8b often names what is missing but leaves the question out, then goes ahead
        # ("book a meeting with John" -> a web search for how to book a meeting)
        if missing.endswith("?"):
            question = missing
        else:
            question = f"Before I go ahead, could you tell me {_need(missing)}?"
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
