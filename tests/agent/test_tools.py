import logging
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.utils.function_calling import convert_to_openai_tool
from langgraph.checkpoint.memory import InMemorySaver

from layover.agent.deps import Deps
from layover.agent.graph import build_graph, run_graph
from layover.agent.scripted import ScriptedChatModel, call, say
from layover.agent.steps import ApprovalStep, dump
from layover.agent.tools import (
    DENIAL_TEXT,
    HANDLERS,
    REFUND_DENIED,
    REFUND_EXECUTED,
    REFUND_FAILED,
    REFUND_REJECTED,
    SEARCH_UNAVAILABLE,
    TOOL_SCHEMAS,
    GetBookingArgs,
    ListRebookingOptionsArgs,
    RebookArgs,
    SearchRulesArgs,
    for_the_model,
    format_brl,
)
from layover.domain.models import Booking, BookingStatus, Flight
from layover.domain.policy import Denial
from layover.domain.refunds import InMemoryRefundLedger
from layover.domain.scenarios import alternative_flights, build_booking, make_booking
from layover.rag.static import SAMPLE_RULES, StaticRetriever
from layover.rag.types import RuleChunk

NOW = datetime(2026, 12, 3, 15, 0, tzinfo=UTC)


def _deps(now: datetime = NOW) -> Deps:
    return Deps(
        model=ScriptedChatModel(scripts={}),
        retriever=StaticRetriever(SAMPLE_RULES),
        ledger=InMemoryRefundLedger(),
        clock=lambda: now,
        approval_limit_cents=50_000,
        flights=alternative_flights,
    )


def _state(scenario_id: str = "delay-5h", **extra) -> dict:
    booking = build_booking(scenario_id, NOW)
    return {"messages": [], "booking": booking.model_dump(mode="json"), **extra}


def _run(name: str, state: dict, args, deps: Deps | None = None):
    return HANDLERS[name](state, args, deps or _deps())


def _listed_state() -> tuple[dict, list[dict]]:
    outcome = _run(
        "list_rebooking_options",
        _state("cancelled"),
        ListRebookingOptionsArgs(booking_code="LAY002"),
    )
    return _state("cancelled", **outcome.update), outcome.update["rebooking_options"]


def test_format_brl_uses_dot_thousands_and_comma_cents():
    assert format_brl(124000) == "R$ 1.240,00"
    assert format_brl(5) == "R$ 0,05"
    assert format_brl(123456789) == "R$ 1.234.567,89"


def test_refund_words_open_the_refund_results():
    assert {REFUND_EXECUTED, REFUND_REJECTED, REFUND_DENIED, REFUND_FAILED} == {
        "REFUND_EXECUTED",
        "REFUND_REJECTED",
        "REFUND_DENIED",
        "REFUND_FAILED",
    }


def test_request_refund_has_no_handler():
    assert set(HANDLERS) == {
        "get_booking",
        "search_rules",
        "list_rebooking_options",
        "rebook",
    }


def test_get_booking_returns_the_facts_in_brasilia_time():
    outcome = _run("get_booking", _state(), GetBookingArgs(booking_code="lay001"))

    assert outcome.update == {}
    assert "LAY001" in outcome.content
    assert "DELAYED" in outcome.content and "300" in outcome.content
    assert "R$" in outcome.content
    assert "Brasília" in outcome.content


def test_get_booking_gives_the_current_time_and_both_departures_of_a_delayed_flight():
    outcome = _run("get_booking", _state(), GetBookingArgs(booking_code="LAY001"))

    # NOW is 15:00 UTC, 12:00 in Brasília; the flight is scheduled at 13:00 and delayed 5 hours.
    assert "Current time: 2026-12-03 12:00" in outcome.content
    assert "scheduled departure 2026-12-03 13:00" in outcome.content
    assert "DELAYED by 300 minutes" in outcome.content
    assert "expected departure 2026-12-03 18:00" in outcome.content


