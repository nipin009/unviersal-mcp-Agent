"""The chat models a conversation can use (see nexus.llm.catalog)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request

from nexus.api.deps import runtime
from nexus.security.auth import CurrentUser

router = APIRouter(prefix="/models", tags=["models"])


@router.get("")
async def list_models(user: CurrentUser, request: Request) -> dict[str, Any]:
    registry = runtime(request).models
    if registry is None:
        return {"default": None, "options": []}
    return {"default": registry.default_id, "options": [o.as_dict() for o in registry.options()]}
