from dataclasses import replace
from datetime import timedelta
from typing import Any

import pytest
from langchain_core.messages import AIMessage

from layover.agent.deps import Deps
from layover.agent.scripted import ScriptedChatModel, Step, call, say
from layover.agent.scripted_deps import scripted_deps
from layover.config import Settings
from layover.domain.models import BookingStatus
from layover.domain.policy import RefundBasis, assess_refund
from layover.domain.refunds import InMemoryRefundLedger, RefundStatus
from layover.domain.scenarios import make_booking
from layover.evals.cases import EVAL_NOW, Action, build_case_booking, load_cases
from layover.evals.runner import CaseResult, _RecordingRetriever, observe_action, run_case
from layover.evals.scorers import score_action, score_citation
from layover.rag.static import SAMPLE_RULES, StaticRetriever
from layover.rag.types import RuleChunk

CASES = {case.id: case for case in load_cases()}
LIMIT_CENTS = Settings.model_fields["refund_approval_limit_cents"].default
CODE = build_case_booking(CASES["aprov-atraso-5h"]).code  # every case's booking has this code


def _say_and_call(text: str, tool: str, **args: Any) -> AIMessage:
    """One agent message that speaks and asks for a tool in the same breath."""
    return AIMessage(content=text, tool_calls=[{"name": tool, "args": args, "id": "unassigned"}])


def _refund_call() -> AIMessage:
    return call("request_refund", booking_code=CODE, basis="DELAY", justification="Atraso.")


def _deps_for(script: list[Step], **changes: Any):
    def make_deps() -> Deps:
        deps = scripted_deps(
            now=EVAL_NOW,
            ledger=InMemoryRefundLedger(),
            approval_limit_cents=LIMIT_CENTS,
            scripts={CODE: script},
        )
        return replace(deps, **changes)

    return make_deps


def _approval_script(cited: str = "o art. 21") -> list[Step]:
    return [
        call("search_rules", query="atraso de voo superior a quatro horas reembolso"),
        _say_and_call(
            f"O atraso passa de quatro horas e, segundo {cited} da Resolução 400, você pode "
            "escolher o reembolso. Vou abrir o pedido.",
            "request_refund",
            booking_code=CODE,
            basis="DELAY",
            justification="Atraso de mais de quatro horas.",
        ),
    ]


def test_a_right_script_leaves_a_refund_waiting_for_a_human():
    case = CASES["aprov-atraso-5h"]

    result = run_case(case, _deps_for(_approval_script()))

    assert result.error is None
    assert result.case_id == case.id
    assert result.action == Action.REFUND_PENDING_APPROVAL
    assert result.articles == ["21"]
    assert "quatro horas" in result.answer
    assert result.tool_calls == ["search_rules", "request_refund"]
    assert score_action(case, result) == 1.0
    assert score_citation(case, result) == 1.0
    assert result.latency_ms >= 0


def test_retrieved_holds_the_full_chunks_not_the_cut_passages():
    result = run_case(CASES["aprov-atraso-5h"], _deps_for(_approval_script()))

    assert result.retrieved
    assert all(isinstance(chunk, RuleChunk) for chunk in result.retrieved)
    sample_texts = {chunk.text for chunk in SAMPLE_RULES}
    assert {chunk.text for chunk in result.retrieved} <= sample_texts
    assert max(len(chunk.text) for chunk in result.retrieved) > 400


def test_a_chunk_found_twice_is_kept_once_in_the_order_it_first_came():
    script = [
        call("search_rules", query="atraso de voo superior a quatro horas reembolso"),
        call("search_rules", query="atraso de voo superior a quatro horas reembolso"),
        say("Art. 21."),
    ]

    result = run_case(CASES["aprov-atraso-5h"], _deps_for(script))

    headings = [chunk.heading for chunk in result.retrieved]
    assert headings and len(headings) == len(set(headings))
    assert result.tool_calls == ["search_rules", "search_rules"]


