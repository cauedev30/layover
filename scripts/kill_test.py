"""Kills the API container in the middle of an approval and checks that nothing was lost.

Needs the database and the API up (`docker compose up -d --wait --build db api`) and only the
standard library, so CI runs it with the runner's `python3`. With `--no-kill` the two Docker
commands are skipped, which runs the same flow against any API that is already listening (for
example a local `uvicorn`).
"""

import argparse
import json
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
HEALTH_TIMEOUT_SECONDS = 60


class CheckFailed(Exception):
    """A check of the flow did not hold; the message says what was expected and what came back."""


def mismatch_message(step: str, expected: object, got: object) -> str:
    return f"{step}: expected {expected!r}, got {got!r}"


def expect(step: str, expected: object, got: object) -> None:
    if expected != got:
        raise CheckFailed(mismatch_message(step, expected, got))


def executed_for(approvals: list[dict], conversation_id: str) -> list[dict]:
    """The requests of one conversation in a list of approvals."""
    return [a for a in approvals if a["conversation_id"] == conversation_id]


def parse_docker_time(value: str) -> datetime:
    """Docker's `StartedAt` (`2026-12-07T14:03:21.123456789Z`, nanoseconds) as an aware datetime.

    The fraction is cut to microseconds, which is all `datetime` holds and keeps the order.
    """
    match = re.fullmatch(r"(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(?:\.(\d+))?Z", value.strip())
    if match is None:
        raise CheckFailed(
            mismatch_message("Docker start time format", "YYYY-MM-DDTHH:MM:SS[.f]Z", value)
        )
    whole, fraction = match.groups()
    return datetime.fromisoformat(f"{whole}.{(fraction or '').ljust(6, '0')[:6]}+00:00")


def check_restarted(started_before: str, started_after: str) -> None:
    """The API only counts as restarted if its second start time is later than the first."""
    if parse_docker_time(started_after) <= parse_docker_time(started_before):
        raise CheckFailed(
            mismatch_message(
                "API start time after the restart", f"later than {started_before}", started_after
            )
        )


def last_agent_message(view: dict) -> str:
    """The text of the agent's last message in a conversation view ('' if it has not spoken)."""
    texts = [m["text"] for m in view["messages"] if m["role"] == "agent"]
    return texts[-1] if texts else ""


def call(
    base_url: str, method: str, path: str, body: dict | None = None
) -> tuple[int, dict | list]:
    """One HTTP call; returns (status, parsed JSON) and does not raise on 4xx or 5xx."""
    data = None if body is None else json.dumps(body).encode("utf-8")
    request = urllib.request.Request(
        base_url + path, data=data, method=method, headers={"Content-Type": "application/json"}
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return response.status, json.load(response)
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read() or "null")


def wait_for_health(base_url: str) -> None:
    deadline = time.monotonic() + HEALTH_TIMEOUT_SECONDS
    while time.monotonic() < deadline:
        try:
            if call(base_url, "GET", "/health")[0] == 200:
                return
        except (urllib.error.URLError, OSError):
            pass
        time.sleep(1)
    raise CheckFailed(f"/health did not answer 200 within {HEALTH_TIMEOUT_SECONDS} s")


def docker(*args: str) -> None:
    subprocess.run(["docker", "compose", *args], cwd=REPO_ROOT, check=True)


def api_started_at() -> str:
    """When the `api` container's current process started, as Docker reports it."""
    container = subprocess.run(
        ["docker", "compose", "ps", "-q", "api"],
        cwd=REPO_ROOT,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    if not container:
        raise CheckFailed(mismatch_message("the api container", "an id", container))
    return subprocess.run(
        ["docker", "inspect", "-f", "{{.State.StartedAt}}", container],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


def run(base_url: str, kill: bool) -> None:
    wait_for_health(base_url)
    print("1. the API is healthy")

    status, created = call(base_url, "POST", "/api/conversations", {"scenario_id": "delay-5h"})
    expect("create a conversation: HTTP status", 201, status)
    conversation_id = created["id"]
    # The first suggested line already asks for the money back, so it pauses the conversation: a
    # second line would be refused with a 409 while the refund waits for a human.
    first_line = created["suggested_messages"][0]
    status, view = call(
        base_url, "POST", f"/api/conversations/{conversation_id}/messages", {"text": first_line}
    )
    expect("send the first suggested line: HTTP status", 200, status)
    expect("status before the kill", "awaiting_approval", view["status"])
    request_id = view["pending_refund"]["request_id"]
    print(f"2. conversation {conversation_id} is waiting for a human to decide {request_id}")

    if kill:
        started_before = api_started_at()
        docker("kill", "api")
        docker("up", "-d", "--wait", "api")
        wait_for_health(base_url)
        started_after = api_started_at()
        check_restarted(started_before, started_after)
        print(
            "3. the API container was killed and started again "
            f"(started at {started_before}, then at {started_after})"
        )
    else:
        print("3. skipped (--no-kill): the API was not killed")

    status, after = call(base_url, "GET", f"/api/conversations/{conversation_id}")
    expect("get the conversation after the kill: HTTP status", 200, status)
    expect("status after the kill", "awaiting_approval", after["status"])
    expect("pending refund after the kill", view["pending_refund"], after["pending_refund"])
    expect("messages after the kill", view["messages"], after["messages"])
    print("4. the conversation is as it was: same pause, same refund, same messages")

    decision = {"decision": "approve", "note": "kill test"}
    for attempt in ("first", "second"):
        status, _ = call(base_url, "POST", f"/api/approvals/{request_id}/decision", decision)
        expect(f"{attempt} approval: HTTP status", 200, status)
    print("5. approved twice")

    status, final = call(base_url, "GET", f"/api/conversations/{conversation_id}")
    expect("get the conversation at the end: HTTP status", 200, status)
    expect("final status", "active", final["status"])
    confirmation = last_agent_message(final)
    paid = "foi aprovado e enviado para pagamento"
    if "reembolso" not in confirmation or paid not in confirmation:
        raise CheckFailed(
            mismatch_message("last agent message", "a text that confirms the refund", confirmation)
        )
    status, approvals = call(base_url, "GET", "/api/approvals?status=executed")
    expect("list executed approvals: HTTP status", 200, status)
    executed = executed_for(approvals, conversation_id)
    expect(
        "executed requests of this conversation",
        [request_id],
        [a["id"] for a in executed],
    )
    print("6. the refund was confirmed and paid exactly once")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--base-url", default="http://localhost:8000")
    parser.add_argument(
        "--no-kill", action="store_true", help="skip the Docker commands; run the flow only"
    )
    args = parser.parse_args()
    base_url = args.base_url.rstrip("/")
    try:
        run(base_url, kill=not args.no_kill)
    except CheckFailed as error:
        print(f"FAILED - {error}")
        return 1
    except subprocess.CalledProcessError as error:
        print(f"FAILED - command {error.cmd} exited with {error.returncode}")
        return 1
    if args.no_kill:
        print("OK - the flow works (the container was not killed)")
    else:
        print("OK - the conversation survived the death of the API container")
    return 0


if __name__ == "__main__":
    sys.exit(main())
