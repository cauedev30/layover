"""The central story with the real model. It spends a few cents: run it with `-m live` only."""

import pytest
from psycopg_pool import ConnectionPool

from layover.bootstrap import bootstrap
from layover.citations import extract_articles
from layover.config import Mode, Settings
from layover.domain.refunds import RefundStatus
from layover.service import build_service
from layover.storage.refunds import PostgresRefundLedger

pytestmark = [pytest.mark.live, pytest.mark.integration]


def test_the_real_model_takes_a_five_hour_delay_to_a_pending_refund(
    database_url: str, pool: ConnectionPool, delay_5h_story
) -> None:
    settings = Settings(_env_file=None, database_url=database_url, mode=Mode.LIVE)
    if settings.openai_api_key is None:
        pytest.skip("OPENAI_API_KEY is not set")
    bootstrap(pool, settings)  # loads the rules with the real embedder
    service = build_service(settings)
    try:
        conversation_id, view = delay_5h_story.play_to_the_pause(service)

        assert view.mode is Mode.LIVE
        assert view.status == "awaiting_approval"
        assert view.pending_refund is not None
        assert view.pending_refund.amount_cents == 124_000
        pending = PostgresRefundLedger(pool).list(RefundStatus.PENDING)
        request_id = view.pending_refund.request_id
        assert [request.id for request in pending] == [request_id]
        # Before the pause the model may ask for the refund without a word (an explicit request
        # already counts as confirmation), so the text so far need not cite an article. What it
        # must have done is look the rule up: that is where the article comes from.
        messages = delay_5h_story.messages(service, conversation_id)
        searched = [call["name"] for m in messages for call in getattr(m, "tool_calls", [])].count(
            "search_rules"
        )
        assert searched, (
            "the model never searched the rules; the run was:\n"
            + delay_5h_story.transcript(messages)
        )

        # A human approves, the graph pays, and the agent tells the passenger. What the visitor
        # reads is that last answer, and the product promises it names the article.
        view = delay_5h_story.approve(service, conversation_id, view.pending_refund.request_id)
        assert view.status == "active", delay_5h_story.transcript(
            delay_5h_story.messages(service, conversation_id)
        )
        assert view.pending_refund is None
        executed = PostgresRefundLedger(pool).list(RefundStatus.EXECUTED)
        assert [request.id for request in executed] == [request_id]
        answer = view.messages[-1]
        assert answer.role == "agent"
        usage = view.usage
        print(
            f"live usage: {usage.input_tokens} in, {usage.output_tokens} out, US$ {usage.cost_usd}"
        )
        print(f"live final answer: {answer.text!r}")
        assert extract_articles(answer.text), (
            f"the final answer cites no article; the run was:\n"
            f"{delay_5h_story.transcript(delay_5h_story.messages(service, conversation_id))}"
        )
        assert usage.input_tokens > 0
        assert usage.output_tokens > 0
        assert usage.cost_usd > 0
    finally:
        service.close()
