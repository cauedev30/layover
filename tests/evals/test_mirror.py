"""The Langfuse mirror with a fake client: the right calls with the right names, offline."""

from types import SimpleNamespace
from typing import Any

import pytest
from langchain_core.callbacks import BaseCallbackHandler

from layover.config import Settings
from layover.evals import mirror as mirror_module
from layover.evals.cases import load_cases
from layover.evals.mirror import DATASET_NAME, Mirror, build_mirror
from layover.evals.run import evaluate_case, run_cases
from layover.observability.tracing import Tracing


class FakeLangfuse:
    """The few calls of `langfuse.Langfuse` the mirror makes; `run_experiment` plays the runner's
    part: the task per item, then the evaluators on its output."""

    def __init__(self, *, dataset_exists: bool = False) -> None:
        self.dataset_exists = dataset_exists
        self.calls: list[str] = []
        self.items: dict[str, SimpleNamespace] = {}
        self.item_writes: list[str] = []
        self.experiments: list[dict[str, Any]] = []
        self.scores: dict[str, list[dict[str, Any]]] = {}

    def create_dataset(self, **kwargs: Any) -> None:
        self.calls.append("create_dataset")
        self.dataset = kwargs
        if self.dataset_exists:
            raise RuntimeError("already exists")

    def create_dataset_item(self, **kwargs: Any) -> None:
        self.calls.append("create_dataset_item")
        self.item_writes.append(kwargs["id"])
        self.items[kwargs["id"]] = SimpleNamespace(
            id=kwargs["id"],
            input=kwargs["input"],
            expected_output=kwargs["expected_output"],
            metadata=kwargs["metadata"],
            dataset_name=kwargs["dataset_name"],
        )

    def get_dataset(self, name: str) -> SimpleNamespace:
        self.calls.append("get_dataset")
        assert name == DATASET_NAME
        return SimpleNamespace(items=list(self.items.values()))

    def run_experiment(self, **kwargs: Any) -> None:
        self.calls.append("run_experiment")
        self.experiments.append(kwargs)
        for item in kwargs["data"]:
            output = kwargs["task"](item=item)
            for evaluator in kwargs["evaluators"]:
                self.scores[item.id] = evaluator(
                    input=item.input,
                    output=output,
                    expected_output=item.expected_output,
                    metadata=item.metadata,
                )

    def flush(self) -> None:
        self.calls.append("flush")


def _mirror(client: FakeLangfuse, handlers: list[BaseCallbackHandler] | None = None) -> Mirror:
    return Mirror(client, lambda: [] if handlers is None else [handlers.pop(0)])


def _play(kit, mirror: Mirror, **kwargs: Any):
    return run_cases(
        [kit.approval, kit.no_action],
        kit.both_cases_deps(),
        kit.judge(),
        mirror=mirror,
        run_name="eval-2026-12-11T10-00-00Z",
        metadata={"chat_model": "openai:gpt-6-luna"},
        **kwargs,
    )


def test_every_case_becomes_an_item_with_the_case_id_as_its_id(kit):
    client = FakeLangfuse()
    every_case = load_cases()

    _play(kit, _mirror(client), dataset_cases=every_case)

    assert sorted(client.items) == sorted(case.id for case in every_case)
    assert len(client.items) == 28
    item = client.items[kit.approval_id]
    assert item.dataset_name == DATASET_NAME == "layover-evals"
    assert item.input["turns"] == kit.approval.turns
    assert item.expected_output["action"] == "REFUND_PENDING_APPROVAL"
    assert item.expected_output["articles"] == ["21"]
    assert item.metadata == {"tags": ["approval"]}


def test_running_again_writes_the_same_item_ids_and_no_new_ones(kit):
    client = FakeLangfuse()
    two = [kit.approval, kit.no_action]

    _play(kit, _mirror(client), dataset_cases=two)
    first = dict(client.items)
    client.item_writes.clear()
    _play(kit, _mirror(client), dataset_cases=two)

    assert client.items.keys() == first.keys()
    assert sorted(client.item_writes) == sorted(first)  # upserted by id, not created anew


