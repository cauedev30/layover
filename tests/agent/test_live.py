"""The central story with the real model. It spends a few cents: run it with `-m live` only."""

import pytest
from psycopg_pool import ConnectionPool

from layover.bootstrap import bootstrap
from layover.citations import extract_articles
from layover.config import Mode, Settings
from layover.domain.refunds import RefundStatus
from layover.domain.scenarios import list_scenarios
from layover.service import ConversationService, build_service
from layover.storage.refunds import PostgresRefundLedger

pytestmark = [pytest.mark.live, pytest.mark.integration]

SCENARIO = next(s for s in list_scenarios() if s.id == "delay-5h")


def _messages(service: ConversationService, conversation_id: str) -> list:
    graph = service._graphs[Mode.LIVE]
    return graph.get_state({"configurable": {"thread_id": conversation_id}}).values["messages"]


def _transcript(messages: list) -> str:
    """What each message of the run was, to read when an assertion fails."""
    lines = []
    for message in messages:
        calls = [call["name"] for call in getattr(message, "tool_calls", [])]
        lines.append(f"{message.type}: {message.text[:200]!r} {calls or ''}")
    return "\n".join(lines)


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
        request_id = view.pending_refund.request_id
        assert [request.id for request in pending] == [request_id]
        # Before the pause the model may ask for the refund without a word (an explicit request
        # already counts as confirmation), so the text so far need not cite an article. What it
        # must have done is look the rule up: that is where the article comes from.
        messages = _messages(service, conversation_id)
        searched = [call["name"] for m in messages for call in getattr(m, "tool_calls", [])].count(
            "search_rules"
        )
        assert searched, (
            f"the model never searched the rules; the run was:\n{_transcript(messages)}"
        )

        # A human approves, the graph pays, and the agent tells the passenger. What the visitor
        # reads is that last answer, and the product promises it names the article.
        service.decide(view.pending_refund.request_id, True, "Atraso comprovado.")
        view = service.get(conversation_id)
        assert view.status == "active", _transcript(_messages(service, conversation_id))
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
            f"{_transcript(_messages(service, conversation_id))}"
        )
        assert usage.input_tokens > 0
        assert usage.output_tokens > 0
        assert usage.cost_usd > 0
    finally:
        service.close()
