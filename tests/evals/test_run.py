"""The run loop with the scripted agent and a fake judge: no key, no database, no network."""

import pytest
from langchain_core.callbacks import BaseCallbackHandler

from layover.agent.deps import Deps
from layover.config import Settings
from layover.evals.cases import Action
from layover.evals.report import read_results, summarize, write_results
from layover.evals.run import CreditExhausted, MirrorFailed, evaluate_case, run_cases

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


def _counting(make_deps):
    made = []

    def counted() -> Deps:
        made.append(1)
        return make_deps()

    return counted, made


def test_a_credit_that_runs_out_in_the_agent_stops_the_run_and_drops_that_case(kit, quota_error):
    make_deps, made = _counting(
        kit.deps_in_turn(
            kit.approval_script(), kit.credit_gone_script(quota_error), kit.no_action_script()
        )
    )
    judge = kit.judge()

    with pytest.raises(CreditExhausted) as stop:
        run_cases([kit.approval, kit.no_action, kit.approval], make_deps, judge)

    # The case that found the credit gone has only the "credit is over" text as its answer: it
    # would look like a quality drop, so it is not an outcome. The third case never starts.
    assert [o.case_id for o in stop.value.outcomes] == [kit.approval_id]
    assert len(made) == 2
    assert judge.calls == [1]  # the judge was not asked about the dropped case


def test_a_credit_that_runs_out_in_the_judge_keeps_that_case_and_stops_after_it(kit, quota_error):
    make_deps, made = _counting(
        kit.deps_in_turn(kit.approval_script(), kit.no_action_script(), kit.approval_script())
    )

    with pytest.raises(CreditExhausted) as stop:
        run_cases(
            [kit.approval, kit.no_action, kit.approval],
            make_deps,
            kit.judge(fail_on=[1], fail_with=quota_error),
        )

    (done,) = stop.value.outcomes
    assert done.case_id == kit.approval_id
    assert done.result.action == Action.REFUND_PENDING_APPROVAL  # the agent's part is real
    assert done.scores is None and "RateLimitError" in (done.judge_error or "")
    assert len(made) == 1


def test_a_credit_that_runs_out_on_the_last_judge_call_still_ends_the_run_as_exhausted(
    kit, quota_error
):
    with pytest.raises(CreditExhausted) as stop:
        run_cases(
            [kit.approval],
            kit.deps_in_turn(kit.approval_script()),
            kit.judge(fail_on=[1], fail_with=quota_error),
        )

    assert len(stop.value.outcomes) == 1


def test_an_ordinary_rate_limit_is_just_a_failed_judge_call(kit, rate_limit_error):
    outcomes = run_cases(
        [kit.approval, kit.no_action],
        kit.both_cases_deps(),
        kit.judge(fail_on=[1], fail_with=rate_limit_error),
    )

    assert len(outcomes) == 2 and outcomes[0].judge_error is not None


def test_the_mirror_failing_after_the_cases_ran_keeps_every_outcome(kit):
    class Broken:
        def run(self, cases, evaluate, **kwargs):
            for case in cases:
                evaluate(case, None)
            raise RuntimeError("Langfuse is down")

    with pytest.raises(MirrorFailed) as stop:
        run_cases(
            [kit.approval, kit.no_action], kit.both_cases_deps(), kit.judge(), mirror=Broken()
        )

    assert [o.case_id for o in stop.value.outcomes] == [kit.approval_id, kit.no_action_id]
    assert "Langfuse is down" in str(stop.value.__cause__)


def test_the_mirror_failing_before_any_case_runs_spends_nothing(kit):
    class Broken:
        def run(self, cases, evaluate, **kwargs):
            raise RuntimeError("Langfuse refused the dataset")

    make_deps, made = _counting(kit.both_cases_deps())

    with pytest.raises(MirrorFailed) as stop:
        run_cases([kit.approval], make_deps, kit.judge(), mirror=Broken())

    assert stop.value.outcomes == [] and made == []
