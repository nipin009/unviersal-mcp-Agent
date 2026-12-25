"""Sign in with Google (OpenID Connect, authorization code flow with PKCE).

The browser goes to Google from `/auth/google/start` and comes back to `/oauth/google/callback`;
the API exchanges the code for an ID token directly with Google's token endpoint. A token
received that way, over TLS from the endpoint itself, may be trusted without checking its
signature (OpenID Connect Core 3.1.3.7, point 6); its claims are still checked here: issuer,
audience, expiry, the nonce of this sign-in and a verified email.
"""

from __future__ import annotations

import base64
import hashlib
import secrets
import time
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlencode

import httpx
import jwt

AUTHORIZE_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"  # noqa: S105 - an endpoint, not a secret
ISSUERS = {"https://accounts.google.com", "accounts.google.com"}


class GoogleAuthError(Exception):
    """Sign-in failed; the message is safe to show the user."""


@dataclass(frozen=True)
class GoogleIdentity:
    sub: str
    email: str
    name: str


def new_flow() -> dict[str, str]:
    """State, nonce and PKCE verifier for one sign-in (kept in a short-lived cookie)."""
    return {
        "state": secrets.token_urlsafe(24),
        "nonce": secrets.token_urlsafe(24),
        "verifier": secrets.token_urlsafe(48),
    }


def challenge(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode()).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode()


def authorize_url(client_id: str, redirect_uri: str, flow: dict[str, str]) -> str:
    query = {
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": "openid email profile",
        "state": flow["state"],
        "nonce": flow["nonce"],
        "code_challenge": challenge(flow["verifier"]),
        "code_challenge_method": "S256",
        "prompt": "select_account",
    }
    return f"{AUTHORIZE_URL}?{urlencode(query)}"


def identity_from_id_token(
    id_token: str, client_id: str, nonce: str, now: float | None = None
) -> GoogleIdentity:
    try:
        claims: dict[str, Any] = jwt.decode(id_token, options={"verify_signature": False})
    except jwt.PyJWTError as exc:
        raise GoogleAuthError("Google returned an unreadable sign-in token") from exc
    now = time.time() if now is None else now
    if claims.get("iss") not in ISSUERS:
        raise GoogleAuthError("the sign-in token was not issued by Google")
    aud = claims.get("aud")
    if client_id not in (aud if isinstance(aud, list) else [aud]):
        raise GoogleAuthError("the sign-in token was issued for another app")
    if not isinstance(claims.get("exp"), int | float) or claims["exp"] < now - 60:
        raise GoogleAuthError("the sign-in token has expired; try again")
    if not nonce or claims.get("nonce") != nonce:
        raise GoogleAuthError("the sign-in token does not belong to this sign-in; try again")
    email = claims.get("email")
    if not isinstance(email, str) or not email or claims.get("email_verified") is not True:
        raise GoogleAuthError("this Google account has no verified email address")
    sub = claims.get("sub")
    if not isinstance(sub, str) or not sub:
        raise GoogleAuthError("Google returned no account id")
    name = claims.get("name")
    return GoogleIdentity(sub=sub, email=email, name=name if isinstance(name, str) else "")


async def exchange_code(
    client_id: str, client_secret: str, redirect_uri: str, code: str, flow: dict[str, str]
) -> GoogleIdentity:
    async with httpx.AsyncClient(timeout=15) as http:
        try:
            r = await http.post(
                TOKEN_URL,
                data={
                    "grant_type": "authorization_code",
                    "code": code,
                    "redirect_uri": redirect_uri,
                    "client_id": client_id,
                    "client_secret": client_secret,
                    "code_verifier": flow["verifier"],
                },
                headers={"Accept": "application/json"},
            )
        except httpx.HTTPError as exc:
            raise GoogleAuthError("could not reach Google; try again") from exc
    if r.status_code != 200:
        raise GoogleAuthError(f"Google refused the sign-in ({r.status_code})")
    id_token = r.json().get("id_token")
    if not isinstance(id_token, str):
        raise GoogleAuthError("Google returned no sign-in token")
    return identity_from_id_token(id_token, client_id, flow["nonce"])


def allowed(
    email: str,
    emails: list[str],
    domains: list[str],
    *,
    admin_email: str | None = None,
    anyone: bool = False,
) -> bool:
    """The admin, a listed email or a listed domain; everyone only when `anyone` is set."""
    if anyone:
        return True
    email = email.strip().lower()
    if admin_email and email == admin_email.strip().lower():
        return True
    domain = email.rsplit("@", 1)[-1]
    return email in {e.strip().lower() for e in emails} or domain in {
        d.strip().lower().lstrip("@") for d in domains
    }


class LoginCodes:
    """One-time codes that hand a finished Google sign-in to the web app: the callback
    redirects the browser to the app with a code, the app exchanges it for a token once."""

    def __init__(self, ttl_s: float = 120) -> None:
        self.ttl_s = ttl_s
        self._codes: dict[str, tuple[Any, float]] = {}

    def issue(self, user: Any) -> str:
        now = time.monotonic()
        self._codes = {k: v for k, v in self._codes.items() if v[1] > now}
        code = secrets.token_urlsafe(32)
        self._codes[code] = (user, now + self.ttl_s)
        return code

    def redeem(self, code: str) -> Any | None:
        found = self._codes.pop(code, None)
        if found is None or found[1] < time.monotonic():
            return None
        return found[0]
