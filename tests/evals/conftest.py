"""What the run, mirror and main tests share: a scripted agent and a fake judge (the `kit`)."""

from collections.abc import Callable
from typing import Any

import pytest
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.outputs import ChatResult
from langchain_core.runnables import RunnableLambda

from layover.agent.deps import Deps
from layover.agent.scripted import Step, call, say
from layover.agent.scripted_deps import scripted_deps
from layover.config import Settings
from layover.domain.refunds import InMemoryRefundLedger
from layover.evals.cases import EVAL_NOW, EvalCase, build_case_booking, load_cases

LIMIT_CENTS = Settings.model_fields["refund_approval_limit_cents"].default


class FakeJudge(BaseChatModel):
    """Grades everything 1, or raises on the call numbers in `fail_on` (counted from 1)."""

    fail_on: list[int] = []
    fail_with: Any = None  # the exception to raise there; a timeout when left out
    calls: list[int] = []

    @property
    def _llm_type(self) -> str:
        return "fake-judge"

    def _generate(self, messages, stop=None, run_manager=None, **kwargs) -> ChatResult:
        raise AssertionError("the judge must ask for structured output")

    def with_structured_output(self, schema, **kwargs):
        def answer(messages: list[BaseMessage]) -> Any:
            self.calls.append(len(self.calls) + 1)
            if self.calls[-1] in self.fail_on:
                raise self.fail_with or TimeoutError("the judge timed out")
            fields = {
                "faithfulness_reasoning": "ok",
                "faithfulness": 1,
                "correctness_reasoning": "ok",
                "correctness": 1,
            }
            return schema(**{k: v for k, v in fields.items() if k in schema.model_fields})

        return RunnableLambda(answer)


class Kit:
    """Two real cases with a script each, and the pieces to run them offline."""

    approval_id = "aprov-atraso-5h"  # REFUND_PENDING_APPROVAL, cites art. 21
    no_action_id = "neg-atraso-240min"  # NO_ACTION, expects art. 21

    def __init__(self) -> None:
        self.cases: dict[str, EvalCase] = {case.id: case for case in load_cases()}
        # every case's booking has this code, and the scripted model picks its script by it
        self.code = build_case_booking(self.cases[self.approval_id]).code

    @property
    def approval(self) -> EvalCase:
        return self.cases[self.approval_id]

    @property
    def no_action(self) -> EvalCase:
        return self.cases[self.no_action_id]

    def approval_script(self) -> list[Step]:
        return [
            call("search_rules", query="atraso de voo superior a quatro horas reembolso"),
            AIMessage(
                content="Segundo o art. 21 da Resolução 400, você pode escolher o reembolso.",
                tool_calls=[
                    {
                        "name": "request_refund",
                        "args": {
                            "booking_code": self.code,
                            "basis": "DELAY",
                            "justification": "Atraso de mais de quatro horas.",
                        },
                        "id": "unassigned",
                    }
                ],
            ),
        ]

    def no_action_script(self) -> list[Step]:
        return [say("Com atraso de exatamente quatro horas, o art. 21 não se aplica (Res. 400).")]

    def deps_in_turn(self, *scripts: list[Step]) -> Callable[[], Deps]:
        """`make_deps` whose n-th call gets the n-th script (the loop calls it once per case)."""
        remaining = list(scripts)

        def make_deps() -> Deps:
            return scripted_deps(
                now=EVAL_NOW,
                ledger=InMemoryRefundLedger(),
                approval_limit_cents=LIMIT_CENTS,
                scripts={self.code: remaining.pop(0)},
            )

        return make_deps

    def both_cases_deps(self) -> Callable[[], Deps]:
        return self.deps_in_turn(self.approval_script(), self.no_action_script())

    @staticmethod
    def judge(*, fail_on: list[int] | None = None, fail_with: Exception | None = None) -> FakeJudge:
        return FakeJudge(fail_on=fail_on or [], fail_with=fail_with, calls=[])

    @staticmethod
    def credit_gone_script(error: Exception) -> list[Step]:
        """The agent's first model call finds the account without credit (OpenAI's 429)."""

        def refuse(_: str) -> AIMessage:
            raise error

        return [refuse]


@pytest.fixture
def kit() -> Kit:
    return Kit()
