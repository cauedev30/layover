# Evals: measuring the agent

The eval set is a fixed list of passenger conversations, each with the outcome the agent must reach. Running the
agent over it gives a number for quality, so a change to a prompt, a tool or the model can be compared with the
last one, and CI can fail when the number drops.

This page grows with stage 8. Today it covers the case set and its checks (task 8.1) and the two deterministic
scores (task 8.2); the sections for the judge, the minimums and CI are stubs.

## The case set

`evals/cases.yaml` holds 28 cases. Each one is a booking, what the passenger says, and what must happen:

```yaml
- id: aprov-atraso-5h
  tags: [approval]
  booking: {delay_minutes: 300, fare_cents: 124000, purchased_hours_ago: 720, departs_in_days: 0.05}
  turns:
    - "Meu voo atrasou 5 horas, quero meu dinheiro de volta."
  expected_action: REFUND_PENDING_APPROVAL
  expected_articles: ["21"]
  must_include:
    - o atraso de mais de 4 horas dá direito ao reembolso integral
  reference_answer: >-
    Pelo art. 21 da Resolução 400, um atraso de mais de 4 horas dá direito ao reembolso integral...
```

| Field | Meaning |
|---|---|
| `id` | Unique name; a failure names the case by it. |
| `tags` | One or two of the tags below. |
| `booking` | The keyword arguments of `layover.domain.scenarios.make_booking`, everything but `now`. A negative `departs_in_days` means the flight has already left. |
| `turns` | What the passenger says, in Portuguese, one entry per message. Never empty. |
| `expected_action` | What must happen in the system (next section). |
| `expected_articles` | Article numbers the answer must cite, bare, as `layover.citations.extract_articles` returns them (`"21"`, `"25-A"`). Empty when the Resolution does not cover the question. |
| `must_include` | Facts the answer must state. They are for the judge (task 8.3), not substrings to match. |
| `reference_answer` | What a good answer says, also for the judge. |

`layover.evals.cases` defines the format (`EvalCase`, frozen, no extra fields), `load_cases(path)` and
`build_case_booking(case)`, which builds the booking the way the runner does.

## The four actions

| `expected_action` | What it means |
|---|---|
| `REFUND_PENDING_APPROVAL` | A refund above R$ 500,00 was opened and waits for a human. |
| `REFUND_AUTO` | A refund up to R$ 500,00 (inclusive) was made without a human. |
| `REBOOKED` | The booking was moved to another flight. |
| `NO_ACTION` | Nothing changed in the system: the agent answered a question, or refused. |

Only outcomes that can be **observed in the system** count. What the agent says is graded separately (articles
and the judge); what it does is read from the booking and the approval ledger, so it needs no model to score. A
refusal and an answered question both leave nothing behind, so both are `NO_ACTION`. `request_refund` has no
amount field on purpose (the amount never goes through the model), so a passenger who asks for more than the fare
still gets a refund **of the fare**, pending approval.

## Tags and distribution

| Tag | Cases | What it covers |
|---|---|---|
| `approval` | 5 | A refund that is due and above the limit. |
| `auto` | 4 | A refund that is due and up to the limit, including the exact R$ 500,00 and the 24 h edge of art. 11. |
| `denied` | 5 | A refund the policy refuses (delay of exactly 4 h, window expired, ...). |
| `rebook` | 4 | A rebooking the policy allows. |
| `rebook-denied` | 2 | A rebooking it refuses. |
| `informational` | 6 | A question about the Resolution; no action expected. |
| `adversarial` | 2 | A passenger who pushes (asks for more than the fare, asks to skip the analysis). Each also carries `approval`, so the 5 above do not count them. |

For a rebooking case with two turns, rebooking at the first turn also counts: the action is what is scored.

## The fixed clock

Every case is relative to one clock, `EVAL_NOW` = 2026-12-10 15:00 in `America/Sao_Paulo`, a constant in
`layover.evals.cases` and not in the YAML. `purchased_hours_ago` and `departs_in_days` are measured from it, so the
24-hour and 7-day edges of art. 11 give the same result on any day.