def test_get_booking_shows_one_departure_for_a_flight_that_is_not_delayed():
    outcome = _run("get_booking", _state("withdrawal-24h"), GetBookingArgs(booking_code="LAY003"))

    assert "Current time: 2026-12-03 12:00" in outcome.content
    assert "departs 2026-12-18 12:00" in outcome.content
    assert "expected departure" not in outcome.content


def _booking_state(booking: Booking) -> dict:
    return {"messages": [], "booking": booking.model_dump(mode="json")}


def _delayed(minutes: int) -> Booking:
    return make_booking(
        NOW, delay_minutes=minutes, fare_cents=100_000, purchased_hours_ago=48, departs_in_days=2
    )


def _cancelled() -> Booking:
    return make_booking(
        NOW, cancelled=True, fare_cents=100_000, purchased_hours_ago=48, departs_in_days=2
    )


def _lookup(booking: Booking, deps: Deps | None = None):
    code = GetBookingArgs(booking_code=booking.code)
    return _run("get_booking", _booking_state(booking), code, deps)


_CHOICE = "the passenger chooses between rebooking, a refund and another means of transport."


def test_get_booking_states_the_art_21_choice_for_a_cancelled_flight():
    outcome = _lookup(_cancelled())

    assert f"Under Art. 21, II of Resolution 400 {_CHOICE}" in outcome.content
    assert outcome.for_model is None
    assert outcome.content.index("Flight ") < outcome.content.index("Under Art. 21")
    assert outcome.content.index("Under Art. 21") < outcome.content.index("Fare ")


def test_get_booking_states_the_art_21_choice_for_a_delay_over_4_hours():
    outcome = _lookup(_delayed(300))

    assert f"Under Art. 21, I of Resolution 400 {_CHOICE}" in outcome.content
    assert "up to 4 hours" not in outcome.content


@pytest.mark.parametrize("minutes", [180, 240])
def test_get_booking_says_a_delay_up_to_4_hours_gives_no_choice(minutes):
    outcome = _lookup(_delayed(minutes))

    assert (
        "A delay of up to 4 hours gives no choice under Art. 21, I "
        "(it requires more than 4 hours)." in outcome.content
    )
    assert "the passenger chooses" not in outcome.content


_NOT_DUE = (
    "Nothing is due yet under Art. 27 either: food requires a wait of more than 2 hours, and "
    "lodging more than 4 hours with an overnight stay."
)


@pytest.mark.parametrize("minutes", [40, 120])
def test_get_booking_says_nothing_is_due_yet_for_a_delay_up_to_2_hours(minutes):
    outcome = _lookup(_delayed(minutes))

    assert _NOT_DUE in outcome.content
    # How to open the answer is an order to the model: the panel shows only the facts.
    assert "Ainda não" not in outcome.content
    assert outcome.model_text.startswith(outcome.content)
    assert 'open with "Ainda não", never with "Sim"' in outcome.model_text


@pytest.mark.parametrize("minutes", [121, 180, 240, 300])
def test_get_booking_does_not_deny_the_assistance_once_the_delay_passes_2_hours(minutes):
    outcome = _lookup(_delayed(minutes))

    assert "Art. 27" not in outcome.model_text
    assert outcome.for_model is None


def test_the_notice_that_nothing_is_due_yet_asks_for_both_passages():
    retriever = _OneArticle()
    _lookup(_delayed(40), replace(_deps(), retriever=retriever))

    assert retriever.asked == ["21", "27"]


def test_get_booking_says_nothing_about_the_choice_for_a_flight_on_time():
    outcome = _run("get_booking", _state("withdrawal-24h"), GetBookingArgs(booking_code="LAY003"))

    assert "Art. 21" not in outcome.content
    assert outcome.detail is None


