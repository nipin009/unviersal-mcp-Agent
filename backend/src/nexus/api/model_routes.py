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
    # The model that reads the user's own data instead of a hosted one, if any.
    private = registry.settings.private_model.partition(":")[2] or None
    options = [{**o.as_dict(), "private_model": private} for o in registry.options()]
    return {"default": registry.default_id, "options": options}
