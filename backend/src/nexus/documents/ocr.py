"""Text in pictures (OCR) with RapidOCR: PP-OCR models on ONNX Runtime, bundled with the package,
so it runs offline on the CPU, the same on macOS and in the Linux container."""

from __future__ import annotations

import itertools
import threading
from typing import Any

from PIL import Image

from nexus.observability.logging import get_logger

log = get_logger(__name__)

MAX_SIDE = 2000  # larger pictures are scaled down first (the models work at this size anyway)


class OCR:
    """Callable: picture -> its text, in reading order (lines top to bottom, left to right)."""

    def __init__(self) -> None:
        self._engine: Any = None
        self._lock = threading.Lock()  # one ONNX session; calls come from worker threads

    def __call__(self, image: Image.Image) -> str:
        img = image.convert("RGB")
        if max(img.size) > MAX_SIDE:
            img.thumbnail((MAX_SIDE, MAX_SIDE))
        with self._lock:
            if self._engine is None:
                from rapidocr import RapidOCR

                self._engine = RapidOCR(params={"Global.log_level": "error"})
            result = self._engine(img)
        if result.boxes is None or result.txts is None:
            return ""
        return lines_of(
            [[(float(x), float(y)) for x, y in box] for box in result.boxes], list(result.txts)
        )


def lines_of(boxes: list[list[tuple[float, float]]], texts: list[str]) -> str:
    """Group detected text boxes into lines and order them for reading.

    A box joins a line when its vertical middle falls inside the line's span; within a line
    boxes go left to right, with a wide gap kept as a tab (columns such as item | price)."""
    items = []
    for box, text in zip(boxes, texts, strict=False):
        if not text.strip():
            continue
        ys, xs = [p[1] for p in box], [p[0] for p in box]
        items.append((min(ys), max(ys), min(xs), max(xs), text.strip()))
    items.sort(key=lambda b: (b[0] + b[1]) / 2)
    lines: list[list[tuple[float, float, float, float, str]]] = []
    for it in items:
        mid = (it[0] + it[1]) / 2
        if lines:
            top = min(b[0] for b in lines[-1])
            bottom = max(b[1] for b in lines[-1])
            if top <= mid <= bottom:
                lines[-1].append(it)
                continue
        lines.append([it])
    out: list[str] = []
    for line in lines:
        line.sort(key=lambda b: b[2])
        height = max(b[1] - b[0] for b in line)
        text = line[0][4]
        for prev, cur in itertools.pairwise(line):
            text += ("\t" if cur[2] - prev[3] > 1.5 * height else " ") + cur[4]
        out.append(text)
    return "\n".join(out)
