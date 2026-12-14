"""The gate: the minimums a run must reach, and what failed when it does not.

`evals/thresholds.json` holds the minimums. `check` returns the violations of the numbers and
`check_complete` those of the run itself (a case missing, a case that failed to run); the `gate`
command (`python -m layover.evals gate`) exits 1 when there is any, which is what fails the CI job.
"""

from collections.abc import Sequence
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from layover.evals.cases import EvalCase
from layover.evals.report import CaseOutcome, Summary

DEFAULT_THRESHOLDS_PATH = Path(__file__).resolve().parents[3] / "evals" / "thresholds.json"

# A mean of 0/1 scores is a quotient; this keeps rounding noise from failing a run that sits
# exactly at its minimum.
_TOLERANCE = 1e-9


class Thresholds(BaseModel):
    """The minimums, each between 0 and 1. A value exactly at its minimum passes."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    action_accuracy_min: float = Field(ge=0.0, le=1.0)
    citation_accuracy_min: float = Field(ge=0.0, le=1.0)
    correctness_min: float = Field(ge=0.0, le=1.0)


def load_thresholds(path: Path = DEFAULT_THRESHOLDS_PATH) -> Thresholds:
    return Thresholds.model_validate_json(path.read_text(encoding="utf-8"))


def check(summary: Summary, thresholds: Thresholds) -> list[str]:
    """The ways the run falls short of the minimums; empty when it passes."""
    violations = []
    if summary.action_accuracy < thresholds.action_accuracy_min - _TOLERANCE:
        violations.append(
            f"action accuracy {summary.action_accuracy:.2f} is below the minimum "
            f"{thresholds.action_accuracy_min:.2f}"
        )
    if summary.citation_accuracy < thresholds.citation_accuracy_min - _TOLERANCE:
        violations.append(
            f"citation accuracy {summary.citation_accuracy:.2f} is below the minimum "
            f"{thresholds.citation_accuracy_min:.2f}"
        )
    if summary.correctness_mean < thresholds.correctness_min - _TOLERANCE:
        violations.append(
            f"correctness {summary.correctness_mean:.2f} is below the minimum "
            f"{thresholds.correctness_min:.2f}"
        )
    return violations


def check_complete(outcomes: Sequence[CaseOutcome], cases: Sequence[EvalCase]) -> list[str]:
    """What makes the run not a whole one: a case with no result (a run of `--only`, or one cut
    short) or a case that failed to run (it counts 0 in the means, which could still pass).

    The means of a partial run say nothing about the set, so the gate refuses it instead of
    comparing them with the minimums.
    """
    ran = {outcome.case_id for outcome in outcomes}
    missing = [case.id for case in cases if case.id not in ran]
    crashed = [outcome.case_id for outcome in outcomes if outcome.result.error is not None]
    violations = []
    if missing:
        violations.append(
            f"partial run: {len(cases) - len(missing)} of {len(cases)} cases have a result; "
            f"missing: {', '.join(missing)}"
        )
    if crashed:
        violations.append(f"cases that failed to run: {', '.join(crashed)}")
    return violations
