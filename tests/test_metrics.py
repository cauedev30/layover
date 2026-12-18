"""`scripts/metrics.py`: the published numbers are the ones the stored eval runs give."""

import importlib.util
from pathlib import Path

import pytest

from layover.evals.cases import load_cases
from layover.evals.report import ResultsFile, read_results

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "metrics.py"
STORED = sorted((ROOT / "docs" / "metrics-runs").glob("*.json"))


@pytest.fixture(scope="module")
def metrics():
    spec = importlib.util.spec_from_file_location("metrics", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _run(**summary) -> ResultsFile:
    """The first stored run with other numbers in its summary."""
    base = read_results(STORED[0])
    return base.model_copy(update={"summary": base.summary.model_copy(update=summary)})


def _row(text: str, name: str) -> str:
    return next(line for line in text.splitlines() if line.startswith(f"| {name}"))


def test_the_document_is_what_the_script_writes(metrics):
    written = (ROOT / "docs" / "metrics.md").read_text(encoding="utf-8")

    assert written == metrics.render(STORED)


def test_the_readme_has_the_same_table(metrics):
    text = (ROOT / "README.md").read_text(encoding="utf-8")

    assert text == metrics.with_table(text, metrics.table([read_results(p) for p in STORED]))


def test_a_readme_without_the_markers_is_refused(metrics):
    with pytest.raises(SystemExit, match="metrics:start"):
        metrics.with_table("no markers here", "| a |")


def test_the_stored_runs_are_whole_and_of_one_commit(metrics):
    assert len(STORED) >= 3
    assert len({metrics.parse_name(path).commit for path in STORED}) == 1
    for path in STORED:
        run = read_results(path)
        assert len(run.outcomes) == run.summary.n == len(load_cases())
        assert run.summary.errors == run.summary.judge_errors == 0


def test_a_row_has_the_mean_the_range_and_the_minimum(metrics):
    runs = [_run(action_accuracy=value) for value in (0.80, 0.90, 1.00)]

    row = _row(metrics.table(runs), "Action")

    assert row.split("|")[2:5] == [" 90% ", " 80% to 100% ", " 75% "]


def test_the_cost_is_per_conversation_and_of_the_agent_only(metrics):
    runs = [_run(n=30, cost_usd=0.03, judge_cost_usd=0.5, total_cost_usd=0.53)]

    assert "US$ 0.0010" in _row(metrics.table(runs), "Cost")


def test_a_case_that_missed_is_listed_with_how_many_times(metrics):
    base = read_results(STORED[0])
    hit = [o.model_copy(update={"action_score": 1.0, "citation_score": 1.0}) for o in base.outcomes]
    missed = [hit[0].model_copy(update={"action_score": 0.0}), *hit[1:]]
    runs = [base.model_copy(update={"outcomes": outcomes}) for outcomes in (missed, hit, missed)]

    rows = metrics.misses(runs)

    assert rows == [(hit[0].case_id, 2, 0)]


def test_runs_of_two_commits_are_refused(metrics, tmp_path):
    paths = [tmp_path / "2026-12-15-aaaaaaa-1.json", tmp_path / "2026-12-15-bbbbbbb-2.json"]
    for path in paths:
        path.write_bytes(STORED[0].read_bytes())

    with pytest.raises(SystemExit, match="one commit"):
        metrics.render(paths)


def test_a_file_name_without_date_and_commit_is_refused(metrics):
    with pytest.raises(SystemExit, match="results.json"):
        metrics.parse_name(Path("results.json"))
