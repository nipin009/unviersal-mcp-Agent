"""Voice messages: decoding recordings and the transcribe route (no model is loaded)."""

from __future__ import annotations

import asyncio
import io
import math
import struct
import threading
import uuid
import wave
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from nexus.api import speech_routes
from nexus.db.usage import DailyLimitError
from nexus.security.auth import User, current_user
from nexus.speech import SAMPLE_RATE, SpeechError, Transcriber, decode


def wav(seconds: float, rate: int = 44_100) -> bytes:
    """A stereo tone, to check mixing down and resampling."""
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(rate)
        tone = (int(9000 * math.sin(i * 0.06)) for i in range(int(seconds * rate)))
        w.writeframes(b"".join(struct.pack("<hh", s, s) for s in tone))
    return out.getvalue()


def test_decode_gives_mono_16k_float() -> None:
    audio = decode(wav(1.0))
    assert audio.ndim == 1 and str(audio.dtype) == "float32"
    assert abs(audio.size - SAMPLE_RATE) < 200
    assert 0.1 < abs(audio).max() <= 1.0


def test_decode_refuses_long_and_broken_recordings() -> None:
    with pytest.raises(SpeechError, match="longer than"):
        decode(wav(3.0), max_seconds=2)
    for junk in (b"", b"not audio at all"):
        with pytest.raises(SpeechError):
            decode(junk)


def test_language_setting() -> None:
    assert Transcriber("small", Path("x")).language is None  # detected
    assert Transcriber("small", Path("x"), " HI ").language == "hi"


class Engine:
    """Stands in for WhisperModel: hears nothing in silence, "hello" in anything else."""

    def __init__(self, broken: bool) -> None:
        self.broken = broken

    def transcribe(self, audio: Any, **_: Any) -> tuple[Any, Any]:
        if self.broken:
            raise RuntimeError("Metal error")
        said = [SimpleNamespace(text=" hello "), SimpleNamespace(text="there ")]
        return iter(said), SimpleNamespace(duration=1.0, language="en")


def test_falls_back_to_the_cpu_once(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    loaded: list[tuple[str, str]] = []

    def model(name: str, *, device: str, **_: Any) -> Engine:
        loaded.append((name, device))
        return Engine(broken=device == "mps")

    monkeypatch.setattr("faster_whisper.WhisperModel", model)
    monkeypatch.setattr("nexus.speech.has_apple_gpu", lambda: True)
    transcriber = Transcriber("auto", tmp_path / "models")
    assert transcriber(wav(0.5)) == "hello there"
    assert transcriber(wav(0.5)) == "hello there"  # stays on the CPU, model kept loaded
    assert loaded == [("large-v3-turbo", "mps"), ("small", "cpu")]


def test_a_named_model_is_used_as_is(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    loaded: list[tuple[str, str]] = []

    def model(name: str, *, device: str, **_: Any) -> Engine:
        loaded.append((name, device))
        return Engine(broken=False)

    monkeypatch.setattr("faster_whisper.WhisperModel", model)
    monkeypatch.setattr("nexus.speech.has_apple_gpu", lambda: False)
    assert Transcriber("medium", tmp_path)(wav(0.5)) == "hello there"
    assert loaded == [("medium", "cpu")]


USER = User(id=uuid.uuid4(), email="a@b.c", display_name="A", is_admin=False)


class NoLimit:
    async def take(self, user_id: str, kind: str) -> None:
        assert kind == "voice"


class UsedUp:
    async def take(self, user_id: str, kind: str) -> None:
        raise DailyLimitError("You have used all 30 voice messages for today.")


def client_for(
    transcriber: Callable[[bytes], str] | None, usage: object | None = None
) -> httpx.AsyncClient:
    app = FastAPI()
    app.include_router(speech_routes.router)
    app.state.transcriber = transcriber
    app.state.transcribing = set()
    app.state.usage = usage or NoLimit()
    app.dependency_overrides[current_user] = lambda: USER
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")


FILE = {"file": ("voice.webm", b"abc", "audio/webm")}


async def test_route_returns_the_text() -> None:
    async with client_for(lambda data: f"heard {len(data)} bytes") as c:
        assert (await c.get("/speech")).json() == {"enabled": True}
        r = await c.post("/speech/transcribe", files=FILE)
        assert r.status_code == 200 and r.json() == {"text": "heard 3 bytes"}


async def test_the_daily_limit_applies_to_voice() -> None:
    async with client_for(lambda data: "heard", UsedUp()) as c:
        r = await c.post("/speech/transcribe", files=FILE)
        assert r.status_code == 429 and "30 voice messages" in r.json()["detail"]


async def test_route_when_off_or_failing(monkeypatch: pytest.MonkeyPatch) -> None:
    async with client_for(None) as c:
        assert (await c.get("/speech")).json() == {"enabled": False}
        assert (await c.post("/speech/transcribe", files=FILE)).status_code == 503

    def unreadable(_: bytes) -> str:
        raise SpeechError("the recording can't be read")

    async with client_for(unreadable) as c:
        r = await c.post("/speech/transcribe", files=FILE)
        assert r.status_code == 422 and r.json()["detail"] == "the recording can't be read"

    def broken(_: bytes) -> str:
        raise RuntimeError("no such file: /secret/path")

    async with client_for(broken) as c:
        for _ in range(2):  # a failure doesn't leave the user marked as busy
            r = await c.post("/speech/transcribe", files=FILE)
            assert r.status_code == 503 and "secret" not in r.text
        monkeypatch.setattr(speech_routes, "MAX_BYTES", 2)
        assert (await c.post("/speech/transcribe", files=FILE)).status_code == 413


async def test_one_recording_at_a_time_per_user() -> None:
    started, release = threading.Event(), threading.Event()

    def slow(_: bytes) -> str:
        started.set()
        release.wait(5)
        return "done"

    async with client_for(slow) as c:
        first = asyncio.create_task(c.post("/speech/transcribe", files=FILE))
        await asyncio.to_thread(started.wait, 5)
        assert (await c.post("/speech/transcribe", files=FILE)).status_code == 429
        release.set()
        assert (await first).json() == {"text": "done"}
        assert (await c.post("/speech/transcribe", files=FILE)).status_code == 200
