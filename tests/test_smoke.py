"""`scripts/smoke.py` without a network: what it accepts and what it reports."""

import importlib.util
import json
import urllib.error
from pathlib import Path

import pytest

from layover.domain.scenarios import list_scenarios

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "smoke.py"
PAGE = "<!DOCTYPE html><html><body>Layover</body></html>"


@pytest.fixture(scope="module")
def smoke():
    spec = importlib.util.spec_from_file_location("smoke", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _answers(**changes: str) -> dict[str, str]:
    good = {
        "/health": '{"status":"ok"}',
        "/api/scenarios": json.dumps([s.model_dump(mode="json") for s in list_scenarios()]),
        "/": PAGE,
        "/approvals": PAGE,
    }
    return good | changes


def _get(answers: dict[str, str]):
    return lambda url: answers[url.removeprefix("https://demo.test")]


def test_a_healthy_deploy_has_no_failure(smoke) -> None:
    assert smoke.run("https://demo.test/", _get(_answers())) == []


@pytest.mark.parametrize(
    ("path", "body", "problem"),
    [
        ("/health", PAGE, "unexpected answer"),  # the rewrite sent it to the page
        ("/api/scenarios", "[]", "missing scenarios"),
        ("/api/scenarios", PAGE, "not a list"),
        ("/", '{"detail":"Not Found"}', "not an HTML page"),
        ("/approvals", PAGE + "http://localhost:8000", "localhost"),
    ],
)
def test_a_wrong_answer_is_reported(smoke, path: str, body: str, problem: str) -> None:
    failures = smoke.run("https://demo.test", _get(_answers(**{path: body})))

    assert len(failures) == 1
    assert failures[0].startswith(path)
    assert problem in failures[0]


def test_one_unreachable_path_does_not_hide_the_others(smoke) -> None:
    def down(url: str) -> str:
        raise urllib.error.URLError("refused")

    assert len(smoke.run("https://demo.test", down)) == 4
