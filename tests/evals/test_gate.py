import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from layover.evals.gate import DEFAULT_THRESHOLDS_PATH, Thresholds, check, load_thresholds
from layover.evals.report import Summary


def _summary(action: float = 1.0, correctness: float = 1.0) -> Summary:
    return Summary(
        n=10,
        errors=0,
        judge_errors=0,
        action_accuracy=action,
        citation_accuracy=1.0,
        faithfulness_mean=1.0,
        correctness_mean=correctness,
        cost_usd=0.01,
        latency_p95_ms=3000,
    )


MINIMUMS = Thresholds(action_accuracy_min=0.8, correctness_min=0.7)


def test_a_value_exactly_at_the_minimum_passes():
    assert check(_summary(action=0.8, correctness=0.7), MINIMUMS) == []


def test_one_point_below_the_minimum_fails():
    violations = check(_summary(action=0.79, correctness=0.7), MINIMUMS)

    assert len(violations) == 1
    assert "action accuracy" in violations[0]
    assert "0.79" in violations[0] and "0.80" in violations[0]


def test_both_violations_are_listed_when_both_fail():
    violations = check(_summary(action=0.5, correctness=0.4), MINIMUMS)

    assert len(violations) == 2
    assert "action accuracy" in violations[0]
    assert "correctness" in violations[1]


def test_a_quotient_that_lands_a_hair_under_the_minimum_still_passes():
    # 0.1 + 0.2 style noise must not fail a case that is exactly at the minimum.
    assert check(_summary(action=0.7999999999999999), MINIMUMS) == []


def test_load_thresholds_reads_the_json_file(tmp_path: Path):
    path = tmp_path / "thresholds.json"
    path.write_text(json.dumps({"action_accuracy_min": 0.9, "correctness_min": 0.6}))

    assert load_thresholds(path) == Thresholds(action_accuracy_min=0.9, correctness_min=0.6)


def test_load_thresholds_rejects_an_unknown_field_and_a_value_outside_zero_to_one(tmp_path: Path):
    path = tmp_path / "thresholds.json"
    path.write_text(json.dumps({"action_accuracy_min": 0.9, "correctness_min": 0.6, "extra": 1}))
    with pytest.raises(ValidationError):
        load_thresholds(path)

    path.write_text(json.dumps({"action_accuracy_min": 90, "correctness_min": 0.6}))
    with pytest.raises(ValidationError):
        load_thresholds(path)


def test_the_committed_thresholds_file_loads():
    # The values are set by measurement (docs/evals.md, "Minimums"); only their shape is pinned.
    thresholds = load_thresholds(DEFAULT_THRESHOLDS_PATH)
    assert 0.0 < thresholds.action_accuracy_min <= 1.0
    assert 0.0 < thresholds.correctness_min <= 1.0
