"""Application settings.

Every environment variable goes through ``Settings``; nothing else in the project reads
``os.environ``. Later stages add their own fields here.
"""

from enum import StrEnum

from pydantic_settings import BaseSettings, SettingsConfigDict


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
    )

    mode: Mode = Mode.SCRIPTED
    # Money is always integer cents. Refunds above this amount wait for a human.
    refund_approval_limit_cents: int = 50_000


def get_settings() -> Settings:
    """Build the settings from the current environment."""
    return Settings()