@pytest.mark.parametrize("status", [BookingStatus.REBOOKED, BookingStatus.REFUNDED])
@pytest.mark.parametrize("booking", [_cancelled(), _delayed(300), _delayed(180)])
def test_get_booking_says_nothing_about_the_choice_once_it_was_used(booking, status):
    outcome = _lookup(booking.model_copy(update={"status": status}))

    assert "Art. 21" not in outcome.content
    assert outcome.detail is None


_REFUSED = (
    "A refund for this booking was refused by our team in this conversation: do not offer it "
    "again. Rebooking is still possible."
)


def _refused_state(booking: Booking, *, approved: bool = False) -> dict:
    decision = ApprovalStep(turn=1, duration_ms=1, approved=approved, note=None, waited_seconds=1.0)
    return {**_booking_state(booking), "steps": dump(decision)}


@pytest.mark.parametrize("booking", [_cancelled(), _delayed(300)])
def test_get_booking_after_a_refused_refund_says_so_and_no_longer_states_the_choice(booking):
    code = GetBookingArgs(booking_code=booking.code)

    outcome = _run("get_booking", _refused_state(booking), code)

    assert f"{_REFUSED} " in outcome.content
    assert "Art. 21" not in outcome.content
    assert "the passenger chooses" not in outcome.content
    assert outcome.detail is None


def test_get_booking_still_states_the_choice_after_an_approved_decision():
    booking = _cancelled()
    code = GetBookingArgs(booking_code=booking.code)

    outcome = _run("get_booking", _refused_state(booking, approved=True), code)

    assert f"Under Art. 21, II of Resolution 400 {_CHOICE}" in outcome.content
    assert _REFUSED not in outcome.content


def test_get_booking_after_a_refused_refund_says_nothing_new_for_a_short_delay():
    booking = _delayed(180)
    code = GetBookingArgs(booking_code=booking.code)

    outcome = _run("get_booking", _refused_state(booking), code)

    assert _REFUSED not in outcome.content
    assert "gives no choice under Art. 21, I" in outcome.content


class _OneArticle:
    """A store that has the passage of art. 21 only, and records what was asked by number."""

    def __init__(self) -> None:
        self.asked: list[str] = []

    def search(self, query: str, k: int = 4) -> list[RuleChunk]:
        return []

    def by_article(self, article: str) -> RuleChunk | None:
        self.asked.append(article)
        if article != "21":
            return None
        return RuleChunk(
            source="t",
            article="21",
            heading="Art. 21",
            text="Art. 21. A escolha é do passageiro.",
            score=1.0,
        )


def test_the_get_booking_step_carries_the_art_21_passage_fetched_by_number():
    retriever = _OneArticle()
    outcome = _lookup(_cancelled(), replace(_deps(), retriever=retriever))

    assert retriever.asked == ["21"]
    assert outcome.detail == {
        "passages": [
            {"article": "21", "heading": "Art. 21", "text": "Art. 21. A escolha é do passageiro."}
        ]
    }


def test_the_passage_of_the_delay_sentence_is_attached_too():
    retriever = _OneArticle()
    outcome = _lookup(_delayed(180), replace(_deps(), retriever=retriever))

    assert retriever.asked == ["21"]
    assert outcome.detail is not None and outcome.detail["passages"][0]["article"] == "21"


def test_an_article_an_earlier_step_carries_is_not_fetched_again():
    retriever = _OneArticle()
    earlier = [{"kind": "tool", "passages": [{"article": "21", "heading": "Art. 21", "text": "x"}]}]
    state = {**_booking_state(_cancelled()), "steps": earlier}
    outcome = _run(
        "get_booking",
        state,
        GetBookingArgs(booking_code=_cancelled().code),
        replace(_deps(), retriever=retriever),
    )

    assert retriever.asked == []
    assert outcome.detail is None
    assert "Under Art. 21, II" in outcome.content


