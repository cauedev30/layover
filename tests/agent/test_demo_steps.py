"""The demo's `--steps` option: the steps of each run, one per line (task 7.4)."""

import pytest

from layover.agent.demo import format_step, main
from layover.agent.steps import (
    ApprovalStep,
    ModelStep,
    Passage,
    PolicyStep,
    RefundStep,
    ToolStep,
)
from layover.service import ModelStepView


def _lines(capsys: pytest.CaptureFixture[str], *argv: str) -> list[str]:
    assert main(["--scenario", "delay-5h", *argv]) == 0
    return capsys.readouterr().out.splitlines()


def test_without_steps_the_demo_prints_none(capsys: pytest.CaptureFixture[str]) -> None:
    out = "\n".join(_lines(capsys))

    assert "] model " not in out and "] policy " not in out


def test_steps_prints_each_run_s_steps_one_per_line_after_the_run(
    capsys: pytest.CaptureFixture[str],
) -> None:
    lines = _lines(capsys, "--steps")

    step_lines = [line for line in lines if line.startswith("  [")]
    assert [line.split()[1] for line in step_lines] == [
        "model",
        "tool",
        "model",
        "tool",
        "model",
        "policy",
        "approval",
        "refund",
        "model",
        "model",
        "policy",
        "model",
    ]
    assert "  [1] tool search_rules ok" in "\n".join(step_lines)
    policy_line = next(line for line in step_lines if "] policy " in line)
    assert policy_line.endswith("needs_approval  R$ 1.240,00  Art. 21, I  limit R$ 500,00")
    # The pause comes between the policy and the approval, which the resume writes.
    policy = next(i for i, line in enumerate(lines) if "] policy " in line)
    pause = next(i for i, line in enumerate(lines) if "=== PAUSA" in line)
    resume = next(i for i, line in enumerate(lines) if "=== RETOMADA" in line)
    approval = next(i for i, line in enumerate(lines) if "] approval " in line)
    assert policy < pause < resume < approval


def test_a_model_step_line_has_tokens_cost_time_and_the_tools_it_asked_for() -> None:
    step = ModelStepView(
        turn=2,
        duration_ms=1200,
        input_tokens=812,
        output_tokens=64,
        tool_calls=["request_refund"],
        limited=False,
        cost_usd=0.00011,
    )

    assert format_step(step) == "  [2] model 812 in / 64 out  US$ 0.00011  1.2 s  → request_refund"


def test_a_model_step_without_a_price_leaves_the_cost_out_and_marks_a_limit() -> None:
    step = ModelStep(
        turn=1, duration_ms=0, input_tokens=0, output_tokens=0, tool_calls=[], limited=True
    )

    assert format_step(step) == "  [1] model 0 in / 0 out  0.0 s  (turn limit or deadline)"


def test_a_tool_step_line_names_the_tool_its_arguments_and_the_articles_found() -> None:
    step = ToolStep(
        turn=2,
        duration_ms=5,
        tool="search_rules",
        args={"query": "atraso 5 horas"},
        ok=True,
        result="...",
        passages=[
            Passage(article="21", heading="Art. 21", text="x"),
            Passage(article="26", heading="Art. 26", text="y"),
        ],
    )

    assert format_step(step) == (
        '  [2] tool search_rules ok  query="atraso 5 horas"  → Art. 21, Art. 26'
    )


def test_a_refused_tool_call_shows_the_reason() -> None:
    step = ToolStep(
        turn=1,
        duration_ms=0,
        tool="get_booking",
        args={},
        ok=False,
        result="Invalid arguments for get_booking: booking_code: Field required.",
    )

    line = format_step(step)

    assert line.startswith("  [1] tool get_booking refused")
    assert "booking_code: Field required" in line


def test_the_other_lines() -> None:
    denied = PolicyStep(
        turn=1,
        duration_ms=0,
        booking_code="LAY004",
        basis="DELAY",
        eligible=False,
        denial="DELAY_NOT_OVER_4H",
        amount_cents=None,
        article="Art. 21, I",
        approval_limit_cents=50_000,
        outcome="denied",
    )
    approval = ApprovalStep(
        turn=2, duration_ms=0, approved=False, note="Dados não conferem.", waited_seconds=12.0
    )
    refund = RefundStep(turn=2, duration_ms=1, amount_cents=124_000, outcome="executed")

    assert format_step(denied) == "  [1] policy denied  DELAY_NOT_OVER_4H  Art. 21, I"
    assert format_step(approval) == '  [2] approval rejected  waited 12 s  "Dados não conferem."'
    assert format_step(refund) == "  [2] refund executed  R$ 1.240,00"
