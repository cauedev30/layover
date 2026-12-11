"""The run loop with the scripted agent and a fake judge: no key, no database, no network."""

from langchain_core.callbacks import BaseCallbackHandler

from layover.agent.deps import Deps
from layover.config import Settings
from layover.evals.cases import Action
from layover.evals.report import read_results, summarize, write_results
from layover.evals.run import evaluate_case, run_cases

SETTINGS = Settings(_env_file=None)


def test_a_case_is_run_and_graded(kit):
    outcome = evaluate_case(kit.approval, kit.deps_in_turn(kit.approval_script()), kit.judge())

    assert outcome.case_id == kit.approval_id
    assert outcome.result.action == Action.REFUND_PENDING_APPROVAL
    assert outcome.expected_action == Action.REFUND_PENDING_APPROVAL
    assert (outcome.action_score, outcome.citation_score) == (1.0, 1.0)
    assert outcome.scores is not None and outcome.scores.correctness == 1.0
    assert outcome.judge_error is None


def test_a_judge_that_raises_becomes_a_judge_error_and_the_loop_goes_on(kit):
    seen: list[tuple[int, int, str]] = []

    outcomes = run_cases(
        [kit.approval, kit.no_action],
        kit.both_cases_deps(),
        kit.judge(fail_on=[1]),
        progress=lambda done, total, outcome: seen.append((done, total, outcome.case_id)),
    )

    first, second = outcomes
    assert first.scores is None
    assert first.judge_error == "TimeoutError: the judge timed out"
    assert first.result.error is None and first.action_score == 1.0
    assert second.judge_error is None and second.scores is not None
    assert seen == [(1, 2, kit.approval_id), (2, 2, kit.no_action_id)]


def test_a_case_that_crashes_is_graded_without_calling_the_judge(kit):
    def broken() -> Deps:
        raise RuntimeError("no database")

    judge = kit.judge()
    outcome = evaluate_case(kit.approval, broken, judge)

    assert outcome.result.error == "RuntimeError: no database"
    assert outcome.action_score == 0.0 and outcome.citation_score == 0.0
    assert outcome.correctness == 0.0 and outcome.judge_error is None
    assert judge.calls == []


def test_cases_run_in_the_order_given_one_after_the_other(kit):
    outcomes = run_cases(
        [kit.no_action, kit.approval],
        kit.deps_in_turn(kit.no_action_script(), kit.approval_script()),
        kit.judge(),
    )

    assert [o.case_id for o in outcomes] == [kit.no_action_id, kit.approval_id]
    assert [o.result.action for o in outcomes] == [Action.NO_ACTION, Action.REFUND_PENDING_APPROVAL]


def test_results_json_reads_back_into_the_same_outcomes_and_summary(kit, tmp_path):
    outcomes = run_cases(
        [kit.approval, kit.no_action], kit.both_cases_deps(), kit.judge(fail_on=[2])
    )
    summary = summarize(outcomes, SETTINGS)
    path = tmp_path / "results.json"

    write_results(path, summary, outcomes)
    read = read_results(path)

    assert read.summary == summary
    assert read.outcomes == outcomes
    assert read.outcomes[0].result.retrieved  # the full passages survive, the judge needs them


def test_the_callbacks_reach_the_graph(kit):
    class Spy(BaseCallbackHandler):
        started = 0

        def on_chain_start(self, *args, **kwargs):
            Spy.started += 1

    outcome = evaluate_case(
        kit.no_action, kit.deps_in_turn(kit.no_action_script()), kit.judge(), [Spy()]
    )

    assert outcome.result.error is None
    assert Spy.started > 0
