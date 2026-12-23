# Architecture

layover is an agent for a fictional airline ("Layover Linhas Aéreas"). It answers passengers based on
ANAC Resolution 400, rebooks on its own, and waits for a human to approve refunds above a limit.

The web UI and the API are deployed together to Vercel, at one address (see `infra/README.md`). Both also run
locally: the terminal demo (no Docker, database or network) and the HTTP API on a PostgreSQL (see
[running.md](running.md)). The rules are loaded into
the database by `python -m layover.bootstrap` and searched with `python -m layover.rag.retriever`; the
API's agent reads them from there. The demo still uses the fixed sample rules.

## System overview

```
Passenger ──► web (Next.js) ──► API (FastAPI) ──► LangGraph graph ──► OpenAI
Agent     ──► web /approvals ─┘        │                 │
(human)                                │                 ├─► tools ─► fictional data (bookings, flights)
                                       │                 └─► rules search ─► pgvector
                                       ▼
                        PostgreSQL (Neon): checkpoints, rule excerpts, refund requests
                                       │
                             Langfuse Cloud: one session per conversation, cost and latency
```

## Pieces

| Piece | Responsibility | Depends on |
|---|---|---|
| `domain` | Bookings, flights and the policy in code: who is entitled to what and how much | Data only |
| `rag` | Ingest Resolution 400 by article and search excerpts with the article number | PostgreSQL, embeddings |
| `agent` | The graph, the state, the tools, the prompts and the model factory | `domain`, `rag`, model |
| `storage` | Everything that speaks SQL: refund requests, conversations, rule excerpts | PostgreSQL |
| `observability` | Langfuse tracing: the handler, the session and the metadata of each graph run | Langfuse (only when the keys are set) |
| `service` | The single entry point to the graph: start a conversation, send a message, read, list approvals, decide | `agent`, `storage` |
| `api` | HTTP: conversation, conversation state, approvals; no rules, only translation | `service` |
| `web` | Passenger chat and the human agent's approvals inbox | `api` |
| `evals` | Case set, runner, scores, judge, report, CI gate and the Langfuse mirror | `agent`, `rag`, Langfuse |
| `infra` | Deployment walkthrough and the GitHub Actions workflows | None |

Each piece can be tested on its own: `domain` knows nothing about LLMs, `agent` receives the model and
the retriever as parameters (which is how the fake model gets into the tests), and `api` only translates
HTTP into calls to `service`.

## The agent graph

The graph is built by hand with LangGraph's `StateGraph`, not with a prebuilt agent, because the
project is meant to show what a prebuilt agent hides.

```
START ─► agent ─┬─► tools ─────────────────────────────► agent   (loop: the model calls a tool and comes back)
                ├─► check_refund ─┬─► (denied) ─────────► agent
                │                 ├─► (up to limit) ────► execute_refund ─► agent
                │                 └─► human_approval ─┬─► execute_refund ─► agent
                │                                     └─► (rejected) ─────► agent
                └─► END
```

There are five nodes. `check_refund` verifies the entitlement, computes the amount and records the
request in the refund ledger; `human_approval` only pauses; `execute_refund` is the only node that
refunds.

The drawing above is for reading. The exact shape comes from the compiled graph: `layover.agent.diagram`
exports it to `web/lib/agent-graph.json` (the "Bastidores" panel draws from it) and as the Mermaid diagram
in the README. `uv run python -m layover.agent.diagram --write` rewrites both, with no key or database, and
`tests/agent/test_diagram.py` fails when either is out of date with `build_graph`.

### The resume trap

When a graph resumes after `interrupt()`, LangGraph does not continue from the line that paused: it runs
the pausing node again **from its first line**. Anything the node did before `interrupt()` happens twice.
That is why `human_approval` does nothing but call `interrupt()` and read the answer: no ledger, no clock.
The answer carries `approved`, `note` and `waited_seconds` (how long the request waited for the human, from
its creation to the decision in the ledger); the service works that number out once and gives the same value to
the resume and to the trace's `approval_wait_seconds`.

The refund itself has the mirror problem. If the process dies after the money moved and before the
checkpoint was saved, resuming runs `execute_refund` again. The ledger makes `execute` a one-shot gate
(true only on the call that moves the request to `EXECUTED`). When it returns `False`, the node asks
`ledger.executed_for(thread_id, booking code)` whether this conversation already paid this booking: if so
it is a replay (the money moved once, and the booking still ends `REFUNDED`); if not, nobody approved the
request and it is a failure, so the resume value alone never releases money: whoever decides writes the
decision to the ledger before resuming.

One more rule closes a gap the replay cannot reach: **a conversation refunds a booking at most once**
(scope: `thread_id` plus booking code, because bookings are copies per conversation). If the process
dies right after the payment and the passenger writes again instead of the run being resumed, LangGraph
drops the pending `execute_refund` and the state still says `CONFIRMED`. So `ledger.execute` refuses a
second request of the same pair, and a single helper in `nodes.py` answers "what is this booking really":
when the state says `CONFIRMED` and `ledger.executed_for(thread_id, code)` finds a payment, the booking
is `REFUNDED`.

`check_refund` and `tools` ask that helper (`execute_refund` also reads the booking, with the check
above). `check_refund` answers "already refunded" without opening a request when the model asks for the
refund again (with a new call id). `tools` applies it once, before running the tools, and writes the
corrected booking to the state: otherwise a passenger who writes again after the crash could be
**rebooked on a refunded booking**, because `rebook` would still see `CONFIRMED`.

By default LangGraph saves a checkpoint in the background while the next node already runs, so a crash
could also lose the checkpoint that precedes the payment. `run_graph` invokes the graph with
`durability="sync"`, which saves each checkpoint before the next node starts; the demo, the service
and the evals call the graph only through it.

