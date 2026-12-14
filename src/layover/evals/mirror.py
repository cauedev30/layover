"""The Langfuse mirror of a run (`python -m layover.evals run --langfuse`).

The cases become the items of one dataset, `layover-evals`, and the run becomes one experiment of
that dataset: each case's agent run is a trace linked to its item, with the same spans as the app
(Langfuse's LangChain handler), and carries the scores of the case. Nothing here is imported or
called without `--langfuse`.

It is built on the SDK's experiment runner (`Langfuse.run_experiment`). In the installed version
(5.3.0) no dataset-run API exists to call: an experiment is recorded only through its traces, which
the runner tags with the dataset item and the run name. The runner's task and evaluator callbacks
are where the case runs and where its scores are written, with `max_concurrency=1`, so the cases
still run one after the other.
"""

from collections.abc import Callable, Sequence
from typing import Any

from langchain_core.callbacks import BaseCallbackHandler

from layover.config import Settings
from layover.evals.cases import EvalCase
from layover.evals.report import CaseOutcome
from layover.observability.tracing import build_tracing

DATASET_NAME = "layover-evals"
EXPERIMENT_NAME = "layover-evals"

Evaluate = Callable[[EvalCase, list[BaseCallbackHandler] | None], CaseOutcome]


class Mirror:
    """Records a run in Langfuse. `client` is a `langfuse.Langfuse`; `callbacks` makes one
    LangChain handler for one case (never shared between cases, as in `Tracing.callbacks`)."""

    def __init__(self, client: Any, callbacks: Callable[[], list[BaseCallbackHandler]]) -> None:
        self._client = client
        self._callbacks = callbacks

    def sync_dataset(self, cases: Sequence[EvalCase]) -> None:
        """Make the dataset if missing and put one item per case in it, id = case id.

        Both calls are upserts on the server (by name, and by item id), so running again never
        duplicates an item; it only refreshes what the case file says now.
        """
        try:
            self._client.create_dataset(
                name=DATASET_NAME,
                description="The layover agent's eval cases (evals/cases.yaml).",
            )
        except Exception as first:
            # Not all servers upsert; if the dataset is already there, go on. When it cannot be
            # read either, the first error is the real one (a wrong key looks the same twice), so
            # it leads the message and is the cause.
            try:
                self._client.get_dataset(DATASET_NAME)
            except Exception as second:
                raise RuntimeError(
                    f"Langfuse would not create the dataset {DATASET_NAME!r} "
                    f"({type(first).__name__}: {first}) and could not read it either "
                    f"({type(second).__name__}: {second})"
                ) from first
        for case in cases:
            self._client.create_dataset_item(
                dataset_name=DATASET_NAME,
                id=case.id,
                input={"turns": case.turns, "booking": case.booking},
                expected_output={
                    "action": case.expected_action.value,
                    "articles": case.expected_articles,
                    "must_include": case.must_include,
                    "reference_answer": case.reference_answer,
                },
                metadata={"tags": case.tags},
            )

    def run(
        self,
        cases: Sequence[EvalCase],
        evaluate: Evaluate,
        *,
        run_name: str,
        dataset_cases: Sequence[EvalCase],
        metadata: dict[str, str] | None = None,
    ) -> list[CaseOutcome]:
        """Play `cases` as one experiment run and return their outcomes, in the order given."""
        self.sync_dataset(dataset_cases)
        items = {item.id: item for item in self._client.get_dataset(DATASET_NAME).items}
        missing = [case.id for case in cases if case.id not in items]
        if missing:
            raise RuntimeError(f"Langfuse's dataset {DATASET_NAME!r} has no item for: {missing}")
        by_id = {case.id: case for case in cases}
        outcomes: dict[str, CaseOutcome] = {}
        latest: list[CaseOutcome] = []

        def task(*, item: Any, **_: Any) -> str:
            outcome = evaluate(by_id[item.id], self._callbacks())
            outcomes[item.id] = outcome
            latest[:] = [outcome]
            return _trace_output(outcome)

        def scores(**_: Any) -> list[dict[str, Any]]:
            # The task's output is now the agent's text, which says nothing about which case it
            # was. One item at a time (`max_concurrency=1`), so the task that just ran is it.
            return _evaluations(latest[0])

        self._client.run_experiment(
            name=EXPERIMENT_NAME,
            run_name=run_name,
            data=[items[case.id] for case in cases],
            task=task,
            evaluators=[scores],
            max_concurrency=1,
            metadata=metadata,
        )
        self._client.flush()
        absent = [case.id for case in cases if case.id not in outcomes]
        if absent:
            raise RuntimeError(f"the Langfuse experiment did not run these cases: {absent}")
        return [outcomes[case.id] for case in cases]


def _trace_output(outcome: CaseOutcome) -> str:
    """What the trace shows as the case's output (`experiment-item-task`): what the agent said, as
    the passenger read it. What it did is in the scores' comments and in the trace's own spans."""
    result = outcome.result
    if result.answer:
        return result.answer
    if result.error is not None:
        return f"(the case failed to run) {result.error}"
    return "(the agent said nothing)"


def _evaluations(outcome: CaseOutcome) -> list[dict[str, Any]]:
    """The case's scores, as the experiment runner takes them (`name`, `value`, `comment`)."""
    result = outcome.result
    found = [
        {
            "name": "action",
            "value": outcome.action_score,
            "comment": f"expected {outcome.expected_action.value}, got {result.action.value}"
            + (f"; the case failed to run: {result.error}" if result.error else ""),
        },
        {
            "name": "citation",
            "value": outcome.citation_score,
            "comment": f"expected articles {outcome.expected_articles}, cited {result.articles}",
        },
        {
            "name": "correctness",
            "value": outcome.correctness,
            "comment": outcome.judge_error or (outcome.scores.reasoning if outcome.scores else ""),
        },
    ]
    if outcome.faithfulness is not None:
        found.append(
            {
                "name": "faithfulness",
                "value": outcome.faithfulness,
                "comment": outcome.scores.reasoning if outcome.scores else "",
            }
        )
    return found


def build_mirror(settings: Settings) -> Mirror:
    """The mirror on the Langfuse project in `settings`; refuses to start without both keys."""
    tracing = build_tracing(settings)
    if not tracing.enabled:
        raise ValueError(
            "--langfuse needs the LANGFUSE_PUBLIC_KEY and LANGFUSE_SECRET_KEY environment variables"
        )
    return Mirror(tracing.client, tracing.callbacks)
