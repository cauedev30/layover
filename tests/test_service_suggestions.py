"""The view offers the passenger's next suggested line only when it makes sense to say it.

No database: the service runs on in-memory stores and the scripted model, as in the limits tests.
"""

import os
from datetime import UTC, datetime, timedelta

import pytest
from langgraph.checkpoint.memory import InMemorySaver

from layover.agent.deps import Deps
from layover.agent.graph import build_graph
from layover.agent.scripted import ScriptedChatModel, call, say
from layover.agent.scripts import SCENARIO_SCRIPTS
from layover.config import Mode, Settings
from layover.domain.refunds import InMemoryRefundLedger
from layover.domain.scenarios import alternative_flights, list_scenarios
from layover.rag.static import SAMPLE_RULES, StaticRetriever
from layover.service import ConversationService
from layover.storage.conversations import Conversation

NOW = datetime(2026, 12, 18, 15, 0, tzinfo=UTC)
LINES = {s.id: s.suggested_messages for s in list_scenarios()}


@pytest.fixture(autouse=True)
def _clean_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in list(os.environ):
        if name.startswith(("LAYOVER_", "LANGFUSE_")) or name in ("DATABASE_URL", "OPENAI_API_KEY"):
            monkeypatch.delenv(name)


class MemoryConversations:
    def __init__(self) -> None:
        self.rows: dict[str, Conversation] = {}

    def create(self, conversation: Conversation) -> None:
        self.rows[conversation.id] = conversation

    def get(self, conversation_id: str) -> Conversation | None:
        return self.rows.get(conversation_id)

    def acquire_run(self, conversation_id: str, owner: str, ttl: timedelta) -> bool:
        return True

    def release_run(self, conversation_id: str, owner: str) -> None:
        pass


def _service(scripts=SCENARIO_SCRIPTS) -> ConversationService:
    ledger = InMemoryRefundLedger()
    deps = Deps(
        model=ScriptedChatModel(scripts=scripts),
        retriever=StaticRetriever(SAMPLE_RULES),
        ledger=ledger,
        clock=lambda: NOW,
        approval_limit_cents=50_000,
        flights=alternative_flights,
    )
    return ConversationService(
        graphs={Mode.SCRIPTED: build_graph(deps, InMemorySaver())},
        conversations=MemoryConversations(),  # type: ignore[arg-type]
        ledger=ledger,
        clock=lambda: NOW,
        settings=Settings(_env_file=None),
    )


def test_every_scenario_offers_its_opening_line_first():
    service = _service()

    for scenario_id, lines in LINES.items():
        assert service.start(scenario_id, None).suggested_messages == [lines[0]]


def test_cancelled_offers_the_first_flight_with_or_without_a_list_of_flights():
    # The real model gives the three options and asks which one before it lists any flight.
    service = _service({"LAY002": [say("Reacomodação, reembolso ou outro transporte?")]})
    conversation_id = service.start("cancelled", None).id

    view = service.send(conversation_id, LINES["cancelled"][0])

    assert view.suggested_messages == [LINES["cancelled"][1]]

    listed = _service()
    conversation_id = listed.start("cancelled", None).id
    view = listed.send(conversation_id, LINES["cancelled"][0])

    assert view.booking.status == "CONFIRMED"
    assert view.suggested_messages == [LINES["cancelled"][1]]
    assert listed.get(conversation_id).suggested_messages == [LINES["cancelled"][1]]


def test_cancelled_offers_nothing_once_the_passenger_was_rebooked():
    service = _service()
    conversation_id = service.start("cancelled", None).id
    service.send(conversation_id, LINES["cancelled"][0])

    view = service.send(conversation_id, LINES["cancelled"][1])

    assert view.booking.status == "REBOOKED"
    assert view.suggested_messages == []


def test_delay_5h_offers_the_second_line_only_after_the_refund_is_executed():
    service = _service()
    conversation_id = service.start("delay-5h", None).id

    paused = service.send(conversation_id, LINES["delay-5h"][0])

    assert paused.status == "awaiting_approval"
    assert paused.suggested_messages == []
    assert paused.pending_refund is not None

    service.decide(paused.pending_refund.request_id, True, "Atraso comprovado.")
    done = service.get(conversation_id)

    assert done.booking.status == "REFUNDED"
    assert done.suggested_messages == [LINES["delay-5h"][1]]