The double-resume test proves the replay: it runs the graph to the end, goes back to the checkpoint whose next
node is `execute_refund`, runs it again, and checks that the ledger holds one execution and the booking
is `REFUNDED`. Other tests kill the process right after the payment (automatic and approved), let the
passenger write again, and check that no second refund opens and that no rebooking goes through.

### Limits on the model

One passenger message may cost at most `MAX_MODEL_CALLS_PER_TURN` (10) model calls. The `agent` node
counts the `AIMessage`s since the last `HumanMessage`; at the limit it does not call the model and
answers with a fixed Portuguese sentence, with no tool call, so the run ends normally and the next
message starts a new count. A model that keeps calling tools therefore cannot loop (or spend) forever.
The sentence apologizes, says the service was interrupted and asks the passenger to write again; it
never says the request failed, because the tenth call may have been a refund that was paid. The extra call
of a dropped promise (below) is the only one outside this count, and a turn has at most one.

### A promise is not an answer

With reasoning off the model either writes or calls a tool, almost never both. So when it wrote "Como você
pediu o reembolso, vou solicitar agora." the message had no tool call, the turn ended, and no request existed. It
happened in 4 of 62 runs of the first line of `delay-5h` (2026-12-23), always with that announcement, although the
prompt forbids it.

The `agent` node now drops such a message and calls the model once more, with an order to act or to ask
(`ACT_OR_ASK_ORDER`). The passenger never reads the dropped text. Its `model` step stays in the record, because its
tokens were paid, and the panel shows it as a promise the code dropped. All of these must be true:

- the message announces the refund (`announces_refund`: not a question, not a condition, not a refusal);
- **the passenger's own message asks for it** (`asks_for_refund`: "quero o reembolso", "quero cancelar");
- no request was checked in this turn, none was refused by a human in this conversation, and the deadline has not passed.

The second condition is there because of a test, not of caution in the abstract. With the promise put in the history
on purpose, the extra call opened the request in 30 of 30 runs when the passenger had asked. It also paid a refund in 10
of 10 when the passenger had only asked about their rights, although the order said not to: the model believes its own
promise, and below the limit no human stands in between. The check is strict: when it misses a request, the turn ends as it
did before.

The `get_booking` result also gives the model the current time (from `Deps.clock`, in Brasília time)
and, for a delayed flight, both the scheduled and the expected departure, so it never has to guess
what "now" is.

It also states the art. 21 choice, written by the code from `choice_article`: for a still-CONFIRMED
booking on a cancelled flight or a delay over 4 hours, "the passenger chooses between rebooking, a
refund and another means of transport"; for a shorter delay, that it gives no Art. 21 choice (it
requires more than 4 hours). A delay of up to 2 hours gives no right at all, so the sentence adds that food and
lodging (Art. 27) are not due yet either, and the model alone reads an order (`NOTHING_DUE_ORDER`, in `for_model`) to
open the answer with "Ainda não" and not "Sim". This lives in the result and not in the system prompt because a rule
of the prompt is read in every conversation: there, it lowered the citations of unrelated cases. Once a human has refused a refund in the conversation, the sentence says
instead that the refund was refused by our team, not to offer it again, and that rebooking is still
possible. The passage of
the article is fetched by number and travels with the tool step (`notice_passages`), so the article
badge opens it and the evals file it as attached; an article a step already carries is not fetched
again. A failed lookup is logged and the tool still answers.

### Broken tool calls

A tool call whose JSON arguments do not parse arrives in the reply's `invalid_tool_calls`, not in
`tool_calls`. Without care the turn would end there, with no answer. The `agent` node instead gives each call
a `ToolMessage` with an error (and one to any valid call in the same reply, which is not run), and
`route_after_agent` sends the graph back to `agent`. The error counts toward `MAX_MODEL_CALLS_PER_TURN`, so a
model that never gets it right is still stopped. The model is bound with `parallel_tool_calls=False`: one tool
call at a time.

### The demo's limits

The public demo calls a paid model with the project's key, so `layover/limits.py` bounds it. A visitor is
never turned away: past a limit the **new** conversation is simply born `scripted`, which costs nothing.

| Limit | Setting | Default | What happens past it |
|---|---|---|---|
| `live` conversations a day | `LAYOVER_DAILY_CONVERSATION_CAP` | 30 | the new conversation is born `scripted` |
| conversations of one visitor a day | `LAYOVER_PER_IP_CONVERSATION_CAP` | 15 | the new conversation is born `scripted` |
| passenger messages in one conversation | `LAYOVER_MAX_TURNS` | 12 | `409 turn_limit_reached`; the graph does not run |
| OpenAI's credit | (OpenAI's own spending limit) | US$ 2 a month | the turn ends with an answer; new conversations are born `scripted` until 00:00 UTC |

- **`LimitGuard` decides, `ConversationService` asks.** `start` (in `live` mode only: in `scripted` mode no count
  is made) hashes the visitor's address and asks `mode_for_new_conversation`. The counts are queries on
  `conversations` (`count_since` for the `live` ones, `count_by_ip_since` for the visitor), since 00:00 UTC, so
  every process sees the same numbers. A conversation born `live` stays `live` when a cap is reached later: its
  mode is a column. The counts and the insert happen in one transaction under an advisory lock
  (`ConversationStore.exclusive`), so a burst of simultaneous creates stops exactly at the cap.
- **The visitor is a keyed hash.** `hash_ip` is HMAC-SHA256 of the address with `LAYOVER_IP_HASH_SALT`; the plain
  address is never stored or logged. Without a salt there is no hash: the per-visitor cap is off, the daily cap
  still holds, and the live service logs one warning when it is built. The address is the connection's, or the
  first value of the header named by `LAYOVER_CLIENT_IP_HEADER` (Vercel: `x-vercel-forwarded-for`) when it is
  set and present. No other header is read: `X-Forwarded-For` is written by the client, so believing it would
  let anyone pass for a new visitor on every request.
