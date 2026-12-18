import pytest

from layover.agent.models import cost_usd
from layover.config import Settings
from layover.evals.cases import Action
from layover.evals.judge import JudgeScores
from layover.evals.report import (
    CaseOutcome,
    ResultsFile,
    summarize,
    to_markdown,
)
from layover.evals.runner import CaseResult
from layover.rag.types import RuleChunk

SETTINGS = Settings(_env_file=None)


def outcome(
    case_id: str,
    *,
    action: float = 1.0,
    citation: float = 1.0,
    faithfulness: float | None = 1.0,
    correctness: float = 1.0,
    judge_error: str | None = None,
    error: str | None = None,
    input_tokens: int = 0,
    output_tokens: int = 0,
    latency_ms: int = 1000,
    happened: Action = Action.NO_ACTION,
    expected: Action = Action.NO_ACTION,
    reasoning: str = "ok",
    judge_input_tokens: int = 0,
    judge_output_tokens: int = 0,
) -> CaseOutcome:
    result = CaseResult(
        case_id=case_id,
        action=happened,
        articles=[],
        answer="uma resposta",
        retrieved=[],
        tool_calls=[],
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        latency_ms=latency_ms,
        error=error,
    )
    scores = (
        None
        if judge_error is not None
        else JudgeScores(
            faithfulness=faithfulness,
            correctness=correctness,
            reasoning=reasoning,
            input_tokens=judge_input_tokens,
            output_tokens=judge_output_tokens,
        )
    )
    return CaseOutcome(
        case_id=case_id,
        expected_action=expected,
        expected_articles=["21"],
        result=result,
        scores=scores,
        judge_error=judge_error,
        action_score=action,
        citation_score=citation,
    )


def four_outcomes() -> list[CaseOutcome]:
    return [
        outcome("a", input_tokens=1000, output_tokens=200, latency_ms=100),
        outcome(
            "b", action=0.0, faithfulness=None, input_tokens=2000, output_tokens=300, latency_ms=200
        ),
        outcome("c", citation=0.0, correctness=0.0, faithfulness=0.0, latency_ms=300),
        outcome("d", faithfulness=1.0, input_tokens=1000, latency_ms=400),
    ]


def test_summarize_with_round_numbers():
    summary = summarize(four_outcomes(), SETTINGS)

    assert summary.n == 4
    assert summary.errors == 0
    assert summary.judge_errors == 0
    assert summary.action_accuracy == 0.75
    assert summary.citation_accuracy == 0.75
    assert summary.correctness_mean == 0.75
    # faithfulness: 1.0, None, 0.0, 1.0 -> the None is left out, so 2 of 3
    assert summary.faithfulness_mean == 2 / 3
    assert summary.cost_usd == cost_usd(4000, 500, SETTINGS)
    # nearest rank: ceil(0.95 * 4) = 4th value
    assert summary.latency_p95_ms == 400


def test_p95_is_the_nearest_rank():
    twenty = [outcome(str(i), latency_ms=i * 10) for i in range(1, 21)]
    assert summarize(twenty, SETTINGS).latency_p95_ms == 190  # ceil(0.95 * 20) = 19th value

    one = [outcome("only", latency_ms=777)]
    assert summarize(one, SETTINGS).latency_p95_ms == 777


def test_a_case_that_crashed_counts_as_a_wrong_action_and_is_counted_apart():
    crashed = outcome(
        "boom", action=0.0, citation=0.0, correctness=0.0, faithfulness=None, error="X: y"
    )
    summary = summarize([outcome("ok"), crashed], SETTINGS)

    assert summary.n == 2
    assert summary.errors == 1
    assert summary.action_accuracy == 0.5
    assert summary.correctness_mean == 0.5


def test_a_case_whose_judge_failed_counts_zero_for_correctness():
    failed = outcome("j", judge_error="TimeoutError: slow")
    summary = summarize([outcome("ok"), failed], SETTINGS)

    assert summary.judge_errors == 1
    assert summary.correctness_mean == 0.5
    assert summary.action_accuracy == 1.0
    # its faithfulness is unknown, so it is left out of that mean
    assert summary.faithfulness_mean == 1.0


def test_faithfulness_mean_is_none_when_every_case_is_none():
    outcomes = [outcome("a", faithfulness=None), outcome("b", faithfulness=None)]

    assert summarize(outcomes, SETTINGS).faithfulness_mean is None


def test_summarize_refuses_an_empty_run():
    with pytest.raises(ValueError):
        summarize([], SETTINGS)


def test_the_markdown_lists_the_failed_cases_and_not_the_passing_ones():
    outcomes = four_outcomes() + [
        outcome("boom", action=0.0, citation=0.0, correctness=0.0, faithfulness=None, error="X: y"),
        outcome("judged", judge_error="TimeoutError: slow"),
    ]
    markdown = to_markdown(summarize(outcomes, SETTINGS), outcomes)

    for failed in ("`b`", "`c`", "`boom`", "`judged`"):
        assert failed in markdown
    for passing in ("`a`", "`d`"):
        assert passing not in markdown