def test_get_booking_still_answers_when_the_passage_lookup_fails(caplog):
    deps = replace(_deps(), retriever=_BrokenRetriever())

    with caplog.at_level(logging.ERROR, logger="layover.agent.tools"):
        outcome = _lookup(_cancelled(), deps)

    assert "Under Art. 21, II" in outcome.content
    assert outcome.detail is None
    assert any(r.exc_info is not None for r in caplog.records)


def test_another_bookings_code_is_not_found():
    outcome = _run("get_booking", _state(), GetBookingArgs(booking_code="LAY002"))

    assert "not found" in outcome.content.lower()
    # The panel tells "not found" apart by this start (`web/lib/backstage.ts`).
    assert outcome.content.startswith("Booking not found")
    assert outcome.update == {}


def test_codes_are_compared_upper_cased_and_without_spaces():
    outcome = _run("get_booking", _state(), GetBookingArgs(booking_code=" lay 001 "))

    assert "not found" not in outcome.content.lower()


def test_search_rules_starts_each_excerpt_with_the_article():
    outcome = _run("search_rules", _state(), SearchRulesArgs(query="prazo do reembolso"))

    assert outcome.content.startswith("Art. 29. O prazo")
    assert "Art. 29: Art. 29" not in outcome.content
    assert outcome.update == {}


def test_search_rules_hands_over_the_passages_without_changing_the_text_the_model_reads():
    chunks = StaticRetriever(SAMPLE_RULES).search("prazo do reembolso")

    outcome = _run("search_rules", _state(), SearchRulesArgs(query="prazo do reembolso"))

    # The text is what it was before the steps existed: each chunk (they open with their own
    # article, so nothing is prefixed), one after the other.
    assert outcome.content == "\n\n".join(chunk.text for chunk in chunks)
    assert outcome.detail == {
        "passages": [
            {"article": chunk.article, "heading": chunk.heading, "text": chunk.text}
            for chunk in chunks
        ]
    }


def test_the_other_handlers_leave_the_detail_empty():
    outcome = _run(
        "list_rebooking_options",
        _state("cancelled"),
        ListRebookingOptionsArgs(booking_code="LAY002"),
    )

    assert outcome.detail is None


def test_search_rules_uses_the_heading_when_there_is_no_article():
    deps = replace(_deps(), retriever=StaticRetriever([_headed_chunk()]))

    outcome = _run("search_rules", _state(), SearchRulesArgs(query="bagagem despachada"), deps)

    assert outcome.content.startswith("Anexo: ")


def _headed_chunk():
    return RuleChunk(
        source="test", article=None, heading="Anexo", text="bagagem despachada", score=0.0
    )


class _BrokenRetriever:
    """A rule search that fails, as a database that went away would."""

    def search(self, query: str, k: int = 4) -> list[RuleChunk]:
        raise RuntimeError("database went away")

    def by_article(self, article: str) -> RuleChunk | None:
        raise RuntimeError("database went away")


def test_search_rules_answers_unavailable_and_logs_when_the_search_fails(caplog):
    deps = replace(_deps(), retriever=_BrokenRetriever())

    with caplog.at_level(logging.ERROR, logger="layover.agent.tools"):
        outcome = _run("search_rules", _state(), SearchRulesArgs(query="reembolso"), deps)

    assert outcome.content == SEARCH_UNAVAILABLE
    assert outcome.update == {}
    records = [r for r in caplog.records if r.name == "layover.agent.tools"]
    assert len(records) == 1
    assert records[0].exc_info is not None


def test_a_graph_run_whose_rule_search_fails_still_ends_with_an_agent_answer():
    model = ScriptedChatModel(
        scripts={
            "LAY001": [
                call("search_rules", query="prazo do reembolso"),
                say("Não consegui consultar as regras agora, tente de novo em instantes."),
            ]
        }
    )
    deps = replace(_deps(), model=model, retriever=_BrokenRetriever())
    graph = build_graph(deps, InMemorySaver())
    start = {
        "messages": [HumanMessage(content="Qual é o prazo do reembolso?")],
        "booking": build_booking("delay-5h", NOW).model_dump(mode="json"),
    }

    result = run_graph(graph, start, {"configurable": {"thread_id": "t1"}})

    tool_messages = [m for m in result["messages"] if isinstance(m, ToolMessage)]
    assert [m.content for m in tool_messages] == [SEARCH_UNAVAILABLE]
    assert isinstance(result["messages"][-1], AIMessage)
    assert "Não consegui consultar" in result["messages"][-1].content


