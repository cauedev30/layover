"""One real conversation traced in Langfuse. It spends a few cents: run it with `-m live` only.

    python scripts/com_chaves.py uv run pytest -m live -k tracing -s -o faulthandler_timeout=60

Plays the whole `delay-5h` story with the real model and tracing on, flushes, and reads the session
back through Langfuse's public API (read-only). The conversation's id is printed, so the session
can be opened in Langfuse (Sessions, search for the id).
"""

import time
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from psycopg_pool import ConnectionPool

from layover.bootstrap import bootstrap
from layover.config import Mode, Settings
from layover.service import build_service

pytestmark = [pytest.mark.live, pytest.mark.integration]

# Langfuse ingests asynchronously: what was flushed is readable some seconds later.
READ_BACK_SECONDS = 60


def _observations(client: Any, session_id: str, since: datetime) -> list[Any]:
    found: list[Any] = []
    for page in client.iter_observation_pages(
        session_id=session_id,
        from_start_time=since,
        fields="core,basic,metadata,model,usage,trace_context",
    ):
        found.extend(page.data)
    return found


def _problems(observations: list[Any], session_id: str) -> list[str]:
    """What is still missing from the session, as readable sentences (empty when all is there)."""
    problems: list[str] = []
    names = {o.trace_name for o in observations if o.trace_name}
    traces = {o.trace_id for o in observations}
    if len(traces) < 2:
        problems.append(f"expected at least two traces (turn and resume), found {len(traces)}")
    for expected in ("turn", "resume"):
        if expected not in names:
            problems.append(f"no trace named {expected!r} (names: {sorted(names)})")
    if not any(o.session_id == session_id for o in observations):
        problems.append("no observation carries the conversation's id as its session")
    if not any(o.type.upper() == "TOOL" for o in observations):
        problems.append("no tool observation (the rule search)")
    resume_observations = [o for o in observations if o.trace_name == "resume"]
    if not any("approval_wait_seconds" in (o.metadata or {}) for o in resume_observations):
        problems.append("the resume trace does not carry approval_wait_seconds")
    cost = sum(o.total_cost or 0 for o in observations if o.type.upper() == "GENERATION")
    if not cost > 0:
        problems.append("the session has no cost (is gpt-6-luna priced in the Langfuse project?)")
    return problems


def test_a_whole_live_conversation_is_one_langfuse_session_with_cost(
    database_url: str, pool: ConnectionPool, delay_5h_story
) -> None:
    settings = Settings(_env_file=None, database_url=database_url, mode=Mode.LIVE)
    if settings.openai_api_key is None:
        pytest.skip("OPENAI_API_KEY is not set")
    if settings.langfuse_public_key is None or settings.langfuse_secret_key is None:
        pytest.skip("the LANGFUSE_* keys are not set")
    bootstrap(pool, settings)
    started = datetime.now(UTC) - timedelta(minutes=1)
    service = build_service(settings)
    try:
        conversation_id, paused = delay_5h_story.play_to_the_pause(service)
        print(f"langfuse session (the conversation's id): {conversation_id}")
        assert paused.pending_refund is not None
        final = delay_5h_story.approve(service, conversation_id, paused.pending_refund.request_id)
        assert final.status == "active"
    finally:
        service.close()  # flushes the traces still queued

    from langfuse import Langfuse

    client = Langfuse(
        public_key=settings.langfuse_public_key.get_secret_value(),
        secret_key=settings.langfuse_secret_key.get_secret_value(),
        base_url=settings.langfuse_base_url,
    )
    deadline = time.monotonic() + READ_BACK_SECONDS
    while True:
        observations = _observations(client, conversation_id, started)
        problems = _problems(observations, conversation_id)
        if not problems or time.monotonic() > deadline:
            break
        time.sleep(5)

    cost = sum(o.total_cost or 0 for o in observations if o.type.upper() == "GENERATION")
    print(f"langfuse read back: {len(observations)} observations, cost US$ {cost}")
    assert not problems, "\n".join(problems)
