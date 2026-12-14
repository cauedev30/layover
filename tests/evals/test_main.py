"""The `run` and `gate` commands, called through `main(argv)`: no key, no database, no network."""

import json
from contextlib import contextmanager
from pathlib import Path

import pytest
import yaml

from layover.config import Settings
from layover.evals import __main__ as cli
from layover.evals.cases import Action, load_cases
from layover.evals.live import LiveRun
from layover.evals.report import CaseOutcome, Summary, read_results, write_results
from layover.evals.runner import CaseResult

SECRET = "sk-test-secret-value"
DATABASE = "postgresql://user:hunter2@db.example.invalid/layover"


def _settings(**overrides) -> Settings:
    values = {"database_url": DATABASE, "openai_api_key": SECRET}
    return Settings(_env_file=None, **{**values, **overrides})


@pytest.fixture
def no_live_services(monkeypatch):
    """Fail the test if a command reaches for the database, the models or Langfuse."""

    def forbidden(*args, **kwargs):
        raise AssertionError("the command must not get this far")

    monkeypatch.setattr(cli, "live_run", forbidden)
    monkeypatch.setattr(cli, "build_mirror", forbidden)


def test_run_refuses_to_start_without_the_database_address(no_live_services, capsys):
    code = cli.main(["run"], _settings(database_url=None))

    err = capsys.readouterr().err
    assert code == 2
    assert "DATABASE_URL" in err and "OPENAI_API_KEY" not in err
    assert SECRET not in err


def test_run_refuses_to_start_without_the_openai_key(no_live_services, capsys):
    code = cli.main(["run"], _settings(openai_api_key=None))

    err = capsys.readouterr().err
    assert code == 2
    assert "OPENAI_API_KEY" in err and "DATABASE_URL" not in err
    assert "hunter2" not in err


def test_run_names_both_missing_values_and_shows_neither_secret(no_live_services, capsys):
    code = cli.main(["run"], _settings(database_url=None, openai_api_key=None))

    err = capsys.readouterr().err
    assert code == 2
    assert "DATABASE_URL and OPENAI_API_KEY" in err


def test_run_with_an_unknown_case_id_refuses_before_connecting(no_live_services, capsys):
    code = cli.main(["run", "--only", "not-a-case"], _settings())

    assert code == 2
    assert "not-a-case" in capsys.readouterr().err


def test_langfuse_flag_without_the_keys_refuses_before_connecting(monkeypatch, capsys):
    def forbidden(*args, **kwargs):
        raise AssertionError("must not connect")

    monkeypatch.setattr(cli, "live_run", forbidden)

    code = cli.main(["run", "--langfuse"], _settings(langfuse_public_key=None))

    assert code == 2
    assert "LANGFUSE_PUBLIC_KEY" in capsys.readouterr().err


def test_run_plays_the_chosen_cases_prints_the_report_and_writes_the_results(
    kit, monkeypatch, tmp_path, capsys
):
    @contextmanager
    def fake_live_run(settings):
        yield LiveRun(make_deps=kit.deps_in_turn(kit.approval_script()), judge_model=kit.judge())

    def no_mirror(*args, **kwargs):
        raise AssertionError("without --langfuse nothing goes to Langfuse")

    monkeypatch.setattr(cli, "live_run", fake_live_run)
    monkeypatch.setattr(cli, "build_mirror", no_mirror)
    out = tmp_path / "results.json"

    code = cli.main(["run", "--only", kit.approval_id, "--out", str(out)], _settings())

    captured = capsys.readouterr()
    assert code == 0
    assert "## Eval summary" in captured.out
    assert f"[1/1] {kit.approval_id} ok" in captured.err
    results = read_results(out)
    assert [o.case_id for o in results.outcomes] == [kit.approval_id]
    assert results.summary.n == 1 and results.summary.action_accuracy == 1.0


def _fake_live(monkeypatch, kit, *scripts):
    @contextmanager
    def fake_live_run(settings):
        yield LiveRun(make_deps=kit.deps_in_turn(*scripts), judge_model=kit.judge())

    monkeypatch.setattr(cli, "live_run", fake_live_run)


def test_run_exits_4_when_the_credit_runs_out_and_keeps_the_cases_before_it(
    kit, quota_error, monkeypatch, tmp_path, capsys
):
    _fake_live(monkeypatch, kit, kit.approval_script(), kit.credit_gone_script(quota_error))
    out = tmp_path / "results.json"

    code = cli.main(
        ["run", "--only", kit.approval_id, kit.no_action_id, "--out", str(out)], _settings()
    )

    captured = capsys.readouterr()
    assert code == 4  # not 1 (the gate's) and not 2 (a refusal to start)
    assert "credit" in captured.err and "1 of 2" in captured.err
    assert "## Eval summary" in captured.out  # the report of what finished still goes out
    assert [o.case_id for o in read_results(out).outcomes] == [kit.approval_id]
    assert SECRET not in captured.err + captured.out


def test_run_exits_4_and_writes_nothing_when_the_credit_is_gone_at_the_first_case(
    kit, quota_error, monkeypatch, tmp_path, capsys
):
    _fake_live(monkeypatch, kit, kit.credit_gone_script(quota_error))
    out = tmp_path / "results.json"

    code = cli.main(["run", "--only", kit.approval_id, "--out", str(out)], _settings())

    assert code == 4 and not out.exists()
    assert "credit" in capsys.readouterr().err


