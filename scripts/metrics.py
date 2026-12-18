"""Writes the measured numbers of the agent, from the eval runs stored in the repository.

    uv run python scripts/metrics.py

It reads `docs/metrics-runs/*.json` (the `results.json` of eval runs of one commit, named
`<date>-<commit>-<n>.json`), writes `docs/metrics.md` and puts the same table in `README.md`. It
only does arithmetic: no network, no key, no cost. Several runs and not the last one, because the
model does not answer twice the same.
"""

import argparse
import re
import sys
from collections.abc import Sequence
from pathlib import Path
from statistics import mean
from typing import NamedTuple

from layover.config import Settings
from layover.evals.gate import load_thresholds
from layover.evals.report import ResultsFile, read_results

ROOT = Path(__file__).resolve().parents[1]
RUNS_DIR = ROOT / "docs" / "metrics-runs"
OUT = ROOT / "docs" / "metrics.md"
README = ROOT / "README.md"
MARKER_START, MARKER_END = "<!-- metrics:start -->", "<!-- metrics:end -->"
_NAME = re.compile(r"(\d{4}-\d{2}-\d{2})-([0-9a-f]{7})-\d+\.json")


class RunName(NamedTuple):
    date: str
    commit: str


def parse_name(path: Path) -> RunName:
    found = _NAME.fullmatch(path.name)
    if found is None:
        sys.exit(f"{path.name}: expected a name like 2026-12-15-c709a33-1.json")
    return RunName(*found.groups())


def _percent(value: float) -> str:
    return f"{value * 100:.0f}%"


def _usd(value: float) -> str:
    return f"US$ {value:.4f}"


def _seconds(value: float) -> str:
    return f"{value / 1000:.1f} s"


def table(runs: Sequence[ResultsFile]) -> str:
    """Each number as the mean of the runs, the lowest and highest run, and the gate's minimum."""
    summaries = [run.summary for run in runs]
    minimums = load_thresholds()
    rows = [
        (
            "Action: the right thing happened in the system",
            [s.action_accuracy for s in summaries],
            _percent,
            _percent(minimums.action_accuracy_min),
        ),
        (
            "Citation: the answer cites the right article",
            [s.citation_accuracy for s in summaries],
            _percent,
            _percent(minimums.citation_accuracy_min),
        ),
        (
            "Correctness: the judge finds every expected fact",
            [s.correctness_mean for s in summaries],
            _percent,
            _percent(minimums.correctness_min),
        ),
        (
            "Faithfulness: the judge finds support for each rule it reads",
            [s.faithfulness_mean for s in summaries if s.faithfulness_mean is not None],
            _percent,
            "none",
        ),
        (
            "Cost of one conversation (the agent, without the judge)",
            [s.cost_usd / s.n for s in summaries],
            _usd,
            "none",
        ),
        (
            "Latency of one conversation, p95 (all its turns)",
            [s.latency_p95_ms for s in summaries],
            _seconds,
            "none",
        ),
    ]
    lines = ["| Number | Mean | Lowest to highest run | Minimum in CI |", "|---|---|---|---|"]
    for name, values, show, minimum in rows:
        spread = f"{show(min(values))} to {show(max(values))}"
        lines.append(f"| {name} | {show(mean(values))} | {spread} | {minimum} |")
    return "\n".join(lines)


def misses(runs: Sequence[ResultsFile]) -> list[tuple[str, int, int]]:
    """The cases that missed the action or the citation: id, times on each, worst first."""
    counts: dict[str, list[int]] = {}
    for run in runs:
        for outcome in run.outcomes:
            count = counts.setdefault(outcome.case_id, [0, 0])
            count[0] += outcome.action_score == 0
            count[1] += outcome.citation_score == 0
    found = [(case, action, citation) for case, (action, citation) in counts.items()]
    return sorted((f for f in found if f[1] or f[2]), key=lambda f: (-f[1] - f[2], f[0]))


def render(paths: Sequence[Path]) -> str:
    names = [parse_name(path) for path in paths]
    commits = sorted({name.commit for name in names})
    if len(commits) != 1:
        sys.exit(f"the runs must be of one commit; found: {', '.join(commits) or 'none'}")
    runs = [read_results(path) for path in paths]
    # The defaults, not the environment of who runs the script: they are what CI measures.
    model = Settings.model_fields["chat_model"].default
    dates = sorted({name.date for name in names})
    lines = [
        "# Measured numbers",
        "",
        "<!-- Written by scripts/metrics.py; a test fails when this file and the runs differ. -->",
        "",
        f"{len(runs)} runs of {runs[0].summary.n} eval cases at commit `{commits[0]}`, with the "
        f"real model (`{model}`), between {dates[0]} and {dates[-1]}.",
        "The runs are in [metrics-runs](metrics-runs), as CI wrote them; "
        "[evals.md](evals.md) explains each number.",
        "To do the sums again (no network, no key): `uv run python scripts/metrics.py`.",
        "",
        table(runs),
        "",
        "The model does not answer twice the same, so the range matters as much as the mean. "
        "The latency was measured on GitHub's machines, not on the public demo.",
        "",
        "## What still goes wrong",
        "",
        f"How many of the {len(runs)} runs missed the action or the citation, case by case:",
        "",
        "| Case | Action | Citation |",
        "|---|---|---|",
        *(f"| `{case}` | {action} | {citation} |" for case, action, citation in misses(runs)),
        "",
    ]
    return "\n".join(lines)


def with_table(text: str, new_table: str) -> str:
    """`text` with the table between the markers replaced by `new_table`."""
    before, start, rest = text.partition(MARKER_START)
    _, end, after = rest.partition(MARKER_END)
    if not start or not end:
        sys.exit(f"README.md needs {MARKER_START} and, after it, {MARKER_END}")
    return f"{before}{start}\n{new_table}\n{end}{after}"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.parse_args(argv)
    paths = sorted(RUNS_DIR.glob("*.json"))
    OUT.write_text(render(paths), encoding="utf-8", newline="\n")
    readme = with_table(
        README.read_text(encoding="utf-8"), table([read_results(path) for path in paths])
    )
    README.write_text(readme, encoding="utf-8", newline="\n")
    print("Wrote docs/metrics.md and the table in README.md.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
