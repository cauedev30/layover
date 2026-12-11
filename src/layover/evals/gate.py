"""The gate: the minimums a run must reach, and what failed when it does not.

`evals/thresholds.json` holds the minimums. `check` returns the violations, and the `gate` command
(`python -m layover.evals gate`) exits 1 when there is any, which is what fails the CI job.
"""

from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from layover.evals.report import Summary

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
