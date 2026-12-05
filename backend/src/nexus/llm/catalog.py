"""The models a user can pick for a conversation: the default (NEXUS_LLM_PROVIDER /
NEXUS_LLM_MODEL) plus NEXUS_LLM_ALTERNATIVES, each "provider:model". A model is offered only
when it can work right now (its integration is installed and, for hosted providers, an API key
is set); the others are listed with the reason, so the UI can say what is missing."""

from __future__ import annotations

import importlib.util
from collections.abc import Callable
from dataclasses import asdict, dataclass
from typing import Any, get_args

from langchain_core.language_models import BaseChatModel

from nexus.config import LLMProvider, Settings
from nexus.llm.factory import API_KEY_VARS, api_key, create_chat_model

PACKAGES = {
    "ollama": "langchain_ollama",
    "google_genai": "langchain_google_genai",
    "anthropic": "langchain_anthropic",
    "openai": "langchain_openai",
    "openai_compatible": "langchain_openai",
}
LABELS = {
    "ollama": "Local",
    "google_genai": "Gemini",
    "anthropic": "Anthropic",
    "openai": "OpenAI",
    "openai_compatible": "OpenAI-compatible",
}


@dataclass(frozen=True)
class ModelOption:
    id: str  # "provider:model"
    provider: str
    model: str
    label: str
    local: bool  # runs on this machine: free, data stays here
    default: bool
    available: bool
    reason: str | None = None  # why it isn't available

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def parse_model_id(model_id: str) -> tuple[str, str]:
    provider, sep, model = model_id.partition(":")
    if not sep or not model or provider not in get_args(LLMProvider):
        raise ValueError(f"model must be 'provider:model' with a known provider, got {model_id!r}")
    return provider, model


def default_model_id(settings: Settings) -> str:
    return f"{settings.llm_provider}:{settings.llm_model}"


def _availability(settings: Settings, provider: str) -> str | None:
    if importlib.util.find_spec(PACKAGES[provider]) is None:
        return f"the {PACKAGES[provider].replace('_', '-')} package isn't installed"
    if provider in API_KEY_VARS and not api_key(provider):
        return f"set {API_KEY_VARS[provider][0]} in .env"
    if provider == "openai_compatible" and not settings.openai_compatible_base_url:
        return "set NEXUS_OPENAI_COMPATIBLE_BASE_URL in .env"
    return None


def model_options(settings: Settings) -> list[ModelOption]:
    default = default_model_id(settings)
    ids = [default] + [m for m in settings.llm_alternatives if m != default]
    out = []
    for model_id in dict.fromkeys(ids):
        try:
            provider, model = parse_model_id(model_id)
        except ValueError:
            continue
        reason = _availability(settings, provider)
        out.append(
            ModelOption(
                id=model_id,
                provider=provider,
                model=model,
                label=f"{LABELS[provider]} · {model}",
                local=provider == "ollama",
                default=model_id == default,
                available=reason is None,
                reason=reason,
            )
        )
    return out


class ModelRegistry:
    """Creates chat models on first use and keeps them (they hold HTTP clients)."""

    def __init__(
        self,
        settings: Settings,
        default: BaseChatModel,
        factory: Callable[[Settings, str, str], BaseChatModel] | None = None,
    ) -> None:
        self.settings = settings
        self.default_id = default_model_id(settings)
        self._models: dict[str, BaseChatModel] = {self.default_id: default}
        self._factory = factory or (
            lambda s, provider, model: create_chat_model(s, provider=provider, model=model)  # type: ignore[arg-type]
        )

    def options(self) -> list[ModelOption]:
        return model_options(self.settings)

    def check(self, model_id: str | None) -> str:
        """The model id to use, validated; raises ValueError with a user-facing reason."""
        if not model_id or model_id == self.default_id:
            return self.default_id
        option = next((o for o in self.options() if o.id == model_id), None)
        if option is None:
            raise ValueError(f"unknown model {model_id!r}")
        if not option.available:
            raise ValueError(f"{option.label} isn't available: {option.reason}")
        return model_id

    def get(self, model_id: str | None) -> BaseChatModel:
        model_id = model_id or self.default_id
        if model_id not in self._models:
            provider, model = parse_model_id(model_id)
            self._models[model_id] = self._factory(self.settings, provider, model)
        return self._models[model_id]
