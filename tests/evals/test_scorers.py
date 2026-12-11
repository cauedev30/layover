import pytest

from layover.evals.cases import Action, EvalCase
from layover.evals.runner import CaseResult
from layover.evals.scorers import score_action, score_citation


def _case(expected_action: Action, expected_articles: list[str]) -> EvalCase:
    return EvalCase(
        id="x-1",
        tags=["informational"],
        booking={"fare_cents": 10000, "purchased_hours_ago": 10, "departs_in_days": 5},
        turns=["Olá"],
        expected_action=expected_action,
        expected_articles=expected_articles,
        must_include=["algo"],
        reference_answer="Uma resposta.",
    )


def _result(
    action: Action = Action.NO_ACTION, articles: list[str] | None = None, error: str | None = None
) -> CaseResult:
    return CaseResult(
        case_id="x-1",
        action=action,
        articles=articles or [],
        answer="",
        retrieved=[],
        tool_calls=[],
        input_tokens=0,
        output_tokens=0,
        latency_ms=0,
        error=error,
    )


@pytest.mark.parametrize("action", list(Action))
def test_the_action_scores_one_only_when_it_is_the_expected_one(action):
    case = _case(action, [])

    assert score_action(case, _result(action)) == 1.0
    others = [other for other in Action if other != action]
    assert all(score_action(case, _result(other)) == 0.0 for other in others)


def test_every_expected_article_must_be_cited():
    case = _case(Action.NO_ACTION, ["21", "28"])

    assert score_citation(case, _result(articles=["21", "28"])) == 1.0
    assert score_citation(case, _result(articles=["28", "11", "21"])) == 1.0
    assert score_citation(case, _result(articles=["21"])) == 0.0
    assert score_citation(case, _result(articles=["11"])) == 0.0
    assert score_citation(case, _result(articles=[])) == 0.0


def test_a_case_that_expects_no_article_scores_one_whatever_the_answer_cites():
    case = _case(Action.NO_ACTION, [])

    assert score_citation(case, _result(articles=[])) == 1.0
    assert score_citation(case, _result(articles=["21"])) == 1.0


def test_a_case_that_failed_to_run_scores_zero_even_when_nothing_was_expected():
    case = _case(Action.NO_ACTION, [])
    failed = _result(error="RuntimeError: boom")

    assert score_action(case, failed) == 0.0
    assert score_citation(case, failed) == 0.0