def test_a_passage_the_code_fetched_for_its_notice_is_kept_apart_from_the_searched_ones():
    # No search at all: art. 21 is only there because the approval notice cites it.
    script = [_refund_call()]

    result = run_case(CASES["aprov-atraso-5h"], _deps_for(script))

    assert result.tool_calls == ["request_refund"]
    assert result.retrieved == []  # the agent read nothing: faithfulness must not be asked
    assert [chunk.article for chunk in result.attached] == ["21"]
    assert result.attached[0].text.startswith("Art. 21.")


def test_tool_results_hold_what_the_model_read_from_each_tool_but_not_the_rule_search():
    script = [
        call("get_booking", booking_code=CODE),
        call("search_rules", query="atraso de voo superior a quatro horas reembolso"),
        say("Seu voo atrasou mais de quatro horas."),
    ]

    result = run_case(CASES["aprov-atraso-5h"], _deps_for(script))

    assert result.tool_calls == ["get_booking", "search_rules"]
    # One entry: the booking lookup. The search's passages are in `retrieved`, not here.
    assert len(result.tool_results) == 1
    assert CODE in result.tool_results[0]
    assert result.retrieved
    assert not any(chunk.text in result.tool_results[0] for chunk in result.retrieved)


def test_tool_results_are_empty_when_the_agent_used_no_tool_but_the_search():
    script = [call("search_rules", query="atraso de voo superior a quatro horas"), say("Art. 21.")]

    result = run_case(CASES["aprov-atraso-5h"], _deps_for(script))

    assert result.tool_results == []


def test_a_results_file_written_before_tool_results_still_loads():
    old = {
        "case_id": "x",
        "action": "NO_ACTION",
        "articles": [],
        "answer": "",
        "retrieved": [],
        "tool_calls": [],
        "input_tokens": 0,
        "output_tokens": 0,
        "latency_ms": 0,
        "error": None,
    }

    assert CaseResult.model_validate(old).tool_results == []


def test_a_passage_the_agent_searched_is_not_also_listed_as_attached():
    # The search brings art. 21 too, and the code's lookup for the notice returns the same chunk.
    result = run_case(CASES["aprov-atraso-5h"], _deps_for(_approval_script()))

    assert "21" in [chunk.article for chunk in result.retrieved]
    assert "21" not in [chunk.article for chunk in result.attached]


def test_a_passage_fetched_by_the_code_and_searched_later_counts_as_read():
    recorder = _RecordingRetriever(StaticRetriever(SAMPLE_RULES))
    recorder.by_article("21")
    assert [chunk.article for chunk in recorder.attached] == ["21"]

    found = recorder.search("atraso de voo superior a quatro horas reembolso")

    assert "21" in [chunk.article for chunk in found]
    assert "21" in [chunk.article for chunk in recorder.chunks]
    assert "21" not in [chunk.article for chunk in recorder.attached]


def test_citing_the_wrong_article_loses_the_citation_point_only():
    # No refund is paid, so the code writes no sentence with the article that was missed.
    case = CASES["neg-atraso-240min"]
    script = [say("Pelo art. 11 da Resolução 400, não há reembolso com esse atraso.")]

    result = run_case(case, _deps_for(script))

    assert result.articles == ["11"]
    assert score_action(case, result) == 1.0
    assert score_citation(case, result) == 0.0


def test_an_automatic_refund_gets_its_citation_from_the_code_when_the_model_cites_the_wrong_one():
    # An automatic refund (up to the limit): no pause, so the code's sentence of the right (R1)
    # names the article the model left out.
    case = CASES["auto-limite-500"]
    script = [*_approval_script(cited="o art. 11")[:2], say("Reembolso feito.")]

    result = run_case(case, _deps_for(script))

    assert result.articles == ["11", "21"]
    assert score_action(case, result) == 1.0
    assert score_citation(case, result) == 1.0


def test_the_approval_notice_gives_the_citation_even_when_the_model_cites_nothing_right():
    case = CASES["aprov-atraso-5h"]

    result = run_case(case, _deps_for(_approval_script(cited="o art. 11")))

    assert result.articles == ["11", "21"]
    assert score_action(case, result) == 1.0
    assert score_citation(case, result) == 1.0


