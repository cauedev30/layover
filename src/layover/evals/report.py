"""One case's outcome, the summary of a run and its markdown report.

A `CaseOutcome` is everything one case produced: what the agent did (`CaseResult`), what the judge
said (`JudgeScores`, or why it could not) and the two deterministic scores. `results.json` stores
the outcomes next to their summary, so the gate, the calibration and any later reading need no new
run. `docs/evals.md` explains each number.
"""

import math
from collections.abc import Sequence
from pathlib import Path

from pydantic import BaseModel, ConfigDict

from layover.agent.models import cost_usd
from layover.config import Settings
from layover.evals.cases import Action, EvalCase
from layover.evals.judge import JudgeScores
from layover.evals.runner import CaseResult
from layover.evals.scorers import score_action, score_citation

REASONING_LIMIT = 200


class CaseOutcome(BaseModel):
    """What one case produced, scored. One per case, in `results.json`.

    `expected_action` and `expected_articles` are copied from the case so the report and a later
    reading can say what was expected without loading `evals/cases.yaml` again.
    """

    model_config = ConfigDict(frozen=True)

    case_id: str
    expected_action: Action
    expected_articles: list[str]
    result: CaseResult
    # None when the judge failed (`judge_error` says why).
    scores: JudgeScores | None
    judge_error: str | None
    action_score: float
    citation_score: float

    @property
    def correctness(self) -> float:
        """The judge's correctness; 0.0 when the judge failed."""
        return self.scores.correctness if self.scores is not None else 0.0

    @property
    def faithfulness(self) -> float | None:
        return self.scores.faithfulness if self.scores is not None else None


def build_outcome(
    case: EvalCase,
    result: CaseResult,
    scores: JudgeScores | None,
    judge_error: str | None = None,
) -> CaseOutcome:
    """Score a result: the two deterministic scores are worked out here."""
    return CaseOutcome(
        case_id=case.id,
        expected_action=case.expected_action,
        expected_articles=list(case.expected_articles),
        result=result,
        scores=scores,
        judge_error=judge_error,
        action_score=score_action(case, result),
        citation_score=score_citation(case, result),
    )


class Summary(BaseModel):
    """The numbers of one run; `docs/evals.md` says what each one means."""

    model_config = ConfigDict(frozen=True)

    n: int
    # Cases that could not run to their end (`CaseResult.error`).
    errors: int
    # Cases the judge could not grade.
    judge_errors: int
    action_accuracy: float
    citation_accuracy: float
    # None when no case had a retrieved passage to be faithful to.
    faithfulness_mean: float | None
    correctness_mean: float
    # The agent's tokens only, as in every earlier results file, so old and new runs compare.
    cost_usd: float
    # The judge's tokens, priced the same way; None in a file written before they were counted.
    judge_cost_usd: float | None = None
    # The two together; None in that same old file.
    total_cost_usd: float | None = None
    latency_p95_ms: int


class ResultsFile(BaseModel):
    """The content of `results.json`."""

    model_config = ConfigDict(frozen=True)

    summary: Summary
    outcomes: list[CaseOutcome]


def summarize(outcomes: Sequence[CaseOutcome], settings: Settings) -> Summary:
    """Means over all cases (a crash or a failed judge counts 0), except faithfulness, which
    skips the cases that have none. Cost is shown for the agent, for the judge and in total, all
    from `settings`' prices."""
    if not outcomes:
        raise ValueError("there is no outcome to summarize")
    n = len(outcomes)
    faithfulness = [o.faithfulness for o in outcomes if o.faithfulness is not None]
    latencies = sorted(o.result.latency_ms for o in outcomes)
    agent_cost = cost_usd(
        sum(o.result.input_tokens for o in outcomes),
        sum(o.result.output_tokens for o in outcomes),
        settings,
    )
    judge_cost = cost_usd(
        sum(o.scores.input_tokens for o in outcomes if o.scores is not None),
        sum(o.scores.output_tokens for o in outcomes if o.scores is not None),
        settings,
    )
    return Summary(
        n=n,
        errors=sum(1 for o in outcomes if o.result.error is not None),
        judge_errors=sum(1 for o in outcomes if o.judge_error is not None),
        action_accuracy=sum(o.action_score for o in outcomes) / n,
        citation_accuracy=sum(o.citation_score for o in outcomes) / n,
        faithfulness_mean=sum(faithfulness) / len(faithfulness) if faithfulness else None,
        correctness_mean=sum(o.correctness for o in outcomes) / n,
        cost_usd=agent_cost,
        judge_cost_usd=judge_cost,
        total_cost_usd=agent_cost + judge_cost,
        # Nearest rank: the smallest value with at least 95% of the cases at or under it.
        latency_p95_ms=latencies[math.ceil(0.95 * n) - 1],
    )


