from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from langchain_core.language_models import BaseChatModel

from layover.domain.models import Booking, Flight
from layover.domain.refunds import RefundLedger
from layover.rag.types import Retriever

Clock = Callable[[], datetime]


def _nothing() -> None:
    """The default of `Deps.on_quota_exhausted`: tests and the demo have no guard. The eval run
    puts its own in every `Deps` it makes (`layover.evals.run.CreditWatch`)."""


@dataclass(frozen=True)
class Deps:
    """Everything the graph's nodes need from outside; tests and the demo plug in their own."""

    model: BaseChatModel
    retriever: Retriever
    ledger: RefundLedger
    clock: Clock
    approval_limit_cents: int
    flights: Callable[[Booking, datetime], list[Flight]]
    # Called when OpenAI says the credit is over (`models.is_quota_exhausted`), so that whoever owns
    # the demo's limits can send new conversations to the scripted mode
    # (`LimitGuard.live_exhausted`), or the eval run can stop (`CreditWatch.mark`).
    on_quota_exhausted: Callable[[], None] = _nothing
