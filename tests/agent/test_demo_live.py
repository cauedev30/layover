"""The demo's `--live` path, with a fake service: no network, no database, no key."""

from types import SimpleNamespace

import pytest

from layover.agent.demo import main, play_live
from layover.agent.steps import ModelStep, ToolStep
from layover.service import ModelStepView

LIMIT_CENTS = 50_000


def _view(status: str, messages: list, pending=None, articles=(), steps=()) -> SimpleNamespace:
    return SimpleNamespace(
        id="conv123",
        status=status,
        booking=SimpleNamespace(code="LAY001", passenger_name="Ana", status="CONFIRMED"),
        messages=[SimpleNamespace(role="agent", text=t, articles=list(articles)) for t in messages],
        pending_refund=pending,
        steps=list(steps),
        usage=SimpleNamespace(input_tokens=1200, output_tokens=80, cost_usd=0.00047, model_ms=3400),
    )


SEARCH = ToolStep(
    turn=1,
    duration_ms=5,
    tool="search_rules",
    args={"query": "atraso"},
    ok=True,
    result="Art. 21 ...",
)
ASKING = ModelStepView(
    turn=1,
    duration_ms=900,
    input_tokens=1200,
    output_tokens=80,
    tool_calls=["search_rules"],
    limited=False,
    cost_usd=0.00047,
)
ANSWERING = ModelStep(
    turn=1, duration_ms=500, input_tokens=0, output_tokens=0, tool_calls=[], limited=False
)


class FakeService:
    """Pauses on the first line, as the delay-5h story does with the real model.

    It has no graph and no `_graphs`: the demo may use only what the view carries.
    """

    def __init__(self) -> None:
        self.sent: list[str] = []
        self.decided: list[tuple[str, bool]] = []

    def start(self, scenario_id: str, client_ip):
        return _view("active", [])

    def send(self, conversation_id: str, text: str):
        self.sent.append(text)
        pending = SimpleNamespace(request_id="req45678abc", amount_cents=124_000)
        return _view(
            "awaiting_approval",
            ["Vou pedir a aprovação."],
            pending=pending,
            steps=[ASKING, SEARCH],
        )

    def decide(self, request_id: str, approved: bool, note):
        self.decided.append((request_id, approved))

    def get(self, conversation_id: str):
        return _view(
            "active",
            ["Vou pedir a aprovação.", "Reembolso aprovado, conforme o art. 21."],
            articles=["art. 21"],
            steps=[ASKING, SEARCH, ANSWERING],
        )


def _play(service: FakeService, **kwargs) -> list[str]:
    out: list[str] = []
    play_live(
        service,
        "delay-5h",
        decision=kwargs.pop("decision", "approve"),
        emit=out.append,
        approval_limit_cents=LIMIT_CENTS,
        **kwargs,
    )
    return out


def test_live_play_pauses_lets_the_human_decide_and_resumes() -> None:
    service = FakeService()
    out = "\n".join(_play(service, lines=["Meu voo atrasou 5 horas, quero reembolso."]))

    assert service.sent == ["Meu voo atrasou 5 horas, quero reembolso."]
    assert service.decided == [("req45678abc", True)]
    assert "Conversa e sessão no Langfuse: conv123" in out
    assert "search_rules(query='atraso')" in out
    assert "<- resultado: Art. 21 ..." in out
    assert out.count("search_rules(query='atraso')") == 1  # not printed again after the resume
    assert "] model " not in out  # the steps are printed only with show_steps
    assert "=== PAUSA" in out and "R$ 1.240,00" in out
    assert out.index("=== RETOMADA") < out.index("Reembolso aprovado, conforme o art. 21.")
    assert "Artigos citados na última resposta do agente: art. 21." in out
    assert "1200 tokens de entrada, 80 de saída" in out


def test_live_play_prints_the_steps_of_each_run_only_when_asked() -> None:
    service = FakeService()
    out = _play(service, lines=["Meu voo atrasou."], show_steps=True)

    step_lines = [line for line in out if line.startswith("  [")]
    assert [line.split()[1] for line in step_lines] == ["model", "tool", "model"]
    assert "US$ 0.00047" in step_lines[0]  # the price comes with the view's model step
    pause = next(i for i, line in enumerate(out) if "=== PAUSA" in line)
    assert out.index(step_lines[1]) < pause < out.index(step_lines[2])


def test_live_play_sends_the_scenario_lines_when_none_are_given() -> None:
    service = FakeService()
    _play(service, decision="reject")
    assert service.sent  # the suggested lines of delay-5h
    assert service.decided[0][1] is False


def test_live_without_a_database_says_why_and_touches_no_network(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path
) -> None:
    monkeypatch.chdir(tmp_path)  # no .env here, whatever the developer keeps in the repo
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-fake")
    assert main(["--scenario", "delay-5h", "--live"]) == 2
    assert "--live não pode rodar: DATABASE_URL" in capsys.readouterr().err


def test_say_without_live_is_refused() -> None:
    with pytest.raises(SystemExit):
        main(["--scenario", "delay-5h", "--say", "oi"])