def test_errors_are_listed_apart_from_wrong_actions():
    outcomes = [
        outcome("boom", action=0.0, citation=0.0, correctness=0.0, faithfulness=None, error="X: y"),
        outcome("wrong", action=0.0, happened=Action.REBOOKED, expected=Action.NO_ACTION),
    ]
    markdown = to_markdown(summarize(outcomes, SETTINGS), outcomes)

    errors_part, _, wrong_part = markdown.partition("### Scored wrong")
    assert "`boom`" in errors_part and "X: y" in errors_part
    assert "`wrong`" not in errors_part
    assert "`wrong`" in wrong_part and "`boom`" not in wrong_part
    # what was expected and what happened
    assert "NO_ACTION" in wrong_part and "REBOOKED" in wrong_part


def test_the_markdown_shortens_the_reasoning_and_keeps_the_table_whole():
    long = "palavra " * 200 + "\nsegunda linha | com barra"
    outcomes = [outcome("c", correctness=0.0, reasoning=long)]
    markdown = to_markdown(summarize(outcomes, SETTINGS), outcomes)

    row = next(line for line in markdown.splitlines() if line.startswith("| `c`"))
    assert len(row) < 800
    assert "…" in row
    assert row.count("|") - row.count("\\|") == 5  # four columns, no stray cell from the reasoning


def test_the_judges_tokens_are_a_cost_of_their_own_and_the_agents_number_does_not_move():
    outcomes = [
        outcome(
            "a",
            input_tokens=1000,
            output_tokens=200,
            judge_input_tokens=3000,
            judge_output_tokens=400,
        ),
        outcome(
            "b",
            input_tokens=2000,
            output_tokens=300,
            judge_input_tokens=1000,
            judge_output_tokens=100,
        ),
    ]

    summary = summarize(outcomes, SETTINGS)

    assert summary.cost_usd == cost_usd(3000, 500, SETTINGS)  # the agent's, as before
    assert summary.judge_cost_usd == cost_usd(4000, 500, SETTINGS)
    assert summary.total_cost_usd == pytest.approx(summary.cost_usd + summary.judge_cost_usd)
    assert summary.judge_cost_usd > 0


def test_a_case_whose_judge_failed_adds_no_judge_tokens():
    failed = outcome("j", judge_error="TimeoutError: slow")

    assert summarize([failed], SETTINGS).judge_cost_usd == 0.0


def test_a_results_file_from_before_the_judge_cost_still_reads():
    outcomes = [outcome("a", input_tokens=1000, output_tokens=200)]
    file = ResultsFile(summary=summarize(outcomes, SETTINGS), outcomes=outcomes)
    old = file.model_dump(mode="json")
    for key in ("judge_cost_usd", "total_cost_usd"):
        del old["summary"][key]
    for item in old["outcomes"]:
        for key in ("input_tokens", "output_tokens"):
            del item["scores"][key]

    read = ResultsFile.model_validate(old)

    assert read.summary.cost_usd == file.summary.cost_usd
    assert read.summary.judge_cost_usd is None and read.summary.total_cost_usd is None
    assert read.outcomes[0].scores.input_tokens == 0


def test_a_results_file_from_before_attached_passages_still_reads():
    attached = RuleChunk(
        source="resolucao-400", article="28", heading="Art. 28", text="x", score=1.0
    )
    outcomes = [outcome("a")]
    outcomes[0] = outcomes[0].model_copy(
        update={"result": outcomes[0].result.model_copy(update={"attached": [attached]})}
    )
    file = ResultsFile(summary=summarize(outcomes, SETTINGS), outcomes=outcomes)
    assert ResultsFile.model_validate(file.model_dump(mode="json")) == file

    old = file.model_dump(mode="json")
    for item in old["outcomes"]:
        del item["result"]["attached"]

    read = ResultsFile.model_validate(old)

    assert read.outcomes[0].result.attached == []
    assert read.outcomes[0].result.retrieved == outcomes[0].result.retrieved


def test_the_markdown_shows_the_agents_judges_and_total_cost_and_says_so_when_all_passed():
    outcomes = [
        outcome("a", input_tokens=1000, output_tokens=200, judge_input_tokens=2000),
        outcome("b"),
    ]
    summary = summarize(outcomes, SETTINGS)
    markdown = to_markdown(summary, outcomes)

    assert "All 2 cases passed" in markdown
    assert f"| Cost, agent | US$ {summary.cost_usd:.4f} |" in markdown
    assert f"| Cost, judge | US$ {summary.judge_cost_usd:.4f} |" in markdown
    assert f"| Cost, total | US$ {summary.total_cost_usd:.4f} |" in markdown
    assert "not counted" not in markdown


def test_the_results_file_reads_back_into_the_same_outcomes_and_summary():
    outcomes = four_outcomes()
    file = ResultsFile(summary=summarize(outcomes, SETTINGS), outcomes=outcomes)

    assert ResultsFile.model_validate_json(file.model_dump_json()) == file
