"""Sign in with Google: the checks that need no database or network."""

from __future__ import annotations

import time
from typing import Any
from urllib.parse import parse_qs, urlparse

import jwt
import pytest
from nexus.security.google import (
    GoogleAuthError,
    LoginCodes,
    allowed,
    authorize_url,
    challenge,
    identity_from_id_token,
    new_flow,
)

CLIENT = "client-123.apps.googleusercontent.com"


def token(**overrides: Any) -> str:
    claims = {
        "iss": "https://accounts.google.com",
        "aud": CLIENT,
        "sub": "1001",
        "email": "ada@example.com",
        "email_verified": True,
        "name": "Ada",
        "nonce": "n1",
        "exp": int(time.time()) + 600,
    }
    claims.update(overrides)
    claims = {k: v for k, v in claims.items() if v is not None}
    return jwt.encode(claims, "any-key-google-would-have-signed-with", "HS256")


def test_authorize_url_carries_state_nonce_and_pkce() -> None:
    flow = new_flow()
    url = authorize_url(CLIENT, "https://demo.example/oauth/google/callback", flow)
    q = {k: v[0] for k, v in parse_qs(urlparse(url).query).items()}
    assert url.startswith("https://accounts.google.com/")
    assert q["client_id"] == CLIENT and q["response_type"] == "code"
    assert q["redirect_uri"] == "https://demo.example/oauth/google/callback"
    assert q["scope"] == "openid email profile"
    assert q["state"] == flow["state"] and q["nonce"] == flow["nonce"]
    assert (
        q["code_challenge"] == challenge(flow["verifier"]) and q["code_challenge_method"] == "S256"
    )
    assert flow["verifier"] not in url


def test_pkce_challenge_matches_rfc7636_example() -> None:
    verifier = "dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk"
    assert challenge(verifier) == "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM"


def test_identity_from_valid_token() -> None:
    who = identity_from_id_token(token(), CLIENT, "n1")
    assert (who.sub, who.email, who.name) == ("1001", "ada@example.com", "Ada")
    # Google's older issuer form and a list audience are accepted too.
    assert identity_from_id_token(token(iss="accounts.google.com", aud=[CLIENT]), CLIENT, "n1")


@pytest.mark.parametrize(
    ("overrides", "nonce", "reason"),
    [
        ({"iss": "https://evil.example"}, "n1", "not issued by Google"),
        ({"aud": "someone-else"}, "n1", "another app"),
        ({"exp": int(time.time()) - 3600}, "n1", "expired"),
        ({}, "other-nonce", "does not belong"),
        ({}, "", "does not belong"),
        ({"email_verified": False}, "n1", "verified email"),
        ({"email": None}, "n1", "verified email"),
        ({"sub": None}, "n1", "account id"),
    ],
)
def test_identity_rejects_bad_tokens(overrides: dict[str, Any], nonce: str, reason: str) -> None:
    with pytest.raises(GoogleAuthError, match=reason):
        identity_from_id_token(token(**overrides), CLIENT, nonce)


def test_identity_rejects_garbage() -> None:
    with pytest.raises(GoogleAuthError, match="unreadable"):
        identity_from_id_token("not-a-jwt", CLIENT, "n1")


def test_allowed_lists() -> None:
    assert not allowed("anyone@gmail.com", [], [])  # empty lists do not mean everyone
    assert allowed("anyone@gmail.com", [], [], anyone=True)
    assert allowed("Boss@Example.com", [], [], admin_email="boss@example.com")
    assert allowed("boss@example.com", [], ["corp.example"], admin_email="boss@example.com")
    assert not allowed("anyone@gmail.com", [], [], admin_email="boss@example.com")
    assert not allowed("", [], [], admin_email="")
    assert allowed("Ada@Example.com", ["ada@example.com"], [])
    assert allowed("bob@corp.example", [], ["@corp.example"])
    assert not allowed("bob@other.example", ["ada@example.com"], ["corp.example"])
    assert not allowed("bob@evilcorp.example", [], ["corp.example"])


def test_login_codes_are_single_use_and_expire() -> None:
    codes = LoginCodes(ttl_s=60)
    code = codes.issue("user-1")
    assert codes.redeem("wrong") is None
    assert codes.redeem(code) == "user-1"
    assert codes.redeem(code) is None
    expired = LoginCodes(ttl_s=-1)
    assert expired.redeem(expired.issue("user-2")) is None
