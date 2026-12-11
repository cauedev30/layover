"""The graph's dependencies with the scripted model: no key, no database, no network.

Kept apart from `layover.agent.demo` on purpose: the demo imports the service and the PostgreSQL
pool, and the callers here (the demo, the diagram and the eval runner) must not pay for that import.
"""

from datetime import datetime

from layover.agent.deps import Deps
from layover.agent.scripted import ScriptedChatModel
from layover.agent.scripted import Step as ScriptStep
from layover.agent.scripts import SCENARIO_SCRIPTS
from layover.domain.refunds import InMemoryRefundLedger
from layover.domain.scenarios import alternative_flights
from layover.rag.static import SAMPLE_RULES, StaticRetriever
from layover.rag.types import Retriever


def scripted_deps(
    *,
    now: datetime,
    ledger: InMemoryRefundLedger,
    approval_limit_cents: int,
    scripts: dict[str, list[ScriptStep]] = SCENARIO_SCRIPTS,
    retriever: Retriever | None = None,
) -> Deps:
    """The graph's dependencies with no key, database or network: the scripted model, the fixed
    sample rules (unless `retriever` is given) and a clock stopped at `now`."""
    return Deps(
        model=ScriptedChatModel(scripts=scripts),
        retriever=StaticRetriever(SAMPLE_RULES) if retriever is None else retriever,
        ledger=ledger,
        clock=lambda: now,
        approval_limit_cents=approval_limit_cents,
        flights=alternative_flights,
    )
