"""Speech to text for voice messages: Whisper (faster-whisper), inside the API.

Recordings never leave the machine and are not stored. The model is downloaded from Hugging Face
into `data/models` the first time it is needed, and stays loaded after that.

On an Apple Silicon Mac it runs on the GPU (CTranslate2's MPS backend, still marked experimental;
if it fails, the CPU takes over). Everywhere else, Docker on a Mac included, it runs on the CPU."""

from __future__ import annotations

import io
import platform
import sys
import threading
from pathlib import Path
from typing import Any

from nexus.observability.logging import get_logger

log = get_logger(__name__)

SAMPLE_RATE = 16_000  # what Whisper expects
MAX_SECONDS = 180
# What "auto" means. The large model is much better at Hindi and names, but takes 9 s for a short
# sentence on an M5's CPU (1 s on its GPU); the small one takes 2 s.
GPU_MODEL, CPU_MODEL = "large-v3-turbo", "small"


class SpeechError(ValueError):
    """The recording can't be used; the message is shown to the user."""


def decode(data: bytes, max_seconds: int = MAX_SECONDS) -> Any:
    """A recording (webm, mp4, ogg, wav, ...) as mono 16 kHz float samples. Stops reading at
    `max_seconds`, so a small file that unpacks to hours of audio can't fill the memory."""
    import av
    import numpy as np

    limit = max_seconds * SAMPLE_RATE
    chunks: list[Any] = []
    total = 0
    try:
        with av.open(io.BytesIO(data), mode="r") as container:
            resampler = av.AudioResampler(format="flt", layout="mono", rate=SAMPLE_RATE)
            for frame in container.decode(audio=0):
                for out in resampler.resample(frame):
                    samples = out.to_ndarray().reshape(-1)
                    chunks.append(samples)
                    total += samples.size
                if total > limit:
                    raise SpeechError(f"the recording is longer than {max_seconds // 60} minutes")
            chunks += [out.to_ndarray().reshape(-1) for out in resampler.resample(None)]
    except (av.FFmpegError, IndexError) as exc:  # IndexError: no audio track
        raise SpeechError("the recording can't be read") from exc
    if not chunks:
        raise SpeechError("the recording is empty")
    return np.concatenate(chunks).astype(np.float32)


def has_apple_gpu() -> bool:
    return sys.platform == "darwin" and platform.machine() == "arm64"


class Transcriber:
    """Callable: recording -> its text ("" when nobody speaks). Blocking: use a worker thread."""

    def __init__(self, model: str, model_dir: Path, language: str = "") -> None:
        self.model = model
        self.model_dir = model_dir
        self.language = language.strip().lower() or None  # None: Whisper detects it
        self._engine: Any = None
        self._gpu = has_apple_gpu()
        self._lock = threading.Lock()  # one recording at a time; each uses the GPU or several cores

    def __call__(self, data: bytes) -> str:
        audio = decode(data)
        with self._lock:
            try:
                return self._run(audio)
            except Exception as exc:
                if not self._gpu:
                    raise
                log.warning("speech_gpu_failed", error=str(exc)[:200])
                self._gpu, self._engine = False, None
                return self._run(audio)

    def _run(self, audio: Any) -> str:
        if self._engine is None:
            self._engine = self._load()
        segments, info = self._engine.transcribe(
            audio,
            language=self.language,
            vad_filter=True,  # skips silence, where Whisper otherwise invents words
            condition_on_previous_text=False,
        )
        text = " ".join(s.text.strip() for s in segments).strip()
        log.info("speech_transcribed", seconds=round(info.duration, 1), language=info.language)
        return text

    def _load(self) -> Any:
        from faster_whisper import WhisperModel

        model = self.model
        if model == "auto":
            model = GPU_MODEL if self._gpu else CPU_MODEL
        log.info("speech_model_loading", model=model, gpu=self._gpu)
        self.model_dir.mkdir(parents=True, exist_ok=True)
        return WhisperModel(
            model,
            device="mps" if self._gpu else "cpu",
            compute_type="float16" if self._gpu else "int8",
            download_root=str(self.model_dir),
        )
