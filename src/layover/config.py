"""Application settings.

Every environment variable goes through ``Settings``; nothing else in the project reads
``os.environ``. Later stages add their own fields here.
"""

import json
from enum import StrEnum
from typing import Annotated, Literal

from pydantic import AliasChoices, Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict


class Mode(StrEnum):
    """Which model backs the agent: the real one or the scripted fake used in tests and demos."""

    LIVE = "live"
    SCRIPTED = "scripted"


# One request (every run of the graph under one lease) must fit inside the conversation lease
# (2 minutes, see `service.RUN_LEASE`).
# OpenAI's own defaults (about 10 minutes, 2 retries) would not; the model and the embedder both
# use these. `build_service` checks that the deadline plus one call's budget stays under the lease.
OPENAI_TIMEOUT_SECONDS = 15.0
OPENAI_MAX_RETRIES = 1
RUN_DEADLINE_SECONDS = 50.0


class Settings(BaseSettings):
    """Configuration read from ``LAYOVER_*`` environment variables and an optional ``.env``."""

    model_config = SettingsConfigDict(
        env_prefix="LAYOVER_",
        env_file=".env",
        extra="ignore",
        validate_by_name=True,
        validate_by_alias=True,
    )

    mode: Mode = Mode.SCRIPTED
    # Money is always integer cents. Refunds above this amount wait for a human.
    refund_approval_limit_cents: int = 50_000
    # OpenAI's own variable name, so it has no LAYOVER_ prefix. Needed only in `live` mode.
    openai_api_key: SecretStr | None = Field(
        default=None, validation_alias=AliasChoices("OPENAI_API_KEY", "openai_api_key")
    )
    # Which model makes the embeddings in `live` mode (always sent with 1536 dimensions).
    embedding_model: str = "text-embedding-3-small"
    # The chat model, as `provider:model`. Only `openai` is supported. It is the only chat model of
    # the project, for the agent and for the judge.
    chat_model: str = "openai:gpt-6-luna"
    # Cap on the tokens of one answer. It also covers the model's hidden reasoning, so it is far
    # above the length of an answer (a few hundred tokens): a cap that reasoning eats would cut
    # the answer short.
    chat_max_output_tokens: int = 4_000
    # How much the model thinks before it answers; reasoning tokens are billed as output. `none`
    # is the cheapest and fastest, and the only setting where the model accepts `temperature`
    # (the code sets 0). The business rules live in code, so the model has little to reason about.
    chat_reasoning_effort: Literal["none", "low", "medium"] = "none"
    # The same setting for the eval judge (same model, so the agent is untouched). Grading is
    # where a little thinking pays off, so it defaults to `low`.
    judge_reasoning_effort: Literal["none", "low", "medium"] = "low"
    openai_timeout_seconds: float = Field(default=OPENAI_TIMEOUT_SECONDS, gt=0)
    openai_max_retries: int = Field(default=OPENAI_MAX_RETRIES, ge=0)
    # After this long a run starts no new model call or rule search and ends with an apology. A call
    # already running can still take `openai_timeout_seconds * (openai_max_retries + 1)` more.
    run_deadline_seconds: float = Field(default=RUN_DEADLINE_SECONDS, gt=0)
    # US$ per million tokens (checked 2026-12-08). Prices are configuration, not state: the state
    # keeps only tokens, and `cost_usd` multiplies them.
    price_input_usd_per_mtok: float = 0.10
    price_cached_input_usd_per_mtok: float = 0.01
    price_output_usd_per_mtok: float = 0.50
    # Langfuse tracing, with the SDK's own variable names (no LAYOVER_ prefix). Tracing is on only
    # when both keys are set; the address defaults to the EU cloud, where the project lives.
    langfuse_public_key: SecretStr | None = Field(
        default=None, validation_alias=AliasChoices("LANGFUSE_PUBLIC_KEY", "langfuse_public_key")
    )
    langfuse_secret_key: SecretStr | None = Field(
        default=None, validation_alias=AliasChoices("LANGFUSE_SECRET_KEY", "langfuse_secret_key")
    )
    langfuse_base_url: str = Field(
        default="https://cloud.langfuse.com",
        validation_alias=AliasChoices("LANGFUSE_BASE_URL", "langfuse_base_url"),
    )
    # PostgreSQL address (a secret: it carries the password). No LAYOVER_ prefix, like the key.
    # Without it everything runs in memory; the vector store and the ingest command need it.
    database_url: SecretStr | None = Field(
        default=None, validation_alias=AliasChoices("DATABASE_URL", "database_url")
    )
    # The demo's limits (`layover.limits`), for the public `live` mode. Past a cap a visitor is never
    # refused: the new conversation is born `scripted`. The day turns at 00:00 UTC. A cap of 0 closes
    # the `live` mode for everyone (or for every visitor) without a deploy.
    daily_conversation_cap: int = Field(default=30, ge=0)
    per_ip_conversation_cap: int = Field(default=15, ge=0)
    # Passenger messages one conversation takes (`live` and `scripted` alike); the next one is a 409.
    max_turns: int = Field(default=12, ge=1)
    # The secret that turns a visitor's IP into the `ip_hash` stored with its conversations. Without
    # it nothing identifies a visitor: the per-visitor cap is off and only the daily cap holds.
    ip_hash_salt: SecretStr | None = None
    # The request header that carries the visitor's real IP behind a proxy (Vercel:
    # `x-vercel-forwarded-for`). Empty: the address of the connection. No other header is believed,
    # since anyone can write `X-Forwarded-For` and so pass for a new visitor on every request.
    client_ip_header: str = ""
    # Origins the browser may call the API from. `LAYOVER_CORS_ORIGINS` takes `a,b` or a JSON list.
    cors_origins: Annotated[list[str], NoDecode] = ["http://localhost:3000"]

    @field_validator("cors_origins", mode="before")
    @classmethod
    def _split_origins(cls, value: object) -> object:
        if isinstance(value, str):
            text = value.strip()
            if text.startswith("["):
                return json.loads(text)
            return [origin.strip() for origin in text.split(",") if origin.strip()]
        return value


def get_settings() -> Settings:
    """Build the settings from the current environment."""
    return Settings()
