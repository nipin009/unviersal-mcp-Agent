"""Voice messages: a recording in, its text out. The recording is not stored; the web app puts
the text in the message box or sends it like a typed message."""

from __future__ import annotations

import asyncio
import uuid
from typing import Annotated

from fastapi import APIRouter, File, HTTPException, Request, UploadFile, status

from nexus.api.deps import take_daily
from nexus.observability.logging import get_logger
from nexus.security.auth import CurrentUser
from nexus.speech import SpeechError, Transcriber

log = get_logger(__name__)
router = APIRouter(prefix="/speech", tags=["speech"])

MAX_BYTES = 10 * 1024 * 1024  # three minutes from a browser is 1 to 4 MB


def _transcriber(request: Request) -> Transcriber | None:
    return getattr(request.app.state, "transcriber", None)


@router.get("")
async def speech_status(user: CurrentUser, request: Request) -> dict[str, bool]:
    return {"enabled": _transcriber(request) is not None}


@router.post("/transcribe")
async def transcribe(
    user: CurrentUser, request: Request, file: Annotated[UploadFile, File()]
) -> dict[str, str]:
    transcriber = _transcriber(request)
    if transcriber is None:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "voice input is turned off")
    busy: set[uuid.UUID] = request.app.state.transcribing
    if user.id in busy:  # recordings are handled one at a time: nobody may fill the queue
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS, "your last recording is still being read"
        )
    busy.add(user.id)
    try:
        data = await file.read(MAX_BYTES + 1)
        if len(data) > MAX_BYTES:
            raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, "the recording is too large")
        await take_daily(request, user, "voice")
        return {"text": await asyncio.to_thread(transcriber, data)}
    except SpeechError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
    except HTTPException:
        raise
    except Exception as exc:  # e.g. the model can't be downloaded or loaded
        log.error("speech_failed", error=str(exc)[:300])
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, "speech recognition isn't available right now"
        ) from exc
    finally:
        busy.discard(user.id)
