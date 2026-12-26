"""Application settings, loaded from environment variables and `.env`."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[3]

LLMProvider = Literal["ollama", "anthropic", "openai", "google_genai", "openai_compatible"]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="NEXUS_",
        env_file=REPO_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    env: Literal["dev", "test", "prod"] = "dev"
    log_level: str = "INFO"
    log_json: bool = False

    secret_key: SecretStr = SecretStr("")
    jwt_secret: SecretStr = SecretStr("")
    jwt_ttl_minutes: int = 12 * 60
    # Bootstrap admin, created at startup if no user with this email exists.
    admin_email: str | None = None
    admin_password: SecretStr | None = None
    # Sign in with Google (OpenID Connect). On when both are set; the redirect URI to register
    # in Google Cloud is {public_url}/oauth/google/callback. A Google account becomes a Nexus
    # user on first sign-in; it is an admin only if its email is NEXUS_ADMIN_EMAIL.
    google_client_id: str | None = None
    google_client_secret: SecretStr | None = None
    # Who may sign in with Google: NEXUS_ADMIN_EMAIL, plus accounts whose email is listed or
    # whose domain (the part after @) is listed. Both empty = the admin only.
    google_allowed_emails: list[str] = []
    google_allowed_domains: list[str] = []
    # Let any Google account in. Non-admins reach only the tools marked `guest_tools` in the
    # server list, and at most NEXUS_USER_DAILY_MESSAGES questions a day.
    google_allow_anyone: bool = False
    # Let people in without signing in: the login page offers "Start chatting", which makes a new
    # non-admin user for that browser, with the same tools and limits as other non-admins.
    visitors: bool = False
    # The email + password form. Off for a public demo where everyone signs in with Google.
    password_login: bool = True
    # What each non-admin user may do per day (0 = unlimited; admins always are): questions
    # (messages, retries, scheduled tasks), file uploads and voice messages. Everyone shares one
    # model API key and one machine. A day starts at midnight in NEXUS_AGENT_TIMEZONE.
    user_daily_messages: int = 10
    user_daily_uploads: int = 10
    user_daily_voice: int = 30
    # Questions all non-admin users together may ask per day (0 = no such limit): the per-user
    # limit doesn't stop one person with many Google accounts.
    guests_daily_messages: int = 0
    # Whether an admin's Activity page shows answers and tool results that hold other users' own
    # data (linked accounts, uploads). Users are told, and agree before linking an account.
    # Off: those are hidden, and such results are not stored. Admins can never use the accounts.
    admin_sees_private: bool = True
    # Files non-admin users upload are deleted after this many hours (0 = kept).
    upload_retention_hours: int = 0

    database_url: str = "postgresql://nexus:nexus@localhost:5433/nexus"

    llm_provider: LLMProvider = "ollama"
    llm_model: str = "qwen3:8b"
    llm_temperature: float = 0.0
    ollama_base_url: str = "http://localhost:11434"
    openai_compatible_base_url: str | None = None
    embedding_provider: LLMProvider = "ollama"
    embedding_model: str = "nomic-embed-text"
    llm_reasoning: bool = False  # enable "thinking" on models that support it (slower)
    ollama_num_ctx: int = 16384
    # Most tokens one reply may generate: a small local model can fall into a repeating loop,
    # and Ollama then keeps going (it shifts the context instead of stopping).
    ollama_num_predict: int = 4096
    # Other models users can pick per conversation, "provider:model". Each is offered only when
    # usable (integration installed, API key set). The default model is always offered.
    llm_alternatives: list[str] = [
        "ollama:qwen3:8b",
        "google_genai:gemini-3.1-flash-lite",
    ]
    # "provider:model" that takes over from a hosted model once a conversation has read the
    # user's own data with a tool (mail, calendar, Drive, Notion, GitHub, laptop files, notes),
    # so the results never reach the hosted model. Empty = off.
    private_model: str = ""
    # The hosted model is on its provider's free plan, whose terms let the provider learn from
    # what people write (Gemini's do): the login page says so.
    llm_free_plan: bool = False
    # Keep models loaded between messages (Ollama's default unloads them after 5 idle minutes,
    # and reloading costs seconds). Seconds; -1 = until Ollama stops.
    ollama_keep_alive_s: int = 3600
    llm_warmup: bool = True  # load the model when the API starts, not on the first message
    # Hosted models (Gemini, OpenAI, Anthropic): seconds without a response byte before the
    # request is retried (once). They normally answer within 1-3 s; without a limit a stalled
    # request was waited on for over a minute.
    llm_timeout_s: float = 10.0
    # Gemini: seconds without the first token before a spare request goes out (at most two; the
    # first to answer is used). About one request in four hangs for 3-12 s while an identical one
    # is answered in half a second. 0 = never.
    llm_spare_after_s: float = 1.5
    # Gemini: at most this many requests a minute (0 = no limit); more wait their turn instead
    # of failing. Google's free plan allows 15.
    llm_requests_per_minute: int = 0
    # Answers worked on at the same time (0 = no limit); more wait. For a small machine.
    max_active_runs: int = 0
    # Ollama: seconds without a response byte before a call fails. Long on purpose (a cold read
    # of a full prompt can take over a minute on a laptop); it only stops a stuck Ollama from
    # hanging a conversation forever.
    ollama_timeout_s: float = 180.0
    openai_compatible_api_key: SecretStr = SecretStr("not-needed")

    agent_max_steps: int = 15
    agent_timezone: str = "UTC"
    tool_result_max_chars: int = 30_000
    tool_result_max_chars_local: int = 8_000  # the same for local (Ollama) models: they read slowly
    tool_retrieval_top_k: int = 12
    tool_retrieval_threshold: int = 20  # bind all tools when there are at most this many
    pinned_tools: list[str] = ["nexus-core__time_now"]
    # Phase 6: intelligence
    # Measured on qwen3:8b with `nexus eval` (see plan.md): neither improved results, both add
    # latency; re-evaluate with stronger models.
    agent_planner: Literal["auto", "always", "off"] = "off"
    agent_reflect: bool = False
    # Answers about the world given without a tool, while lookup tools were offered, are
    # checked and replaced by a lookup (see GROUND_ in agent/graph.py).
    agent_ground_answers: bool = True
    # Work out what each message means before acting: rewrite it to stand alone (for tool
    # selection), look up facts, state an assumption, or ask when a guess would be costly.
    agent_understand: bool = True
    context_budget_tokens: int = 6000  # conversation tokens sent per call (tools/system extra)
    memory_enabled: bool = True
    # Extract memories once a conversation has been quiet this long: on a local model the
    # extraction would otherwise compete with (and evict the cache of) the next message.
    memory_write_delay_s: float = 45.0
    memory_recall_k: int = 5
    memory_min_score: float = 0.0
    # Uploaded files (PDF, pictures, Word, PowerPoint, Excel, text). Needs the embedding model
    # (Ollama nomic-embed-text).
    documents_enabled: bool = True
    # Scheduled tasks: the agent runs saved requests at set times (checked every interval)
    scheduler_enabled: bool = True
    scheduler_interval_s: float = 30.0
    documents_max_mb: int = 25
    documents_max_pages: int = 500
    # Text recognition (OCR) in pictures and scanned PDF pages: RapidOCR, runs locally.
    ocr_enabled: bool = True
    documents_ocr_max_pages: int = 100  # scanned pages read per PDF
    # A vision model ("provider:model") describes uploaded pictures and answers questions about
    # them. Empty = off (pictures then get OCR text only). Any vision-capable model works, e.g.
    # "google_genai:gemini-3.1-flash-lite" (pictures then go to Google).
    vision_model: str = "ollama:qwen3-vl:8b-instruct"
    vision_keep_alive_s: int = 600  # how long Ollama keeps the vision model loaded after use
    # Voice messages: a Whisper model that runs locally (faster-whisper: tiny, base, small,
    # medium, large-v3-turbo), downloaded to data/models on first use. auto = large-v3-turbo on
    # an Apple Silicon Mac's GPU, small on a CPU. Empty = off.
    speech_model: str = "auto"
    speech_language: str = ""  # e.g. "en" or "hi"; empty = detected in each recording
    # Observability: OTLP/HTTP traces endpoint, e.g. Phoenix http://localhost:6006/v1/traces.
    otel_endpoint: str | None = None
    # Extra exporter headers, "k=v,k2=v2", e.g. "authorization=Bearer <phoenix api key>".
    otel_headers: str | None = None
    otel_service_name: str = "nexus"
    otel_capture_content: bool = False  # attach prompts/tool I/O to spans (may contain emails)

    data_dir: Path = Field(default=REPO_ROOT / "data")
    workspace_dir: Path = Field(default=REPO_ROOT / "workspace")

    mcp_config_path: Path = Field(default=REPO_ROOT / "config" / "mcp_servers.yaml")
    policy_config_path: Path = Field(default=REPO_ROOT / "config" / "policy.yaml")

    cors_origins: list[str] = ["http://localhost:5173"]
    # Where browsers reach the API (OAuth redirect URI = {public_url}/oauth/callback) and the UI.
    public_url: str = "http://localhost:8000"
    app_url: str = "http://localhost:5173"


@lru_cache
def get_settings() -> Settings:
    return Settings()
