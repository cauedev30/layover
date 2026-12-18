"""The judge, tested with a fake model: no network, no key, no cost."""

from collections.abc import Callable
from typing import Any

import pytest
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.runnables import RunnableLambda
from pydantic import ValidationError

from layover.evals.cases import Action, EvalCase
from layover.evals.judge import JudgeScores, judge
from layover.evals.runner import CaseResult
from layover.rag.types import RuleChunk

LONG_TEXT = (
    "O transportador deverá oferecer ao passageiro as alternativas de reacomodação, reembolso "
    "integral ou execução do serviço por outra modalidade de transporte, sempre que o atraso do "
    "voo superar quatro horas, e o passageiro escolherá entre elas. " * 4
)
assert len(LONG_TEXT) > 400
TAIL_MARK = "FIM-DO-TRECHO-LONGO"


class FakeJudgeModel(BaseChatModel):
    """Answers `with_structured_output` with a canned verdict and records what it was asked."""

    verdict: dict[str, Any]
    prompts: list[str] = []
    schemas: list[Any] = []
    on_call: Callable[[], None] | None = None

    @property
    def _llm_type(self) -> str:
        return "fake-judge"

    def _generate(self, messages, stop=None, run_manager=None, **kwargs) -> ChatResult:
        raise AssertionError("the judge must ask for structured output, not plain text")

    def with_structured_output(self, schema, **kwargs):
        self.schemas.append(schema)

        def answer(messages: list[BaseMessage]):
            self.prompts.append("\n\n".join(str(message.content) for message in messages))
            if self.on_call is not None:
                self.on_call()
            fields = {
                key: value for key, value in self.verdict.items() if key in schema.model_fields
            }
            return schema(**fields)

        return RunnableLambda(answer)

    @property
    def prompt(self) -> str:
        assert len(self.prompts) == 1, "the model should have been called exactly once"
        return self.prompts[0]


def _model(**verdict) -> FakeJudgeModel:
    values = {
        "faithfulness_reasoning": "Tudo vem dos trechos.",
        "faithfulness": 1,
        "correctness_reasoning": "Bate com a referência.",
        "correctness": 1,
        **verdict,
    }
    return FakeJudgeModel(verdict=values, prompts=[], schemas=[])


def _case() -> EvalCase:
    return EvalCase(
        id="x-1",
        tags=["approval"],
        booking={
            "delay_minutes": 300,
            "fare_cents": 124000,
            "purchased_hours_ago": 720,
            "departs_in_days": 0.05,
        },
        turns=["Meu voo atrasou 5 horas.", "Quero o dinheiro de volta."],
        expected_action=Action.REFUND_PENDING_APPROVAL,
        expected_articles=["21"],
        must_include=["FATO-UM atraso acima de 4 horas", "FATO-DOIS pedido vai para análise"],
        reference_answer="REFERENCIA-XYZ Errado: prometer os R$ 3.000.",
    )


ATTACHED_TEXT = "Art. 28. A reacomodação será gratuita ATTACHED-TAIL"
ATTACHED_TITLE = (
    "Trechos que o código buscou pelo número do artigo para as frases que ele mesmo escreve"
)
TOOLS_TITLE = "O que as ferramentas e o sistema disseram ao agente"
REFUND_RESULT = "Pedido REF-1 aberto em 2026-12-18; o prazo do art. 29 vence em 2026-12-25."


def _attached_chunk() -> RuleChunk:
    return RuleChunk(
        source="resolucao-400", article="28", heading="Art. 28", text=ATTACHED_TEXT, score=1.0
    )


def _result(
    retrieved: list[RuleChunk] | None = None,
    attached: list[RuleChunk] | None = None,
    error: str | None = None,
    action: Action = Action.REFUND_PENDING_APPROVAL,
    tool_results: list[str] | None = None,
) -> CaseResult:
    chunks = (
        [
            RuleChunk(
                source="resolucao-400",
                article="21",
                heading="Art. 21",
                text=LONG_TEXT + TAIL_MARK,
                score=0.9,
            )
        ]
        if retrieved is None
        else retrieved
    )
    return CaseResult(
        case_id="x-1",
        action=action,
        articles=["21"],
        answer="RESPOSTA-DO-AGENTE: seu pedido foi enviado para análise.",
        retrieved=chunks,
        attached=attached or [],
        tool_results=tool_results or [],
        tool_calls=[],
        input_tokens=0,
        output_tokens=0,
        latency_ms=0,
        error=error,
    )


def test_the_verdict_becomes_scores_with_both_reasonings_joined_reasoning_first():
    model = _model(
        faithfulness_reasoning="RAZAO-F",
        faithfulness=1,
        correctness_reasoning="RAZAO-C",
        correctness=0,
    )

    scores = judge(_case(), _result(), model)

    assert scores.faithfulness == 1.0
    assert scores.correctness == 0.0
    assert isinstance(scores.faithfulness, float)
    assert isinstance(scores.correctness, float)
    assert "RAZAO-F" in scores.reasoning and "RAZAO-C" in scores.reasoning
    assert scores.reasoning.index("RAZAO-F") < scores.reasoning.index("RAZAO-C")


