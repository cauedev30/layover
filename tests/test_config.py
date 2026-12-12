import os

import pytest
from pydantic import ValidationError

from layover.config import Mode, Settings, get_settings

# Besides every LAYOVER_* variable (found in the environment, so a new setting needs no edit here).
OTHER_ENV_VARS = (
    "OPENAI_API_KEY",
    "DATABASE_URL",
    "LANGFUSE_PUBLIC_KEY",
    "LANGFUSE_SECRET_KEY",
    "LANGFUSE_BASE_URL",
)


@pytest.fixture(autouse=True)
def clean_env(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    """Start every test with no LAYOVER_* variables and no stray .env file in reach."""
    for name in [*OTHER_ENV_VARS, *(n for n in os.environ if n.upper().startswith("LAYOVER_"))]:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.chdir(tmp_path)


def test_defaults_load_without_any_environment_variable() -> None:
    settings = Settings()

    assert settings.mode is Mode.SCRIPTED
    assert settings.refund_approval_limit_cents == 50_000
    assert settings.openai_api_key is None
    assert settings.embedding_model == "text-embedding-3-small"


def test_the_chat_model_defaults_to_the_one_model_of_the_project() -> None:
    settings = Settings()

    assert settings.chat_model == "openai:gpt-6-luna"
    assert settings.chat_reasoning_effort == "none"
    assert settings.judge_reasoning_effort == "low"
    assert settings.openai_timeout_seconds == 15
    assert settings.openai_max_retries == 1
    assert settings.run_deadline_seconds == 50
    assert settings.price_input_usd_per_mtok == 0.10
    assert settings.price_cached_input_usd_per_mtok == 0.01
    assert settings.price_output_usd_per_mtok == 0.50


@pytest.mark.parametrize(
    "name",
    ["LAYOVER_OPENAI_TIMEOUT_SECONDS", "LAYOVER_RUN_DEADLINE_SECONDS"],
)
@pytest.mark.parametrize("value", ["0", "-1"])
def test_a_time_limit_must_be_above_zero(monkeypatch: pytest.MonkeyPatch, name, value) -> None:
    monkeypatch.setenv(name, value)

    with pytest.raises(ValidationError):
        Settings()


def test_the_retries_cannot_be_negative_but_may_be_zero(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LAYOVER_OPENAI_MAX_RETRIES", "0")
    assert Settings().openai_max_retries == 0

    monkeypatch.setenv("LAYOVER_OPENAI_MAX_RETRIES", "-1")
    with pytest.raises(ValidationError):
        Settings()


def test_environment_variables_override_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LAYOVER_MODE", "live")
    monkeypatch.setenv("LAYOVER_REFUND_APPROVAL_LIMIT_CENTS", "1000")

    settings = Settings()

    assert settings.mode is Mode.LIVE
    assert settings.refund_approval_limit_cents == 1000


def test_invalid_mode_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LAYOVER_MODE", "turbo")

    with pytest.raises(ValidationError):
        Settings()


def test_dotenv_file_in_working_directory_is_read(tmp_path) -> None:
    (tmp_path / ".env").write_text("LAYOVER_MODE=live\n")

    assert Settings().mode is Mode.LIVE


def test_unknown_entries_in_dotenv_file_are_ignored(tmp_path) -> None:
    (tmp_path / ".env").write_text("LAYOVER_SOMETHING_ELSE=x\nOPENAI_API_KEY=y\n")

    assert Settings().mode is Mode.SCRIPTED


def test_openai_key_is_read_without_the_layover_prefix(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "sk-very-secret")

    settings = Settings()

    assert settings.openai_api_key is not None
    assert settings.openai_api_key.get_secret_value() == "sk-very-secret"


def test_openai_key_is_read_from_the_dotenv_file(tmp_path) -> None:
    (tmp_path / ".env").write_text("OPENAI_API_KEY=sk-from-file\n")

    key = Settings().openai_api_key

    assert key is not None
    assert key.get_secret_value() == "sk-from-file"


def test_openai_key_is_hidden_from_repr_and_str(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "sk-very-secret")

    settings = Settings()

    assert "sk-very-secret" not in repr(settings)
    assert "sk-very-secret" not in str(settings)


def test_embedding_model_can_be_overridden(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LAYOVER_EMBEDDING_MODEL", "text-embedding-3-large")

    assert Settings().embedding_model == "text-embedding-3-large"


def test_database_url_defaults_to_none() -> None:
    assert Settings().database_url is None


def test_database_url_is_read_without_the_layover_prefix(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql://user:hunter2@host/db")

    url = Settings().database_url

    assert url is not None
    assert url.get_secret_value() == "postgresql://user:hunter2@host/db"


def test_database_url_is_hidden_from_repr_and_str(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql://user:hunter2@host/db")

    settings = Settings()

    assert "hunter2" not in repr(settings)
    assert "hunter2" not in str(settings)


def test_cors_origins_default_to_the_local_web_app() -> None:
    assert Settings().cors_origins == ["http://localhost:3000"]


def test_cors_origins_accept_a_comma_separated_list(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LAYOVER_CORS_ORIGINS", "https://a.example, https://b.example")

    assert Settings().cors_origins == ["https://a.example", "https://b.example"]


def test_cors_origins_accept_a_json_list(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LAYOVER_CORS_ORIGINS", '["https://a.example","https://b.example"]')

    assert Settings().cors_origins == ["https://a.example", "https://b.example"]


def test_cors_origins_accept_a_single_origin(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LAYOVER_CORS_ORIGINS", "https://a.example")

    assert Settings().cors_origins == ["https://a.example"]


def test_get_settings_returns_settings() -> None:
    assert isinstance(get_settings(), Settings)


def test_langfuse_is_off_by_default_and_points_at_the_eu_cloud() -> None:
    settings = Settings()

    assert settings.langfuse_public_key is None
    assert settings.langfuse_secret_key is None
    assert settings.langfuse_base_url == "https://cloud.langfuse.com"


def test_langfuse_settings_read_the_sdks_own_variable_names(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", "pk-lf-test")
    monkeypatch.setenv("LANGFUSE_SECRET_KEY", "sk-lf-test")
    monkeypatch.setenv("LANGFUSE_BASE_URL", "https://example.test")

    settings = Settings()

    assert settings.langfuse_public_key is not None
    assert settings.langfuse_public_key.get_secret_value() == "pk-lf-test"
    assert settings.langfuse_secret_key is not None
    assert settings.langfuse_secret_key.get_secret_value() == "sk-lf-test"
    assert settings.langfuse_base_url == "https://example.test"
    assert "sk-lf-test" not in repr(settings)


def test_the_demo_limits_default_to_the_agreed_numbers() -> None:
    settings = Settings()

    assert settings.daily_conversation_cap == 30
    assert settings.per_ip_conversation_cap == 15
    assert settings.max_turns == 12
    assert settings.ip_hash_salt is None
    assert settings.client_ip_header == ""


def test_the_demo_limits_read_their_variables(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LAYOVER_DAILY_CONVERSATION_CAP", "5")
    monkeypatch.setenv("LAYOVER_PER_IP_CONVERSATION_CAP", "2")
    monkeypatch.setenv("LAYOVER_MAX_TURNS", "3")
    monkeypatch.setenv("LAYOVER_IP_HASH_SALT", "pepper")
    monkeypatch.setenv("LAYOVER_CLIENT_IP_HEADER", "x-vercel-forwarded-for")

    settings = Settings()

    assert settings.daily_conversation_cap == 5
    assert settings.per_ip_conversation_cap == 2
    assert settings.max_turns == 3
    assert settings.ip_hash_salt is not None
    assert settings.ip_hash_salt.get_secret_value() == "pepper"
    assert settings.client_ip_header == "x-vercel-forwarded-for"
    assert "pepper" not in repr(settings)


@pytest.mark.parametrize("value", ["0", "7"])
def test_a_cap_of_zero_is_allowed(monkeypatch: pytest.MonkeyPatch, value: str) -> None:
    # Zero turns a limit into "always scripted": useful to close the live mode without a deploy.
    monkeypatch.setenv("LAYOVER_DAILY_CONVERSATION_CAP", value)
    monkeypatch.setenv("LAYOVER_PER_IP_CONVERSATION_CAP", value)

    settings = Settings()

    assert settings.daily_conversation_cap == int(value)
    assert settings.per_ip_conversation_cap == int(value)


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("LAYOVER_DAILY_CONVERSATION_CAP", "-1"),
        ("LAYOVER_PER_IP_CONVERSATION_CAP", "-1"),
        ("LAYOVER_MAX_TURNS", "0"),
        ("LAYOVER_MAX_TURNS", "-3"),
    ],
)
def test_the_demo_limits_refuse_values_out_of_range(
    monkeypatch: pytest.MonkeyPatch, name: str, value: str
) -> None:
    monkeypatch.setenv(name, value)

    with pytest.raises(ValidationError):
        Settings()
