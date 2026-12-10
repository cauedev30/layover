import io
import re
from datetime import UTC, datetime

import pytest
from langchain_core.messages import AIMessage, ToolMessage

from layover.agent.demo import Outcome, main, play
from layover.agent.scripted import SCRIPT_ENDED, call, say
from layover.agent.scripts import SCENARIO_SCRIPTS
from layover.citations import extract_articles
from layover.domain.models import BookingStatus
from layover.domain.refunds import RefundStatus
from layover.domain.scenarios import list_scenarios
from layover.rag.static import SAMPLE_RULES

NOW = datetime(2026, 12, 3, 15, 0, tzinfo=UTC)
LIMIT_CENTS = 50_000
KNOWN_ARTICLES = {chunk.article for chunk in SAMPLE_RULES}


def _play(scenario_id: str, decision: str = "approve", scripts=SCENARIO_SCRIPTS) -> Outcome:
    return play(
        scenario_id,
        decision=decision,
        now=NOW,
        emit=lambda line: None,
        approval_limit_cents=LIMIT_CENTS,
        scripts=scripts,
    )


def _agent_texts(outcome: Outcome) -> list[str]:
    return [
        message.content
        for message in outcome.state["messages"]
        if isinstance(message, AIMessage) and message.content
    ]


def _statuses(outcome: Outcome) -> list[RefundStatus]:
    return [request.status for request in outcome.ledger.list()]


def test_there_is_one_script_per_booking_code():
    assert set(SCENARIO_SCRIPTS) == {s.booking_code for s in list_scenarios()}


def test_delay_5h_pauses_then_the_approved_refund_is_executed():
    outcome = _play("delay-5h", "approve")

    assert outcome.paused
    assert _statuses(outcome) == [RefundStatus.EXECUTED]
    assert outcome.state["booking"]["status"] == BookingStatus.REFUNDED
    assert "R$ 1.240,00" in _agent_texts(outcome)[-1]


def test_delay_5h_rejected_refund_is_repeated_to_the_passenger_with_the_note():
    outcome = _play("delay-5h", "reject")

    assert outcome.paused
    assert _statuses(outcome) == [RefundStatus.REJECTED]
    assert outcome.state["booking"]["status"] == BookingStatus.CONFIRMED
    request = outcome.ledger.list()[0]
    assert request.decision_note
    assert request.decision_note in _agent_texts(outcome)[-1]


def test_delay_5h_rejection_does_not_offer_what_the_script_cannot_do():
    # The scripted agent has no line for "yes, rebook me", so it informs and asks nothing.
    text = _agent_texts(_play("delay-5h", "reject"))[-1]

    assert "Art. 21" in text
    assert "?" not in text
    assert "Se preferir" not in text


def test_cancelled_ends_rebooked_on_the_first_alternative_without_a_refund():
    outcome = _play("cancelled")

    assert not outcome.paused
    assert outcome.ledger.list() == []
    assert outcome.state["booking"]["status"] == BookingStatus.REBOOKED
    assert outcome.state["booking"]["flight"]["number"] == "VOO7001"
    assert "VOO7001" in _agent_texts(outcome)[-1]


def test_withdrawal_is_refunded_automatically_without_pausing():
    outcome = _play("withdrawal-24h")

    assert not outcome.paused
    assert _statuses(outcome) == [RefundStatus.EXECUTED]
    assert outcome.state["booking"]["status"] == BookingStatus.REFUNDED
    assert "R$ 380,00" in _agent_texts(outcome)[-1]


def test_delay_40min_opens_no_request_and_explains_the_right_to_information():
    outcome = _play("delay-40min")

    assert not outcome.paused
    assert outcome.ledger.list() == []
    assert outcome.state["booking"]["status"] == BookingStatus.CONFIRMED
    texts = _agent_texts(outcome)
    assert "Art. 21" in texts[-2]
    assert "Art. 20" in texts[-1]


def test_delay_5h_can_end_rebooked_with_a_test_only_script():
    scripts = {
        "LAY001": [
            call("get_booking", booking_code="LAY001"),
            call("list_rebooking_options", booking_code="LAY001"),
            say("Posso reacomodar você no primeiro voo."),
            call("rebook", booking_code="LAY001", flight_number="VOO7001"),
            say("Reacomodado."),
        ]
    }

    outcome = _play("delay-5h", scripts=scripts)

    assert not outcome.paused
    assert outcome.ledger.list() == []
    assert outcome.state["booking"]["status"] == BookingStatus.REBOOKED


@pytest.mark.parametrize(
    ("scenario_id", "decision"),
    [
        ("delay-5h", "approve"),
        ("delay-5h", "reject"),
        ("cancelled", "approve"),
        ("withdrawal-24h", "approve"),
        ("delay-40min", "approve"),
    ],
)
def test_no_script_runs_out_and_every_cited_article_was_found_first(scenario_id, decision):
    outcome = _play(scenario_id, decision)

    seen = ""
    for message in outcome.state["messages"]:
        if isinstance(message, ToolMessage):
            seen += message.text
        elif isinstance(message, AIMessage):
            assert message.text != SCRIPT_ENDED
            for article in extract_articles(message.text):
                assert article in KNOWN_ARTICLES
                assert f"Art. {article}" in seen, f"Art. {article} cited before it was found"


def test_scripts_write_no_clock_time():
    for script in SCENARIO_SCRIPTS.values():
        for step in script:
            if isinstance(step, AIMessage):
                assert not re.search(r"\d{1,2}:\d{2}", step.text)


@pytest.mark.parametrize("scenario", [s.id for s in list_scenarios()])
def test_main_prints_the_whole_conversation_in_portuguese(scenario, monkeypatch, capsys):
    monkeypatch.delenv("LAYOVER_MODE", raising=False)
    monkeypatch.setenv("LAYOVER_REFUND_APPROVAL_LIMIT_CENTS", str(LIMIT_CENTS))

    assert main(["--scenario", scenario]) == 0

    output = capsys.readouterr().out
    assert "Passageiro" in output
    assert "Agente" in output
    assert SCRIPT_ENDED not in output


def test_main_with_decision_reject_shows_the_human_rejecting_and_the_agent_relaying_the_note(
    monkeypatch, capsys
):
    monkeypatch.setenv("LAYOVER_REFUND_APPROVAL_LIMIT_CENTS", str(LIMIT_CENTS))

    assert main(["--scenario", "delay-5h", "--decision", "reject"]) == 0

    output = " ".join(capsys.readouterr().out.split())
    assert "PAUSA" in output
    assert "Atendente: REJEITOU" in output
    assert "REFUND_REJECTED" in output
    assert "não aprovou o reembolso" in output
    assert "Reserva LAY001: CONFIRMED" in output
    assert "REJECTED" in output.rsplit("=== FIM ===", 1)[1]


def test_play_shows_the_pause_before_the_resume():
    buffer = io.StringIO()

    play(
        "delay-5h",
        decision="reject",
        now=NOW,
        emit=lambda line: buffer.write(line + "\n"),
        approval_limit_cents=LIMIT_CENTS,
    )

    output = buffer.getvalue()
    assert output.index("PAUSA") < output.index("RETOMADA")
    assert "REFUND_REJECTED" in output