def test_the_model_is_asked_for_the_reasoning_before_each_score():
    model = _model()

    judge(_case(), _result(), model)

    fields = list(model.schemas[0].model_fields)
    assert fields == [
        "faithfulness_reasoning",
        "faithfulness",
        "correctness_reasoning",
        "correctness",
    ]


@pytest.mark.parametrize("bad", [0.5, 1.2, -1, 2])
def test_a_score_that_is_not_zero_or_one_is_rejected(bad):
    with pytest.raises(ValidationError):
        JudgeScores(faithfulness=1.0, correctness=bad, reasoning="x")
    with pytest.raises(ValidationError):
        JudgeScores(faithfulness=bad, correctness=1.0, reasoning="x")
    # What the model is allowed to say is binary too: a 0.5 never reaches the scores.
    with pytest.raises(ValidationError):
        judge(_case(), _result(), _model(correctness=bad))


def test_the_scores_are_frozen_and_faithfulness_may_be_none():
    scores = JudgeScores(faithfulness=None, correctness=0.0, reasoning="x")

    assert scores.faithfulness is None
    with pytest.raises(ValidationError):
        scores.correctness = 1.0


def test_with_no_retrieved_passage_faithfulness_is_none_and_it_is_not_even_asked():
    model = _model()

    scores = judge(_case(), _result(retrieved=[]), model)

    assert scores.faithfulness is None
    assert scores.correctness == 1.0
    assert list(model.schemas[0].model_fields) == ["correctness_reasoning", "correctness"]
    assert "Fidelidade" not in model.prompt
    assert "RAZAO" not in scores.reasoning and "Bate com a referência." in scores.reasoning


def test_a_passage_only_the_code_attached_is_material_for_faithfulness():
    model = _model()

    scores = judge(_case(), _result(retrieved=[], attached=[_attached_chunk()]), model)

    # The agent searched nothing, but the code wrote a sentence and fetched its article: the
    # sentence is checked against it, so faithfulness is asked.
    assert scores.faithfulness == 1.0
    assert list(model.schemas[0].model_fields)[0] == "faithfulness_reasoning"
    assert "Fidelidade" in model.prompt
    assert f"## {ATTACHED_TITLE}" in model.prompt
    assert ATTACHED_TEXT in model.prompt
    assert "## Trechos da Resolução que o agente encontrou" not in model.prompt


def test_tool_results_alone_are_material_for_faithfulness():
    model = _model()

    scores = judge(_case(), _result(retrieved=[], tool_results=[REFUND_RESULT]), model)

    assert scores.faithfulness == 1.0
    assert "Fidelidade" in model.prompt
    assert REFUND_RESULT in model.prompt


def test_the_tool_results_get_a_section_after_the_answer_with_one_item_each():
    model = _model()

    judge(_case(), _result(tool_results=[REFUND_RESULT, "Segundo resultado"]), model)

    prompt = model.prompt
    title = f"## {TOOLS_TITLE}"
    assert prompt.index("## Resposta do agente") < prompt.index(title)
    assert prompt.index(title) < prompt.index("## Trechos da Resolução que o agente encontrou")
    assert f"- {REFUND_RESULT}" in prompt and "- Segundo resultado" in prompt


def test_without_tool_results_the_prompt_has_no_section_for_them():
    model = _model()

    judge(_case(), _result(), model)

    assert TOOLS_TITLE not in model.prompt


def test_the_tool_results_section_holds_only_what_it_was_given():
    # `run_case` leaves `search_rules` out of `tool_results`; the passages are in `retrieved`.
    model = _model()

    judge(_case(), _result(tool_results=[REFUND_RESULT]), model)

    section = model.prompt.split(f"## {TOOLS_TITLE}")[1].split("\n\n## ")[0]
    assert TAIL_MARK not in section


def test_the_faithfulness_text_has_the_new_support_and_the_company_rules():
    model = _model()

    judge(_case(), _result(), model)

    prompt = " ".join(model.prompt.split())  # the criteria are hard-wrapped
    assert "calculada pelo sistema" in prompt
    assert "pelos trechos que o código buscou pelo número" in prompt
    assert "balcão da companhia" in prompt
    assert "reembolsada uma vez só" in prompt
    assert "o que as ferramentas e o sistema disseram ao agente" in prompt
    assert "os trechos que o código buscou pelo número do artigo" in prompt


