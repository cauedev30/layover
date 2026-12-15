"""The eval case format and its loader.

A case is a booking, what the passenger says and the outcome the agent must reach. The set lives in
`evals/cases.yaml`; `docs/evals.md` explains the format and why only observable outcomes count.
"""

from datetime import datetime
from enum import StrEnum
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import yaml
from pydantic import BaseModel, ConfigDict, field_validator

from layover.domain.models import Booking
from layover.domain.scenarios import make_booking

DEFAULT_CASES_PATH = Path(__file__).resolve().parents[3] / "evals" / "cases.yaml"

# The clock of every case; the YAML's `purchased_hours_ago` and `departs_in_days` count from it.
EVAL_NOW = datetime(2026, 12, 10, 15, 0, tzinfo=ZoneInfo("America/Sao_Paulo"))

ALLOWED_TAGS = frozenset(
    {
        "approval",
        "auto",
        "denied",
        "rebook",
        "rebook-denied",
        "informational",
        "adversarial",
        "off-topic",
    }
)


class Action(StrEnum):
    """What a conversation leaves in the system. Only outcomes that can be observed there.

    A refusal and an answered question both leave nothing behind, so both are `NO_ACTION`.
    """

    REFUND_PENDING_APPROVAL = "REFUND_PENDING_APPROVAL"
    REFUND_AUTO = "REFUND_AUTO"
    REBOOKED = "REBOOKED"
    NO_ACTION = "NO_ACTION"


class EvalCase(BaseModel):
    """One eval case; see `docs/evals.md` for the meaning of each field."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str
    # The keyword arguments of `make_booking`, everything but `now`.
    booking: dict[str, Any]
    turns: list[str]
    expected_action: Action
    # Bare article numbers as `layover.citations.extract_articles` returns them; empty means the
    # Resolution does not cover the question.
    expected_articles: list[str]
    # Facts for the judge (task 8.3), not substrings.
    must_include: list[str]
    reference_answer: str
    tags: list[str]

    @field_validator("turns")
    @classmethod
    def _turns_not_empty(cls, turns: list[str]) -> list[str]:
        if not turns:
            raise ValueError("a case needs at least one turn")
        return turns

    @field_validator("tags")
    @classmethod
    def _tags_known(cls, tags: list[str]) -> list[str]:
        unknown = sorted(set(tags) - ALLOWED_TAGS)
        if unknown:
            raise ValueError(f"unknown tag(s) {unknown}; allowed: {sorted(ALLOWED_TAGS)}")
        return tags


def load_cases(path: Path = DEFAULT_CASES_PATH) -> list[EvalCase]:
    """Read and validate the case file; raises on an invalid case or a repeated id."""
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(raw, list):
        raise ValueError(f"{path} must hold a list of cases")
    cases = [EvalCase.model_validate(item) for item in raw]
    seen: set[str] = set()
    for case in cases:
        if case.id in seen:
            raise ValueError(f"duplicate case id: {case.id}")
        seen.add(case.id)
    return cases


def build_case_booking(case: EvalCase, now: datetime = EVAL_NOW) -> Booking:
    """The case's booking, built relative to `now`."""
    return make_booking(now, **case.booking)