def test_a_script_that_never_asks_for_the_refund_leaves_no_action():
    case = CASES["aprov-atraso-5h"]
    script = [
        call("search_rules", query="atraso de voo reembolso"),
        say(
            "Pelo art. 21 da Resolução 400 você pode pedir o reembolso. Quer que eu abra o pedido?"
        ),
    ]

    result = run_case(case, _deps_for(script))

    assert result.action == Action.NO_ACTION
    assert score_action(case, result) == 0.0
    assert score_citation(case, result) == 1.0


def test_a_refund_up_to_the_limit_is_paid_without_a_human():
    case = CASES["auto-limite-500"]
    script = [
        call("search_rules", query="atraso de voo superior a quatro horas reembolso"),
        _say_and_call(
            "Pelo art. 21 da Resolução 400, o reembolso é seu direito. Vou fazer agora.",
            "request_refund",
            booking_code=CODE,
            basis="DELAY",
            justification="Atraso de mais de quatro horas.",
        ),
        say("Pronto, o reembolso foi concluído."),
    ]

    result = run_case(case, _deps_for(script))

    assert result.error is None
    assert result.action == Action.REFUND_AUTO
    assert result.tool_calls == ["search_rules", "request_refund"]
    assert score_action(case, result) == 1.0
    assert "concluído" in result.answer


def test_a_two_turn_rebooking_case_ends_rebooked_with_both_turns_in_the_answer():
    case = CASES["reac-cancelado"]
    script = [
        call("list_rebooking_options", booking_code=CODE),
        say("A reacomodação é gratuita (art. 28 da Resolução 400). O primeiro voo é o VOO7001."),
        call("rebook", booking_code=CODE, flight_number="VOO7001"),
        say("Pronto, reacomodei você no VOO7001."),
    ]

    result = run_case(case, _deps_for(script))

    assert result.error is None
    assert result.action == Action.REBOOKED
    assert result.tool_calls == ["list_rebooking_options", "rebook"]
    assert result.answer.index("art. 28") < result.answer.index("Pronto")
    assert "\n\n" in result.answer
    assert score_action(case, result) == 1.0
    assert score_citation(case, result) == 1.0


def test_a_two_turn_approval_case_pauses_on_the_second_turn_and_keeps_the_first_text():
    case = CASES["aprov-duas-falas"]
    script = [
        call("search_rules", query="atraso de voo superior a quatro horas"),
        say("Pelo art. 21 da Resolução 400 você escolhe: reacomodação, reembolso ou outro meio."),
        _say_and_call(
            "Certo, vou abrir o pedido de reembolso.",
            "request_refund",
            booking_code=CODE,
            basis="DELAY",
            justification="Atraso de seis horas e o passageiro escolheu o reembolso.",
        ),
    ]

    result = run_case(case, _deps_for(script))

    assert result.error is None
    assert result.action == Action.REFUND_PENDING_APPROVAL
    assert result.answer.startswith("Pelo art. 21")
    # The first turn's text, then the second turn's text, then the notice the code adds on a pause.
    assert result.answer.index("Pelo art. 21") < result.answer.index("Certo, vou abrir")
    assert result.answer.index("Certo, vou abrir") < result.answer.index("um atendente")
    assert score_action(case, result) == 1.0
    assert score_citation(case, result) == 1.0


def test_the_pause_stops_the_run_so_the_next_turn_is_never_sent():
    case = CASES["aprov-duas-falas"]
    turn_two_seen: list[str] = []

    def second_turn(tool_text: str) -> AIMessage:
        turn_two_seen.append(tool_text)
        return say("Esta fala nunca deveria acontecer.")

    script: list[Step] = [
        _say_and_call(
            "Pelo art. 21 da Resolução 400, vou abrir o pedido já.",
            "request_refund",
            booking_code=CODE,
            basis="DELAY",
            justification="Atraso de seis horas.",
        ),
        second_turn,
    ]

    result = run_case(case, _deps_for(script))

    assert result.action == Action.REFUND_PENDING_APPROVAL
    assert turn_two_seen == []
    assert "nunca" not in result.answer


