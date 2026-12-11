"""Run a set of cases one after the other: the agent, then the judge, then the scores.

Everything the loop needs from outside comes in as a parameter (`make_deps` for the agent, the
judge's model, an optional Langfuse mirror), so the tests run it with the scripted agent and a fake
judge. `layover.evals.live` builds the real ones; `python -m layover.evals run` wires them.
"""

from collections.abc import Callable, Sequence

from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.language_models import BaseChatModel

from layover.agent.deps import Deps
from layover.evals.cases import EvalCase
from layover.evals.judge import JudgeScores, judge
from layover.evals.mirror import Mirror
from layover.evals.report import CaseOutcome, build_outcome
from layover.evals.runner import run_case

Progress = Callable[[int, int, CaseOutcome], None]


def evaluate_case(
    case: EvalCase,
    make_deps: Callable[[], Deps],
    judge_model: BaseChatModel,
    callbacks: list[BaseCallbackHandler] | None = None,
) -> CaseOutcome:
    """Run one case and grade it; never raises.

    `run_case` never raises, and a judge that fails (the call, or the structured answer) becomes
    `judge_error` with no scores: one bad grade must not lose the other cases of a paid run.
    """
    result = run_case(case, make_deps, callbacks)
    scores: JudgeScores | None = None
    judge_error: str | None = None
    try:
        scores = judge(case, result, judge_model)
    except Exception as exc:
        judge_error = f"{type(exc).__name__}: {exc}"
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
    (`dataset_cases` is the whole set the dataset must hold, `cases` what this run plays)."""
    done: list[CaseOutcome] = []

    def evaluate(case: EvalCase, callbacks: list[BaseCallbackHandler] | None) -> CaseOutcome:
        outcome = evaluate_case(case, make_deps, judge_model, callbacks)
        done.append(outcome)
        if progress is not None:
            progress(len(done), len(cases), outcome)
        return outcome

    if mirror is not None:
        return mirror.run(
            cases,
            evaluate,
            run_name=run_name,
            dataset_cases=cases if dataset_cases is None else dataset_cases,
            metadata=metadata,
        )
    return [evaluate(case, None) for case in cases]
