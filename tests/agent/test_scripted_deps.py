import subprocess
import sys
from datetime import UTC, datetime

from layover.agent.scripted import ScriptedChatModel
from layover.agent.scripted_deps import scripted_deps
from layover.domain.refunds import InMemoryRefundLedger
from layover.rag.static import StaticRetriever

NOW = datetime(2026, 12, 10, 15, 0, tzinfo=UTC)


def test_importing_the_module_loads_neither_the_service_nor_the_database_driver():
    code = (
        "import sys\n"
        "import layover.agent.scripted_deps\n"
        "watched = ('layover.service', 'layover.agent.demo', 'psycopg')\n"
        "loaded = [name for name in watched if name in sys.modules]\n"
        "print(','.join(loaded))\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=True
    )
    assert result.stdout.strip() == ""


def test_the_deps_use_the_scripted_model_the_sample_rules_and_a_stopped_clock():
    ledger = InMemoryRefundLedger()

    deps = scripted_deps(now=NOW, ledger=ledger, approval_limit_cents=50_000)

    assert isinstance(deps.model, ScriptedChatModel)
    assert isinstance(deps.retriever, StaticRetriever)
    assert deps.ledger is ledger
    assert deps.clock() == NOW
    assert deps.approval_limit_cents == 50_000


def test_a_given_retriever_replaces_the_sample_rules():
    retriever = StaticRetriever([])

    deps = scripted_deps(
        now=NOW, ledger=InMemoryRefundLedger(), approval_limit_cents=0, retriever=retriever
    )

    assert deps.retriever is retriever
