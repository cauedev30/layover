# Observability: every conversation in Langfuse

With the two Langfuse keys set, every conversation shows up in [Langfuse](https://langfuse.com) as one
**session**, with the cost and the time of each step. Without them nothing is traced and nothing is sent.

![A delay-5h conversation on the real model in Langfuse: two traces, about US$ 0.001, the first model call asking for get_booking](images/langfuse-session.png)

## What is traced

Each time the graph runs, one **trace** is recorded in the conversation's session:

| Trace name | When | Extra |
|---|---|---|
| `turn` | a passenger's message | |
| `resume` | the run after a human's decision on a refund (also the end of a run a dead process left half done) | `approval_wait_seconds`: how long the refund waited for the human |

Tags on every trace: `scenario:<id>` (for example `scenario:delay-5h`) and `mode:<live|scripted>`. Both modes are
traced; the scripted one costs nothing.

Inside a trace, Langfuse records what LangGraph and LangChain do: each graph node, each model call (with the
tokens and the cost) and each tool call that ran (`get_booking`, `search_rules`, `list_rebooking_options`,
`rebook`), the rule search among them. Two things have no tool observation of their own:

- `request_refund` does not go through the `tools` node: it goes `agent` to `check_refund` to the pause or the
  payment, so it shows as those node spans, not as a tool.
- A refused call (`ok` false in the Bastidores panel: bad arguments, an unknown tool, `request_refund` next to
  another tool, a search past the deadline) was never run, so it leaves no tool observation either.

## Three words

- **Session:** a group of traces that belong together. Here: one conversation. Its id is the conversation's id,
  and Langfuse sums the cost and the latency of its traces.
- **Trace:** one run of the graph, from the input to the answer (or to the pause). A conversation with a
  refund has at least two: the turn that ends waiting for approval and the resume after the decision.
- **Span (observation):** one step inside a trace, with a start, an end and what went in and out. A model call
  is a *generation* (it carries tokens and cost), a tool call is a *tool*, the rest are plain spans. They nest:
  the trace's root span holds the graph's nodes, a node holds the model call.

## Find a conversation

The conversation's id is the `id` in the API's responses (`GET /api/conversations/<id>`). In Langfuse, open
**Sessions** and search for it. The session lists its traces in order (`turn`, `turn`, ..., `resume`); open one to
see its spans, and the session itself shows the cost and the latency summed over its traces.

A trace looks like this (the `delay-5h` story, abridged):

```
turn      LangGraph (trace root)
  agent ─ generation ChatOpenAI (gpt-6-luna: tokens and cost) ─ route_after_agent
  tools ─ tool get_booking
  agent ─ generation ...
  tools ─ tool search_rules          (the rule search, with the query and the excerpts)
  agent ─ generation ...
  check_refund ─ route_after_check ─ human_approval        (the pause)
resume    LangGraph (trace root, metadata approval_wait_seconds)
  human_approval ─ execute_refund ─ agent ─ generation ...  (the answer)
```

## How the cost is computed

The model call reports its tokens; Langfuse multiplies them by the price of the model it recognises by name.
`gpt-6-luna` is in Langfuse's own model list (US$ 0.10 per million input tokens, US$ 0.50 per million
output tokens, the same as `LAYOVER_PRICE_*` in the settings; checked 2026-12-09), so no model definition
had to be added to the project. If the price changes or Langfuse drops the model, a custom model definition
(Settings, Models in the Langfuse project) with these prices per token takes over.

The cost the API shows (`usage.cost_usd`) is computed in the code from the same prices and the tokens kept in
the state. The two are close but not equal: the code prices every input token as a fresh one, while Langfuse
splits the input into fresh and cached tokens and prices each part by its own rate.

## Configuration

| Variable | Default | |
|---|---|---|
| `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY` | empty | Tracing is on only when both are set |
| `LANGFUSE_BASE_URL` | `https://cloud.langfuse.com` | The EU cloud. The SDK's own variable name |

The values go through `layover.config.Settings` and are handed to the SDK explicitly. A failure of Langfuse never
breaks a conversation.

## When the traces are sent

Langfuse sends in the background every few seconds, but the API runs in a container that stops after a few idle
minutes, and what is still queued then is lost. So `ConversationService._run_lease` calls `Tracing.flush()` **once per
request**, after it has given the conversation's lease back (a conversation never stays locked while Langfuse is
slow), when the request ran the graph at least once: a message, a resume after a decision, the end of a cut run, and
also when a run raised. A poll (`get`) that runs nothing, a refused message and a decision recorded while another
request holds the lease send nothing. `close()` flushes once more. With tracing off there is no client and the call
does nothing. A flush that fails is logged and swallowed.

**How long a flush can block** (Langfuse SDK 5.3.0, OpenTelemetry 1.46.1, read in the installed code and measured
on 2026-12-12 against addresses that do not answer, with made-up keys and no real call):

- `Langfuse.flush()` runs `force_flush` of the span processor, which exports what is queued **synchronously**. Its
  `timeout_millis` argument is not used (an open issue of OpenTelemetry Python, `#4568`), so the bound comes from
  the exporter instead: every export has a deadline of `LANGFUSE_TIMEOUT`, **5 seconds by default**, covering all
  its attempts and the waits between them.
- Measured: a refused connection, an address nobody answers and a name that does not resolve all gave a flush of
  **5.0 s** (3.0 s for the unresolvable name). The retries wait 1, 2, 4... seconds, but never past the deadline.
- So a Langfuse that is down costs **up to about 5 s per request that ran the graph**, however many runs it made (a
  request that finishes a cut run, resumes a decided pause and takes a message flushes once). The score and media
  queues that `flush` also joins are empty here, because the service writes no scores.
- Not measured: a flush that arrives while the background worker is itself in the middle of a failing export waits
  for that one (at most 5 s) before its own, so the worst case in an outage is about twice the figures above.
- Setting `LANGFUSE_TIMEOUT` (read by the SDK itself, in seconds) lowers the bound; it is not a project setting.

## The tests never trace

`scripts/com_chaves.py` puts the Langfuse keys into the environment of every command, `pytest` included. An
autouse fixture in `tests/conftest.py` removes every `LANGFUSE_*` variable from each test that is not marked
`live`, so those tests build services with tracing off, and `tests/observability/test_tracing.py` checks it.

Only one test sends anything, and only with `-m live`:

```
python scripts/com_chaves.py uv run pytest -m live -k tracing -s -o faulthandler_timeout=60
```

It plays the whole `delay-5h` story with the real model, flushes, reads the session back through Langfuse's public
API (read-only) and checks the session, the two traces, the rule search, `approval_wait_seconds` and the cost. It
prints the conversation's id, so the session can be opened in Langfuse.
