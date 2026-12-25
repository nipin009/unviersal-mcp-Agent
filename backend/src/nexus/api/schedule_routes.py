"""Scheduled tasks: list, create, pause or resume, run now, delete (each user sees only their
own). The runs themselves are started by the scheduler (schedules/runner.py)."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, HTTPException, Request, status
from pydantic import BaseModel, Field

from nexus.api.deps import pool, runtime
from nexus.db.usage import DailyLimitError
from nexus.schedules import store
from nexus.schedules.runner import Scheduler
from nexus.schedules.timing import ScheduleError
from nexus.security.auth import CurrentUser

router = APIRouter(prefix="/schedules", tags=["schedules"])


class ScheduleIn(BaseModel):
    title: str = Field(min_length=1, max_length=80)
    prompt: str = Field(min_length=1, max_length=4000)
    at_time: str = Field(min_length=1, max_length=20, description="'08:00', '6:30 pm'")
    days: str = Field(default="daily", max_length=60)
    date: str | None = Field(
        default=None, max_length=30, description="one-time: 'tomorrow', 'fri', 'YYYY-MM-DD'"
    )
    timezone: str | None = Field(default=None, max_length=60)


class SchedulePatch(BaseModel):
    enabled: bool


def _scheduler(request: Request) -> Scheduler:
    sched: Scheduler | None = getattr(request.app.state, "scheduler", None)
    if sched is None:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "scheduled tasks are disabled")
    return sched


@router.get("")
async def list_schedules(user: CurrentUser, request: Request) -> list[dict[str, Any]]:
    _scheduler(request)
    return await store.list_for(pool(request), str(user.id))


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_schedule(body: ScheduleIn, user: CurrentUser, request: Request) -> dict[str, Any]:
    _scheduler(request)
    tz = body.timezone or runtime(request).settings.agent_timezone
    try:
        return await store.create(
            pool(request),
            str(user.id),
            body.title,
            body.prompt,
            body.at_time,
            body.days,
            tz,
            date=body.date,
        )
    except ScheduleError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc


@router.patch("/{schedule_id}")
async def update_schedule(
    schedule_id: uuid.UUID, body: SchedulePatch, user: CurrentUser, request: Request
) -> dict[str, Any]:
    _scheduler(request)
    try:
        s = await store.set_enabled(pool(request), str(user.id), str(schedule_id), body.enabled)
    except ScheduleError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
    if s is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "schedule not found")
    return s


@router.post("/{schedule_id}/run", status_code=status.HTTP_202_ACCEPTED)
async def run_now(schedule_id: uuid.UUID, user: CurrentUser, request: Request) -> dict[str, Any]:
    """Run the task once now (its regular times don't change)."""
    sched = _scheduler(request)
    s = await store.get(pool(request), str(user.id), str(schedule_id))
    if s is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "schedule not found")
    try:
        return {"thread_id": await sched.start(s)}
    except DailyLimitError as exc:
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, str(exc)) from exc


@router.delete("/{schedule_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_schedule(schedule_id: uuid.UUID, user: CurrentUser, request: Request) -> None:
    _scheduler(request)
    if not await store.delete(pool(request), str(user.id), str(schedule_id)):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "schedule not found")
