"""Checks that a deployed layover answers: the page, the API and the rewrites between them.

    python scripts/smoke.py https://layoverproject.vercel.app

It only reads: it opens no conversation, so it spends no token and leaves nothing in the database.
Standard library only. Exit code 0 when every check holds, 1 when one does not.
"""

import argparse
import json
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Callable

# The API's container sleeps when idle; waking took about 5 s (measured once, 2026-12-12).
TIMEOUT_SECONDS = 60
SCENARIOS = {"delay-5h", "cancelled", "withdrawal-24h", "delay-40min"}


def check_health(body: str) -> str | None:
    return None if _json(body) == {"status": "ok"} else f"unexpected answer: {body[:80]!r}"


def check_scenarios(body: str) -> str | None:
    data = _json(body)
    if not isinstance(data, list):
        return f"not a list of scenarios: {body[:80]!r}"
    found = {item.get("id") for item in data if isinstance(item, dict)}
    missing = sorted(SCENARIOS - found)
    return f"missing scenarios: {', '.join(missing)}" if missing else None


def check_page(body: str) -> str | None:
    """The page is the static export, and it must not point at a developer's machine."""
    if "<html" not in body:
        return f"not an HTML page: {body[:80]!r}"
    return "the page points at localhost" if "localhost:8000" in body else None


CHECKS: dict[str, Callable[[str], str | None]] = {
    "/health": check_health,
    "/api/scenarios": check_scenarios,
    "/": check_page,
    "/approvals": check_page,
}


def _json(body: str) -> object:
    try:
        return json.loads(body)
    except ValueError:
        return None


def fetch(url: str) -> str:
    with urllib.request.urlopen(url, timeout=TIMEOUT_SECONDS) as response:
        return response.read().decode("utf-8", errors="replace")


def run(base_url: str, get: Callable[[str], str] = fetch) -> list[str]:
    """Runs every check and returns what failed; one failure does not hide the next."""
    failures = []
    for path, check in CHECKS.items():
        started = time.perf_counter()
        try:
            problem = check(get(base_url.rstrip("/") + path))
        except (urllib.error.URLError, OSError) as exc:
            problem = f"{type(exc).__name__}: {exc}"
        elapsed = time.perf_counter() - started
        print(f"{'ok  ' if problem is None else 'FAIL'} {path} ({elapsed:.1f} s) {problem or ''}")
        if problem is not None:
            failures.append(f"{path}: {problem}")
    return failures


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("base_url", help="for example https://layoverproject.vercel.app")
    failures = run(parser.parse_args(argv).base_url)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
