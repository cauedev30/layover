import io
import re
from datetime import UTC, datetime
from pathlib import Path

import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from layover.agent.demo import Outcome, main, play
from layover.agent.scripted import SCRIPT_ENDED, call, say
from layover.agent.scripts import PAID_PHRASE, SCENARIO_SCRIPTS
from layover.agent.tools import (
    DENIAL_TEXT,
    NO_REASON_GIVEN,
    REFUND_DENIED,
    REFUND_REJECTED,
    for_the_model,
)
from layover.citations import extract_articles
from layover.domain.models import BookingStatus
from layover.domain.policy import Denial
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


def _reply_after_refund(outcome: Outcome) -> str:
    """What the agent said right after the refund's result (paid or rejected) came back."""
    messages = outcome.state["messages"]
    result = next(
        position
        for position, message in enumerate(messages)
        if isinstance(message, ToolMessage) and message.text.startswith("REFUND_")
    )
    return messages[result + 1].text


def _passenger_lines(outcome: Outcome) -> list[str]:
    return [m.text for m in outcome.state["messages"] if isinstance(m, HumanMessage)]


def _statuses(outcome: Outcome) -> list[RefundStatus]:
    return [request.status for request in outcome.ledger.list()]


def test_there_is_one_script_per_booking_code():
    assert set(SCENARIO_SCRIPTS) == {s.booking_code for s in list_scenarios()}


def test_delay_5h_pauses_then_the_approved_refund_is_executed():
    outcome = _play("delay-5h", "approve")

    assert outcome.paused
    assert _statuses(outcome) == [RefundStatus.EXECUTED]
    assert outcome.state["booking"]["status"] == BookingStatus.REFUNDED
    assert "R$ 1.240,00" in _reply_after_refund(outcome)


def test_delay_5h_rejected_refund_is_repeated_to_the_passenger_with_the_note():
    outcome = _play("delay-5h", "reject")

    assert outcome.paused
    assert _statuses(outcome) == [RefundStatus.REJECTED]
    assert outcome.state["booking"]["status"] == BookingStatus.CONFIRMED
    request = outcome.ledger.list()[0]
    assert request.decision_note
    assert request.decision_note in _reply_after_refund(outcome)


@pytest.mark.parametrize("booking_code", ["LAY001", "LAY003", "LAY004"])
def test_a_rejection_without_a_note_says_nothing_about_a_reason(booking_code):
    # The chat's "Recusar" sends no note, so this is the usual rejection, not a corner case.
    react = next(step for step in SCENARIO_SCRIPTS[booking_code] if callable(step))

    silent = react(f"{REFUND_REJECTED}: {NO_REASON_GIVEN}").text
    assert "Motivo" not in silent
    assert NO_REASON_GIVEN not in silent
    assert (
        "Motivo informado: Documentos incompletos"
        in react(f"{REFUND_REJECTED}: Documentos incompletos").text
    )


def test_delay_5h_rejection_does_not_offer_what_the_script_cannot_do():
    # The scripted agent has no line for "yes, rebook me", so it informs and asks nothing.
    text = _reply_after_refund(_play("delay-5h", "reject"))

    assert "Art. 21" in text
    assert "?" not in text
    assert "Se preferir" not in text


def test_delay_5h_pauses_on_the_first_line_and_the_notice_comes_before_the_second():
    # The real model solves this case on the first line ("quero meu dinheiro de volta" is already
    # the choice), so the scripted story pauses there too; the second line comes after the refund.
    outcome = _play("delay-5h")

    assert _passenger_lines(outcome) == list(
        next(s for s in list_scenarios() if s.id == "delay-5h").suggested_messages
    )
    messages = outcome.state["messages"]
    second_line = next(
        position
        for position, message in enumerate(messages)
        if isinstance(message, HumanMessage) and message.text == _passenger_lines(outcome)[1]
    )
    notice = next(
        position
        for position, message in enumerate(messages)
        if isinstance(message, AIMessage) and "um atendente da nossa equipe" in message.text
    )
    paid = next(
        position
        for position, message in enumerate(messages)
        if isinstance(message, ToolMessage) and message.text.startswith("REFUND_EXECUTED")
    )
    assert notice < paid < second_line
    assert "Art. 21" in messages[notice].text  # the code's notice cites the right it rests on


# What `check_refund` answers to a second request on a booking this conversation already refunded.
REFUND_DENIED_ALREADY = (
    f"{REFUND_DENIED}: "
    f"{for_the_model(DENIAL_TEXT[Denial.ALREADY_REFUNDED], Denial.ALREADY_REFUNDED)}."
)
COULD_NOT = "Peço desculpas, não consegui concluir isso agora. Tente novamente em instantes."
PAID_ONCE_ANSWER = (
    "O seu reembolso já foi aprovado e enviado para pagamento, e eu não posso pagar de novo: "
    "cada reserva é reembolsada uma vez só. Pelo Art. 29 da Resolução 400, o valor chega em até "
    "7 dias a contar do pedido, pelo mesmo meio de pagamento da compra."
)


