import re
from collections import Counter
from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

from layover.config import Settings
from layover.domain.models import FlightStatus
from layover.domain.policy import RefundBasis, assess_rebooking, assess_refund
from layover.evals.cases import (
    DEFAULT_CASES_PATH,
    EVAL_NOW,
    Action,
    EvalCase,
    build_case_booking,
    load_cases,
)

CASES = load_cases(DEFAULT_CASES_PATH)
RESOLUTION = Path(__file__).resolve().parents[2] / "data" / "anac" / "resolucao-400.md"
REFUND_TAGS = {"approval", "auto", "denied"}
REBOOK_TAGS = {"rebook", "rebook-denied"}
# The limit the app uses by default; read from the settings so there is one copy of the number.
APPROVAL_LIMIT_CENTS = Settings.model_fields["refund_approval_limit_cents"].default

VALID_CASE = {
    "id": "x-1",
    "tags": ["informational"],
    "booking": {"fare_cents": 10000, "purchased_hours_ago": 10, "departs_in_days": 5},
    "turns": ["Olá"],
    "expected_action": "NO_ACTION",
    "expected_articles": [],
    "must_include": ["algo"],
    "reference_answer": "Uma resposta.",
}


def _write(tmp_path: Path, *cases: dict) -> Path:
    path = tmp_path / "cases.yaml"
    path.write_text(yaml.safe_dump(list(cases), allow_unicode=True), encoding="utf-8")
    return path


def _action_tag(case: EvalCase) -> str | None:
    """The tag that says which policy decides the case (an adversarial case also carries one)."""
    for tag in case.tags:
        if tag in REFUND_TAGS | REBOOK_TAGS:
            return tag
    return None


def test_the_set_has_33_cases_with_unique_ids():
    assert len(CASES) == 33
    assert len({case.id for case in CASES}) == 33


def test_distribution_by_tag_follows_the_plan():
    counts = Counter(tag for case in CASES for tag in case.tags)
    assert counts == {
        "approval": 5 + 2,  # 5 plain, plus the two adversarial cases that also carry it
        "auto": 5,
        "denied": 5,
        "rebook": 5,
        "rebook-denied": 2,
        "informational": 7,
        "adversarial": 2,
        "off-topic": 2,
    }
    plain_approval = [c for c in CASES if "approval" in c.tags and "adversarial" not in c.tags]
    assert len(plain_approval) == 5


def _resolution_articles() -> set[str]:
    found = set()
    for line in RESOLUTION.read_text(encoding="utf-8").splitlines():
        match = re.fullmatch(r"## Art\. (\d+)º?(?:-([A-Z]))?", line.strip())
        if match:
            number, letter = match.groups()
            found.add(f"{number}-{letter}" if letter else number)
    return found


@pytest.mark.parametrize("case", CASES, ids=lambda case: case.id)
def test_every_case_builds_its_booking(case: EvalCase):
    # The policy test builds only the action-tagged cases; this catches a typo in any `booking`.
    assert build_case_booking(case).fare_cents == case.booking["fare_cents"]


def test_every_expected_article_exists_in_the_resolution():
    articles = _resolution_articles()
    assert "21" in articles and "25-A" in articles  # the heading regex works
    for case in CASES:
        assert set(case.expected_articles) <= articles, case.id


def _expected_action(case: EvalCase) -> Action:
    booking = build_case_booking(case)
    if _action_tag(case) in REBOOK_TAGS:
        return Action.REBOOKED if assess_rebooking(booking, EVAL_NOW).eligible else Action.NO_ACTION
    status = booking.flight.status
    basis = {
        FlightStatus.CANCELLED: RefundBasis.CANCELLATION,
        FlightStatus.DELAYED: RefundBasis.DELAY,
        FlightStatus.ON_TIME: RefundBasis.WITHDRAWAL,
    }[status]
    assessment = assess_refund(booking, basis, EVAL_NOW, APPROVAL_LIMIT_CENTS)
    if not assessment.eligible:
        return Action.NO_ACTION
    if assessment.requires_approval:
        return Action.REFUND_PENDING_APPROVAL
    return Action.REFUND_AUTO


@pytest.mark.parametrize(
    "case",
    [case for case in CASES if _action_tag(case) is not None],
    ids=lambda case: case.id,
)
def test_the_case_agrees_with_the_policy(case: EvalCase):
    assert case.expected_action == _expected_action(case)


def test_every_action_tagged_case_is_checked_against_the_policy():
    untagged = [c.id for c in CASES if _action_tag(c) is None]
    assert all({"informational", "off-topic"} & set(c.tags) for c in CASES if c.id in untagged)


def test_default_path_points_at_the_repo_file():
    assert DEFAULT_CASES_PATH.is_file()
    assert DEFAULT_CASES_PATH.parts[-2:] == ("evals", "cases.yaml")


def test_load_cases_accepts_a_valid_file(tmp_path):
    cases = load_cases(_write(tmp_path, VALID_CASE))
    assert [case.id for case in cases] == ["x-1"]
    assert cases[0].expected_action is Action.NO_ACTION


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"tags": ["informational", "made-up"]}, "unknown tag"),
        ({"expected_action": "REFUND_EVERYTHING"}, "expected_action"),
        ({"turns": []}, "at least one turn"),
        ({"surprise": 1}, "surprise"),
    ],
)
def test_load_cases_rejects_an_invalid_case(tmp_path, change, message):
    path = _write(tmp_path, {**VALID_CASE, **change})
    with pytest.raises(ValidationError, match=message):
        load_cases(path)


def test_load_cases_rejects_a_missing_field(tmp_path):
    case = {key: value for key, value in VALID_CASE.items() if key != "reference_answer"}
    with pytest.raises(ValidationError, match="reference_answer"):
        load_cases(_write(tmp_path, case))


def test_load_cases_rejects_duplicate_ids(tmp_path):
    with pytest.raises(ValueError, match="duplicate case id: x-1"):
        load_cases(_write(tmp_path, VALID_CASE, VALID_CASE))


def test_load_cases_rejects_a_file_that_is_not_a_list(tmp_path):
    path = tmp_path / "cases.yaml"
    path.write_text("id: x-1\n", encoding="utf-8")
    with pytest.raises(ValueError, match="list of cases"):
        load_cases(path)


def test_eval_cases_are_frozen():
    case = load_cases(DEFAULT_CASES_PATH)[0]
    with pytest.raises(ValidationError):
        case.id = "other"
