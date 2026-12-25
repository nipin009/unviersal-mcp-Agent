"""The `schedules` tool set: lets the user set up, list and remove scheduled tasks by asking in
the chat ("every weekday at 8, give me the top tech news")."""

from __future__ import annotations

import json
import re
from typing import Any

from mcp.types import CallToolResult, ToolAnnotations

from nexus.db.pool import Pool
from nexus.mcp.hub import ToolSpec, qualify
from nexus.mcp.local import current_context, text_result
from nexus.schedules import store
from nexus.schedules.timing import ScheduleError

NAME = "schedules"
CREATE = qualify(NAME, "create")

# A request to repeat something: "every weekday", "each Monday", "daily at 6 pm". Such requests
# share few words with the create tool and mostly match the task itself (the weather tool for
# "every weekday at 7:30, tell me the weather"), so retrieval alone left the tool out (measured:
# rank 6 of 134, below the relevance cut; "each Monday ... GitHub issues": rank 45).
_RECURRING = re.compile(
    r"\b(?:every|each)\s+(?:other\s+)?(?:day|weekday|weekend|morning|evening|night|afternoon"
    r"|week|month|hour|mon|tue|wed|thu|fri|sat|sun)"
    r"|\b(?:daily|weekly|nightly|hourly)\s+(?:at|on|in)\b"
    r"|\bon\s+weekdays\b",
    re.IGNORECASE,
)
# A request for something later, once: "remind me tomorrow at 9", "set a reminder".
_REMINDER = re.compile(r"\bremind\s+(?:me|us)\b|\breminder\b", re.IGNORECASE)


def wants_schedule(request: str) -> bool:
    """Whether the request asks for something to happen at set times: repeatedly, or once
    later (a reminder)."""
    return bool(_RECURRING.search(request) or _REMINDER.search(request))


_TOOLS: dict[str, tuple[str, dict[str, Any], ToolAnnotations]] = {
    "create": (
        "Schedule a task that Hugo runs by itself at a set time, repeating (e.g. every "
        "weekday at 08:00) or once later (a reminder); each run's answer appears as a new "
        "conversation. Use it when the user asks for something regularly ('every morning', "
        "'each Monday', 'daily at 6 pm') or to be reminded ('remind me tomorrow at 9 to ...', "
        "'in 20 minutes').",
        {
            "type": "object",
            "properties": {
                "title": {"type": "string", "description": "Short name, e.g. 'Tech news'"},
                "task": {
                    "type": "string",
                    "description": "What to do at each run, as a complete request without the "
                    "timing, e.g. 'Give me the 5 most important tech news stories of today "
                    "with links.' For a reminder: 'Remind me to call the bank.'",
                },
                "time": {
                    "type": "string",
                    "description": "Time of day, e.g. '08:00' or '6 pm'; or 'in 20 minutes', "
                    "'in 2 hours' for a one-time task",
                },
                "date": {
                    "type": "string",
                    "description": "Only for a one-time task: 'today', 'tomorrow', a weekday "
                    "name or YYYY-MM-DD. Leave out for repeating tasks.",
                },
                "days": {
                    "type": "string",
                    "description": "'daily', 'weekdays', 'weekends', or days like 'mon,thu'",
                    "default": "daily",
                },
            },
            "required": ["title", "task", "time"],
        },
        ToolAnnotations(read_only_hint=False, destructive_hint=False, open_world_hint=False),
    ),
    "list": (
        "List the user's scheduled tasks with their times, next run and last result.",
        {"type": "object", "properties": {}},
        ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False),
    ),
    "delete": (
        "Delete one of the user's scheduled tasks so it no longer runs.",
        {
            "type": "object",
            "properties": {
                "schedule": {"type": "string", "description": "The schedule's title or id"},
            },
            "required": ["schedule"],
        },
        ToolAnnotations(read_only_hint=False, destructive_hint=True, open_world_hint=False),
    ),
}


def _brief(s: dict[str, Any]) -> dict[str, Any]:
    nxt = s.get("next_run_at")
    return {
        "id": str(s["id"]),
        "title": s["title"],
        "task": s["prompt"],
        "when": s["when"] + f" ({s['timezone']})",
        "enabled": s["enabled"],
        "next_run": nxt.isoformat(timespec="minutes") if nxt else None,
        "last_status": s.get("last_status"),
    }


class ScheduleTools:
    name = NAME
    private_data = False
    description = (
        "Scheduled tasks and reminders: requests Hugo runs by itself at set times (daily, on "
        "weekdays, on chosen days, or once later), each answer in a new conversation."
    )
    instructions = ""
    core_tools: list[str]

    def __init__(self, pool: Pool, timezone: str) -> None:
        self.pool = pool
        self.timezone = timezone
        self.core_tools = ["create", "list"]
        self._specs = [
            ToolSpec(
                server=NAME,
                name=tool,
                qualified_name=qualify(NAME, tool),
                description=desc,
                input_schema=schema,
                annotations=ann,
            )
            for tool, (desc, schema, ann) in _TOOLS.items()
        ]

    def tools(self) -> list[ToolSpec]:
        return list(self._specs)

    async def call(self, tool: str, arguments: dict[str, Any]) -> CallToolResult:
        user_id = current_context().user_id
        if user_id is None:
            return text_result("Scheduled tasks need a signed-in user.", is_error=True)
        try:
            if tool == "create":
                s = await store.create(
                    self.pool,
                    user_id,
                    str(arguments.get("title", "")),
                    str(arguments.get("task", "")),
                    str(arguments.get("time", "")),
                    str(arguments.get("days") or "daily"),
                    self.timezone,
                    date=str(arguments["date"]) if arguments.get("date") else None,
                )
                return _json({"created": _brief(s)})
            if tool == "list":
                items = await store.list_for(self.pool, user_id)
                return _json({"schedules": [_brief(s) for s in items]})
            if tool == "delete":
                ref = str(arguments.get("schedule", ""))
                found = await store.find(self.pool, user_id, ref)
                if found is None or not await store.delete(self.pool, user_id, str(found["id"])):
                    return text_result(f"No schedule called {ref!r}.", is_error=True)
                return _json({"deleted": found["title"]})
        except ScheduleError as exc:
            return text_result(str(exc), is_error=True)
        return text_result(f"Unknown tool {tool!r}.", is_error=True)


def _json(data: dict[str, Any]) -> CallToolResult:
    return text_result(json.dumps(data, ensure_ascii=False, default=str))