def test_search_rules_says_so_when_nothing_is_found():
    outcome = _run("search_rules", _state(), SearchRulesArgs(query="xylophone"))

    assert "no rule" in outcome.content.lower()


def test_options_are_denied_with_the_article_when_the_delay_is_short():
    outcome = _run(
        "list_rebooking_options",
        _state("delay-40min"),
        ListRebookingOptionsArgs(booking_code="LAY004"),
    )

    assert "Art. 21" in outcome.content
    assert outcome.update == {}


def test_options_for_another_booking_are_not_found():
    outcome = _run(
        "list_rebooking_options", _state(), ListRebookingOptionsArgs(booking_code="LAY009")
    )

    assert "not found" in outcome.content.lower()
    assert outcome.update == {}


def test_options_are_saved_in_the_state_and_shown():
    state, saved = _listed_state()

    assert [flight["number"] for flight in saved] == ["VOO7001", "VOO7002", "VOO7003"]
    shown = _run(
        "list_rebooking_options",
        _state("cancelled"),
        ListRebookingOptionsArgs(booking_code="LAY002"),
    ).content
    assert "VOO7001" in shown
    # The panel tells a list from "no flights" by this start (`web/lib/backstage.ts`).
    assert shown.startswith("Alternative flights")
    assert state["rebooking_options"] == saved


def test_every_denial_has_a_reason_text():
    assert set(DENIAL_TEXT) == set(Denial)


@pytest.mark.parametrize(
    ("denial", "wording"),
    [
        (Denial.ALREADY_REFUNDED, "already refunded"),
        (Denial.ALREADY_REBOOKED, "already rebooked"),
    ],
)
def test_the_status_denials_say_it_is_the_airlines_rule_without_a_prompt_fragment(denial, wording):
    text = DENIAL_TEXT[denial]

    assert wording in text
    assert "airline's rule, not Resolution 400" in text
    assert "cite no article" not in text


@pytest.mark.parametrize("denial", [Denial.ALREADY_REFUNDED, Denial.ALREADY_REBOOKED])
def test_the_instruction_not_to_cite_an_article_is_added_for_the_model_only(denial):
    assert for_the_model(DENIAL_TEXT[denial], denial) == (
        f"{DENIAL_TEXT[denial]}, so cite no article for it"
    )


def test_a_policy_denial_has_no_instruction_for_the_model():
    reason = DENIAL_TEXT[Denial.DELAY_NOT_OVER_4H]

    assert for_the_model(reason, Denial.DELAY_NOT_OVER_4H) == reason


def test_rebook_before_listing_is_an_error_and_changes_nothing():
    outcome = _run(
        "rebook",
        _state("cancelled"),
        RebookArgs(booking_code="LAY002", flight_number="VOO7001"),
    )

    assert "list_rebooking_options" in outcome.content
    assert outcome.update == {}


def test_rebook_with_a_flight_outside_the_list_is_an_error():
    state, _ = _listed_state()

    outcome = _run("rebook", state, RebookArgs(booking_code="LAY002", flight_number="VOO1234"))

    assert "list_rebooking_options" in outcome.content
    assert outcome.update == {}


def test_rebook_after_the_offered_flight_departed_is_an_error():
    state, _ = _listed_state()
    later = datetime(2026, 12, 3, 17, 30, tzinfo=UTC)  # VOO7001 left at 17:00

    outcome = _run(
        "rebook",
        state,
        RebookArgs(booking_code="LAY002", flight_number="VOO7001"),
        _deps(later),
    )

    assert "list_rebooking_options" in outcome.content
    assert outcome.update == {}


