"""A vision model that looks at pictures: describes uploads and answers questions about them.

Separate from the chat model, so a text-only chat model (the default qwen3:8b) still gets
answers about photos: the description goes into the document's text, and specific questions
go to `documents__ask_image`, which shows the picture to this model again.
"""

from __future__ import annotations

import asyncio
import base64
import io

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import HumanMessage
from PIL import Image

from nexus.config import Settings
from nexus.observability.logging import get_logger

log = get_logger(__name__)

VIEW_SIDE = 1536  # the picture is shown to the model at most this large (pixels per side)

DESCRIBE = """Describe this image so that someone who cannot see it can answer questions \
about it.
- Start with what kind of image it is (photo, screenshot, scanned document, receipt, chart, \
diagram, handwriting, drawing, ...).
- Then the main subjects and the setting, with specific details: objects and how many, \
colours, positions, people's appearance and actions, the place, the time of day.
- Quote visible text exactly (signs, labels, headings, numbers, prices, dates).
- For a chart or table give its title, axes or columns and the key values.
- Do not guess who a person is; describe what is visible.
Be factual and specific. About 120-250 words, no preamble."""

ASK = """Look carefully at the image and answer the question about it. Answer from what is \
visible; if the image doesn't show the answer, say so instead of guessing. Quote any text \
you read exactly.

Question: {question}"""


class VisionError(RuntimeError):
    """The vision model could not answer; the message is shown to the user or the agent."""


class Vision:
    def __init__(self, model: BaseChatModel, model_id: str, timeout_s: float = 240.0) -> None:
        self.model = model
        self.model_id = model_id
        self.timeout_s = timeout_s

    async def describe(self, jpeg: bytes) -> str:
        return await self._look(jpeg, DESCRIBE)

    async def ask(self, jpeg: bytes, question: str) -> str:
        return await self._look(jpeg, ASK.format(question=question.strip()))

    async def _look(self, jpeg: bytes, prompt: str) -> str:
        url = "data:image/jpeg;base64," + base64.b64encode(_viewable(jpeg)).decode()
        message = HumanMessage(
            content=[
                {"type": "text", "text": prompt},
                {"type": "image_url", "image_url": {"url": url}},
            ]
        )
        try:
            reply = await asyncio.wait_for(self.model.ainvoke([message]), self.timeout_s)
        except TimeoutError as exc:
            raise VisionError(f"the vision model took longer than {self.timeout_s:.0f} s") from exc
        except Exception as exc:
            raise VisionError(_explain(exc, self.model_id)) from exc
        text = reply.content if isinstance(reply.content, str) else str(reply.text)
        if not text.strip():
            raise VisionError("the vision model returned an empty answer")
        return text.strip()


def _viewable(jpeg: bytes) -> bytes:
    img: Image.Image = Image.open(io.BytesIO(jpeg))
    if max(img.size) <= VIEW_SIDE:
        return jpeg
    img = img.convert("RGB")
    img.thumbnail((VIEW_SIDE, VIEW_SIDE))
    out = io.BytesIO()
    img.save(out, "JPEG", quality=88)
    return out.getvalue()


def _explain(exc: Exception, model_id: str) -> str:
    text = str(exc)
    provider, _, model = model_id.partition(":")
    if provider == "ollama" and "not found" in text.lower():
        return f"the vision model isn't installed: run `ollama pull {model}`"
    if provider == "ollama" and ("connect" in text.lower() or "refused" in text.lower()):
        return "Ollama isn't reachable, so pictures can't be looked at"
    return f"the vision model failed ({type(exc).__name__}: {text[:200]})"


def create_vision(settings: Settings) -> Vision | None:
    """The configured vision model, or None when `NEXUS_VISION_MODEL` is empty or unusable."""
    model_id = settings.vision_model.strip()
    if not model_id:
        return None
    from nexus.llm.catalog import parse_model_id
    from nexus.llm.factory import create_chat_model

    try:
        provider, model = parse_model_id(model_id)
        if provider == "ollama":
            from langchain_ollama import ChatOllama

            # No `reasoning` flag: Ollama rejects it for models without a thinking mode.
            chat: BaseChatModel = ChatOllama(
                model=model,
                base_url=settings.ollama_base_url,
                temperature=0,
                num_ctx=max(settings.ollama_num_ctx, 8192),
                keep_alive=settings.vision_keep_alive_s,
            )
        else:
            chat = create_chat_model(settings, provider=provider, model=model, temperature=0)  # type: ignore[arg-type]
    except Exception as exc:
        log.warning("vision_unavailable", model=model_id, error=str(exc)[:200])
        return None
    return Vision(chat, model_id)
