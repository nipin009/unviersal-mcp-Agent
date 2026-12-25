"""Editing one's own profile: name and photo."""

from __future__ import annotations

import base64

import pytest
from nexus.api.auth_routes import AVATAR_MAX_CHARS, ProfileIn
from nexus.config import Settings
from pydantic import ValidationError
from test_api import login, running_app

JPEG = "data:image/jpeg;base64," + base64.b64encode(b"\xff\xd8\xff\xe0 picture").decode()


def test_name_is_tidied_and_never_empty() -> None:
    assert ProfileIn(display_name="  Asha \n\t Rao\x00 ").display_name == "Asha Rao"
    assert ProfileIn(display_name="आशा राव").display_name == "आशा राव"
    for bad in ("", "   ", "\n", None, "x" * 81):
        with pytest.raises(ValidationError):
            ProfileIn(display_name=bad)


def test_photo_must_be_a_small_jpeg_or_png() -> None:
    assert ProfileIn(avatar=JPEG).avatar == JPEG
    assert ProfileIn(avatar=None).avatar is None
    svg = base64.b64encode(b"<svg onload=alert(1)>").decode()
    for bad in (
        f"data:image/svg+xml;base64,{svg}",
        f"data:image/jpeg;base64,{svg}",  # not what it says it is
        "data:image/jpeg;base64,***",
        "https://example.com/me.jpg",
        "",
        JPEG + "A" * AVATAR_MAX_CHARS,
    ):
        with pytest.raises(ValidationError):
            ProfileIn(avatar=bad)


@pytest.mark.integration
async def test_profile_through_the_api(test_settings: Settings) -> None:
    async with running_app(test_settings, []) as (client, _):
        h = await login(client)
        before = (await client.get("/auth/me", headers=h)).json()
        r = await client.patch("/auth/me", headers=h, json={"display_name": "Asha Rao"})
        assert r.status_code == 200 and r.json() == {**before, "display_name": "Asha Rao"}
        r = await client.patch("/auth/me", headers=h, json={"avatar": JPEG})
        assert r.json()["avatar"] == JPEG and r.json()["display_name"] == "Asha Rao"
        # what isn't the user's to change is ignored
        r = await client.patch("/auth/me", headers=h, json={"is_admin": False, "email": "x@y.z"})
        assert r.json()["is_admin"] == before["is_admin"] and r.json()["email"] == before["email"]
        assert (await client.get("/auth/me", headers=h)).json()["avatar"] == JPEG
        r = await client.patch("/auth/me", headers=h, json={"avatar": None})
        assert r.json()["avatar"] is None and r.json()["display_name"] == "Asha Rao"
        assert (await client.patch("/auth/me", json={"display_name": "x"})).status_code == 401
