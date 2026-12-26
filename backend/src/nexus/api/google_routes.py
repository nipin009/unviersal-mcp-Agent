"""Sign in with Google.

`GET /auth/google/start` (the browser navigates there from the login page) sends the browser to
Google with a fresh state, nonce and PKCE challenge, kept in a signed, short-lived, HttpOnly
cookie scoped to the callback path. Google sends the browser back to
`GET /oauth/google/callback`; when the state matches the cookie the API exchanges the code,
finds or creates the user, and redirects to the web app with a one-time `login_code`, which the
app trades for a token at `POST /auth/google/exchange`. Errors redirect with `login_error`.
"""

from __future__ import annotations

import time
from urllib.parse import urlencode

import jwt
from fastapi import APIRouter, HTTPException, Request, status
from fastapi.responses import RedirectResponse
from pydantic import BaseModel

from nexus.api.auth_routes import TokenOut, UserOut
from nexus.api.deps import pool
from nexus.config import Settings
from nexus.observability.logging import get_logger
from nexus.security import google
from nexus.security.auth import ALGORITHM, User, google_user, issue_token

log = get_logger(__name__)
router = APIRouter(tags=["auth"])

COOKIE = "nexus_google_signin"
COOKIE_PATH = "/oauth/google"
FLOW_TTL_S = 600


def enabled(settings: Settings) -> bool:
    return bool(settings.google_client_id and settings.google_client_secret)


def redirect_uri(settings: Settings) -> str:
    return f"{settings.public_url.rstrip('/')}/oauth/google/callback"


def _signing_key(settings: Settings) -> str:
    return settings.jwt_secret.get_secret_value()


def _to_app(settings: Settings, **params: str) -> RedirectResponse:
    response = RedirectResponse(f"{settings.app_url.rstrip('/')}/?{urlencode(params)}", 303)
    response.delete_cookie(COOKIE, path=COOKIE_PATH)
    return response


@router.get("/auth/providers")
async def providers(request: Request) -> dict[str, bool]:
    """Which sign-in methods the login page offers, and what it must tell people."""
    settings: Settings = request.app.state.settings
    return {
        "password": settings.password_login,
        "google": enabled(settings),
        "visitors": settings.visitors,
        "admin_sees_private": settings.admin_sees_private,
        "free_plan": settings.llm_free_plan,
    }


@router.get("/auth/google/start", include_in_schema=False)
async def google_start(request: Request) -> RedirectResponse:
    settings: Settings = request.app.state.settings
    if not enabled(settings):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Google sign-in is not configured")
    assert settings.google_client_id is not None
    flow = google.new_flow()
    cookie = jwt.encode(
        {**flow, "exp": int(time.time()) + FLOW_TTL_S}, _signing_key(settings), ALGORITHM
    )
    response = RedirectResponse(
        google.authorize_url(settings.google_client_id, redirect_uri(settings), flow), 303
    )
    response.set_cookie(
        COOKIE,
        cookie,
        max_age=FLOW_TTL_S,
        path=COOKIE_PATH,
        httponly=True,
        samesite="lax",  # sent on Google's top-level redirect back to the callback
        secure=settings.public_url.startswith("https://"),
    )
    return response


@router.get("/oauth/google/callback", include_in_schema=False)
async def google_callback(
    request: Request, state: str = "", code: str | None = None, error: str | None = None
) -> RedirectResponse:
    settings: Settings = request.app.state.settings
    if not enabled(settings):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Google sign-in is not configured")
    assert settings.google_client_id and settings.google_client_secret
    if error:
        message = "Google sign-in was cancelled" if error == "access_denied" else error
        return _to_app(settings, login_error=message)
    try:
        flow = jwt.decode(request.cookies.get(COOKIE, ""), _signing_key(settings), [ALGORITHM])
    except jwt.PyJWTError:
        expired = "The sign-in took too long or was interrupted; try again"
        return _to_app(settings, login_error=expired)
    if not state or state != flow.get("state") or not code:
        return _to_app(settings, login_error="The sign-in could not be verified; try again")
    try:
        who = await google.exchange_code(
            settings.google_client_id,
            settings.google_client_secret.get_secret_value(),
            redirect_uri(settings),
            code,
            flow,
        )
    except google.GoogleAuthError as exc:
        log.warning("google_signin_failed", error=str(exc))
        return _to_app(settings, login_error=f"Google sign-in failed: {exc}")
    if not google.allowed(
        who.email,
        settings.google_allowed_emails,
        settings.google_allowed_domains,
        admin_email=settings.admin_email,
        anyone=settings.google_allow_anyone,
    ):
        log.info("google_signin_not_allowed", domain=who.email.rsplit("@", 1)[-1])
        return _to_app(settings, login_error=f"{who.email} is not allowed to sign in here")
    user = await google_user(pool(request), who.sub, who.email, who.name, settings.admin_email)
    if user is None:
        return _to_app(settings, login_error=f"The account {who.email} cannot sign in")
    log.info("google_signin", user_id=str(user.id))
    return _to_app(settings, login_code=request.app.state.login_codes.issue(user))


class ExchangeIn(BaseModel):
    code: str


@router.post("/auth/google/exchange")
async def google_exchange(body: ExchangeIn, request: Request) -> TokenOut:
    user: User | None = request.app.state.login_codes.redeem(body.code)
    if user is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "the sign-in link has expired")
    token, ttl = issue_token(request.app.state.settings, user)
    return TokenOut(access_token=token, expires_in=ttl, user=await UserOut.of(pool(request), user))
