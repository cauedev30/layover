"""The pure helpers of `scripts/kill_test.py`; the script runs in CI against real containers."""

import importlib.util
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "kill_test.py"


@pytest.fixture(scope="module")
def kill_test():
    spec = importlib.util.spec_from_file_location("kill_test", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _approval(request_id: str, conversation_id: str) -> dict:
    return {"id": request_id, "conversation_id": conversation_id, "status": "EXECUTED"}


def test_executed_for_keeps_only_the_requests_of_this_conversation(kill_test) -> None:
    approvals = [_approval("r1", "c1"), _approval("r2", "c2"), _approval("r3", "c1")]

    assert [a["id"] for a in kill_test.executed_for(approvals, "c1")] == ["r1", "r3"]
    assert kill_test.executed_for(approvals, "c3") == []
    assert kill_test.executed_for([], "c1") == []


def test_mismatch_message_says_the_step_what_was_expected_and_what_came_back(kill_test) -> None:
    message = kill_test.mismatch_message("status after the kill", "awaiting_approval", "active")

    assert message == "status after the kill: expected 'awaiting_approval', got 'active'"


def test_expect_passes_silently_when_equal(kill_test) -> None:
    kill_test.expect("same", {"a": [1, 2]}, {"a": [1, 2]})


def test_expect_raises_with_the_mismatch_message_when_different(kill_test) -> None:
    with pytest.raises(kill_test.CheckFailed) as error:
        kill_test.expect("executed requests", 1, 2)

    assert str(error.value) == kill_test.mismatch_message("executed requests", 1, 2)


def test_last_agent_message_is_the_text_of_the_last_agent_turn(kill_test) -> None:
    view = {
        "messages": [
            {"role": "passenger", "text": "oi"},
            {"role": "agent", "text": "primeira"},
            {"role": "passenger", "text": "e agora?"},
            {"role": "agent", "text": "o seu reembolso foi aprovado e enviado para pagamento"},
        ]
    }

    assert (
        kill_test.last_agent_message(view)
        == "o seu reembolso foi aprovado e enviado para pagamento"
    )


def test_last_agent_message_is_empty_when_the_agent_has_not_spoken(kill_test) -> None:
    assert kill_test.last_agent_message({"messages": [{"role": "passenger", "text": "oi"}]}) == ""


def test_parse_docker_time_keeps_the_order_of_nanosecond_timestamps(kill_test) -> None:
    earlier = kill_test.parse_docker_time("2026-12-07T14:03:21.123456789Z")
    later = kill_test.parse_docker_time("2026-12-07T14:03:21.123457999Z")

    assert earlier.tzinfo is not None
    assert earlier < later


def test_parse_docker_time_accepts_a_time_without_a_fraction(kill_test) -> None:
    parsed = kill_test.parse_docker_time("2026-12-07T14:03:21Z")

    assert parsed < kill_test.parse_docker_time("2026-12-07T14:03:22.5Z")


def test_check_restarted_passes_when_the_second_start_is_later(kill_test) -> None:
    kill_test.check_restarted("2026-12-07T14:03:21.123456789Z", "2026-12-07T14:03:29.000000001Z")


def test_check_restarted_fails_when_the_start_time_is_the_same(kill_test) -> None:
    started = "2026-12-07T14:03:21.123456789Z"

    with pytest.raises(kill_test.CheckFailed, match="API start time"):
        kill_test.check_restarted(started, started)


def test_check_restarted_fails_when_the_second_start_is_earlier(kill_test) -> None:
    with pytest.raises(kill_test.CheckFailed, match="API start time"):
        kill_test.check_restarted("2026-12-07T14:03:29.0Z", "2026-12-07T14:03:21.0Z")
