import pytest

from layover.domain.refunds import InMemoryRefundLedger, RefundLedger

# Stage 5 adds a PostgreSQL value here; the contract tests then run against both.
LEDGER_KINDS = ["memory"]


@pytest.fixture(params=LEDGER_KINDS)
def ledger(request: pytest.FixtureRequest) -> RefundLedger:
    """A fresh, empty refund ledger of each kind."""
    if request.param == "memory":
        return InMemoryRefundLedger()
    raise ValueError(f"unknown ledger kind: {request.param}")