def test_delay_5h_never_offers_the_second_line_after_a_human_rejects_the_refund():
    service = _service()
    conversation_id = service.start("delay-5h", None).id
    paused = service.send(conversation_id, LINES["delay-5h"][0])
    assert paused.pending_refund is not None

    service.decide(paused.pending_refund.request_id, False, "Documentos incompletos.")
    rejected = service.get(conversation_id)

    assert rejected.booking.status == "CONFIRMED"
    assert rejected.status == "active"
    assert rejected.suggested_messages == []


def test_withdrawal_offers_the_second_line_after_the_automatic_refund():
    service = _service()
    conversation_id = service.start("withdrawal-24h", None).id

    view = service.send(conversation_id, LINES["withdrawal-24h"][0])

    assert view.booking.status == "REFUNDED"
    assert view.suggested_messages == [LINES["withdrawal-24h"][1]]


def test_delay_40min_offers_the_second_line_right_after_the_first_and_then_none():
    service = _service()
    conversation_id = service.start("delay-40min", None).id

    first = service.send(conversation_id, LINES["delay-40min"][0])
    second = service.send(conversation_id, LINES["delay-40min"][1])

    assert first.suggested_messages == [LINES["delay-40min"][1]]
    assert second.suggested_messages == []


def test_cancelled_still_offers_the_first_flight_after_a_free_text_turn():
    # The model asks first and lists the flights only after the passenger's own words.
    script = [
        say("Posso ver os voos para você?"),
        call("list_rebooking_options", booking_code="LAY002"),
        say("Estes são os voos."),
    ]
    service = _service({"LAY002": script})
    conversation_id = service.start("cancelled", None).id

    asked = service.send(conversation_id, LINES["cancelled"][0])
    listed = service.send(conversation_id, "Sim, mostre os voos, por favor.")

    assert asked.suggested_messages == [LINES["cancelled"][1]]
    assert listed.booking.status == "CONFIRMED"
    assert listed.suggested_messages == [LINES["cancelled"][1]]


def test_delay_5h_still_offers_the_second_line_after_a_confirmation_turn():
    refund = call(
        "request_refund",
        booking_code="LAY001",
        basis="DELAY",
        justification="O passageiro confirmou o pedido de reembolso.",
    )
    service = _service({"LAY001": [say("Posso pedir o reembolso, você confirma?"), refund]})
    conversation_id = service.start("delay-5h", None).id

    asked = service.send(conversation_id, LINES["delay-5h"][0])
    paused = service.send(conversation_id, "Confirmo.")

    assert asked.suggested_messages == []
    assert paused.pending_refund is not None

    service.decide(paused.pending_refund.request_id, True, "Atraso comprovado.")
    done = service.get(conversation_id)

    assert done.booking.status == "REFUNDED"
    assert done.suggested_messages == [LINES["delay-5h"][1]]


def test_cancelled_offers_the_first_flight_when_the_passenger_opened_with_free_text():
    service = _service()
    conversation_id = service.start("cancelled", None).id

    view = service.send(conversation_id, "meu voo foi cancelado, e agora?")

    assert view.booking.status == "CONFIRMED"
    assert view.suggested_messages == [LINES["cancelled"][1]]


def test_delay_5h_offers_the_second_line_when_the_passenger_opened_with_free_text():
    service = _service()
    conversation_id = service.start("delay-5h", None).id

    paused = service.send(conversation_id, "Meu voo atrasou, quero o dinheiro de volta.")
    assert paused.pending_refund is not None
    assert paused.suggested_messages == []

    service.decide(paused.pending_refund.request_id, True, "Atraso comprovado.")
    done = service.get(conversation_id)

    assert done.booking.status == "REFUNDED"
    assert done.suggested_messages == [LINES["delay-5h"][1]]