- **The turn limit** is checked by `send` after the "awaiting approval" check and before the graph runs, in both
  modes, over the passenger messages already in the conversation's state.
- **An exhausted credit ends the turn, it does not break it.** OpenAI answers `429` with a
  code for the limit that was reached (`project_spend_limit_exceeded` for the project's monthly cap; the others are
  in `models.SPENT_BUDGET_CODES`) or the broad type `insufficient_quota`. An ordinary rate limit has
  `rate_limit_exceeded` and keeps its old behaviour: the exception leaves the graph. What `ChatOpenAI` raises is `langchain_openai`'s `OpenAIRateLimitError`, a
  subclass of `openai.RateLimitError`; `models.is_quota_exhausted` reads its `status_code`, `code` and `type`. The
  `agent` node catches it and ends the turn like the call limit does: one final assistant message in
  Portuguese (the demo's AI usage limit is over, a new conversation follows a script, what was concluded
  stands: it never says the request failed, because a refund may have been paid in this very turn), then END, and
  a `limited` model step with no tokens. If the exception left the graph instead, the run would be "cut", and
  every later `get` would finish it by calling the model again. The node also calls `Deps.on_quota_exhausted`,
  which is `LimitGuard.live_exhausted`: until 00:00 UTC new conversations are `scripted`, without counting.
- **That is the one thing the service keeps in Python between calls**, on purpose: a restarted process (the
  container sleeps and wakes) finds out again with one failed call, and a table for it would be one more thing to
  keep right.
- **The scripted graph of a `live` service makes no OpenAI call.** It searches the rules by keyword in memory
  (`StaticRetriever(SAMPLE_RULES)`, verbatim passages of the Resolution; `test_scripts.py` checks that the four
  scripts find every article they cite). A search that embeds the question would fail exactly when the credit is
  gone and the script is all that is left. In `scripted` mode the graph keeps the database retriever, as before.

## Model

The only chat model is `openai:gpt-6-luna` (`LAYOVER_CHAT_MODEL`, written `provider:model`; `openai` is the
only provider `build_chat_model` knows). `build_service` builds it in `live` mode; the scripted model stays
for tests and `scripted` mode.

- **API path.** It is a reasoning model, and it calls tools only on OpenAI's Responses API (the installed
  `langchain-openai` also routes `gpt-6*` there when tools are bound). `build_chat_model` sets
  `use_responses_api=True` so the choice is visible. The reply's `content` is a list of blocks; the code
  reads it through `message.text`.
- **Reasoning effort: `none`** (`LAYOVER_CHAT_REASONING_EFFORT`, also `low` or `medium`). The business rules
  live in code (`domain/policy.py`), so the model mostly reads, chooses a tool and writes a short answer.
  Reasoning is billed as output and takes seconds, and the run has to fit a 2-minute lease. Prompt tuning
  may raise it. The eval judge uses the same model with its own effort, `low`
  (`LAYOVER_JUDGE_REASONING_EFFORT`, built by `build_judge_model`); the agent's setting is untouched.
- **Temperature 0, only with effort `none`.** The model refuses `temperature` with reasoning on (a 400,
  "Unsupported parameter"; checked on 2026-12-08), so the code sends 0 only when the effort is `none`.
- **Token cap: 4000 per answer** (`LAYOVER_CHAT_MAX_OUTPUT_TOKENS`). An answer is a few hundred tokens; the
  rest is headroom for reasoning tokens, which count against the cap and would otherwise cut the answer.
- **Time budget.** The conversation lease lasts 2 minutes (`RUN_LEASE`), and one run of the graph must never
  outlast it, also when OpenAI stalls. Three limits work together:
  - Each OpenAI call (the chat model and the embedder, `OpenAIEmbedder`) gets
    `LAYOVER_OPENAI_TIMEOUT_SECONDS` (15) and `LAYOVER_OPENAI_MAX_RETRIES` (1), because the client's own
    defaults (about 10 minutes, 2 retries) would outlive the lease. One call is then at most
    15 x (1 + 1) = 30 seconds.
  - The service sets one deadline per request, when it takes the conversation's lease: `LAYOVER_RUN_DEADLINE_SECONDS`
    (50) from then, passed in each run's `config["configurable"]`, not in the checkpointed state. A request can
    run the graph more than once under the lease (finish a cut run, resume a decided pause, then the new
    message), and all of those runs share that deadline, so the lease covers the whole request; a run that starts
    after it ends at once with the apology. The `agent` node checks it before each model call, and past it the turn ends
    with the fixed apology (the same path as the per-turn call limit). The `tools` node checks it before
    `search_rules`, the only tool that calls OpenAI, and answers that call with an error text instead. A run
    with no deadline in its config (the demo, most tests) behaves as before.
  - `build_service` refuses to start when `deadline + timeout x (retries + 1)` reaches the lease.

  **Worst case with the defaults: 50 + 30 = 80 seconds**, 40 under the lease: a call that starts just before
  the deadline can still take its whole budget, and nothing starts after it. A normal turn is two to four
  model calls of a few seconds each.
- **Cost.** `cost_usd(input_tokens, output_tokens, settings)` multiplies the tokens by the prices in the
  settings (US$ per million tokens, checked 2026-12-08: input 0.10, cached input 0.01, output 0.50). The
  state keeps only tokens, since prices are configuration. LangChain's `output_tokens` already includes the
  reasoning tokens (`output_token_details.reasoning` is a breakdown), so only `output_tokens` is summed. Cached
  input tokens are not tracked yet and are priced as fresh ones, so the number is a slight over-estimate.
  `UsageView.cost_usd` shows it for `live` conversations and `0.0` for `scripted` ones.
