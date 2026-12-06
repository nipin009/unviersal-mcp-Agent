"""YouTube video transcripts (captions) through youtube-transcript-api; no API key."""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import parse_qs, urlparse

import anyio
from youtube_transcript_api import YouTubeTranscriptApi
from youtube_transcript_api._errors import (
    CouldNotRetrieveTranscript,
    NoTranscriptFound,
)

from nexus_core.common import SourceError, page

_ID = re.compile(r"^[A-Za-z0-9_-]{11}$")
MARK_EVERY_S = 60  # a [mm:ss] marker about once a minute, for citing a moment


def video_id(video: str) -> str:
    """An 11-character id or any usual YouTube URL (watch, youtu.be, shorts, embed, live)."""
    video = video.strip()
    if _ID.match(video):
        return video
    url = urlparse(video if "://" in video else f"https://{video}")
    host = (url.hostname or "").removeprefix("www.").removeprefix("m.")
    candidate = ""
    if host == "youtu.be":
        candidate = url.path.strip("/").split("/")[0]
    elif host.endswith("youtube.com") or host.endswith("youtube-nocookie.com"):
        if url.path == "/watch":
            candidate = parse_qs(url.query).get("v", [""])[0]
        else:
            parts = url.path.strip("/").split("/")
            if len(parts) >= 2 and parts[0] in ("shorts", "embed", "live", "v"):
                candidate = parts[1]
    if not _ID.match(candidate):
        raise SourceError(f"{video!r} is not a YouTube video URL or id")
    return candidate


def _stamp(seconds: float) -> str:
    s = int(seconds)
    return (
        f"{s // 3600}:{s % 3600 // 60:02d}:{s % 60:02d}" if s >= 3600 else f"{s // 60}:{s % 60:02d}"
    )


def _fetch(vid: str, languages: list[str]) -> tuple[list[Any], str, bool]:
    api = YouTubeTranscriptApi()
    try:
        fetched = api.fetch(vid, languages=languages)
        return list(fetched), fetched.language_code, fetched.is_generated
    except NoTranscriptFound:
        # Not in the asked languages: take whatever the video has, preferring human captions.
        available = sorted(api.list(vid), key=lambda t: t.is_generated)
        if not available:
            raise
        fetched = available[0].fetch()
        return list(fetched), fetched.language_code, fetched.is_generated


async def transcript(
    video: str, language: str = "en", start: int = 0, max_chars: int = 15_000
) -> dict[str, Any]:
    vid = video_id(video)
    languages = [language, "en"] if language != "en" else ["en"]
    try:
        snippets, lang, generated = await anyio.to_thread.run_sync(_fetch, vid, languages)
    except CouldNotRetrieveTranscript as exc:
        reason = str(exc).strip().splitlines()
        cause = next(
            (ln for ln in reason if ln.strip().startswith(("This", "No", "The", "Sub"))), ""
        )
        raise SourceError(
            f"no transcript for video {vid}: {type(exc).__name__}. {cause}".strip()
        ) from exc
    parts, next_mark = [], 0.0
    for s in snippets:
        if s.start >= next_mark:
            parts.append(f"\n[{_stamp(s.start)}] ")
            next_mark = s.start + MARK_EVERY_S
        parts.append(s.text.replace("\n", " ") + " ")
    text = re.sub(r"[ \t]+", " ", "".join(parts)).strip()
    return {
        "video_id": vid,
        "url": f"https://www.youtube.com/watch?v={vid}",
        "language": lang,
        "auto_generated": generated,
        **page(text, start, max_chars),
    }
