import logging
import traceback

import pytest

from layover.storage.db import check_database_url, create_pool

PASSWORD = "s3cr3t-pw-xyz"
# A URL left inside quotes (a common slip in a shell or a .env file) is not a valid address.
QUOTED = f'"postgresql://layover:{PASSWORD}@db.example.invalid/layover"'


def test_a_valid_address_passes() -> None:
    check_database_url(f"postgresql://layover:{PASSWORD}@db.example.invalid/layover")


def test_a_malformed_address_raises_a_fixed_message_without_the_password() -> None:
    with pytest.raises(ValueError, match="DATABASE_URL") as error:
        check_database_url(QUOTED)

    formatted = "".join(traceback.format_exception(error.value))
    assert PASSWORD not in str(error.value)
    assert PASSWORD not in formatted
    assert error.value.__cause__ is None
    assert error.value.__suppress_context__


def test_create_pool_checks_the_address_first_and_logs_nothing_with_the_password(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level(logging.DEBUG), pytest.raises(ValueError, match="DATABASE_URL") as error:
        create_pool(QUOTED)

    assert PASSWORD not in "".join(traceback.format_exception(error.value))
    assert PASSWORD not in caplog.text