def test_rebook_for_a_booking_that_is_not_eligible_returns_the_reason():
    state = _state("delay-40min", rebooking_options=[])

    outcome = _run("rebook", state, RebookArgs(booking_code="LAY004", flight_number="VOO7001"))

    assert "Art. 21" in outcome.content
    assert outcome.update == {}


def test_a_valid_rebook_moves_the_booking_to_the_offered_flight():
    state, saved = _listed_state()
    offered = next(flight for flight in saved if flight["number"] == "VOO7002")

    later = NOW + timedelta(minutes=10)  # the flight is still ahead, but a new list would differ

    outcome = _run(
        "rebook",
        state,
        RebookArgs(booking_code="LAY002", flight_number=" voo7002 "),
        _deps(later),
    )

    # The panel tells a rebooking from a refusal by this start (`web/lib/backstage.ts`).
    assert outcome.content.startswith("REBOOKED")
    assert "VOO7002" in outcome.content
    new_booking = Booking.model_validate(outcome.update["booking"])
    assert new_booking.status == BookingStatus.REBOOKED
    assert new_booking.flight == Flight.model_validate(offered)
    assert new_booking.flight.departure == Flight.model_validate(offered).departure
    assert outcome.update["rebooking_options"] == []


def test_a_second_rebook_of_the_same_booking_is_denied():
    state, _ = _listed_state()
    first = _run("rebook", state, RebookArgs(booking_code="LAY002", flight_number="VOO7001"))
    after = {**state, **first.update}

    second = _run("rebook", after, RebookArgs(booking_code="LAY002", flight_number="VOO7002"))

    assert second.update == {}
    assert "airline's rule, not Resolution 400" in second.content
    assert "Art." not in second.content
    assert "None" not in second.content
    # The panel shows `content`; the model also reads the order not to cite an article.
    assert "cite no article" not in second.content
    assert second.for_model is not None
    assert second.for_model.endswith("so cite no article for it.")
    assert second.model_text == second.for_model


def test_the_tools_the_model_receives():
    schemas = [convert_to_openai_tool(schema) for schema in TOOL_SCHEMAS]
    by_name = {schema["function"]["name"]: schema["function"] for schema in schemas}

    assert set(by_name) == {
        "get_booking",
        "search_rules",
        "list_rebooking_options",
        "rebook",
        "request_refund",
    }
    assert all(function["description"] for function in by_name.values())
    basis = by_name["request_refund"]["parameters"]["properties"]["basis"]
    assert basis["enum"] == ["DELAY", "CANCELLATION", "WITHDRAWAL"]


@pytest.mark.parametrize("schema", TOOL_SCHEMAS)
def test_every_argument_has_a_description(schema):
    properties = convert_to_openai_tool(schema)["function"]["parameters"]["properties"]

    assert all(prop.get("description") for prop in properties.values())


def test_the_label_is_kept_when_the_text_only_starts_like_it():
    chunk = RuleChunk(
        source="test", article="2", heading="Art. 2", text="Art. 21. reembolso", score=0.0
    )
    deps = replace(_deps(), retriever=StaticRetriever([chunk]))

    outcome = _run("search_rules", _state(), SearchRulesArgs(query="reembolso"), deps)

    assert outcome.content == "Art. 2: Art. 21. reembolso"


def test_the_label_is_not_repeated_when_the_text_opens_with_an_ordinal():
    chunk = RuleChunk(
        source="test", article="1", heading="", text="Art. 1º Estabelecer as condições.", score=0.0
    )
    deps = replace(_deps(), retriever=StaticRetriever([chunk]))

    outcome = _run("search_rules", _state(), SearchRulesArgs(query="condições"), deps)

    assert outcome.content == "Art. 1º Estabelecer as condições."