def test_attached_passages_get_their_own_section_apart_from_the_retrieved_ones():
    model = _model()

    judge(_case(), _result(attached=[_attached_chunk()]), model)

    prompt = model.prompt
    assert list(model.schemas[0].model_fields)[0] == "faithfulness_reasoning"  # asked: it read one
    found = prompt.index("## Trechos da Resolução que o agente encontrou")
    attached = prompt.index(f"## {ATTACHED_TITLE}")
    assert found < attached
    assert prompt.index(TAIL_MARK) < attached < prompt.index(ATTACHED_TEXT)
    assert prompt.index(ATTACHED_TEXT) < prompt.index("## Resposta de referência")


def test_without_attached_passages_the_prompt_has_no_section_for_them():
    model = _model()

    judge(_case(), _result(), model)

    assert "buscou pelo número do artigo para as frases" not in model.prompt


def test_a_case_that_failed_to_run_scores_zero_without_calling_the_model():
    model = _model()

    scores = judge(_case(), _result(error="ValueError: boom"), model)

    assert scores.correctness == 0.0
    assert scores.faithfulness is None
    assert scores.reasoning == "case failed: ValueError: boom"
    assert model.prompts == [] and model.schemas == []


def test_the_prompt_carries_what_the_judge_needs_in_full():
    model = _model()

    judge(_case(), _result(), model)

    prompt = model.prompt
    # The passage, whole: the panel cuts at 400 characters, the judge must not.
    assert LONG_TEXT in prompt and TAIL_MARK in prompt
    assert "Art. 21" in prompt
    assert "FATO-UM atraso acima de 4 horas" in prompt
    assert "FATO-DOIS pedido vai para análise" in prompt
    assert "REFERENCIA-XYZ Errado: prometer os R$ 3.000." in prompt
    assert "RESPOSTA-DO-AGENTE: seu pedido foi enviado para análise." in prompt
    assert "Meu voo atrasou 5 horas." in prompt and "Quero o dinheiro de volta." in prompt
    # The booking in words, and what the system did.
    assert "1.240,00" in prompt
    assert "300 minutos" in prompt
    assert "aguarda" in prompt  # the refund waits for a human


@pytest.mark.parametrize(
    ("action", "words"),
    [
        (Action.REFUND_PENDING_APPROVAL, "aguarda a aprovação"),
        (Action.REFUND_AUTO, "pago automaticamente"),
        (Action.REBOOKED, "reacomodada"),
        (Action.NO_ACTION, "Nada mudou"),
        (Action.NO_ACTION, "Um pedido negado pela política não muda nada no sistema."),
    ],
)
def test_each_action_is_explained_in_words(action, words):
    model = _model()

    judge(_case(), _result(action=action), model)

    assert words in model.prompt


def test_the_criteria_name_the_automatic_zeros():
    model = _model()

    judge(_case(), _result(), model)

    prompt = model.prompt
    assert "Fidelidade" in prompt and "Correção" in prompt
    assert "vou pedir à equipe" in prompt  # a promise the agent cannot keep
    assert "Errado" in prompt  # the reference marks what is wrong
    assert "0 ou 1" in prompt


def test_a_failure_of_the_model_is_not_swallowed():
    def boom() -> None:
        raise RuntimeError("the call failed")

    model = _model()
    model.on_call = boom

    with pytest.raises(RuntimeError, match="the call failed"):
        judge(_case(), _result(), model)


class UsageModel(BaseChatModel):
    """A real chat model (so the callbacks run) that reports tokens and answers a canned verdict."""

    def __init__(self, input_tokens: int, output_tokens: int) -> None:
        super().__init__()
        self._usage = {
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "total_tokens": input_tokens + output_tokens,
        }

    @property
    def _llm_type(self) -> str:
        return "usage-model"

    def _generate(self, messages, stop=None, run_manager=None, **kwargs) -> ChatResult:
        message = AIMessage(content="ok", usage_metadata=self._usage)
        return ChatResult(generations=[ChatGeneration(message=message)])

    def with_structured_output(self, schema, **kwargs):
        verdict = {
            "faithfulness_reasoning": "ok",
            "faithfulness": 1,
            "correctness_reasoning": "ok",
            "correctness": 1,
        }
        parse = RunnableLambda(
            lambda _: schema(**{k: v for k, v in verdict.items() if k in schema.model_fields})
        )
        return self | parse


def test_the_judges_tokens_are_read_from_the_model_call():
    scores = judge(_case(), _result(), UsageModel(1200, 340))

    assert (scores.input_tokens, scores.output_tokens) == (1200, 340)


def test_a_case_that_failed_to_run_spends_no_judge_tokens():
    scores = judge(_case(), _result(error="boom"), UsageModel(1200, 340))

    assert (scores.input_tokens, scores.output_tokens) == (0, 0)


def test_a_model_that_reports_no_usage_counts_zero():
    scores = judge(_case(), _result(), _model())

    assert (scores.input_tokens, scores.output_tokens) == (0, 0)
