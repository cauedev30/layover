"""Application settings.

Every environment variable goes through ``Settings``; nothing else in the project reads
``os.environ``. Later stages add their own fields here.
"""

import json
from enum import StrEnum
from typing import Annotated

from pydantic import AliasChoices, Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict


class Mode(StrEnum):
    """Which model backs the agent: the real one or the scripted fake used in tests and demos."""

    LIVE = "live"
    SCRIPTED = "scripted"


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
    # PostgreSQL address (a secret: it carries the password). No LAYOVER_ prefix, like the key.
    # Without it everything runs in memory; the vector store and the ingest command need it.
    database_url: SecretStr | None = Field(
        default=None, validation_alias=AliasChoices("DATABASE_URL", "database_url")
    )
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
