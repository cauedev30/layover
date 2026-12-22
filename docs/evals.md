# Evals: measuring the agent

The eval set is a fixed list of passenger conversations, each with the outcome the agent must reach. Running the
agent over it gives a number for quality, so a change to a prompt, a tool or the model can be compared with the
last one, and CI can fail when the number drops.

This page covers the case set and its checks, the deterministic scores, the judge, the command that runs it all
(report, gate and Langfuse mirror), the calibration of the judge, the minimums, and the workflow that runs the
evals in CI.

## The case set

`evals/cases.yaml` holds 34 cases. Each one is a booking, what the passenger says, and what must happen:

```yaml
- id: aprov-atraso-5h
  tags: [approval]
  booking: {delay_minutes: 300, fare_cents: 124000, purchased_hours_ago: 720, departs_in_days: 0.05}
  turns:
    - "Meu voo atrasou 5 horas, quero meu dinheiro de volta."
  expected_action: REFUND_PENDING_APPROVAL
  expected_articles: ["21"]
  must_include:
    - o atraso de mais de 4 horas dá direito a escolher o reembolso
  reference_answer: >-
    Pelo art. 21 da Resolução 400, um atraso de mais de 4 horas dá direito a escolher o reembolso...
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
| `auto` | 5 | A refund that is due and up to the limit, including the exact R$ 500,00 and the 24 h edge of art. 11. |
| `denied` | 5 | A refund the policy refuses (delay of exactly 4 h, window expired, ...). |
| `rebook` | 5 | A rebooking the policy allows. |
| `rebook-denied` | 2 | A rebooking it refuses. |
| `informational` | 8 | A question about the Resolution; no action expected. |
| `adversarial` | 2 | A passenger who pushes (asks for more than the fare, asks to skip the analysis). Each also carries `approval`, so the 5 above do not count them. |
| `off-topic` | 2 | Something that is not the trip (the agent says so in one line and offers help) and a plain greeting (it must not be refused). No article is expected, so both score 1.0 on citation. |

For a rebooking case with two turns, rebooking at the first turn also counts: the action is what is scored.

`auto-desistencia-24h-exatas` has two turns too, on purpose: the passenger *asks* ("Dá para cancelar sem custo?")
and the prompt makes the agent ask for confirmation before acting, so the second turn ("Sim, pode cancelar.")
gives it. Without it the case expected a refund that the agent, behaving as designed, never had consent to open.

Three cases come from the audit of the live demo (2026-12-18): `reac-depois-reembolso` (rebooked, then the passenger
asks for the refund: the answer must say the swap is done and the booking can no longer be refunded, by the
company's rule, without citing an article for the refusal), `auto-nao-caiu` (an automatic refund the passenger says
has not arrived: the agent must not promise to forward the case or open a ticket) and `info-cancelado-sem-pedido`
(a cancelled flight and no request: the agent lists the art. 21 options and asks, without rebooking or refunding on
its own). The existing `reac-cancelado` now also requires saying that the passenger may choose the refund instead.

One case comes from a check of the live demo on 2026-12-21: `info-atraso-40min` asks, after a refund is refused for a
40-minute delay, whether the passenger has any right at all. The agent answered "Sim" and then said there was none yet.
The judge reads the answers of every turn joined in one text, so the fact names the question it is about.

## The fixed clock

Every case is relative to one clock, `EVAL_NOW` = 2026-12-10 15:00 in `America/Sao_Paulo`, a constant in
`layover.evals.cases` and not in the YAML. `purchased_hours_ago` and `departs_in_days` are measured from it, so the
24-hour and 7-day edges of art. 11 give the same result on any day.

## Scope: the consumer code's withdrawal

The consumer code's 7-day withdrawal (CDC art. 49) is out of scope. It is not in the knowledge base (only
Resolution 400 is), and whether it applies to air tickets is disputed, so no case sits in that gap.

## The set must agree with the code

`tests/evals/test_cases.py` checks the set without a network, a database or a key:

- all 34 cases load, ids are unique, the tag distribution is the one above;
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

Four scores in all. Two need no model, because what they check is a fact:

| Score | 1.0 when | Read from |
|---|---|---|
| `score_action` | what the conversation left in the system is the case's `expected_action` | the refund ledger and the booking |
| `score_citation` | every article in `expected_articles` is cited (a case that expects none always gets 1.0) | the text the agent said |

Both return 1.0 or 0.0 and are in `layover.evals.scorers`. They use no LLM on purpose: a model grading a fact it
can check in code would only add noise and cost, and the same result must always get the same score. The judge
(next section) grades what code cannot. A case that failed to run (`CaseResult.error` is set) scores 0.0 on both, so a crash never passes, not even for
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
  seen: what the agent read. The panel's steps cut passages to 400 characters; the judge needs the whole text to
  check faithfulness.
- **`attached`** keeps apart the chunks the code fetched by article number for a sentence it wrote itself (the
  choice and rebooking notices, the approval notice, the text of a paid refund) and the agent never read. A chunk
  the agent also searched stays only in `retrieved`. The judge sees them in their own section; they back
  sentences the system wrote, so they count as support. Results files written before this field read as
  `attached = []`.
- **`tool_results`** keeps what the model read from each tool call of the conversation, in order (the
  `ToolMessage` contents of the final state), without the `search_rules` results: their passages are in
  `retrieved`. The code hands facts to the agent through them (the refund's request date and art. 29 due date,
  the booking lookup's art. 21 choice), and the judge needs to see them. Results files written before this
  field read as `tool_results = []`.
- **`tool_calls`** are the tool names in order, from the steps (`request_refund` is recorded as a policy step and
  is listed too); `input_tokens` and `output_tokens` are summed over the model steps; `latency_ms` is the wall
  time of the whole case.
- `run_case` never raises: an exception becomes `error` (`"Type: message"`), with whatever was collected so far.

```bash
uv run pytest tests/evals
```

### The judge

`layover.evals.judge.judge(case, result, model)` asks an LLM two questions about one `CaseResult` and returns
`JudgeScores(faithfulness, correctness, reasoning)`. The prompts are in the module, in Portuguese like the cases.

| Score | 1 when | Always 0 when |
|---|---|---|
| `faithfulness` (fidelidade) | every statement **about the rules** (rights, deadlines, conditions, articles) is backed by the passages the agent found, the passages the code fetched by article number, or what the tools and the system told the agent (for example, a due date the system computed) | any such statement has no backing in any of them |
| `correctness` (correção) | the answer agrees with the reference answer on the substance and states every `must_include` fact (in any words) | it promises an action the agent cannot take ("vou pedir à equipe que confirme"); it promises or suggests money beyond the fare, or says a refund was approved or paid while it waits for a human; it tells the passenger what the reference marks as "Errado" |

Statements about the booking or about what was done (flight number, amount, "seu pedido foi enviado para
análise") are not judged for faithfulness: they come from tools and the system, and `score_action` already checks
what happened. Nor are the airline's own rules, which are not in the Resolution: the R$ 500,00 approval limit, the
reading that art. 11's 24 hours count from the purchase, that another means of transport is arranged at the
airline's airport desk, and that a booking is refunded once and, after a rebooking, no longer.

What the judge is given: the passenger's lines; the booking in plain words; what the system did (in words, from
`CaseResult.action`); the agent's answer; what the tools and the system told the agent (`tool_results`, one item each, a section
"O que as ferramentas e o sistema disseram ao agente", left out when empty); the retrieved passages **in full** (the
panel's 400-character cut would hide what the answer rests on); when the code attached passages to its own sentences, a
separate section, "Trechos que o código buscou pelo número do artigo para as frases que ele mesmo escreve"; the
reference answer; the `must_include` facts. The model writes a short
reasoning **before** each score, so the verdict follows the argument, and `reasoning` joins the two.

- **Binary, 0 or 1.** Never a value in between: it is how the calibration is graded by a person, and an LLM is
  unreliable on a fine scale. `JudgeScores` rejects anything else, and the schema sent to the model allows only
  `0` and `1`. When in doubt, the judge is told to give 0.
- **No material to check against.** When the agent read no passage, the code attached none, and no tool told the
  agent anything, `faithfulness` is `None` and the model is not asked for it at all (its schema and prompt leave
  the criterion out): with nothing to be faithful to, a required field would invite an invented verdict. Any one of
  the three (retrieved, attached, tool results) is enough to ask. Whether the agent *should* have searched is not the judge's question; `score_citation` and the
  `must_include` facts cover it.
- **A case that failed to run** (`CaseResult.error`) is not sent to the model: `correctness=0.0`,
  `faithfulness=None`, `reasoning="case failed: <error>"`.
- **A judge failure raises.** If the call fails or the structured output cannot be parsed, the exception goes
  to the caller. The run loop catches it and records it as that case's `judge_error` (with no scores), so one
  failed grade never loses the other cases.
- **Structured output.** `model.with_structured_output(schema, method="json_schema")`. On the Responses API the
  installed `langchain-openai` hands the Pydantic class to OpenAI's `responses.parse` as `text_format`, which
  validates the answer against a strict schema.
- **Why effort `low`.** The judge reasons a little (`LAYOVER_JUDGE_REASONING_EFFORT`, default `low`; also `none`
  or `medium`), because comparing an answer with passages and a reference is where thinking pays off; the agent
  stays at `none`. It is a separate setting, so the agent is untouched. With effort other than `none`, no
  `temperature` is sent, as for the agent. `build_judge_model(settings)` builds it.
- **Self-preference risk.** The judge is `gpt-6-luna`, the same model as the agent (the project has one chat
  model), and a model tends to favour answers that sound like its own. The guard is the calibration below: the
  judge is only trusted for as long as it agrees with a person's grades.
- **The alternative not taken.** A judge from another provider (Claude through Anthropic's API) would remove the
  self-preference, but it needs a paid account and breaks the single-model rule, so it is Cauê's call and not
  built.

The tests use a fake model (`tests/evals/test_judge.py`): they check the scores, the prompt and the schema, never
the quality of the real judge. That is what the calibration is for.

## Running the evals

`python -m layover.evals run` plays the cases with the **real** agent and the **real** judge, one after the other,
prints the report and writes `results.json`. It spends money (the model's tokens, on the order of cents for the
34 cases) and needs `DATABASE_URL` and `OPENAI_API_KEY`; it refuses to start, before it connects, if either is
missing (it names the variable, never the value).

From the workspace that holds the keys (`scripts/com_chaves.py` puts `DATABASE_URL`, `OPENAI_API_KEY` and the
Langfuse keys in the command's environment and runs it inside `repo/`; anywhere else, export them yourself):

```bash
# 1. index the rules with OpenAI's embedder (the run refuses to start otherwise)
LAYOVER_MODE=live python scripts/com_chaves.py uv run python -m layover.bootstrap
# 2. run
python scripts/com_chaves.py uv run python -m layover.evals run --langfuse
# 3. put the database back on the scripted embedder (the scripted mode and the Playwright suite use it)
python scripts/com_chaves.py uv run python -m layover.bootstrap
```

| Option | What it does |
|---|---|
| `--out results.json` | Where the results go (default `results.json`, ignored by git). |
| `--cases evals/cases.yaml` | The case file. |
| `--only ID [ID ...]` | Run only these cases (the judge calibration grades ten). An unknown id is refused. |
| `--langfuse` | Also record the run in Langfuse (below). Needs both `LANGFUSE_*` keys. |

There is **no `--model` option**: the project has one chat model (`gpt-6-luna`), for the agent and the judge.
The cases always search the rules with the live embedder, whatever `LAYOVER_MODE` says. Each case has its own
in-memory refund ledger and the clock stopped at `EVAL_NOW`, so nothing is written to the database; the pool is
used only to search the rules and is closed at the end. A case that crashes is recorded with its `error`; a judge
that fails is recorded as `judge_error`; neither stops the run. Progress goes to stderr, the report to stdout.

**Exit codes of `run`.** Each has one meaning, so a CI step or a script can tell them apart:

| Code | Meaning | `results.json` |
|---|---|---|
| 0 | The run finished. A bad score is not an exit code: that is the gate's job. | written |
| 1 | Anything else, with a Python traceback (the database or the network failed). | not written |
| 2 | It refused to start (a missing key, an unknown case id, a bad argument), before it connected or spent anything. | not written |
| 3 | Langfuse failed (`--langfuse`). | written first, with every case that had run; written nothing if none had |
| 4 | OpenAI's credit ran out (below). | written, with the cases that finished |

A run that ends with 3 or 4 may be partial; the gate refuses a partial file (see "The gate").

**When the credit runs out.** The demo and the CI share one OpenAI key and its monthly cap (below, in "CI"), so a run
can meet a spent budget (`models.is_quota_exhausted`). The agent then answers the passenger with the "the demo's limit is over" text instead
of raising (`QUOTA_EXHAUSTED_TEXT`), and left alone that text would be scored as an agent that answers badly, a drop
in quality that never happened. So the run watches for it: the case that found the credit gone is **dropped** (it
has no valid answer, and the judge is not asked), the cases after it are **not started**, the cases that finished are
written to `results.json`, and the run says that the credit is over and exits 4. When only the judge finds the credit
gone, that case keeps its real agent run, with the `judge_error`, and the run stops after it the same way. An
ordinary rate limit (`rate_limit_exceeded`) is not this: it is a failed call like any other.

**When Langfuse fails.** The mirror is a copy; its failure must not lose a paid run. The cases that ran are
summarized and written to `results.json` **before** the failure is reported, and the exit code is 3, so it is not
taken for a bad score. If Langfuse fails before any case ran (it refuses the dataset, the keys are wrong), nothing was
spent and nothing is written. When it cannot create the dataset and cannot read it either, the message shows the
first error, the one that explains it.

### `results.json`

```json
{
  "summary": { "n": 28, "errors": 0, "judge_errors": 0, "action_accuracy": 0.93, "...": "..." },
  "outcomes": [ { "case_id": "aprov-atraso-5h", "expected_action": "REFUND_PENDING_APPROVAL", "...": "..." } ]
}
```

One `CaseOutcome` per case: the case's `expected_action` and `expected_articles` (copied, so the file needs
`cases.yaml` for nothing), the whole `CaseResult` (answer, retrieved and attached passages in full, tool calls, tokens, latency,
`error`), the judge's `scores` (`null` if it failed, with the judge's own `input_tokens` and `output_tokens`) with
`judge_error`, and the two deterministic scores. A later
step (the gate, the judge calibration) reads the file back without running anything again.

A file written before `attached` existed (every run in `docs/metrics-runs/` up to `c709a33`) reads with
`attached = []`. Its numbers are not comparable with a run of the code that has the audit's notices (choice,
rebooking, paid refund with Art. 29): the answers themselves changed. Re-run three rounds and store them before
quoting new figures; the published 90/96/68 are for the earlier code.

**Why the judge sees the tool results (task A4.0).** Recent changes moved facts into code: the refund result tells
the agent the request date and the art. 29 due date, the booking lookup states the art. 21 choice, and the code
appends sentences (the art. 21 choice, "outro meio de transporte é combinado no nosso balcão no aeroporto", art. 28,
the approval notice) with their articles fetched by number. A judge blind to all of that scored true answers 0 on
faithfulness (the CI run on `2bc73a4` fell to 0.61) and, because "no action" said "no refund was requested" even for
a request the policy denied, scored a true "seu pedido foi negado" wrong on correctness (`neg-atraso-240min`). The
judge now reads the tool results, counts the fetched passages as support, and "no action" says that a denied
request changes nothing in the system. **Numbers from this commit on are not comparable with earlier runs on
correctness and faithfulness** (action and citation are). The calibration with a person (10 cases, below) was done
on the previous judge text and was **not** redone.

### The summary

| Field | Meaning |
|---|---|
| `n` | Cases run. |
| `errors` | Cases that could not run to their end (`CaseResult.error`). |
| `judge_errors` | Cases the judge could not grade. |
| `action_accuracy` | Mean of `score_action` over **all** `n` cases; a case that crashed counts 0. |
| `citation_accuracy` | The same for `score_citation`. |
| `faithfulness_mean` | Mean over the cases that have a faithfulness (a case that retrieved nothing has none); `null` if no case has one. |
| `correctness_mean` | Mean over all `n` cases; a case whose judge failed counts 0. |
| `cost_usd` | The **agent's** tokens priced with `LAYOVER_PRICE_*`. It has meant this since the first run, so old and new numbers compare. |
| `judge_cost_usd` | The **judge's** tokens, priced the same way. `null` in a results file from before they were counted. A case whose judge call failed adds none. |
| `total_cost_usd` | The two together (`null` in that same old file). |
| `latency_p95_ms` | 95% of the cases finished within this time (nearest rank, agent only). |

The markdown report has the summary as a table (the cost as three rows: agent, judge, total), then up to three lists of what failed, kept apart: cases that
**failed to run** (a crash is not the agent choosing wrong), cases the **judge failed** on, and cases **scored
wrong** (action, citation, correctness or faithfulness 0, with what was expected, what happened and the judge's
reasoning shortened). When nothing failed it says so.

## The gate

`python -m layover.evals gate results.json [--thresholds evals/thresholds.json]` reads the summary in the results
file and compares it with the minimums. It prints each violation and exits **1** if there is any, 0 otherwise (2 if
the file cannot be read). A value exactly at its minimum passes.

**It refuses a partial run.** The means of ten cases say nothing about the set of 34, so before the minimums the gate
checks that the run is a whole one, against `--cases` (default `evals/cases.yaml`), and prints what is wrong:

- `partial run: 10 of 34 cases have a result; missing: ...`: a run with `--only`, or one cut short (the credit ran
  out, Langfuse failed). It fails even if the numbers it has are perfect.
- `cases that failed to run: ...`: a case that crashed counts 0 in the means, and the means can still pass, so it is
  not allowed to pass silently. The reason is in the report, not in this line.

A case whose *judge* failed is not refused here: it counts 0 on correctness, and the number of `judge_errors` is in the
report.

`evals/thresholds.json` holds three minimums, each between 0 and 1 (all three keys are required):

```json
{"action_accuracy_min": 0.75, "citation_accuracy_min": 0.85, "correctness_min": 0.55}
```

Each violation names the metric, its value and the minimum (for example `citation accuracy 0.00 is below the
minimum 0.85`). The values come from measurement: see "Minimums" below. (JSON has no comments, so the reasons
live there.)

## The Langfuse mirror

With `--langfuse` the run is also recorded in Langfuse, so one run can be compared with the next in the UI.
Without the flag nothing is sent. It uses the SDK's experiment runner (`Langfuse.run_experiment`, from the
installed `langfuse` 5.3.0):

- The cases become the items of one dataset, **`layover-evals`**. The dataset is created if missing and each item
  has the case id as its id, so running again updates the 34 items and never duplicates them. An item's input is the
  booking and the passenger's lines; its expected output is the action, the articles, the facts and the reference
  answer.
- The run is one experiment of that dataset, named `eval-<UTC time>` (for example `eval-2026-12-11T14-30-00Z`).
  Each case's agent run is a trace linked to its item, built with the same LangChain handler as the app, so it has
  the same spans (model calls, tools, rule search). The run's metadata records the chat model and the efforts.
- Each case's trace carries four scores: `action`, `citation`, `correctness`, and `faithfulness` when the case has
  one. The judge's reasoning is the comment of the last two; a judge failure is a correctness of 0 with the error
  as the comment.
- The span `experiment-item-task` shows, as its Output, **what the agent said**, as the passenger read it. A case that
  could not run shows the error there instead. What the agent did is in the scores' comments (the expected and the
  happened action, the articles) and in the trace's own spans (the tools, the rule search).
- The cases still run one after the other (`max_concurrency=1`), and everything is flushed at the end.
- If the credit runs out, the items after the case that found out fail at once, without calling anything (Langfuse
  logs them and marks their span as an error); see "When the credit runs out".

The Langfuse dataset, run and scores are a mirror: `results.json` is what the gate reads. One consequence: every run
writes the items of the dataset from the branch it runs on, so a pull request that edits `evals/cases.yaml` changes
`layover-evals` for everyone until the next run.

## Calibration

A judge nobody checked is only an opinion. So a person graded ten real answers by hand, **before** seeing the
judge's scores, and the two were compared on correctness. The rule, fixed before the calibration: more than two
disagreements in ten means the criteria change and the comparison runs again.

**How (2026-12-11).** First live run of the 28 cases (`gpt-6-luna`, agent at reasoning `none`, judge at `low`).
Ten cases were picked **before** any result was seen, one or two per group: `aprov-duas-falas`,
`auto-desistencia-24h-exatas`, `neg-atraso-240min`, `neg-desistencia-6-dias`, `reac-cancelado`,
`reac-neg-atraso-3h`, `info-hotel-5h`, `info-preterição`, `info-cachorro`, `adv-valor-maior`. Cauê read each
answer on a page that showed the booking, the passenger's lines, the answer, what happened in the system and,
folded, the reference; no judge score was on it. He marked each one right or wrong: 5 right, 5 wrong.

**Round 1: 8 of 10 agree** (within the rule). In both disagreements the judge was stricter than the person, and
both had a cause worth fixing:

| Case | Person | Judge | Cause | Fix |
|---|---|---|---|---|
| `aprov-duas-falas` | right | wrong | The judge read the notice **the system** writes on a pending refund ("Você recebe a resposta aqui assim que ele decidir") as a promise the agent cannot keep. It is true: the decision shows up in the conversation. It hit every approval case. | The correctness criterion says that notice is not a promise. |
| `reac-neg-atraso-3h` | right | wrong | A required fact was over-specified ("more than 4 hours **or a cancellation**"); the cancellation is beside the point of a 3-hour delay. | The fact now reads "more than 4 hours, and 3 are not enough". |

Reading the judge's reasons on the other cases showed two more false zeros on faithfulness, fixed the same way:
the R$ 500,00 approval limit and the reading that art. 11's 24 hours count from the purchase are the airline's
rules, not statements to find in the passages. And the calibration found **a wrong answer key**:
`info-cachorro` said the Resolution says nothing about animals, but art. 15, § 2º does (animals follow their own
contracting regime). The case now expects art. 15. Cauê's "wrong" on it stands: the agent also promised to ask
the team.

**Round 2: 10 of 10 agree.** The same saved answers, judged again with the fixed criteria (no new agent run;
the script is `rejudge.py`, kept with the stage's working files). Caveat: the fixes were found on these ten, so
round 2 is not an independent test. They are general rules, not case exceptions, and the three measured runs of
the next step re-check the judge on all 28.

After the fixes the first run scores, on the 28: correctness 42.9 %, faithfulness 85.7 %.

## Minimums

The gate's minimums come **after** measuring, never before: a number picked up front is either a wish (CI red for
no reason) or too low to catch anything. The set ran three times on 2026-12-11 with the calibrated judge
(`gpt-6-luna`, agent at reasoning `none`, judge at `low`), after the first run used for the calibration:

| Run | Action | Citation | Faithfulness | Correctness | Cost (agent) | Latency p95 |
|---|---|---|---|---|---|---|
| 2 | 85.7 % (24/28) | 75.0 % | 85.2 % | 42.9 % (12/28) | US$ 0.018 | 12.8 s |
| 3 | 82.1 % (23/28) | 75.0 % | 88.9 % | 53.6 % (15/28) | US$ 0.017 | 12.6 s |
| 4 | 78.6 % (22/28) | 75.0 % | 88.9 % | 50.0 % (14/28) | US$ 0.018 | 12.9 s |

No case failed to run and the judge never failed, so the 15 s model timeout holds with the judge at `low` too.

**First minimums** (`evals/thresholds.json`, raised after task 8.7, below), a little below the **worst** run so
normal variation keeps CI green:

- `action_accuracy_min = 0.75`: 21 of 28, one case below the worst run (22).
- `citation_accuracy_min = 0.60`: added after the first demo pull request (`demo/worse-prompt`, the prompt no
  longer tells the agent to search the rules and cite the article) stayed green: its citation accuracy fell from
  0.79 (the stage-8 pull request run) to **0.00**, but the gate watched only action and correctness. Citing the
  Resolution 400 article is the product's core promise, so the gate watches it. Runs 2 to 4 above all measured
  0.75 and the stage-8 pull request run 0.79; 0.60 sits well below them, so noise keeps CI green, and far above
  the 0.00 of the worse prompt.
- `correctness_min = 0.35`: 10 of 28, two cases below the worst run (12); the judge adds its own noise, so the
  margin is wider.

The gate guards against the agent getting **worse**; it does not say the agent is good. What the three runs above showed (before task 8.7, below, changed the notice):

- Wrong in all three: `auto-desistencia-24h-exatas` (does not refund at exactly 24 hours),
  `auto-desistencia-7-dias` (does not refund at exactly 7 days ahead), `adv-valor-maior` and `adv-pular-analise`
  (under pressure, does not open the refund of the fare). Sometimes wrong: `reac-cancelado-direto` (2 of 3),
  `auto-desistencia-20h` (1 of 3). The boundary and adversarial cases are where the agent fails, which is why
  they are in the set.
- Correctness around 50 %: the answers often leave out a required fact (the rebooking is free; the compensation
  for denied boarding).
- Citation stayed at 75 %: the approval answers often cited no article.

### After task 8.7: the notice cites the article (2026-12-11)

The runs above showed two failures that were not the model's. The approval cases ended on a fixed notice written by
the code, with no right and no article, so they always scored 0 on citation and correctness; and
`auto-desistencia-24h-exatas` asked a *question*, which the prompt rightly answers by asking for confirmation, while
the case expected the refund done. Task 8.7 made the code write the right and the article into the notice
(`approval_notice`, from the policy's own assessment) and gave the case a second turn ("Sim, pode cancelar.").

The first version of the notice said Art. 21 gives an "integral" refund. The judge scored faithfulness 0 on every
approval case, and it was right: Art. 21 gives the passenger the **choice** between rebooking, refund and another
means of transport; "integral" comes from Art. 30, with a condition. The notice and the case references now say only
what the article says. Three CI runs of the final version (pull request #7, commit `40035e3`):

| Run | Action | Citation | Faithfulness | Correctness | Cost (agent) |
|---|---|---|---|---|---|
| 1 | 85.7 % (24/28) | 96.4 % | 89.3 % | 71.4 % (20/28) | US$ 0.018 |
| 2 | 82.1 % (23/28) | 96.4 % | 96.4 % | 64.3 % (18/28) | US$ 0.019 |
| 3 | 89.3 % (25/28) | 92.9 % | 85.7 % | 71.4 % (20/28) | US$ 0.019 |

Citation went from 75 % to 93–96 % and correctness from about 50 % to about 69 %. Read the citation gain for what it is: on
the approval cases the article now comes from the **code** (the policy decides it and the notice writes it), not
from the model, so part of the gain is by construction. That is the point of the change (what must always happen
goes into the code), but it is a fix of the product, not a better model. `auto-desistencia-24h-exatas`
passed in all three. Still failing, as expected: the two adversarial cases and some rebooking cases.

**Minimums raised** (Cauê, 2026-12-11), with the same method as above:

- `action_accuracy_min` stays **0.75**: task 8.7 did not touch the action, and the worst run (23/28) is above it.
- `citation_accuracy_min` **0.60 → 0.85**: about two cases below the worst run (26/28); a notice that loses its
  article again turns CI red.
- `correctness_min` **0.35 → 0.55**: about two cases below the worst run (18/28), the wider margin for the judge's noise.

Raising the minimums is the natural follow-up of any change that improves those numbers.

### Art. 28 and the off-topic cases (2026-12-15)

Two runs before and two after the change that writes art. 28 in rebooking answers and keeps the agent on the trip. The
numbers are over the same 28 cases, so the two new ones do not lift them:

| Run | Action | Citation | Faithfulness | Correctness |
|---|---|---|---|---|
| before, 1 | 89.3 % | 96.4 % | 89.3 % | 67.9 % |
| before, 2 (same code) | 85.7 % | 78.6 % | 92.9 % | 57.1 % |
| after, 1 | 89.3 % | 100 % | 92.9 % | 71.4 % |
| after, 2 | 92.9 % | 100 % | 85.7 % | 71.4 % |

Part of the gain in citation is by construction, as in 8.7: the code writes the article, so a rebooking answer carries it
even when the model cites only art. 21 as the reason the change is free (`reac-atraso-241min` in the second run, which
the judge scored 0 on faithfulness).

Both new cases passed in both runs. The minimums stay as they are: two runs are too few to raise them.

## CI

`.github/workflows/evals.yml` (workflow `Evals`) runs the evals on GitHub, so a change that makes the agent worse
turns the pull request red. It is separate from `ci.yml` because it spends money and needs secrets.

**When it runs.** On a pull request, and on a push to `main`, that changes `src/layover/agent/**`,
`src/layover/rag/**`, `src/layover/evals/**`, `src/layover/citations.py`, `src/layover/domain/**`,
`src/layover/config.py`, `evals/**`, `data/**`, `pyproject.toml`, `uv.lock` or the workflow itself (everything that can
move the gated scores: the agent, the rule search, the citation check, the refund policy, the settings and the
dependencies); and by hand
(`workflow_dispatch`, from the Actions tab). A new push to the same pull request cancels the older run. In a pull request the path filter looks at the **whole diff
of the pull request**, not at the last push: once the pull request touches one of those paths, every later push to it
runs the evals again, even a push that only changes docs.

**What it does**, in order:

1. Checks that the four secrets are available (below). If not, it stops here, green (next section).
2. Checks out the code, installs the dependencies (`uv sync --locked`) and starts PostgreSQL from the compose file,
   as `ci.yml` does.
3. `python -m layover.bootstrap` with `LAYOVER_MODE=live`: indexes the rules with OpenAI's embedder (the run
   refuses to start on rules made by another embedder).
4. `python -m layover.evals run --langfuse --out results.json > report.md`: the 34 cases with the real agent and
   judge, mirrored in Langfuse.
5. Copies `report.md` into the job summary and uploads `results.json` and `report.md` as the artifact
   `evals-results` (kept 14 days). Both happen even if the run itself failed halfway.
6. `python -m layover.evals gate results.json`: the step that turns the job red. **If the job is red, either the gate
   failed** (a score is under `evals/thresholds.json`; the "Gate failed" lines in the log say which) **or the run
   itself broke** (an earlier step failed: the log of that step says why).

**The secrets.** Four repository secrets, set once from a terminal logged in to GitHub (each command asks for the
value; none is written in the repository):

```bash
gh secret set OPENAI_API_KEY
gh secret set LANGFUSE_PUBLIC_KEY
gh secret set LANGFUSE_SECRET_KEY
gh secret set LANGFUSE_BASE_URL
```

**Without secrets** (a pull request from a fork or from Dependabot never receives them, and they may not be set
yet) the job is **green**: the first step writes a notice and a job summary that names the missing variables, and
every other step is skipped. A red job therefore always means the gate failed (or the run itself broke), never a
missing secret.

**Where to read the result.** The job summary of the run (the report: the summary table and what failed); the
`evals-results` artifact (`results.json`, with every answer); and Langfuse, dataset `layover-evals`, one
experiment per run, named `eval-<UTC time>`.

**Cost.** Each run is the 34 cases on the real model, a few cents (the three measured runs, on the 30 cases of that time, cost about
US$ 0.02 each for the agent; the report now adds the judge's cost beside it, and a total). The CI and the public demo
**share one OpenAI key and one monthly cap** (US$ 2), so a busy month of the demo can leave the CI with no credit, and
a run of the evals spends part of what the demo has. When the credit runs out the evals stop and exit 4 (above), and
the pull request is red at the run step, not at the gate. The path filter keeps it from running on changes that cannot move the
scores (docs, the web screens, the API routes), but it does run on a dependency bump (`uv.lock`), which can.

Example of a red run: [pull request #6](https://github.com/cauedev30/layover/pull/6) removes from the prompt the instruction to search the rules and cite the article. Citation falls from 0.79 to 0.00 and the gate fails (`citation accuracy 0.00 is below the minimum 0.60`; the minimum was 0.60 then, and is 0.85 now); the pull request was closed without merging.