def test_an_existing_dataset_does_not_stop_the_run(kit):
    client = FakeLangfuse(dataset_exists=True)

    outcomes = _play(kit, _mirror(client))

    assert len(outcomes) == 2
    assert client.calls.count("run_experiment") == 1


def test_the_run_is_one_named_experiment_played_one_case_at_a_time(kit):
    client = FakeLangfuse()

    _play(kit, _mirror(client))

    (experiment,) = client.experiments
    assert experiment["name"] == "layover-evals"
    assert experiment["run_name"] == "eval-2026-12-11T10-00-00Z"
    assert experiment["max_concurrency"] == 1
    assert experiment["metadata"] == {"chat_model": "openai:gpt-6-luna"}
    assert [item.id for item in experiment["data"]] == [kit.approval_id, kit.no_action_id]


def test_each_case_gets_its_scores_and_faithfulness_only_when_it_has_one(kit):
    client = FakeLangfuse()

    outcomes = _play(kit, _mirror(client))

    scores = client.scores[kit.approval_id]
    assert [score["name"] for score in scores] == [
        "action",
        "citation",
        "correctness",
        "faithfulness",
    ]
    assert {score["value"] for score in scores} == {1.0}
    # the second case searched for nothing, so it has no faithfulness to report
    assert outcomes[1].faithfulness is None
    assert [score["name"] for score in client.scores[kit.no_action_id]] == [
        "action",
        "citation",
        "correctness",
    ]


def test_a_judge_failure_is_a_zero_with_the_error_as_its_comment(kit):
    client = FakeLangfuse()

    run_cases(
        [kit.approval],
        kit.deps_in_turn(kit.approval_script()),
        kit.judge(fail_on=[1]),
        mirror=_mirror(client),
        run_name="r",
    )

    correctness = next(s for s in client.scores[kit.approval_id] if s["name"] == "correctness")
    assert correctness["value"] == 0.0
    assert "TimeoutError" in correctness["comment"]


def test_each_case_has_its_own_handler_and_the_run_is_flushed_at_the_end(kit):
    client = FakeLangfuse()
    first, second = BaseCallbackHandler(), BaseCallbackHandler()
    used: list[Any] = []
    make_deps = kit.both_cases_deps()
    judge = kit.judge()

    def evaluate(case, callbacks):
        used.append(callbacks)
        return evaluate_case(case, make_deps, judge, callbacks)

    _mirror(client, [first, second]).run(
        [kit.approval, kit.no_action],
        evaluate,
        run_name="r",
        dataset_cases=[kit.approval, kit.no_action],
    )

    assert used == [[first], [second]]
    assert client.calls[-1] == "flush"
    assert client.calls.index("flush") > client.calls.index("run_experiment")


def test_an_item_missing_from_the_dataset_is_an_error_before_anything_runs(kit):
    client = FakeLangfuse()
    client.create_dataset_item = lambda **_: None  # the server dropped the items

    with pytest.raises(RuntimeError, match="no item"):
        _play(kit, _mirror(client))

    assert client.experiments == []


def test_without_both_langfuse_keys_the_mirror_refuses_to_start():
    with pytest.raises(ValueError, match="LANGFUSE_PUBLIC_KEY"):
        build_mirror(Settings(_env_file=None, langfuse_public_key=None, langfuse_secret_key=None))


def test_with_the_keys_the_mirror_uses_the_tracing_client_and_handlers(kit, monkeypatch):
    client = FakeLangfuse()
    tracing = Tracing(client=client, handler_factory=BaseCallbackHandler)
    monkeypatch.setattr(mirror_module, "build_tracing", lambda settings: tracing)

    mirror = build_mirror(Settings(_env_file=None))

    _play(kit, mirror)
    assert client.experiments
