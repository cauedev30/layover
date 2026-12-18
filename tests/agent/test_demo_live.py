"""The demo's `--live` path, with a fake service: no network, no database, no key."""

from types import SimpleNamespace

import pytest

from layover.agent.demo import main, play_live
from layover.agent.steps import (
    ApprovalStep,
    ModelStep,
    PolicyStep,
    RefundStep,
    ToolStep,
)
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


def _policy(outcome: str, **fields) -> PolicyStep:
    base = {
        "turn": 1,
        "duration_ms": 1,
        "booking_code": "LAY001",
        "basis": "DELAY",
        "eligible": True,
        "denial": None,
        "amount_cents": 124_000,
        "article": "Art. 21, I",
        "approval_limit_cents": LIMIT_CENTS,
        "outcome": outcome,
    }
    return PolicyStep(**{**base, **fields})


class RefundService(FakeService):
    """The refund story as the view tells it: the policy at the pause, the rest after the resume."""

    def __init__(self, at_the_pause: list, after_the_resume: list) -> None:
        super().__init__()
        self.at_the_pause = at_the_pause
        self.after_the_resume = after_the_resume

    def send(self, conversation_id: str, text: str):
        view = super().send(conversation_id, text)
        view.steps = [ASKING, *self.at_the_pause]
        if self.at_the_pause and self.at_the_pause[0].outcome == "denied":
            view.pending_refund = None
            view.status = "active"
        return view

    def get(self, conversation_id: str):
        view = super().get(conversation_id)
        view.steps = [ASKING, *self.at_the_pause, *self.after_the_resume]
        return view


def test_live_play_prints_the_refund_request_and_its_result_from_the_steps() -> None:
    service = RefundService(
        [_policy("needs_approval")],
        [
            ApprovalStep(turn=1, duration_ms=0, approved=True, note="ok", waited_seconds=3.0),
            RefundStep(turn=1, duration_ms=1, amount_cents=124_000, outcome="executed"),
        ],
    )

    out = _play(service, lines=["Quero o reembolso."])

    call = "  -> ferramenta: request_refund(booking_code='LAY001', basis='DELAY')"
    result = "  <- resultado: REFUND_EXECUTED: R$ 1.240,00 refunded."
    assert call in out and result in out
    pause = next(i for i, line in enumerate(out) if "=== PAUSA" in line)
    resume = next(i for i, line in enumerate(out) if "=== RETOMADA" in line)
    assert out.index(call) < pause < resume < out.index(result)
    assert out.count(call) == 1


def test_live_play_prints_the_reason_when_a_human_rejects_the_refund() -> None:
    service = RefundService(
        [_policy("needs_approval")],
        [ApprovalStep(turn=1, duration_ms=0, approved=False, note="Dados.", waited_seconds=3.0)],
    )

    out = _play(service, decision="reject", lines=["Quero o reembolso."])

    assert "  <- resultado: REFUND_REJECTED: Dados." in out
    assert not any("REFUND_EXECUTED" in line for line in out)


def test_live_play_prints_a_denied_refund_with_its_reason_and_article() -> None:
    denied = _policy("denied", eligible=False, denial="DELAY_NOT_OVER_4H", amount_cents=None)
    service = RefundService([denied], [])

    out = _play(service, lines=["Quero o reembolso."])

    assert "  -> ferramenta: request_refund(booking_code='LAY001', basis='DELAY')" in out
    assert "  <- resultado: REFUND_DENIED: the delay is not over 4 hours (Art. 21, I)." in out


def test_live_play_prints_a_status_denial_without_an_article() -> None:
    denied = _policy(
        "denied", eligible=False, denial="ALREADY_REBOOKED", amount_cents=None, article=None
    )
    service = RefundService([denied], [])

    out = _play(service, lines=["Quero o reembolso."])

    result = next(line for line in out if line.startswith("  <- resultado: REFUND_DENIED"))
    assert "the booking was already rebooked" in result
    assert "the booking was already rebooked" in result
    assert "cite no article" not in result
    assert "(" not in result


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
