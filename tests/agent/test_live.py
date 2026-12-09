"""The central story with the real model. It spends a few cents: run it with `-m live` only."""

import pytest
from psycopg_pool import ConnectionPool

from layover.bootstrap import bootstrap
from layover.config import Mode, Settings
from layover.domain.refunds import RefundStatus
from layover.domain.scenarios import list_scenarios
from layover.service import build_service
from layover.storage.refunds import PostgresRefundLedger

pytestmark = [pytest.mark.live, pytest.mark.integration]

SCENARIO = next(s for s in list_scenarios() if s.id == "delay-5h")


def test_the_real_model_takes_a_five_hour_delay_to_a_pending_refund(
    database_url: str, pool: ConnectionPool
) -> None:
    settings = Settings(_env_file=None, database_url=database_url, mode=Mode.LIVE)
    if settings.openai_api_key is None:
        pytest.skip("OPENAI_API_KEY is not set")
    bootstrap(pool, settings)  # loads the rules with the real embedder
    service = build_service(settings)
    try:
        conversation_id = service.start(SCENARIO.id, None).id
        view = None
        for line in SCENARIO.suggested_messages:
            view = service.send(conversation_id, line)
            if view.status == "awaiting_approval":
                break

        assert view is not None
        assert view.mode is Mode.LIVE
        assert view.status == "awaiting_approval"
        assert view.pending_refund is not None
        assert view.pending_refund.amount_cents == 124_000
        pending = PostgresRefundLedger(pool).list(RefundStatus.PENDING)
        assert [request.id for request in pending] == [view.pending_refund.request_id]
        cited = [article for m in view.messages if m.role == "agent" for article in m.articles]
        assert cited, "no agent message cites an article"
        assert view.usage.input_tokens > 0
        assert view.usage.output_tokens > 0
        assert view.usage.cost_usd > 0
    finally:
        service.close()
