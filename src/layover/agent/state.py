import operator
from typing import Annotated, TypedDict

from langgraph.graph.message import add_messages


def add_usage(left: dict[str, int], right: dict[str, int]) -> dict[str, int]:
    """Reducer for `AgentState.usage`: sums each counter; either side may be empty."""
    merged = dict(left)
    for key, value in right.items():
        merged[key] = merged.get(key, 0) + value
    return merged


class AgentState(TypedDict):
    """What flows through the graph; the checkpoint holds only simple types.

    Keys that no node has written are absent, so read the optional ones with `.get`.

    - `booking`: the booking as `Booking.model_dump(mode="json")`.
    - `pending_refund`: `request_id`, `tool_call_id`, `amount_cents`, `requires_approval` and
      `requested_at` (ISO, when the request was opened); None when no refund is waiting.
    - `rebooking_options`: the alternative flights as `Flight.model_dump(mode="json")`.
    - `usage`: `input_tokens`, `output_tokens` and `model_ms`, summed across model calls.
    - `steps`: what each node did, as `Step.model_dump(mode="json")` dicts (`layover.agent.steps`).
      Nodes only append; a conversation made before steps existed has none.
    """

    messages: Annotated[list, add_messages]
    booking: dict
    pending_refund: dict | None
    rebooking_options: list[dict]
    usage: Annotated[dict, add_usage]
    steps: Annotated[list[dict], operator.add]