def test_a_langfuse_failure_after_the_cases_still_writes_the_results_and_exits_3(
    kit, monkeypatch, tmp_path, capsys
):
    class DownAfterTheCases:
        def run(self, cases, evaluate, **kwargs):
            for case in cases:
                evaluate(case, None)
            raise RuntimeError("Langfuse answered 503")

    _fake_live(monkeypatch, kit, kit.approval_script())
    monkeypatch.setattr(cli, "build_mirror", lambda settings: DownAfterTheCases())
    out = tmp_path / "results.json"

    code = cli.main(
        ["run", "--only", kit.approval_id, "--out", str(out), "--langfuse"], _settings()
    )

    captured = capsys.readouterr()
    assert code == 3  # tells it apart from a bad score (0) and from the gate (1)
    assert "Langfuse" in captured.err and "503" in captured.err
    assert f"Results written to {out}" in captured.err
    assert [o.case_id for o in read_results(out).outcomes] == [kit.approval_id]
    assert "## Eval summary" in captured.out


def test_a_langfuse_failure_before_any_case_writes_no_results_and_exits_3(
    kit, monkeypatch, tmp_path, capsys
):
    class RefusesTheDataset:
        def run(self, cases, evaluate, **kwargs):
            raise RuntimeError("Langfuse refused the dataset")

    _fake_live(monkeypatch, kit, kit.approval_script())
    monkeypatch.setattr(cli, "build_mirror", lambda settings: RefusesTheDataset())
    out = tmp_path / "results.json"

    code = cli.main(
        ["run", "--only", kit.approval_id, "--out", str(out), "--langfuse"], _settings()
    )

    assert code == 3 and not out.exists()
    assert "refused the dataset" in capsys.readouterr().err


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
        action_score=1.0,
        citation_score=1.0,
    )


def _whole_set(**errors: str) -> list[CaseOutcome]:
    return [_outcome(case.id, errors.get(case.id)) for case in load_cases()]


def _results(
    tmp_path: Path,
    *,
    action: float,
    correctness: float,
    outcomes: list[CaseOutcome] | None = None,
) -> Path:
    summary = Summary(
        n=28,
        errors=0,
        judge_errors=0,
        action_accuracy=action,
        citation_accuracy=1.0,
        faithfulness_mean=1.0,
        correctness_mean=correctness,
        cost_usd=0.02,
        latency_p95_ms=4000,
    )
    path = tmp_path / "results.json"
    write_results(path, summary, _whole_set() if outcomes is None else outcomes)
    return path


def _thresholds(tmp_path: Path) -> Path:
    path = tmp_path / "thresholds.json"
    path.write_text(
        json.dumps(
            {"action_accuracy_min": 0.8, "citation_accuracy_min": 0.6, "correctness_min": 0.7}
        )
    )
    return path


def test_gate_exits_1_on_a_violation_and_says_which(tmp_path, capsys):
    results = _results(tmp_path, action=0.5, correctness=0.9)

    code = cli.main(["gate", str(results), "--thresholds", str(_thresholds(tmp_path))])

    out = capsys.readouterr().out
    assert code == 1
    assert "Gate failed" in out and "action accuracy 0.50" in out
    assert "correctness" not in out


def test_gate_exits_0_when_every_minimum_is_met_even_exactly(tmp_path, capsys):
    results = _results(tmp_path, action=0.8, correctness=0.7)

    code = cli.main(["gate", str(results), "--thresholds", str(_thresholds(tmp_path))])

    out = capsys.readouterr().out
    assert code == 0
    assert "Gate passed" in out
    assert "action accuracy 0.80" in out
    assert "citation accuracy 1.00" in out
    assert "correctness 0.70" in out


def test_gate_uses_the_committed_thresholds_by_default(tmp_path):
    assert cli.main(["gate", str(_results(tmp_path, action=1.0, correctness=1.0))]) == 0
    assert cli.main(["gate", str(_results(tmp_path, action=0.0, correctness=0.0))]) == 1


def test_gate_on_a_missing_file_is_a_refusal_not_a_pass(tmp_path, capsys):
    code = cli.main(["gate", str(tmp_path / "nope.json")])

    assert code == 2
    assert "error" in capsys.readouterr().err


def test_gate_refuses_a_partial_run_even_when_the_numbers_are_perfect(tmp_path, capsys):
    ten = _whole_set()[:10]
    results = _results(tmp_path, action=1.0, correctness=1.0, outcomes=ten)

    code = cli.main(["gate", str(results), "--thresholds", str(_thresholds(tmp_path))])

    out = capsys.readouterr().out
    assert code == 1
    assert "Gate failed" in out and "partial run" in out and "10 of 28" in out
    assert "Gate passed" not in out


def test_gate_refuses_a_run_with_a_case_that_failed_to_run(tmp_path, capsys):
    first = load_cases()[0].id
    results = _results(
        tmp_path, action=1.0, correctness=1.0, outcomes=_whole_set(**{first: "RuntimeError: x"})
    )

    code = cli.main(["gate", str(results), "--thresholds", str(_thresholds(tmp_path))])

    out = capsys.readouterr().out
    assert code == 1 and "failed to run" in out and first in out


def test_gate_checks_against_the_case_file_it_is_given(tmp_path, capsys):
    two = load_cases()[:2]
    case_file = tmp_path / "cases.yaml"
    case_file.write_text(
        yaml.safe_dump([case.model_dump(mode="json") for case in two]), encoding="utf-8"
    )
    results = _results(
        tmp_path, action=1.0, correctness=1.0, outcomes=[_outcome(case.id) for case in two]
    )

    code = cli.main(
        [
            "gate",
            str(results),
            "--thresholds",
            str(_thresholds(tmp_path)),
            "--cases",
            str(case_file),
        ]
    )

    assert code == 0 and "Gate passed" in capsys.readouterr().out
