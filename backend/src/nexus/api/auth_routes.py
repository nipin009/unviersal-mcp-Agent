from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request, status
from pydantic import BaseModel

from nexus.api.deps import pool
from nexus.security.auth import CurrentUser, User, get_user_by_email, issue_token, verify_password

router = APIRouter(prefix="/auth", tags=["auth"])


class LoginRequest(BaseModel):
    email: str
    password: str


class UserOut(BaseModel):
    id: str
    email: str
    display_name: str
    is_admin: bool

    @classmethod
    def of(cls, u: User) -> UserOut:
        return cls(id=str(u.id), email=u.email, display_name=u.display_name, is_admin=u.is_admin)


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
    throttle.succeeded(body.email)
    token, ttl = issue_token(request.app.state.settings, found[0])
    return TokenOut(access_token=token, expires_in=ttl, user=UserOut.of(found[0]))


@router.get("/me")
async def me(user: CurrentUser) -> UserOut:
    return UserOut.of(user)