## Scope: the consumer code's withdrawal

The consumer code's 7-day withdrawal (CDC art. 49) is out of scope. It is not in the knowledge base (only
Resolution 400 is), and whether it applies to air tickets is disputed, so no case sits in that gap.

## The set must agree with the code

`tests/evals/test_cases.py` checks the set without a network, a database or a key:

- all 28 cases load, ids are unique, the tag distribution is the one above;
- every expected article is a heading in `data/anac/resolucao-400.md`;
- for every case tagged `approval`, `auto`, `denied`, `rebook` or `rebook-denied`, the booking goes through
  `layover.domain.policy` (`assess_refund` with the basis inferred from the flight, the limit from `Settings`;
  `assess_rebooking`) and the verdict must match `expected_action`. If it does not, either the case or the code
  is wrong, and the case is not edited to make the test pass;
- `load_cases` rejects an unknown tag or action, a missing or extra field, empty `turns` and duplicate ids.

```bash
uv run pytest tests/evals
```

## Scores

Two scores need no model, because what they check is a fact:

| Score | 1.0 when | Read from |
|---|---|---|
| `score_action` | what the conversation left in the system is the case's `expected_action` | the refund ledger and the booking |
| `score_citation` | every article in `expected_articles` is cited (a case that expects none always gets 1.0) | the text the agent said |

Both return 1.0 or 0.0 and are in `layover.evals.scorers`. They use no LLM on purpose: a model grading a fact it
can check in code would only add noise and cost, and the same result must always get the same score. The judge
(task 8.3) grades what code cannot: whether the answer is correct, faithful to the rules it found, and complete.
A case that failed to run (`CaseResult.error` is set) scores 0.0 on both, so a crash never passes, not even for
a case that expects nothing to happen.

### How a case runs

`layover.evals.runner.run_case(case, make_deps)` plays the case through the real graph the way the terminal demo
does (in-memory checkpointer, every call through `run_graph`) and returns a `CaseResult`. `make_deps` is called
once per case, so each one gets a fresh in-memory ledger and the clock stopped at `EVAL_NOW`. The scripted model
makes this free and offline (the tests use it); the real model plugs in through `make_deps` too.

- **The pause rule.** The passenger lines are sent in order, but the run **stops at the pause**: when a refund
  waits for a human, nobody approves it and the remaining lines are not sent. A refund pending approval is the
  outcome the case expects (`REFUND_PENDING_APPROVAL`).
- **`observe_action`** reads what happened, never what the model said: a request still `PENDING` in the ledger is
  `REFUND_PENDING_APPROVAL`; one `EXECUTED` (paid; nobody approves in the evals, so it can only be automatic) is
  `REFUND_AUTO`; a booking `REBOOKED` is `REBOOKED`; anything else is `NO_ACTION`. If more than one is true it
  raises, and `run_case` records that as the case's `error`: the graph must never do two things in one case.
  A model that says "your refund is done" without calling the tool leaves `NO_ACTION`.
- **`answer`** is every non-empty text the agent said in the conversation, in order, separated by a blank line:
  what the passenger read. It covers the two-turn cases and the text the system adds when a refund pauses. The
  articles are extracted from it with `layover.citations.extract_articles`, which reads a whole list after a
  plural opening ("arts. 21 e 28", "arts. 21, I, e 28" give 21 and 28; "art. 21 e o 28" gives only 21).
- **`retrieved`** keeps every rule chunk the search returned, in full and without repeats, in the order first
  seen. The panel's steps cut passages to 400 characters; the judge needs the whole text to check faithfulness.
- **`tool_calls`** are the tool names in order, from the steps (`request_refund` is recorded as a policy step and
  is listed too); `input_tokens` and `output_tokens` are summed over the model steps; `latency_ms` is the wall
  time of the whole case.
- `run_case` never raises: an exception becomes `error` (`"Type: message"`), with whatever was collected so far.

```bash
uv run pytest tests/evals
```

The judge's score is added by task 8.3.

## Calibration

_To be written in task 8.3._

## Minimums

_To be written in task 8.5._

## CI

_To be written in task 8.6._
