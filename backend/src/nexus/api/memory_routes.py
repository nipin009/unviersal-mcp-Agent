"""The user's long-term memories: list, add, edit, delete (each user sees only their own)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request, status
from pydantic import BaseModel, Field

from nexus.api.deps import runtime
from nexus.memory.store import MemoryStore
from nexus.security.auth import CurrentUser

router = APIRouter(prefix="/memories", tags=["memory"])


class MemoryIn(BaseModel):
    text: str = Field(min_length=1, max_length=300)
    kind: str = Field(default="fact", pattern="^(fact|preference|instruction)$")


class MemoryPatch(BaseModel):
    text: str = Field(min_length=1, max_length=300)


def _memory(request: Request) -> MemoryStore:
    mem = runtime(request).memory
    if mem is None:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "long-term memory is disabled")
    return mem


@router.get("")
async def list_memories(
    user: CurrentUser, request: Request, q: str | None = None
) -> list[dict[str, Any]]:
    mem = _memory(request)
    items = await mem.search(str(user.id), q, limit=20) if q else await mem.list(str(user.id))
    return [m.as_dict() for m in items]


@router.post("", status_code=status.HTTP_201_CREATED)
async def add_memory(body: MemoryIn, user: CurrentUser, request: Request) -> dict[str, Any]:
    mem = _memory(request)
    key = await mem.add(str(user.id), body.text.strip(), body.kind)
    m = await mem.get(str(user.id), key)
    assert m is not None
    return m.as_dict()


@router.patch("/{memory_id}")
async def edit_memory(
    memory_id: str, body: MemoryPatch, user: CurrentUser, request: Request
) -> dict[str, Any]:
    mem = _memory(request)
    if not await mem.update(str(user.id), memory_id, body.text.strip()):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "memory not found")
    m = await mem.get(str(user.id), memory_id)
    assert m is not None
    return m.as_dict()


@router.delete("/{memory_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_memory(memory_id: str, user: CurrentUser, request: Request) -> None:
    if not await _memory(request).delete(str(user.id), memory_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "memory not found")