- **Modes in one service.** In `live` mode the service has two graphs, `SCRIPTED` and `LIVE`, on one
  retriever (the real embedder, so the database must be bootstrapped with it). New conversations are `LIVE`;
  one made earlier in `scripted` mode keeps working. A conversation whose mode has no graph (a `LIVE` one
  read by a server running `scripted`) raises `ModeUnavailable`, which the API answers with 503
  `mode_unavailable`. `live` without `OPENAI_API_KEY` stops `build_service` (and so the API's startup). So does a database whose
  rules were not embedded by the live embedder (or are missing): without this check every search would fail
  with `EmbedderMismatchError`, the agent would answer that it cannot look the rule up, and the cited answer
  would be gone with only a log line to say why. The message names `python -m layover.bootstrap`; the service
  never re-indexes, because that calls the embedding API (the container runs bootstrap before the API).
  One database still has one embedder at a time: running the scripted demo or `demo --live` on it re-indexes it
  for that mode, and the other mode's API then refuses to start until bootstrap runs again (task 9.2 decides
  how production avoids that).

## Tracing

`ConversationService._run` is the one place the graph starts, so it is also where tracing is attached. It adds a
fresh Langfuse handler to the run's `config["callbacks"]` and the conversation's id, a trace name (`turn` or
`resume`), the tags and, on a resume, `approval_wait_seconds` to `config["metadata"]`. The handler is new for
every run on purpose: Langfuse's handler would otherwise link a resumed run to the paused trace, and here each
run is a trace of its own inside the conversation's session. Without both keys `build_tracing` returns a
disabled `Tracing` (no import of Langfuse, empty callbacks and metadata). The traces are **sent once per request**,
by `_run_lease` after it gives the conversation's lease back, when the request ran the graph at least once (also if
a run raised); a poll that runs nothing sends nothing. The container can stop between two visits, and what is
still queued then is lost. `docs/observability.md` has the rest.

## The scripted model and the terminal demo

Tests and the keyless demo plug a `ScriptedChatModel` into `Deps.model`. `agent/scripts.py` holds one
script per booking code: the agent's side of each scenario. The passenger's side is the scenario's
`suggested_messages`, in order. After a refund request the script reads the word that opens the result
(`REFUND_EXECUTED`, `REFUND_DENIED`) and answers for each, as a real model would; a human's refusal is answered by the code in both modes.
Amounts and flight times in the answers are copied from what the system returned, never calculated.

The scripts tell the story the real model tells. With the real model the two refund cases are solved on
the passenger's first line ("quero meu dinheiro de volta" already is the choice), so `delay-5h` and
`withdrawal-24h` ask for the refund at once: `delay-5h` pauses for a human on line 1 (the code writes the notice,
with the right and its article) and `withdrawal-24h` is paid on the spot. Their second suggested line, "Ainda não caiu, pode
pagar de novo?", comes after the refund: the script asks for the refund again, `check_refund` refuses it (a booking
is refunded once, the airline's rule, no article) and the script answers that the refund was already approved and
cannot be paid again, with the deadline of Art. 29 (its passage came with the first refund's step). A message sent
while the refund waits is a `409 awaiting_approval`, so a client (or `scripts/kill_test.py`) sends only the first
line to reach the pause.

Each suggested line also has a moment (`When` in `domain/scenarios.py`): `start`, `booking_open` (the booking is
still `CONFIRMED`, neither rebooked nor refunded) or `refund_done` (the booking is `REFUNDED`). The conversation view's
`suggested_messages` holds only the next line, and only when its moment has come, so "Quero o primeiro voo
disponível." goes away once the passenger is rebooked (it makes sense with or without the flights on screen, because the
real model may ask which option first and list them later), and after a refund a human rejected the second line never shows (`demo.py` skips it too).
"Next" means the first suggested line whose text the passenger has not sent yet (trimmed), not a count of
messages: in `live` mode the model may ask first, and the passenger's own words before the moment of a line
do not use it up (`due_suggestions` takes the texts the passenger sent; the demo does the same). The opener counts as said
as soon as the passenger sent any message, even in their own words, so it is never offered again.

`agent/demo.py` plays one scenario against the real graph with an in-memory checkpointer and ledger.
When the graph pauses, it records the human's decision in the ledger and resumes, as the service will.
`play` receives the approval limit as a parameter; only `main` reads the settings, so the tests do not
depend on the environment.

`--live` plays the scenario through the real service instead (`play_live`): the real model, the rules in
PostgreSQL (loaded with the real embedder on the first run), the run deadline and one Langfuse session per
conversation, whose id it prints. `--say "..."` (repeatable) replaces the scenario's lines, for prompt tuning.
It runs through `scripts/com_chaves.py` and costs about US$ 0.001 per conversation. It reads everything it prints
from the view the service returns, the tool calls from the view's steps, and never touches the graph.

`--steps` (scripted and `--live`) also prints the steps each run recorded, one line per step:
`[turn] kind  details`, for example `[2] policy needs_approval  R$ 1.240,00  Art. 21, I  limit R$ 500,00`.

## Steps

