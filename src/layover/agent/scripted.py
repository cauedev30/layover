"""A chat model that follows a script instead of calling an LLM.

It stands in for the real model in every test and in the keyless demo. The script and the step are
derived from the message history on every call, so a new instance (or a restarted process) given the
same history answers the same way.
"""

from collections.abc import Callable, Sequence
from copy import deepcopy
from typing import Annotated, Any

from langchain_core.callbacks import CallbackManagerForLLMRun
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, SystemMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from pydantic import SkipValidation

Step = AIMessage | Callable[[str], AIMessage]

SCRIPT_ENDED = "O roteiro desta demonstração terminou. Não tenho mais respostas preparadas."


def say(text: str) -> AIMessage:
    """A step that answers with plain text."""
    return AIMessage(content=text)


def call(tool: str, **args: Any) -> AIMessage:
    """A step that asks for one tool call; the call id is assigned when the step is generated."""
    return AIMessage(content="", tool_calls=[{"name": tool, "args": args, "id": "unassigned"}])


class ScriptedChatModel(BaseChatModel):
    """Answers with the next step of the script whose booking code appears in the system message.

    The step is the number of `AIMessage`s already in the history. A callable step receives the
    text of the last `ToolMessage` (`""` if none), so one script can react to a tool result.
    """

    scripts: Annotated[dict[str, list[Step]], SkipValidation]
    default: Annotated[list[Step] | None, SkipValidation] = None

    @property
    def _llm_type(self) -> str:
        return "scripted"

    def bind_tools(self, tools: Sequence[Any], **kwargs: Any) -> "ScriptedChatModel":
        return self

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        script = self._pick_script(messages)
        step_number = sum(isinstance(message, AIMessage) for message in messages)
        if script is None or step_number >= len(script):
            reply = AIMessage(content=SCRIPT_ENDED)
        else:
            step = script[step_number]
            reply = step(_last_tool_text(messages)) if callable(step) else step
            # Copy: `invoke` writes an id onto what it returns, and the script must stay untouched.
            reply = deepcopy(reply)
            for position, tool_call in enumerate(reply.tool_calls):
                suffix = f"_{position}" if len(reply.tool_calls) > 1 else ""
                tool_call["id"] = f"call_{step_number}{suffix}"
        reply.usage_metadata = {"input_tokens": 0, "output_tokens": 0, "total_tokens": 0}
        return ChatResult(generations=[ChatGeneration(message=reply)])

    def _pick_script(self, messages: list[BaseMessage]) -> list[Step] | None:
        system_text = " ".join(
            message.text for message in messages if isinstance(message, SystemMessage)
        )
        for booking_code, script in self.scripts.items():
            if booking_code in system_text:
                return script
        return self.default


def _last_tool_text(messages: list[BaseMessage]) -> str:
    for message in reversed(messages):
        if isinstance(message, ToolMessage):
            return message.text
    return ""
