from __future__ import annotations

import base64
import binascii

from fastapi import APIRouter, HTTPException, Request, status
from pydantic import BaseModel, Field, field_validator

from nexus.api.deps import pool
from nexus.db.pool import Pool
from nexus.db.usage import DailyUsage
from nexus.security.auth import (
    CurrentUser,
    User,
    avatar_of,
    create_visitor,
    get_user_by_email,
    issue_token,
    update_profile,
    verify_password,
)

router = APIRouter(prefix="/auth", tags=["auth"])


class LoginRequest(BaseModel):
    email: str
    password: str


class UserOut(BaseModel):
    id: str
    email: str
    display_name: str
    is_admin: bool
    avatar: str | None = None  # data URL

    @classmethod
    async def of(cls, pool: Pool, u: User) -> UserOut:
        return cls(
            id=str(u.id),
            email=u.email,
            display_name=u.display_name,
            is_admin=u.is_admin,
            avatar=await avatar_of(pool, u.id),
        )


# The web app sends a 256 px square; other picture types (SVG can hold scripts) are refused.
AVATAR_MAX_CHARS = 200_000
_PICTURES = {"image/jpeg": b"\xff\xd8\xff", "image/png": b"\x89PNG\r\n\x1a\n"}


class ProfileIn(BaseModel):
    """Fields left out stay as they are; `avatar: null` removes the photo."""

    display_name: str | None = Field(None, max_length=80)
    avatar: str | None = Field(None, max_length=AVATAR_MAX_CHARS)

    @field_validator("display_name")
    @classmethod
    def _name(cls, value: str | None) -> str:
        name = " ".join("".join(c if c.isprintable() else " " for c in value or "").split())
        if not name:
            raise ValueError("the name can't be empty")
        return name

    @field_validator("avatar")
    @classmethod
    def _picture(cls, value: str | None) -> str | None:
        if value is None:
            return None
        head, _, data = value.partition(";base64,")
        magic = _PICTURES.get(head.removeprefix("data:"))
        try:
            content = base64.b64decode(data, validate=True)
        except (binascii.Error, ValueError):
            content = b""
        if magic is None or not content.startswith(magic):
            raise ValueError("the photo must be a JPEG or PNG picture")
        return value


class TokenOut(BaseModel):
    access_token: str
    token_type: str = "bearer"  # noqa: S105 - OAuth token type, not a secret
    expires_in: int
    user: UserOut


@router.post("/login")
async def login(body: LoginRequest, request: Request) -> TokenOut:
    if not request.app.state.settings.password_login:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "sign in with Google")
    throttle = request.app.state.login_throttle
    client = request.client.host if request.client else "unknown"
    if wait := throttle.retry_after(body.email, client):
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            "too many failed sign-in attempts; try again later",
            headers={"Retry-After": str(wait)},
        )
    found = await get_user_by_email(pool(request), body.email)
    if found is None or not verify_password(body.password, found[1]):
        throttle.failed(body.email, client)
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "invalid email or password")
    throttle.succeeded(body.email, client)
    token, ttl = issue_token(request.app.state.settings, found[0])
    user = await UserOut.of(pool(request), found[0])
    return TokenOut(access_token=token, expires_in=ttl, user=user)


@router.post("/visitor")
async def visitor(request: Request) -> TokenOut:
    """Start without signing in (NEXUS_VISITORS): a new user for this browser."""
    settings = request.app.state.settings
    if not settings.visitors:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "please sign in")
    throttle = request.app.state.visitor_throttle
    client = request.client.host if request.client else "unknown"
    if wait := throttle.retry_after("visitor", client):
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            "too many new visitors right now; try again later",
            headers={"Retry-After": str(wait)},
        )
    throttle.failed("visitor", client)  # counts every new visitor, not failures
    user = await create_visitor(pool(request))
    token, ttl = issue_token(settings, user)
    return TokenOut(access_token=token, expires_in=ttl, user=await UserOut.of(pool(request), user))


@router.get("/me")
async def me(user: CurrentUser, request: Request) -> UserOut:
    return await UserOut.of(pool(request), user)


@router.get("/usage")
async def usage(user: CurrentUser, request: Request) -> dict[str, int | None]:
    """Today's questions: `limit` null means unlimited (admins)."""
    daily: DailyUsage = request.app.state.usage
    limit = daily.limit("question")
    if user.is_admin or limit <= 0:
        return {"limit": None, "used": 0}
    return {"limit": limit, "used": min(await daily.used(str(user.id)), limit)}


@router.patch("/me")
async def update_me(body: ProfileIn, user: CurrentUser, request: Request) -> UserOut:
    """Change the signed-in user's own name or photo."""
    changes = {name: getattr(body, name) for name in body.model_fields_set}
    if changes:
        user = await update_profile(pool(request), user.id, changes)
    return await UserOut.of(pool(request), user)
