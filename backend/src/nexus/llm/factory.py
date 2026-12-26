"""Provider-independent construction of chat and embedding models."""

from __future__ import annotations

from typing import Any

from langchain_core.embeddings import Embeddings
from langchain_core.language_models import BaseChatModel

from nexus.config import LLMProvider, Settings


class LLMConfigError(RuntimeError):
    pass


# Environment variables holding each hosted provider's API key (the first one set wins).
API_KEY_VARS: dict[str, tuple[str, ...]] = {
    "google_genai": ("GOOGLE_API_KEY", "GEMINI_API_KEY"),
    "anthropic": ("ANTHROPIC_API_KEY",),
    "openai": ("OPENAI_API_KEY",),
}


def api_key(provider: str) -> str | None:
    """The provider's API key from the process environment or `.env` (which pydantic settings
    read but don't export, so SDKs wouldn't see it)."""
    from nexus.mcp.config import runtime_env

    env = runtime_env()
    return next(
        (env[v].strip() for v in API_KEY_VARS.get(provider, ()) if env.get(v, "").strip()), None
    )


def create_chat_model(
    settings: Settings,
    *,
    provider: LLMProvider | None = None,
    model: str | None = None,
    temperature: float | None = None,
) -> BaseChatModel:
    provider = provider or settings.llm_provider
    model = model or settings.llm_model
    temperature = settings.llm_temperature if temperature is None else temperature

    if provider == "ollama":
        from langchain_ollama import ChatOllama

        return ChatOllama(
            model=model,
            base_url=settings.ollama_base_url,
            temperature=temperature,
            reasoning=settings.llm_reasoning,
            num_ctx=settings.ollama_num_ctx,
            num_predict=settings.ollama_num_predict,
            keep_alive=settings.ollama_keep_alive_s,
            client_kwargs={"timeout": settings.ollama_timeout_s},
        )

    from langchain.chat_models import init_chat_model

    if provider == "openai_compatible":
        if not settings.openai_compatible_base_url:
            raise LLMConfigError(
                "NEXUS_OPENAI_COMPATIBLE_BASE_URL is required for openai_compatible"
            )
        chat = init_chat_model(
            model,
            model_provider="openai",
            base_url=settings.openai_compatible_base_url,
            api_key=settings.openai_compatible_api_key.get_secret_value(),
            temperature=temperature,
        )
    elif provider == "google_genai":
        try:
            from nexus.llm.spare import GeminiWithSpare
        except ImportError as exc:
            raise LLMConfigError(f"Gemini needs langchain-google-genai: {exc}") from exc
        key = api_key(provider)
        if not key:
            raise LLMConfigError("set GOOGLE_API_KEY (from aistudio.google.com) to use Gemini")
        # Google recommends the default temperature (1.0) for Gemini 3 models: lower values can
        # make them loop. Older Gemini models get the configured temperature.
        extra: dict[str, Any] = {} if model.startswith("gemini-3") else {"temperature": temperature}
        # max_retries counts attempts here: 2 = one retry (after a timeout, 429 or 5xx).
        return GeminiWithSpare(
            model=model,
            api_key=key,
            max_retries=2,
            timeout=settings.llm_timeout_s,
            spare_after_s=settings.llm_spare_after_s,
            requests_per_minute=settings.llm_requests_per_minute,
            **extra,
        )
    else:
        key = api_key(provider)
        kwargs: dict[str, Any] = {
            "temperature": temperature,
            "timeout": settings.llm_timeout_s,
            "max_retries": 1,
        }
        if key:
            kwargs["api_key"] = key
        try:
            chat = init_chat_model(model, model_provider=provider, **kwargs)
        except ImportError as exc:
            raise LLMConfigError(
                f"provider {provider!r} needs its integration package: {exc}"
            ) from exc
    if not isinstance(chat, BaseChatModel):  # configurable models are not used here
        raise LLMConfigError("unexpected configurable model")
    return chat


def create_embeddings(settings: Settings) -> Embeddings:
    if settings.embedding_provider == "ollama":
        from langchain_ollama import OllamaEmbeddings

        return OllamaEmbeddings(
            model=settings.embedding_model,
            base_url=settings.ollama_base_url,
            keep_alive=settings.ollama_keep_alive_s,
        )
    if settings.embedding_provider == "google_genai":
        from langchain_google_genai import GoogleGenerativeAIEmbeddings

        key = api_key("google_genai")
        if not key:
            raise LLMConfigError("set GOOGLE_API_KEY (from aistudio.google.com) to use Gemini")
        # 768 like nomic-embed-text: pgvector indexes at most 2,000 dimensions.
        return GoogleGenerativeAIEmbeddings(
            model=settings.embedding_model, google_api_key=key, output_dimensionality=768
        )
    from langchain.embeddings import init_embeddings

    return init_embeddings(settings.embedding_model, provider=settings.embedding_provider)