Each node records what it did, and the conversation view returns the record as `steps`: the data the
"Bastidores" panel draws (`web/components/Backstage.tsx`; the rules behind it, `turnsOf` and `litPath`, are in
`web/lib/backstage.ts`). The graph in that panel is drawn by hand in `web/lib/graph-layout.ts` (node positions and
edge paths); a test compares it with `web/lib/agent-graph.json`, so a node or edge added to the code breaks the
test until it is placed. The panel shows actions and data (the tools called, the passages found, the
policy's verdict, the human's decision), not a "reasoning" of the model, so it can be audited. Each step is one
row in plain words, with the technical side (the tool's code name, arguments, result) folded under a button.
One thing in it reads text: the panel tells apart the results of three tools by how their text starts
(`REBOOKED`, "Alternative flights" and "Booking not found", in `web/lib/backstage.ts`). `tests/agent/test_tools.py`
pins those starts, so a changed wording fails there and not silently in the panel.

**Why record instead of reading the checkpoint history.** Three reasons: the history has no structured
passages or policy verdict (only the text the model read); it would be read again on every poll of the screen;
and its format changes between LangGraph versions.

**The reducer.** `AgentState.steps` is `Annotated[list[dict], operator.add]`: a node returns the steps it
wrote, and LangGraph appends them to the list in the same checkpoint as the node's other writes. A step is a
plain dict (`Step.model_dump(mode="json")`), like the rest of the state, and nobody edits one after it is
written. A conversation saved before steps existed has no `steps` key and the view returns `[]`. Every step
carries its `turn` (`current_turn`: how many messages the passenger has sent), its `node` and `duration_ms`.
The price is configuration, not state: the state keeps tokens only, and the service adds `cost_usd` to each
model step (zero in `scripted` mode, like the conversation's usage).

| `kind` | Node | What it records |
|---|---|---|
| `model` | `agent` | tokens in and out, the names of the tools asked for, and `limited` (the turn's call limit, the deadline or an exhausted credit stopped it: no call, zero tokens; the panel's row says "Parou no limite"), and `passages` when the code added a choice or rebooking notice to the reply: the passage of each article the notice cites, fetched by number (`Retriever.by_article`, no embedding), except an article an earlier step already carries |
| `tool` | `tools` (or `agent`) | one per call: tool, arguments, `ok`, the result (cut at 600 characters) and, for `search_rules`, the passages (article, heading, text cut at 400). `ok` is false for a refused call: bad arguments, an unknown tool, `request_refund` next to another tool, a search past the deadline. A call whose JSON the provider could not parse is answered by `agent`, so its step says `node="agent"` |
| `policy` | `check_refund` | the verdict: booking, basis, eligibility, denial, amount, article, the approval limit, and `outcome` (`denied`, `auto`, `needs_approval`, `already_paid`, `invalid`). The fields come from `RefundAssessment` and the request, never from the tool text. When the code wrote the approval notice, `passages` holds the passage of its article, fetched by number, so the badge under the answer opens it |
| `approval` | `human_approval` | `approved`, the human's `note` as given, and `waited_seconds` |
| `refund` | `execute_refund` | the amount and `outcome` (`executed`, `replayed` when the ledger had already paid it, `failed`) |

In the HTTP API the five are a union discriminated by `kind` (`oneOf` with a `discriminator` mapping in
`openapi.json`); there is no new route.

**A pause is not a step.** While the graph waits, the view's `status` is already `awaiting_approval`, and the
panel knows it is stopped at `human_approval`. The `approval` step is written by the run that resumes.

**The double-resume trap.** `human_approval` runs again from its first line on resume (see "The resume trap").
`interrupt()` raises on the first run, before the node reaches its `return`, and LangGraph saves only the
interrupt (and the resume value) for a task that interrupted, never its writes (checked in
`langgraph/pregel/_runner.py`, `commit`). So nothing is recorded while the graph waits. On resume the node runs
again, `interrupt()` returns the answer, and the step is written once with the node's other writes, in the
checkpoint of the node's completion. Resuming again (a repeated `decide`, or a resume after `execute_refund`
crashed) does not run the finished node a second time. The tests resume twice, and resume after a crash in
`execute_refund`, and count one `approval` and one `refund`.

## Prompt notes

What task 7.2 changed in the prompt (`agent/prompts.py`), the tool descriptions and the graph, and why. Each
change was checked with `demo --live` on `delay-5h`, three runs in a row.

- **Act in the turn the passenger asks.** The model said "vou enviar o pedido" and waited for another message,
  although "quero meu dinheiro de volta" already counts as consent. The prompt now says to act in the same answer.
- **"Um atendente da nossa equipe", never "o sistema".** The passenger read that "o sistema" processed the
  refund, which sounds cold and hides the human step the demo is about (Cauê's choice, 2026-12-09).
- **The notice before the pause is written by the code.** Asked in the prompt and in the `request_refund`
  description, the model still paused without a word in 3 of 3 runs: with effort `none` it almost never writes
  text in the message that calls a tool. `check_refund` now adds the notice (`approval_notice`) to that
  same message, as a text block before the call (`_with_notice`); a new message between a call and its result
  would break the order the provider requires. The prompt tells the model not to repeat it. The notice states
  the passenger's right and its article first ("Pelo Art. 21, I da Resolução 400, com atraso de mais de 4
  horas você pode escolher entre reacomodação, reembolso e outra modalidade de transporte."), then the amount
  and the wait for a human. The article and the basis come from the policy's assessment (`assess_refund`), so
  the domain still decides them; the sentence for each basis lives in `nodes.py`, and a test ties its hours and
  days to the policy's constants. For a withdrawal the sentence counts the 24 hours "do recebimento do
  comprovante da compra", as Art. 11 does. Why: the first evals (8.5) scored the approval cases 0 on citation and correctness, because the
  last words the passenger read named neither the right nor the article.
- **The answer to a human's refusal is written by the code, with no model call.** The model read `REFUND_REJECTED: <note>` as a call
  that failed and told the passenger "Não consegui solicitar o reembolso", of a request that was made and refused (2026-12-23); a note it did not
  take for a reason (`Teste <b>negrito</b>`) became "não informa o motivo". The `agent` node now answers (`_refusal_answer`): "Um atendente
  analisou o seu pedido e não aprovou o reembolso.", then "Motivo informado: " with the note exactly as written, or nothing about a
  reason when there is none, and, on a cancellation or a delay over 4 hours, that art. 21 also gives the rebooking. The page escapes the note, so HTML in
  it is shown as text. The graph is the same and the turn's last step is the `approval`.
- **The article of a rebooking, and the passenger's choice, are written by the code too.** The model writes its own search, and when art. 28 does not
  come back it cites only art. 21: the same code scored 0.96 and 0.79 on citation on the same day (2026-12-15). Art. 21 says the airline
  offers rebooking, refund and another transport and the passenger chooses, and the agent listed flights on a cancelled flight without
  saying so. When a turn showed flights and the booking is still confirmed, the `agent` node adds `choice_notice` ("Pelo Art. 21, II da
  Resolução 400, a escolha é sua: posso trocar seu voo por um dos voos disponíveis, sem custo (Art. 28), ou pedir o reembolso da passagem ...") with the article from the policy's `choice_article`
  (II for a cancellation, I for a delay over 4 hours), unless the choice was already given: this answer, or an earlier agent message of the conversation, cites art. 21 and names the refund ("reembols...", "devolução" or "dinheiro de volta"), or an earlier turn already showed flights (a passenger who asks for flights again has chosen; offering the refund again is the repetition the prompt forbids). That sentence carries
  art. 28 too, so there is never a second notice. When the answer already says the choice, or the turn moved the booking, the older rule
  stays: "Pelo Art. 28 da Resolução 400, a reacomodação é gratuita." (`rebooking_notice`) unless the answer cites art. 28. A refused
  rebooking, a turn without flights and a turn that paid a refund get nothing of these two. After a refund that a human refused (in any turn of the
  conversation) the booking can still be moved, but the choice sentence would offer the refund again right after the refusal, so only
  the art. 28 sentence is written. The cost: when the search did not bring art. 28, the panel has no passage to open for it.
- **The article of the right, on a paid refund, is written by the code.** The text the model reads when a refund is paid carries the
  deadline and art. 29, and an automatic refund (below R$ 500) was sometimes answered citing only art. 29, without the article that grants it
  (the Evals of the `main` scored 0.82 on citation, 2026-12-18). When a turn paid a refund (a `refund` step `executed` or `replayed`) and no agent
  message of the turn cites the article of the request (the policy step's: art. 21 on a delay or cancellation, art. 11 on a withdrawal), the
  `agent` node adds `right_notice`: "O reembolso é um direito seu pelo Art. 11 da Resolução 400." A refund approved by a person gets nothing, because
  the approval notice of the pause is an agent message of the same turn and already cites it. The choice sentence and this one never meet
  (the first needs a confirmed or rebooked booking, a paid refund leaves it refunded), so an answer has one sentence at most.
- **Another subject gets one line.** The prompt said how to answer and never about what, so the agent gave advice on API
  keys. It now says that the subject is the trip, and that a greeting, a thank-you or a complaint is not another subject.
  One rule in the prompt, not a second model that filters each message: that would add a call to every turn.
- **The paid answer says amount, article and deadline.** "Diga apenas o que o sistema respondeu" made it one
  bare line with no article. It now names the amount the system confirmed, the article and, if found, the
  deadline with its article (Art. 29). The tool result (`_refund_sent_text`) names the date of the *request* (never as the
  approval date: a human may decide days later) and the due date, and tells the model to apologise, with no new date, when the
  7 days have already passed at payment time. The code fetches the Art. 29 passage by number and attaches it to the `RefundStep`
  (or to the `PolicyStep` of an already-paid answer), so its badge opens a passage.
- **Cite the article that grants the right.** In 2 of 3 runs the model cited the article on how a refund is
  paid (Art. 30) as the basis. The prompt describes which article to cite instead of naming it, so "never cite
  an article the search did not return" still holds.
- **Plain text.** The web app shows the text as it is, and the model wrote `**bold**` in 1 of 3 runs.
- **The rebooking is confirmed with its article.** `cancelled` ended with the new flight and no article in 3
  of 3 runs; the prompt now asks for the flight's details and the article, as for a paid refund.
- **The agent speaks for the company.** Asked about something the rules leave to the airline (a dog in the
  cabin), it told the passenger to "consultar a Layover", which is itself. It now says "nossa equipe".

Checked on 2026-12-09, three runs each: the four scenarios reach their outcome with the article cited; a
baggage question gets Art. 14; a question the rules do not settle gets "the rules do not define it", with no
invented answer.

## Retrieval

The path from the norm to an answer:

```
data/anac/resolucao-400.md ─► one chunk per article ─► embeddings ─► rule_chunks (pgvector)
passenger question ─► embedding ─► cosine distance ─► the closest chunks ─► `search_rules` result
```

- **One chunk per article.** An article is the unit the norm is cited by, so a hit carries the number the
  agent must quote (`Art. 21`). Smaller pieces would split an article's conditions from its `caput`; a
  fixed-size window would cut across articles and lose the number.
- **The embedder's name is stored** with every row. Vectors from two embedders live in different spaces
  and cannot be compared, yet the database would happily rank them. `VectorRetriever.search` compares the
  stored name with its own before it embeds the question, and raises `EmbedderMismatchError` (also on an
  empty table, which must not look like "no rule found"). The fix is to run `python -m layover.rag.ingest`
  with the same settings.
- **Try it:** `python -m layover.rag.retriever "Meu voo atrasou mais de quatro horas"` prints the four best
  articles with their score. The terminal demo still uses the fixed sample rules; only `play(...,
  retriever=...)` accepts the database retriever.

The cases in `tests/rag/retrieval_cases.yaml` are ten passenger questions with the article that answers
each. With the fake embedder (`hashing-v1`, which matches shared word stems only), 8 of 10 find their
article among the first four results; the two misses are questions that use other words than the
article. That is the point of the fake: it proves the plumbing, not the quality of the search.

With the real embedder (`text-embedding-3-small`, measured on 2026-12-03), 9 of 10 do. The miss is art. 33, which comes
fifth. Ten questions are enough to compare embedders, not to estimate how often the search is right. Measure again with
`uv run pytest -m live tests/rag/test_retriever.py`; today that test fails on the miss.

## Persistence

Nothing lives in the memory of the process: a container can die at any moment and another one continues
the conversation from the database. Three tables of the project and the checkpointer's own, all in one PostgreSQL:

| Table | Holds |
|---|---|
| `rule_chunks` | one row per article of Resolution 400, with its embedding and the embedder's name |
| `refund_requests` | the refund ledger: every request, its status and who decided it |
| `conversations` | one row per conversation: scenario, mode, `ip_hash` (a keyed hash of the visitor, never the address), creation time (the id is the graph's `thread_id`), and the run lease |
| `checkpoints`, `checkpoint_blobs`, `checkpoint_writes`, `checkpoint_migrations` (the checkpointer's own) | the graph's state after each step, per `thread_id` |

The first three come from `storage/schema.sql`, the checkpointer's from `PostgresSaver.setup()`; the
service creates none of them, `python -m layover.bootstrap` does, before the service starts (the container runs it on every start,
and running it again changes nothing).

A conversation is its row, its checkpoints and its requests in the ledger, so any process that knows the
id can continue it. `ConversationService` is the only code that touches the graph; it keeps no state
between calls (but for the guard's "credit is over" day, see "The demo's limits"). If a process dies after the human's decision reached the ledger but before the graph
resumed, `get` and `send` finish the resume. If a process dies in the middle of a run (before paying, say),
`send`, a repeated `decide` and `get` finish that run, so the refund is paid and the confirmation appears
without the passenger typing again.

**One run per conversation.** Two runs of the graph on one `thread_id` would both start from the same
checkpoint and fork it, and the last writer would win (a poll racing a decision, a message racing a run in
flight). So every request that runs the graph first takes a lease on the conversation's row:
`run_owner` and `run_lease_until` in `conversations`, taken by one guarded `UPDATE` that uses the database's
own `now()` (several processes share the row) and given back by its owner when the run ends. The lease lasts
two minutes, so a process that dies does not block the conversation for good: it simply expires. When the
lease is taken:

- `send` answers `409 conversation_busy`: the passenger's line was not taken, and they can send it again.
- `decide` still writes the decision to the ledger, which is what counts, and returns without resuming the
  graph (its answer is `APPROVED`, not yet `EXECUTED`). The next `get`, or a repeated `decide`, carries it on
  from the ledger; the request holding the lease may not, if it read the ledger before the decision.
- `get` does not touch the graph and shows what the last checkpoint says.

If a process dies while it holds the lease, the conversation waits up to those two minutes: `get` shows
`running` or `awaiting_approval` without healing, `send` answers `409 conversation_busy`, and `decide` only
records. A client that keeps polling heals it on its own once the lease expires.

This is also what lets `get` finish a cut run: with every run holding the lease, a graph that has steps left
and a free lease can only belong to a process that died.

The conversation's `status` in the view is `awaiting_approval` while the graph waits for a human, `running`
while it has steps left and no pause (a request is working on it), and `active` otherwise. A client keeps
polling while the status is `awaiting_approval` or `running`.

**A refund is paid once** because two things hold at the database, not in Python:

- `PostgresRefundLedger.execute` is a guarded `UPDATE`: it moves a request to `EXECUTED` only when it is
  `APPROVED` or `AUTO_APPROVED` and the same booking has no executed request in this conversation, and it
  says so by its return value. A second call finds nothing to change and returns `False`.
- A partial unique index, `refund_requests_one_executed_per_booking`, allows one `EXECUTED` request per
  `(thread_id, booking_code)`, so even two requests executed at the same moment cannot both pay.

## The HTTP API

`api/routes.py` parses the request, calls one `ConversationService` method and returns what it gives; it
holds no rule. The service's exceptions become answers in `api/app.py`, with one error shape,
`{"error": {"code", "message"}}`: `scenario_not_found`, `conversation_not_found` and `approval_not_found`
(404), `awaiting_approval`, `conversation_busy` and `turn_limit_reached` (409), `invalid_request` (422; the message names the
fields, never the values), `mode_unavailable` (503: the conversation's mode has no graph in this server) and
`service_unavailable` (503: the database did not answer) and `internal_error`
(500: anything else). The 503 and the 500 carry the CORS headers too: a small middleware inside
`CORSMiddleware` catches what no handler took, because Starlette's own 500 handler sits outside it and the
browser would report a "CORS failure" that hides the cause. The endpoints are plain `def`: the service and
the connection pool are synchronous, and FastAPI runs them in its thread pool. The responses are the
service's views, so `/openapi.json` describes them and
the web app can generate its types from it.
`GET /api/conversations/{id}` also returns the conversation's `steps` (see "Steps").
`GET /api/approvals` takes `?limit=` (default 50, 1 to 200, otherwise 422). The list puts the `PENDING` requests
first (newest first), then the rest (latest decided first), and the limit holds for each group apart: the approvals screen
shows both from this one list, and in a public demo many visitors leave a request waiting for good.
The `note` of a decision has at most 500 characters (otherwise 422): a rejection's note enters the conversation, so
the paid model reads it again on every later turn.

## The web app

What the screen does with the demo's limits (see "The demo's limits"):

- **A scripted conversation takes only its suggested line.** The fake model does not read what the passenger
  writes, so free text would get an answer out of context. In `mode === "scripted"` `ChatScreen` renders
  `ScriptedComposer` instead of `Composer`: no text field. The first line is not in the composer: while the
  conversation is empty it is a card (`FirstMessage`, "Comece com esta mensagem:") with one button,
  "Enviar mensagem". From the second line on, the one action is a button with the next line under the label
  "Próxima fala do roteiro". The composer says "Esperando a sua decisão" while a refund waits,
  "O agente está trabalhando" while the agent runs (no line shows while it works, so a line never shows disabled), and "Fim do roteiro." with a link,
  "Trocar de caso", when no line is left (the same link is at the top of the page). A `live` conversation keeps the
  `Composer`, with the line as a shortcut; its first line is also the card, with the text field under it. The banner
  under the header (`ModeBanner`) says the conversation follows a script and asks for the suggested line; it does
  not say why the conversation is scripted, because the API does not say.
- **`409 turn_limit_reached`** is translated like the other codes ("Esta conversa chegou ao limite de mensagens da
  demonstração. Escolha outra situação para começar uma nova."), and the text typed goes back to the input.
- **Live steps.** The API answers a message or a decision only when the graph stops, which takes seconds. While one
  of ours is in flight, `useConversation` polls `GET /api/conversations/{id}` every second (`LIVE_POLL_MS`) and
  shows only the steps that are new, never fewer than the screen already has, so the Bastidores panel and the
  line "Buscando na Resolução 400…" move while the agent works. The status and the pending refund are not taken
  from that poll: while our request runs, the server's view is the state before it ends (after a decision the graph
  is still paused until the resume runs), so using it would bring the decision card back. The page keeps
  `running` itself until the answer arrives. When the conversation waits for a human, or runs a request that is not
  ours, the poll takes the whole view (every 3 s while it waits for a person). If a send gets `409 conversation_busy`
  (another request holds the conversation), the page waits one second and sends again once, with no poll meanwhile
  (a poll takes the lease when it is free, and the resend would be refused again). The 409 says the message was
  not accepted, so the resend cannot duplicate it. If the second try is refused too, the page shows the error and
  waits for the other request. A failure that does not say whether the message was accepted (no connection, a 5xx)
  is checked before the text goes back to the input: if the server has the message, the page keeps it and follows
  the run, because sending again would put it in the conversation twice.
- **The decision in the chat.** While a refund waits, the thread shows `DecisionCard`: "Aprovar R$ 1.240,00" and
  "Recusar" (the amount comes from `pending_refund`, the limit from the policy step). It calls the same route as the
  approvals page, `POST /api/approvals/{id}/decision`, with no note: the passenger's text then does not talk about
  a reason nobody gave (the approvals page is where a refusal can carry one). The ledger decides who wins: it records
  the first decision and the graph resumes with what the ledger says, so a double click, or the chat and the
  approvals page deciding at the same moment, pay once. After the call the page fetches the conversation whether
  it worked or not, because someone else may have decided. The card takes no focus when it shows, and none after a
  failed decision: Enter pressed by habit must not pay.
- **No polling in a hidden tab.** `useConversation` and `useApprovals` poll through one helper,
  `web/lib/pollWhileVisible.ts`: a chain of timeouts (the next poll starts after the last one ended, never two at
  once) that schedules nothing while `document.visibilityState` is `"hidden"` and polls at once when the tab shows
  again. The first load is made even in a tab opened hidden. A forgotten tab would otherwise keep the container and
  the database awake. A message or a decision already in flight is not affected.

`web/` is a Next.js app exported as a static site (`output: "export"`): there is no server code, so the browser
only calls the public API and nothing secret can leak from the page. Its TypeScript types are generated from the
API's OpenAPI document (`python -m layover.api.openapi web/openapi.json`, then `npm run gen:api`), and both
generated files are checked in. The `web` job in CI regenerates them and fails if they differ, so a change to the
API that the screen has not caught up with shows up as a red build. `web/lib/api.ts` is the only module that
calls `fetch`; it turns every error answer into an `ApiError` with the API's error code.

## Three kinds of tests

| Kind | What it runs | Example here |
|---|---|---|
| **Unit** | one function, nothing else: no database, no network, no browser | `domain/policy.py` in `tests/domain/test_policy.py` (a booking in, an assessment out); `formatBRL` in `web/lib/format.test.ts` |
| **Integration** | one piece working with a real neighbour | the refund ledger on a real PostgreSQL, in `tests/storage/test_refunds.py`: a guarded `UPDATE` and a unique index make two payments of one booking impossible (marked `integration`, skipped without `DATABASE_URL`) |
| **End to end** | the whole product, through the screen, as a visitor uses it | the central story in `web/e2e/central-story.spec.ts` (Playwright): the passenger asks for a refund in one tab, the approver approves in another, and the passenger is told |

The lower the kind, the faster and the more precise a failure is; the higher, the more it proves that the pieces
work together. The end-to-end tests are the slowest (a browser, the API and the database, and polling that takes
seconds), so they cover the stories that matter (the central story, one payment under a double click and under two
approvers, the decision in the chat and on the approvals page at the same moment, the rejection, a click on a cited
article, the other three scenarios, a phone-sized screen) and leave the rules to the layers below.
In CI the `e2e` job starts the whole product with `docker compose up` and runs them against it.

## Three layers of decision

1. The **model proposes**, in the `agent` node: it understands the request, searches the rule and picks
   a tool.
2. The **code verifies**, in the `check_refund` node: the policy in `domain` checks the entitlement
   against the booking data and computes the amount. The model never chooses a refund amount.
3. A **human approves** above the limit, in the `human_approval` node, through `interrupt()`.

## Policy

`domain/policy.py` holds the business rules as pure functions: no model, no database, no clock (`now` is
a parameter). Every verdict carries the ANAC article that justifies it, also when it is a denial.

- `assess_refund(booking, basis, now, approval_limit_cents)` checks the claimed basis (`DELAY`,
  `CANCELLATION` or `WITHDRAWAL`) against the booking and returns the eligibility, the denial reason, the
  article, the amount (always the full fare) and whether a human must approve. An already refunded or
  rebooked booking is denied first.
- `assess_rebooking(booking, now)` allows a free rebooking after a cancellation or a delay over 4 hours.
- `apply_refund` and `apply_rebooking` return a changed copy of a `CONFIRMED` booking and raise
  `ValueError` otherwise.

Boundaries (details in `docs/rules-map.md`):

- A delay gives a right only when it is strictly above 240 minutes.
- Withdrawal is allowed up to 24 hours inclusive after purchase, and only when the departure date is at
  least 7 calendar days (dates in Brasília time, `America/Sao_Paulo`) after the purchase date.
- The approval limit is a **project rule**, not an ANAC rule: a refund needs approval only when the
  amount is strictly above the limit.
