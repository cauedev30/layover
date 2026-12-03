from langchain_core.messages import (
    AIMessage,
    BaseMessage,
    HumanMessage,
    SystemMessage,
    ToolMessage,
)
from langgraph.graph.message import add_messages

from layover.agent.scripted import ScriptedChatModel, call, say


def _history(system_text: str, *turns: BaseMessage) -> list[BaseMessage]:
    return [SystemMessage(content=system_text), HumanMessage(content="Oi"), *turns]


def _model() -> ScriptedChatModel:
    return ScriptedChatModel(
        scripts={
            "LAY001": [
                call("lookup_booking", booking_code="LAY001"),
                say("Seu voo foi cancelado."),
            ],
            "LAY002": [say("Resposta do roteiro 2.")],
        },
        default=[say("Roteiro padrão.")],
    )


def test_steps_run_in_order_as_the_history_grows():
    model = _model()
    history = _history("Reserva LAY001")

    first = model.invoke(history)
    assert first.tool_calls[0]["name"] == "lookup_booking"
    assert first.tool_calls[0]["args"] == {"booking_code": "LAY001"}

    history += [first, ToolMessage(content="ok", tool_call_id=first.tool_calls[0]["id"])]
    second = model.invoke(history)

    assert second.content == "Seu voo foi cancelado."
    assert not second.tool_calls


def test_a_new_instance_with_the_same_history_gives_the_same_step_and_call_id():
    history = _history("Reserva LAY001")

    first_run = _model().invoke(history)
    second_run = _model().invoke(history)

    assert first_run.tool_calls[0]["id"] == second_run.tool_calls[0]["id"] == "call_0"
    assert first_run.tool_calls == second_run.tool_calls


def test_call_ids_include_the_position_when_a_message_has_several_calls():
    model = ScriptedChatModel(
        scripts={
            "LAY001": [
                AIMessage(
                    content="",
                    tool_calls=[
                        {"name": "a", "args": {}, "id": "x"},
                        {"name": "b", "args": {}, "id": "y"},
                    ],
                )
            ]
        },
    )

    reply = model.invoke(_history("Reserva LAY001"))

    assert [c["id"] for c in reply.tool_calls] == ["call_0_0", "call_0_1"]


def test_call_id_follows_the_step_not_the_instance():
    model = _model()
    history = _history(
        "Reserva LAY001",
        AIMessage(content="", tool_calls=[{"name": "t", "args": {}, "id": "call_0"}]),
        ToolMessage(content="ok", tool_call_id="call_0"),
    )

    assert model.invoke(history).content == "Seu voo foi cancelado."


def test_a_callable_step_sees_the_text_of_the_last_tool_result():
    def after_approval(last_tool_text: str) -> AIMessage:
        if "aprovado" in last_tool_text:
            return say("Reembolso aprovado.")
        return say("Reembolso negado.")

    model = ScriptedChatModel(
        scripts={"LAY001": [call("refund"), after_approval]},
    )
    base = [
        AIMessage(content="", tool_calls=[{"name": "refund", "args": {}, "id": "call_0"}]),
    ]

    approved = model.invoke(
        _history("LAY001", *base, ToolMessage(content="aprovado", tool_call_id="call_0"))
    )
    rejected = model.invoke(
        _history("LAY001", *base, ToolMessage(content="rejeitado", tool_call_id="call_0"))
    )

    assert approved.content == "Reembolso aprovado."
    assert rejected.content == "Reembolso negado."


def test_a_callable_step_gets_an_empty_string_when_there_is_no_tool_result():
    seen: list[str] = []

    def step(last_tool_text: str) -> AIMessage:
        seen.append(last_tool_text)
        return say("feito")

    ScriptedChatModel(scripts={"LAY001": [step]}).invoke(_history("LAY001"))

    assert seen == [""]


def test_an_unknown_booking_uses_the_default_script():
    reply = _model().invoke(_history("Reserva LAY999"))

    assert reply.content == "Roteiro padrão."


def test_each_booking_code_selects_its_own_script():
    reply = _model().invoke(_history("Reserva LAY002"))

    assert reply.content == "Resposta do roteiro 2."


def test_no_script_and_no_default_gives_the_end_of_demo_sentence():
    reply = ScriptedChatModel(scripts={}).invoke(_history("Reserva LAY999"))

    assert "roteiro" in reply.content.lower()
    assert not reply.tool_calls


def test_a_finished_script_gives_the_fixed_sentence_and_add_messages_keeps_every_copy():
    model = ScriptedChatModel(scripts={"LAY001": [say("Única.")]})
    history = _history("LAY001", AIMessage(content="Única."))

    first = model.invoke(history)
    history_after_first = add_messages(history, [first])
    second = model.invoke(history_after_first)
    history_after_second = add_messages(history_after_first, [second])

    assert first.content == second.content
    assert "roteiro" in first.content.lower()
    assert first.id != second.id
    assert len(history_after_second) == len(history) + 2


def test_the_script_s_own_messages_are_not_changed():
    scripted = say("Olá.")
    scripted_call = call("lookup_booking", booking_code="LAY001")
    model = ScriptedChatModel(scripts={"LAY001": [scripted_call, scripted]})

    first = model.invoke(_history("LAY001"))
    second = model.invoke(_history("LAY001", first))

    assert first is not scripted_call
    assert second is not scripted
    assert scripted.id is None
    assert scripted_call.id is None
    assert scripted_call.tool_calls[0]["id"] != "call_0"


def test_the_same_step_asked_twice_gives_distinct_message_ids():
    model = _model()
    history = _history("LAY999")

    first = model.invoke(history)
    second = model.invoke(history)

    assert first.id != second.id


def test_usage_metadata_is_present_with_zeros():
    reply = _model().invoke(_history("LAY001"))

    assert reply.usage_metadata == {"input_tokens": 0, "output_tokens": 0, "total_tokens": 0}


def test_bind_tools_returns_the_model_itself():
    model = _model()

    assert model.bind_tools([]) is model
