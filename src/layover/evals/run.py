"""Run a set of cases one after the other: the agent, then the judge, then the scores.

Everything the loop needs from outside comes in as a parameter (`make_deps` for the agent, the
judge's model, an optional Langfuse mirror), so the tests run it with the scripted agent and a fake
judge. `layover.evals.live` builds the real ones; `python -m layover.evals run` wires them.
"""

from collections.abc import Callable, Sequence
from dataclasses import replace

from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.language_models import BaseChatModel

from layover.agent.deps import Deps
from layover.agent.models import is_quota_exhausted
from layover.evals.cases import EvalCase
from layover.evals.judge import JudgeScores, judge
from layover.evals.mirror import Mirror
from layover.evals.report import CaseOutcome, build_outcome
from layover.evals.runner import run_case

Progress = Callable[[int, int, CaseOutcome], None]


class CreditExhausted(Exception):
    """OpenAI said the credit is over (`insufficient_quota`) while the run was going.

    `outcomes` are the cases that finished before it. The case that found out is not among them:
    its answer is the "credit is over" text, which would read as a quality drop, not as the cause.
    The cases after it are never started.
    """

    def __init__(self, outcomes: Sequence[CaseOutcome] = ()) -> None:
        super().__init__("OpenAI's credit ran out during the run")
        self.outcomes = list(outcomes)


class MirrorFailed(Exception):
    """The Langfuse mirror raised. `outcomes` are the cases that had been graded by then, so the
    caller can still write them down: the mirror is a copy, and its failure must not lose a paid
    run. The mirror's own exception is `__cause__`."""

    def __init__(self, outcomes: Sequence[CaseOutcome] = ()) -> None:
        super().__init__("the Langfuse mirror failed")
        self.outcomes = list(outcomes)


class CreditWatch:
    """Remembers that the credit ran out: the agent's node calls `mark` (`Deps.on_quota_exhausted`)
    and so does the judge's error handler."""

    def __init__(self) -> None:
        self.exhausted = False

    def mark(self) -> None:
        self.exhausted = True


def evaluate_case(
    case: EvalCase,
    make_deps: Callable[[], Deps],
    judge_model: BaseChatModel,
    callbacks: list[BaseCallbackHandler] | None = None,
    credit: CreditWatch | None = None,
) -> CaseOutcome:
    """Run one case and grade it; never raises, except `CreditExhausted`.

    `run_case` never raises, and a judge that fails (the call, or the structured answer) becomes
    `judge_error` with no scores: one bad grade must not lose the other cases of a paid run.
    When the agent finds the credit gone, its answer is the "credit is over" text and the judge
    would fail too, so the case is dropped with `CreditExhausted`. When only the judge finds it
    gone, the agent's part is real and the case is kept, with the `judge_error`; `credit` is marked
    either way, for the loop to stop.
    """
    watch = CreditWatch() if credit is None else credit

    def deps_with_guard() -> Deps:
        return replace(make_deps(), on_quota_exhausted=watch.mark)

    result = run_case(case, deps_with_guard, callbacks)
    if watch.exhausted:
        raise CreditExhausted()
    scores: JudgeScores | None = None
    judge_error: str | None = None
    try:
        scores = judge(case, result, judge_model)
    except Exception as exc:
        judge_error = f"{type(exc).__name__}: {exc}"
        if is_quota_exhausted(exc):
            watch.mark()
    return build_outcome(case, result, scores, judge_error)


def run_cases(
    cases: Sequence[EvalCase],
    make_deps: Callable[[], Deps],
    judge_model: BaseChatModel,
    *,
    mirror: Mirror | None = None,
    run_name: str = "",
    dataset_cases: Sequence[EvalCase] | None = None,
    metadata: dict[str, str] | None = None,
    progress: Progress | None = None,
) -> list[CaseOutcome]:
    """The outcomes of `cases`, in order. With a `mirror` the run is also recorded in Langfuse
    (`dataset_cases` is the whole set the dataset must hold, `cases` what this run plays).

    Two things stop the run early, and each raises with the outcomes so far (`.outcomes`) so the
    caller can still write them: `CreditExhausted` when OpenAI says the credit is over (the
    remaining cases are skipped, not started), and `MirrorFailed` when Langfuse raises.
    """
    done: list[CaseOutcome] = []
    credit = CreditWatch()

    def evaluate(case: EvalCase, callbacks: list[BaseCallbackHandler] | None) -> CaseOutcome:
        if credit.exhausted:
            raise CreditExhausted(done)  # an earlier case found the credit gone: do not spend more
        outcome = evaluate_case(case, make_deps, judge_model, callbacks, credit)
        done.append(outcome)
        if progress is not None:
            progress(len(done), len(cases), outcome)
        return outcome

    if mirror is None:
        try:
            for case in cases:
                evaluate(case, None)
        except CreditExhausted:
            raise CreditExhausted(done) from None
    else:
        try:
            mirror.run(
                cases,
                evaluate,
                run_name=run_name,
                dataset_cases=cases if dataset_cases is None else dataset_cases,
                metadata=metadata,
            )
        except Exception as exc:
            # Langfuse's experiment runner logs an item's exception and goes on, so a stop shows
            # here as the mirror finding items without an outcome, not as `CreditExhausted`.
            if credit.exhausted:
                raise CreditExhausted(done) from exc
            raise MirrorFailed(done) from exc
    if credit.exhausted:
        raise CreditExhausted(done)
    return done
