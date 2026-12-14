"""The evals' commands.

    python -m layover.evals run [--out results.json] [--cases evals/cases.yaml] [--only ID ...]
        [--langfuse]
    python -m layover.evals gate results.json [--thresholds evals/thresholds.json]
        [--cases evals/cases.yaml]

`run` plays the cases with the real agent and the real judge (it spends money: see
`docs/evals.md`), prints the report and writes `results.json`. `gate` reads that file and exits 1
when a minimum is not reached or the run is not a whole one.

Exit codes. `run`: 0 it finished (a bad score is not an exit code: that is the gate's job);
2 it refused to start (missing keys, a bad argument); 3 Langfuse failed (the results were written
first when any case had run); 4 OpenAI's credit ran out (the cases that finished were written);
1 anything else, with a traceback (the database, the network). `gate`: 0 passed, 1 failed, 2 the
file or the arguments could not be read.
"""

import argparse
import sys
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path

from layover.config import Settings, get_settings
from layover.evals.cases import DEFAULT_CASES_PATH, EvalCase, load_cases
from layover.evals.gate import DEFAULT_THRESHOLDS_PATH, check, check_complete, load_thresholds
from layover.evals.live import live_run, require_live_settings
from layover.evals.mirror import Mirror, build_mirror
from layover.evals.report import (
    CaseOutcome,
    read_results,
    summarize,
    to_markdown,
    write_results,
)
from layover.evals.run import CreditExhausted, MirrorFailed, run_cases

EXIT_REFUSED = 2
EXIT_MIRROR_FAILED = 3
EXIT_CREDIT_EXHAUSTED = 4


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m layover.evals",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    commands = parser.add_subparsers(dest="command", required=True)

    run = commands.add_parser("run", help="run the cases with the real agent and judge")
    run.add_argument("--out", type=Path, default=Path("results.json"))
    run.add_argument("--cases", type=Path, default=DEFAULT_CASES_PATH)
    run.add_argument("--only", nargs="+", metavar="ID", help="run only these case ids")
    run.add_argument("--langfuse", action="store_true", help="mirror the run in Langfuse")

    gate = commands.add_parser("gate", help="fail when results.json is below the minimums")
    gate.add_argument("results", type=Path)
    gate.add_argument("--thresholds", type=Path, default=DEFAULT_THRESHOLDS_PATH)
    gate.add_argument(
        "--cases", type=Path, default=DEFAULT_CASES_PATH, help="the set a whole run must cover"
    )
    return parser


def _select(cases: list[EvalCase], only: Sequence[str] | None) -> list[EvalCase]:
    if not only:
        return cases
    known = {case.id for case in cases}
    unknown = [case_id for case_id in only if case_id not in known]
    if unknown:
        raise ValueError(f"unknown case id(s): {', '.join(unknown)}")
    wanted = set(only)
    return [case for case in cases if case.id in wanted]


def _progress(done: int, total: int, outcome: CaseOutcome) -> None:
    flags = []
    if outcome.result.error is not None:
        flags.append("FAILED TO RUN")
    elif outcome.action_score == 0.0:
        flags.append("wrong action")
    if outcome.judge_error is not None:
        flags.append("judge failed")
    print(f"[{done}/{total}] {outcome.case_id} {' '.join(flags) or 'ok'}", file=sys.stderr)


def _run(args: argparse.Namespace, settings: Settings) -> int:
    all_cases = load_cases(args.cases)
    cases = _select(all_cases, args.only)
    # Refuse before anything connects or spends: the keys, then the mirror's keys.
    require_live_settings(settings)
    mirror: Mirror | None = build_mirror(settings) if args.langfuse else None
    run_name = "eval-" + datetime.now(UTC).strftime("%Y-%m-%dT%H-%M-%SZ")
    metadata = {
        "chat_model": settings.chat_model,
        "chat_reasoning_effort": settings.chat_reasoning_effort,
        "judge_reasoning_effort": settings.judge_reasoning_effort,
    }
    stopped: CreditExhausted | MirrorFailed | None = None
    with live_run(settings) as live:
        try:
            outcomes = run_cases(
                cases,
                live.make_deps,
                live.judge_model,
                mirror=mirror,
                run_name=run_name,
                dataset_cases=all_cases,
                metadata=metadata,
                progress=_progress,
            )
        except (CreditExhausted, MirrorFailed) as stop:
            outcomes, stopped = stop.outcomes, stop
    # The file first: it is what the gate reads and what a paid run leaves behind, whatever
    # happened to Langfuse or to the credit after the cases that finished.
    if outcomes:
        summary = summarize(outcomes, settings)
        write_results(args.out, summary, outcomes)
        print(to_markdown(summary, outcomes))
        print(f"Results written to {args.out}", file=sys.stderr)
    if isinstance(stopped, CreditExhausted):
        print(
            f"error: OpenAI's credit ran out after {len(outcomes)} of {len(cases)} cases; "
            + (
                "the cases that finished are in the results, but the run is partial and the gate "
                "will refuse it."
                if outcomes
                else "nothing was written."
            )
            + " Add credit (or wait for the monthly cap to reset) and run again.",
            file=sys.stderr,
        )
        return EXIT_CREDIT_EXHAUSTED
    if isinstance(stopped, MirrorFailed):
        cause = stopped.__cause__
        print(
            f"error: the Langfuse mirror failed ({type(cause).__name__}: {cause}); "
            + (
                f"the {len(outcomes)} of {len(cases)} cases that had run are in the results."
                if outcomes
                else "no case had run, so nothing was written."
            ),
            file=sys.stderr,
        )
        return EXIT_MIRROR_FAILED
    return 0


def _gate(args: argparse.Namespace) -> int:
    results = read_results(args.results)
    summary = results.summary
    violations = check_complete(results.outcomes, load_cases(args.cases))
    violations += check(summary, load_thresholds(args.thresholds))
    if violations:
        print("Gate failed:")
        for violation in violations:
            print(f"- {violation}")
        return 1
    print(
        f"Gate passed: action accuracy {summary.action_accuracy:.2f}, "
        f"citation accuracy {summary.citation_accuracy:.2f}, "
        f"correctness {summary.correctness_mean:.2f}."
    )
    return 0


def main(argv: Sequence[str] | None = None, settings: Settings | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        if args.command == "gate":
            return _gate(args)
        return _run(args, get_settings() if settings is None else settings)
    except (ValueError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_REFUSED


if __name__ == "__main__":
    sys.exit(main())
