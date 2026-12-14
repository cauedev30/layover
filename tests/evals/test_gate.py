import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from layover.evals.cases import Action, load_cases
from layover.evals.gate import (
    DEFAULT_THRESHOLDS_PATH,
    Thresholds,
    check,
    check_complete,
    load_thresholds,
)
from layover.evals.report import CaseOutcome, Summary
from layover.evals.runner import CaseResult


def _summary(action: float = 1.0, correctness: float = 1.0, citation: float = 1.0) -> Summary:
    return Summary(
        n=10,
        errors=0,
        judge_errors=0,
        action_accuracy=action,
        citation_accuracy=citation,
        faithfulness_mean=1.0,
        correctness_mean=correctness,
        cost_usd=0.01,
        latency_p95_ms=3000,
    )


MINIMUMS = Thresholds(action_accuracy_min=0.8, citation_accuracy_min=0.6, correctness_min=0.7)


def test_a_value_exactly_at_the_minimum_passes():
    assert check(_summary(action=0.8, correctness=0.7), MINIMUMS) == []


def test_one_point_below_the_minimum_fails():
    violations = check(_summary(action=0.79, correctness=0.7), MINIMUMS)

    assert len(violations) == 1
    assert "action accuracy" in violations[0]
    assert "0.79" in violations[0] and "0.80" in violations[0]


def test_citation_below_the_minimum_fails_and_names_the_metric():
    violations = check(_summary(citation=0.0), MINIMUMS)

    assert len(violations) == 1
    assert "citation accuracy" in violations[0]
    assert "0.00" in violations[0] and "0.60" in violations[0]


def test_citation_exactly_at_the_minimum_passes():
    assert check(_summary(citation=0.6), MINIMUMS) == []


def test_every_violation_is_listed_when_all_fail():
    violations = check(_summary(action=0.5, correctness=0.4, citation=0.3), MINIMUMS)

    assert len(violations) == 3
    assert "action accuracy" in violations[0]
    assert "citation accuracy" in violations[1]
    assert "correctness" in violations[2]


def test_a_quotient_that_lands_a_hair_under_the_minimum_still_passes():
    # 0.1 + 0.2 style noise must not fail a case that is exactly at the minimum.
    assert check(_summary(action=0.7999999999999999), MINIMUMS) == []


def test_load_thresholds_reads_the_json_file(tmp_path: Path):
    path = tmp_path / "thresholds.json"
    path.write_text(
        json.dumps(
            {"action_accuracy_min": 0.9, "citation_accuracy_min": 0.5, "correctness_min": 0.6}
        )
    )

    assert load_thresholds(path) == Thresholds(
        action_accuracy_min=0.9, citation_accuracy_min=0.5, correctness_min=0.6
    )


def test_load_thresholds_requires_the_citation_minimum(tmp_path: Path):
    path = tmp_path / "thresholds.json"
    path.write_text(json.dumps({"action_accuracy_min": 0.9, "correctness_min": 0.6}))

    with pytest.raises(ValidationError):
        load_thresholds(path)


def test_load_thresholds_rejects_an_unknown_field_and_a_value_outside_zero_to_one(tmp_path: Path):
    path = tmp_path / "thresholds.json"
    valid = {"action_accuracy_min": 0.9, "citation_accuracy_min": 0.5, "correctness_min": 0.6}
    path.write_text(json.dumps({**valid, "extra": 1}))
    with pytest.raises(ValidationError):
        load_thresholds(path)

    path.write_text(json.dumps({**valid, "action_accuracy_min": 90}))
    with pytest.raises(ValidationError):
        load_thresholds(path)


def test_the_committed_thresholds_file_loads():
    # The values are set by measurement (docs/evals.md, "Minimums"); only their shape is pinned.
    thresholds = load_thresholds(DEFAULT_THRESHOLDS_PATH)
    assert 0.0 < thresholds.action_accuracy_min <= 1.0
    assert 0.0 < thresholds.citation_accuracy_min <= 1.0
    assert 0.0 < thresholds.correctness_min <= 1.0


def _outcome(case_id: str, error: str | None = None) -> CaseOutcome:
    return CaseOutcome(
        case_id=case_id,
        expected_action=Action.NO_ACTION,
        expected_articles=[],
        result=CaseResult(
            case_id=case_id,
            action=Action.NO_ACTION,
            articles=[],
            answer="",
            retrieved=[],
            tool_calls=[],
            input_tokens=0,
            output_tokens=0,
            latency_ms=0,
            error=error,
        ),
        scores=None,
        judge_error=None,
        action_score=0.0 if error else 1.0,
        citation_score=0.0 if error else 1.0,
    )


def test_a_run_with_every_case_and_none_failed_is_complete():
    cases = load_cases()

    assert check_complete([_outcome(case.id) for case in cases], cases) == []


def test_a_run_that_lacks_cases_is_refused_and_says_which():
    cases = load_cases()
    ten = [_outcome(case.id) for case in cases[:10]]

    (violation,) = check_complete(ten, cases)

    assert "partial run" in violation and "10 of 28" in violation
    for case in cases[10:]:
        assert case.id in violation
    assert cases[0].id not in violation


def test_a_case_that_failed_to_run_refuses_the_run_even_if_the_scores_are_high():
    cases = load_cases()
    outcomes = [
        _outcome(case.id, error="OperationalError: gone" if i == 3 else None)
        for i, case in enumerate(cases)
    ]

    (violation,) = check_complete(outcomes, cases)

    assert cases[3].id in violation and "failed to run" in violation
    assert "OperationalError" not in violation  # the reason is in the report, not here


def test_both_problems_are_reported_apart():
    cases = load_cases()
    outcomes = [_outcome(cases[0].id, error="boom"), _outcome(cases[1].id)]

    violations = check_complete(outcomes, cases)

    assert len(violations) == 2
