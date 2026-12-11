"""The real dependencies of an eval run: the database, the real agent model and the real judge.

Built the way `layover.service.build_service` builds the service, minus what the evals do not need
(no checkpointer in PostgreSQL, no conversation store, no per-conversation tracing). The evals
always search the rules with the live embedder, whatever `LAYOVER_MODE` says.
"""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass

from langchain_core.language_models import BaseChatModel

from layover.agent.deps import Deps
from layover.agent.models import build_chat_model, build_judge_model
from layover.config import Mode, Settings
from layover.domain.refunds import InMemoryRefundLedger
from layover.domain.scenarios import alternative_flights
from layover.evals.cases import EVAL_NOW
from layover.rag.embeddings import build_embedder
from layover.rag.retriever import VectorRetriever
from layover.rag.store import RuleStore, require_rules_of
from layover.storage.db import create_pool


@dataclass(frozen=True)
class LiveRun:
    """What a run needs: the agent's dependencies (one fresh set per case) and the judge's model."""

    make_deps: Callable[[], Deps]
    judge_model: BaseChatModel


def require_live_settings(settings: Settings) -> None:
    """Fail early, before any connection, naming what is missing and never its value."""
    missing = []
    if settings.database_url is None or not settings.database_url.get_secret_value().strip():
        missing.append("DATABASE_URL")
    if settings.openai_api_key is None or not settings.openai_api_key.get_secret_value().strip():
        missing.append("OPENAI_API_KEY")
    if missing:
        raise ValueError(
            f"the evals run the real model and the rule search: set {' and '.join(missing)}"
        )


@contextmanager
def live_run(settings: Settings) -> Iterator[LiveRun]:
    """One connection pool for the whole run, closed at the end.

    Refuses to start when the stored rules were not embedded with OpenAI's embedder: every rule
    search would fail and the agent would answer without the rules. The fix is `bootstrap` with
    `LAYOVER_MODE=live`.
    """
    require_live_settings(settings)
    assert settings.database_url is not None  # require_live_settings checked it
    live = settings.model_copy(update={"mode": Mode.LIVE})
    pool = create_pool(settings.database_url.get_secret_value())
    try:
        store = RuleStore(pool)
        embedder = build_embedder(live)
        require_rules_of(store, embedder.name)
        retriever = VectorRetriever(store, embedder)
        model = build_chat_model(live)

        def make_deps() -> Deps:
            return Deps(
                model=model,
                retriever=retriever,
                ledger=InMemoryRefundLedger(),
                clock=lambda: EVAL_NOW,
                approval_limit_cents=live.refund_approval_limit_cents,
                flights=alternative_flights,
            )

        yield LiveRun(make_deps=make_deps, judge_model=build_judge_model(live))
    finally:
        pool.close()
