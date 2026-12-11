"""The `run` and `gate` commands, called through `main(argv)`: no key, no database, no network."""

import json
from contextlib import contextmanager
from pathlib import Path

import pytest

from layover.config import Settings
from layover.evals import __main__ as cli
from layover.evals.live import LiveRun
from layover.evals.report import Summary, read_results, write_results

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


def _results(tmp_path: Path, *, action: float, correctness: float) -> Path:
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
    write_results(path, summary, [])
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
