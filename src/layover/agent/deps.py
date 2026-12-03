from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from langchain_core.language_models import BaseChatModel

from layover.domain.models import Booking, Flight
from layover.domain.refunds import RefundLedger
from layover.rag.types import Retriever

Clock = Callable[[], datetime]


@dataclass(frozen=True)
class Deps:
    """Everything the graph's nodes need from outside; tests and the demo plug in their own."""

    model: BaseChatModel
    retriever: Retriever
    ledger: RefundLedger
    clock: Clock
    approval_limit_cents: int
    flights: Callable[[Booking, datetime], list[Flight]]
