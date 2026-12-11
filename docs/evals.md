# Evals: measuring the agent

The eval set is a fixed list of passenger conversations, each with the outcome the agent must reach. Running the
agent over it gives a number for quality, so a change to a prompt, a tool or the model can be compared with the
last one, and CI can fail when the number drops.

This page grows with stage 8. Today it covers the case set and its checks (task 8.1); the sections for the
scores, the judge, the minimums and CI are stubs.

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
`build_case_booking(case)`, which builds the booking the way the runner (task 8.2) will.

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

_To be written in tasks 8.2 (deterministic scores) and 8.3 (the judge)._

## Calibration

_To be written in task 8.3._

## Minimums

_To be written in task 8.5._

## CI

_To be written in task 8.6._