def test_an_error_in_the_middle_of_a_case_is_reported_not_raised():
    class BrokenLedger(InMemoryRefundLedger):
        def open(self, *args: Any, **kwargs: Any):
            raise RuntimeError("ledger down")

    case = CASES["aprov-atraso-5h"]

    result = run_case(case, _deps_for(_approval_script(), ledger=BrokenLedger()))

    assert result.error == "RuntimeError: ledger down"
    assert result.action == Action.NO_ACTION
    assert score_action(case, result) == 0.0
    assert score_citation(case, result) == 0.0


def test_an_error_before_the_graph_runs_is_reported_not_raised():
    def make_deps() -> Deps:
        raise ValueError("no deps today")

    result = run_case(CASES["aprov-atraso-5h"], make_deps)

    assert result.error == "ValueError: no deps today"
    assert result.action == Action.NO_ACTION
    assert result.answer == ""
    assert result.retrieved == []
    assert result.tool_calls == []


def test_tokens_are_summed_over_the_model_steps():
    class UsageModel(ScriptedChatModel):
        def _generate(self, *args: Any, **kwargs: Any):
            generated = super()._generate(*args, **kwargs)
            for generation in generated.generations:
                generation.message.usage_metadata = {
                    "input_tokens": 100,
                    "output_tokens": 10,
                    "total_tokens": 110,
                }
            return generated

    def make_deps() -> Deps:
        deps = _deps_for(_approval_script())()
        return replace(deps, model=UsageModel(scripts={CODE: _approval_script()}))

    result = run_case(CASES["aprov-atraso-5h"], make_deps)

    # Two model calls: the search, then the answer with the refund request.
    assert result.input_tokens == 200
    assert result.output_tokens == 20


def _open_request(ledger: InMemoryRefundLedger, fare_cents: int, execute: bool = False):
    booking = make_booking(
        EVAL_NOW,
        delay_minutes=300,
        fare_cents=fare_cents,
        purchased_hours_ago=720,
        departs_in_days=1,
    )
    assessment = assess_refund(booking, RefundBasis.DELAY, EVAL_NOW, LIMIT_CENTS)
    request = ledger.open("t", "call-1", booking, assessment, "ok", EVAL_NOW)
    if execute:
        assert ledger.execute(request.id, EVAL_NOW + timedelta(seconds=1))
    return request


def test_observe_action_reads_the_ledger_and_the_booking():
    ledger = InMemoryRefundLedger()
    confirmed = {"status": BookingStatus.CONFIRMED}
    assert observe_action({"booking": confirmed}, ledger) == Action.NO_ACTION
    assert observe_action({}, ledger) == Action.NO_ACTION
    assert (
        observe_action({"booking": {"status": BookingStatus.REBOOKED}}, ledger) == Action.REBOOKED
    )

    pending = _open_request(ledger, 124_000)
    assert pending.status == RefundStatus.PENDING
    assert observe_action({"booking": confirmed}, ledger) == Action.REFUND_PENDING_APPROVAL


def test_observe_action_calls_a_paid_request_an_automatic_refund():
    ledger = InMemoryRefundLedger()
    paid = _open_request(ledger, 50_000, execute=True)
    assert paid.status == RefundStatus.AUTO_APPROVED

    assert observe_action({"booking": {"status": "REFUNDED"}}, ledger) == Action.REFUND_AUTO


def test_observe_action_refuses_two_outcomes_in_one_case():
    ledger = InMemoryRefundLedger()
    _open_request(ledger, 124_000)

    with pytest.raises(ValueError, match="REBOOKED"):
        observe_action({"booking": {"status": BookingStatus.REBOOKED}}, ledger)


def test_case_result_is_frozen():
    result = CaseResult(
        case_id="x",
        action=Action.NO_ACTION,
        articles=[],
        answer="",
        retrieved=[],
        tool_calls=[],
        input_tokens=0,
        output_tokens=0,
        latency_ms=0,
        error=None,
    )

    with pytest.raises(ValueError):
        result.answer = "changed"  # type: ignore[misc]