def write_results(path: Path, summary: Summary, outcomes: Sequence[CaseOutcome]) -> None:
    file = ResultsFile(summary=summary, outcomes=list(outcomes))
    path.write_text(file.model_dump_json(indent=2) + "\n", encoding="utf-8")


def read_results(path: Path) -> ResultsFile:
    return ResultsFile.model_validate_json(path.read_text(encoding="utf-8"))


def _usd(value: float | None) -> str:
    return "not recorded" if value is None else f"US$ {value:.4f}"


def _percent(value: float) -> str:
    return f"{value * 100:.1f}%"


def _cell(text: str, limit: int | None = None) -> str:
    """Text safe inside a markdown table cell: one line, no bare pipes, shortened to `limit`."""
    flat = " ".join(text.split())
    if limit is not None and len(flat) > limit:
        flat = flat[: limit - 1].rstrip() + "…"
    return flat.replace("|", "\\|")


def _scored_wrong(outcome: CaseOutcome) -> bool:
    return outcome.result.error is None and (
        outcome.action_score == 0.0
        or outcome.citation_score == 0.0
        or outcome.correctness == 0.0
        or outcome.faithfulness == 0.0
    )


def to_markdown(summary: Summary, outcomes: Sequence[CaseOutcome]) -> str:
    """The report for the terminal and the CI job summary: the numbers, then what failed.

    A case that could not run, a case the judge could not grade and a case scored wrong each have
    their own list: a crash is not the agent choosing wrong.
    """
    faithfulness = (
        "n/a (no case retrieved a passage)"
        if summary.faithfulness_mean is None
        else _percent(summary.faithfulness_mean)
    )
    lines = [
        "## Eval summary",
        "",
        "| Metric | Value |",
        "|---|---|",
        f"| Cases | {summary.n} |",
        f"| Cases that failed to run | {summary.errors} |",
        f"| Cases the judge failed on | {summary.judge_errors} |",
        f"| Action accuracy | {_percent(summary.action_accuracy)} |",
        f"| Citation accuracy | {_percent(summary.citation_accuracy)} |",
        f"| Faithfulness (mean) | {faithfulness} |",
        f"| Correctness (mean) | {_percent(summary.correctness_mean)} |",
        f"| Cost, agent | US$ {summary.cost_usd:.4f} |",
        f"| Cost, judge | {_usd(summary.judge_cost_usd)} |",
        f"| Cost, total | {_usd(summary.total_cost_usd)} |",
        f"| Latency p95 | {summary.latency_p95_ms} ms |",
    ]

    crashed = [o for o in outcomes if o.result.error is not None]
    judge_failed = [o for o in outcomes if o.judge_error is not None]
    wrong = [o for o in outcomes if _scored_wrong(o)]
    if not (crashed or judge_failed or wrong):
        return "\n".join(lines + ["", f"All {summary.n} cases passed."]) + "\n"

    if crashed:
        lines += ["", "### Failed to run", "", "| Case | Error |", "|---|---|"]
        lines += [f"| `{o.case_id}` | {_cell(o.result.error or '', 300)} |" for o in crashed]
    if judge_failed:
        lines += ["", "### The judge failed", "", "| Case | Error |", "|---|---|"]
        lines += [f"| `{o.case_id}` | {_cell(o.judge_error or '', 300)} |" for o in judge_failed]
    if wrong:
        lines += [
            "",
            "### Scored wrong",
            "",
            "| Case | Expected | Happened | Judge |",
            "|---|---|---|---|",
        ]
        for o in wrong:
            expected = f"{o.expected_action}; articles {', '.join(o.expected_articles) or 'none'}"
            happened = (
                f"{o.result.action}; articles {', '.join(o.result.articles) or 'none'}; "
                f"tools {', '.join(o.result.tool_calls) or 'none'}"
            )
            lines.append(
                f"| `{o.case_id}` | {_cell(expected)} | {_cell(happened)} | {_judge_cell(o)} |"
            )
    return "\n".join(lines) + "\n"


def _judge_cell(outcome: CaseOutcome) -> str:
    scores = outcome.scores
    if scores is None:
        return "no grade"
    faithfulness = "n/a" if scores.faithfulness is None else f"{scores.faithfulness:.0f}"
    head = f"faithfulness {faithfulness}, correctness {scores.correctness:.0f}: "
    return _cell(head + scores.reasoning, REASONING_LIMIT + len(head))