@pytest.mark.parametrize("scenario_id", ["delay-5h", "withdrawal-24h"])
def test_the_second_line_asks_for_the_refund_again_and_is_told_it_is_paid_once(scenario_id):
    outcome = _play(scenario_id, "approve")

    assert _passenger_lines(outcome)[1] == "Ainda não caiu, pode pagar de novo?"
    answer = _agent_texts(outcome)[-1]
    assert answer == PAID_ONCE_ANSWER
    assert extract_articles(answer) == ["29"]
    # The second request is a tool call of its own, refused by the company's rule (no article).
    requests = [
        m.text
        for m in outcome.state["messages"]
        if isinstance(m, ToolMessage) and m.name == "request_refund"
    ]
    assert len(requests) == 2
    assert requests[0].startswith("REFUND_EXECUTED")
    assert requests[1].startswith("REFUND_DENIED: the booking was already refunded")
    # One refund was paid; the second line moved no money.
    assert _statuses(outcome) == [RefundStatus.EXECUTED]
    assert outcome.state["booking"]["status"] == BookingStatus.REFUNDED


def test_a_rejected_refund_ends_the_play_without_the_second_line():
    # As in the web app: the second line is offered only when the refund was paid.
    outcome = _play("delay-5h", "reject")

    assert _passenger_lines(outcome) == [
        next(s for s in list_scenarios() if s.id == "delay-5h").suggested_messages[0]
    ]
    assert _statuses(outcome) == [RefundStatus.REJECTED]


@pytest.mark.parametrize("booking_code", ["LAY001", "LAY003"])
def test_the_paid_once_step_answers_only_to_the_already_refunded_denial(booking_code):
    # The step right after the second request_refund reads the code's denial, not a loose word.
    react = [step for step in SCENARIO_SCRIPTS[booking_code] if callable(step)][1]
    already = REFUND_DENIED_ALREADY

    assert react(already).text == PAID_ONCE_ANSWER
    for other in (
        "REFUND_DENIED: the delay is not over 4 hours (Art. 21).",
        "REFUND_EXECUTED: R$ 380,00 approved and sent for payment for booking X.",
        f"{REFUND_REJECTED}: {NO_REASON_GIVEN}",
        "",
    ):
        assert react(other).text == COULD_NOT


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
    assert "R$ 380,00" in _reply_after_refund(outcome)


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


def _every_scripted_line() -> list[str]:
    """Every passenger line a script can write, including the answer to a paid refund."""
    executed = (
        "REFUND_EXECUTED: R$ 100,00 approved and sent for payment for booking X on 03/12/2026. "
        "Per Art. 29 the money reaches the passenger by 10/12/2026, 7 days from the request."
    )
    lines = []
    for steps in SCENARIO_SCRIPTS.values():
        for step in steps:
            for message in (
                (step(executed), step(REFUND_DENIED_ALREADY)) if callable(step) else (step,)
            ):
                if message.text:
                    lines.append(message.text)
    return lines


def test_no_scripted_line_says_the_refund_was_concluded():
    lines = _every_scripted_line()

    assert lines
    assert not [line for line in lines if "foi concluído" in line]
    assert any(PAID_PHRASE in line for line in lines)
    assert PAID_ONCE_ANSWER in lines


def test_the_paid_phrase_is_the_one_the_kill_test_and_the_e2e_specs_wait_for():
    root = Path(__file__).parents[2]

    for path in ("scripts/kill_test.py", "web/e2e/helpers.ts"):
        assert PAID_PHRASE in (root / path).read_text(encoding="utf-8"), path


@pytest.mark.parametrize("scenario_id", ["LAY001", "LAY003", "LAY004"])
def test_every_scripted_paid_refund_line_says_the_paid_phrase(scenario_id):
    executed = "REFUND_EXECUTED: R$ 100,00 approved and sent for payment for booking X."
    texts = [
        (step(executed) if callable(step) else step).text for step in SCENARIO_SCRIPTS[scenario_id]
    ]

    assert any(PAID_PHRASE in text for text in texts)


def test_no_scripted_line_says_paid_next_to_the_deadline():
    offenders = [line for line in _every_scripted_line() if "pago" in line and "7 dias" in line]

    assert offenders == []


def test_the_delay_40min_paid_refund_line_gives_the_deadline():
    # delay-5h and withdrawal-24h give the deadline again in the second line; delay-40min has none.
    executed = (
        "REFUND_EXECUTED: R$ 100,00 approved and sent for payment for booking X on 03/12/2026."
    )
    line = SCENARIO_SCRIPTS["LAY004"][3](executed).text

    assert "7 dias, a contar do pedido (Art. 29 da Resolução 400)" in line
