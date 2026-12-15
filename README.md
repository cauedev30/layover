# layover

[![CI](https://github.com/cauedev30/layover/actions/workflows/ci.yml/badge.svg)](https://github.com/cauedev30/layover/actions/workflows/ci.yml)

A LangGraph agent for a fictional airline, "Layover Linhas Aéreas", that answers passengers based on ANAC Resolution 400, rebooks on its own, and waits for a human to approve refunds above a limit.

**Work in progress.**

## How the agent works

The agent is a LangGraph graph with five nodes: `agent` (the model decides), `tools` (booking lookup, rule search, alternative flights, rebooking), `check_refund` (the code verifies the entitlement and the amount), `human_approval` (the graph pauses until a person decides) and `execute_refund` (the only node that refunds). Dashed arrows are routing decisions. This diagram is generated from the compiled graph by `python -m layover.agent.diagram --write` and checked by a test, so it cannot drift from the code.

<!-- graph:start -->
```mermaid
---
config:
  flowchart:
    curve: linear
---
graph TD;
	__start__([<p>__start__</p>]):::first
	agent(agent)
	tools(tools)
	check_refund(check_refund)
	human_approval(human_approval)
	execute_refund(execute_refund)
	__end__([<p>__end__</p>]):::last
	__start__ --> agent;
	agent -.-> __end__;
	agent -.-> check_refund;
	agent -.-> tools;
	check_refund -.-> agent;
	check_refund -.-> execute_refund;
	check_refund -.-> human_approval;
	execute_refund --> agent;
	human_approval -.-> agent;
	human_approval -.-> execute_refund;
	tools --> agent;
	agent -.-> agent;
	classDef default fill:#f2f0ff,color:#1e1b4b,line-height:1.2
	classDef first fill:#f2f0ff,color:#1e1b4b
	classDef last fill:#bfb6fc,color:#1e1b4b
```
<!-- graph:end -->

## Run it without an API key

You need Docker and nothing else: the model is a scripted fake, so there is no key, no account and no cost.

```
docker compose up -d --wait --build
```

Open http://localhost:3000 and play both roles:

1. Choose **"Voo atrasou 5 horas"**. The page shows the first line of the passenger in a card: click
   **"Enviar mensagem"**. This line already asks for the money back, so the agent asks for the refund at once.
   (A scripted conversation has no text field, because the fake model does not read what is written: from the
   second line on, the next line of the script is the one action, as a button.)
2. See what the agent did. The graph on the side lights up the path, with one row per step (at once here, because
   the script answers in an instant; with a real model the nodes light up one by one). The refund is above the
   limit (R$ 500,00), so the agent does not pay: it stops, and the chat shows
   **"O agente parou. Agora a decisão é sua."**
3. Decide in the chat: **"Aprovar R$ 1.240,00"** or **"Recusar"**. The agent tells the passenger what was
   decided. Then click the next suggested line ("Em quanto tempo recebo o dinheiro de volta?"): the agent
   answers with the refund deadline of Art. 29.

The same request is also in **Aprovações** (the attendant's inbox, in a second tab), where a refusal can carry a
reason for the passenger. Whichever decides first counts, and the refund is paid once.

![The four situations the visitor can play](docs/images/picker.png)

![The passenger waits for a human to decide the refund](docs/images/chat-pending.png)

![The approver sees the waiting request and decides](docs/images/approvals.png)

The same story runs as an end-to-end test in CI (the `e2e` job). To run the tests yourself, with the API running
on port 8000 (the stack above, or `uvicorn` as in "Run it locally"):

```
cd web
npm ci
npx playwright install chromium
npm run e2e
```

Without `E2E_BASE_URL`, the tests build the page and serve it on port 3000 themselves; with it, they visit the
page that is already up (`E2E_BASE_URL=http://localhost:3000 npm run e2e`). The tests add conversations and refund
requests to whatever database the API uses.

Run the tests with `uv run pytest`. The tests marked `integration` need a PostgreSQL with pgvector and are skipped
without one. To run them locally:

```
docker compose up -d --wait db
DATABASE_URL=postgresql://layover:layover@localhost:5432/layover uv run pytest -rs
DATABASE_URL=postgresql://layover:layover@localhost:5432/layover uv run python -m layover.rag.ingest
```

The last command stores the 49 articles of Resolution 400, one row each with its embedding, in `rule_chunks`.

To search the stored articles (the four closest to a question, with score, heading and first line):

```
DATABASE_URL=postgresql://layover:layover@localhost:5432/layover uv run python -m layover.rag.retriever "Meu voo atrasou mais de quatro horas. Posso pedir reembolso?"
```

The search fails, saying so, if the stored articles were embedded with another embedder than the one in use
(for example, ingested in `scripted` mode and searched in `live` mode): run the ingest again.

## Run it locally

The API keeps every conversation in PostgreSQL, so it needs a database (with pgvector). It runs in `scripted`
mode (the fake model), so no API key is needed.

```
uv sync
docker compose up -d --wait db
export DATABASE_URL=postgresql://layover:layover@localhost:5432/layover
uv run python -m layover.bootstrap
uv run uvicorn --factory layover.api.app:app_from_env
```

To run it with the real model, set `LAYOVER_MODE=live` and `OPENAI_API_KEY` before `bootstrap` (which then
embeds the rules with OpenAI) and before the API. The chat model is `openai:gpt-6-luna`; the settings below
are optional (`.env.example` lists them). `live` without the key stops the start with a clear message, and so does a database whose rules were
embedded by another embedder (or not loaded): run `bootstrap` with `LAYOVER_MODE=live` first. The API never
re-indexes on its own, because that calls the embedding API and costs money.

| Variable | Default | What it does |
|---|---|---|
| `LAYOVER_CHAT_MODEL` | `openai:gpt-6-luna` | The chat model, as `provider:model` (only `openai`) |
| `LAYOVER_CHAT_REASONING_EFFORT` | `none` | `none`, `low` or `medium`; temperature 0 is sent only with `none` |
| `LAYOVER_JUDGE_REASONING_EFFORT` | `low` | The same for the eval judge (`none`, `low` or `medium`); the agent keeps its own setting |
| `LAYOVER_CHAT_MAX_OUTPUT_TOKENS` | `4000` | Cap on one answer, reasoning tokens included |
| `LAYOVER_OPENAI_TIMEOUT_SECONDS` / `LAYOVER_OPENAI_MAX_RETRIES` | `15` / `1` | Bounds for the chat and embedding calls |
| `LAYOVER_RUN_DEADLINE_SECONDS` | `50` | After this long a request (all the runs under one lease) starts no new model call or rule search and ends with an apology; the service refuses to start if this plus one call (timeout x (retries + 1)) reaches the 2-minute lease |
| `LAYOVER_PRICE_INPUT_USD_PER_MTOK` / `..._CACHED_INPUT_...` / `..._OUTPUT_...` | `0.10` / `0.01` / `0.50` | Prices that turn tokens into the cost shown |
| `LAYOVER_DAILY_CONVERSATION_CAP` | `30` | In `live` mode, how many `live` conversations a day (UTC); past it a new conversation is born `scripted`, nobody is turned away. `0` closes the `live` mode |
| `LAYOVER_PER_IP_CONVERSATION_CAP` | `15` | The same for the conversations of one visitor a day, of any mode (needs `LAYOVER_IP_HASH_SALT`) |
| `LAYOVER_MAX_TURNS` | `12` | Passenger messages one conversation takes; the next one is `409 turn_limit_reached`. Both modes |
| `LAYOVER_IP_HASH_SALT` | empty | Secret that hashes each visitor's IP (HMAC-SHA256; the plain IP is never stored or logged). Empty: the per-visitor cap is off and the live service warns once |
| `LAYOVER_CLIENT_IP_HEADER` | empty | Header with the visitor's real IP behind a proxy (Vercel: `x-vercel-forwarded-for`); its first value is used. Empty: the connection's address. No other header is read |
| `LANGFUSE_PUBLIC_KEY` / `LANGFUSE_SECRET_KEY` | empty | With both set, every conversation is traced in Langfuse as one session ([docs/observability.md](docs/observability.md)); empty means no tracing |
| `LANGFUSE_BASE_URL` | `https://cloud.langfuse.com` | The Langfuse address (this is the EU cloud) |

`bootstrap` makes the tables and loads Resolution 400; run it once per database (running it again is safe: it only loads the rules again when the embedder differs).

To run the API in a container instead (it builds the image, starts PostgreSQL and the API, and runs the
bootstrap on every start), use `docker compose up -d --wait --build db api` (without `db api` it also builds and
starts the page); `python3 scripts/kill_test.py` then kills the API container in the middle of an approval and
checks that the conversation and the refund survive.

`python -m layover.api.openapi web/openapi.json` writes the API's OpenAPI document (it needs no database). The web
app generates its TypeScript types from that file, and CI fails when the checked-in copy is out of date.

The API listens on `http://localhost:8000`; `http://localhost:8000/docs` lists the routes. The browser may call it
from the origins in `LAYOVER_CORS_ORIGINS` (default `http://localhost:3000`).

### Web app

The screens live in `web/` (Next.js, TypeScript, Tailwind). With the API running on port 8000:

```
cd web
npm ci
npm run dev
```

The page is a static site (`npm run build` writes `web/out/`): it has no server code and holds no secret. The one
setting it reads is `NEXT_PUBLIC_API_URL` (default `http://localhost:8000`), the API's address; that address is
public by design, because the browser has to call it. The API must list the page's origin in
`LAYOVER_CORS_ORIGINS` (default `http://localhost:3000`, where `npm run dev` serves it). `npm run lint`,
`npm run typecheck`, `npm test` and `npm run build` are the checks CI runs.

Next to the booking strip the chat has a "Bastidores" panel. At the top it shows the agent's graph: the path lights
up while the agent works. Below, each turn has one row per step, in plain words ("Buscou na Resolução 400",
"Conferiu o direito e o valor", "Uma pessoa aprovou", "Pagou R$ 1.240,00"), and the technical side of a row (the
tool's name, its arguments and result, the rule passages) is folded under "Detalhes" or "Ver os N trechos". A click
on an article under an answer opens the passage the agent read, in the panel. A fixed footer keeps the totals in
view: tokens, cost and model calls. It reads the `steps` the API already returns, so it works in scripted mode,
without a key; there the footer says "Roteiro, sem modelo e sem custo" (no model, no cost). On a phone it opens
full screen from a "Ver bastidores" button.

![The Bastidores panel paused on the human approval](docs/images/backstage.png)

The refund story (`delay-5h`) over HTTP, in a second terminal:

```
curl -s localhost:8000/api/scenarios
# start a conversation; the answer has its "id" and the two "suggested_messages"
curl -s -X POST localhost:8000/api/conversations -H 'Content-Type: application/json'   -d '{"scenario_id": "delay-5h"}'
# send the first line (replace $ID); it asks for the refund, so the status is already "awaiting_approval"
curl -s -X POST localhost:8000/api/conversations/$ID/messages -H 'Content-Type: application/json'   -d '{"text": "Meu voo atrasou 5 horas, quero meu dinheiro de volta."}'
# the human's inbox: the pending request has an "id" ($REQUEST_ID)
curl -s 'localhost:8000/api/approvals?status=pending'
curl -s -X POST localhost:8000/api/approvals/$REQUEST_ID/decision -H 'Content-Type: application/json'   -d '{"decision": "approve", "note": "ok"}'
# the conversation is "active" again, with the refund confirmation
curl -s localhost:8000/api/conversations/$ID
# only now the second line: a message while the refund waits would be a 409 awaiting_approval
curl -s -X POST localhost:8000/api/conversations/$ID/messages -H 'Content-Type: application/json'   -d '{"text": "Em quanto tempo recebo o dinheiro de volta?"}'
```

| Route | Does |
|---|---|
| `GET /health` | `{"status": "ok"}` |
| `GET /api/scenarios` | the four demo scenarios, each with its `origin` and `destination` airport codes |
| `POST /api/conversations` | starts a conversation (`201`) |
| `GET /api/conversations/{id}` | the conversation as it is now; `status` is `active`, `awaiting_approval` or `running` (keep polling while it is one of the last two) |
| `POST /api/conversations/{id}/messages` | the passenger's next line (1 to 1,000 characters); `409 awaiting_approval` while a refund waits for a human, `409 conversation_busy` while another request is running the conversation (send again in a moment), `409 turn_limit_reached` when the conversation already has `LAYOVER_MAX_TURNS` messages |
| `GET /api/approvals?status=pending&limit=50` | the refund requests, waiting ones first, then newest first; `status` is `pending`, `approved`, `auto_approved`, `rejected` or `executed`, and absent means all. The query is lowercase, but the `status` in each answer is uppercase (`"EXECUTED"`). `limit` (default 50, 1 to 200, otherwise 422) is how many waiting ones and how many others, the newest of each |
| `POST /api/approvals/{request_id}/decision` | `{"decision": "approve" or "reject", "note": ...}`, the note with at most 500 characters; deciding twice changes nothing |

Every error has the shape `{"error": {"code": "...", "message": "..."}}`. The codes are `scenario_not_found`, `conversation_not_found` and `approval_not_found` (404), `awaiting_approval`, `conversation_busy` and `turn_limit_reached` (409), `invalid_request` (422), `mode_unavailable` (503, the conversation was made in a mode this server does not run, such as a `live` one read by a `scripted` server), `service_unavailable` (503, the database did not answer) and `internal_error` (500, anything else; both carry the CORS headers). A wrong path answers `not_found` (404), a wrong method `method_not_allowed` (405), and any other HTTP error `http_error`.

## Try the agent in the terminal

No API key, database or network needed: the model is a scripted fake, so every run tells the same story. Flight times and request ids change between runs, because they are relative to the moment you run it.

```
uv run python -m layover.agent.demo --scenario delay-5h
uv run python -m layover.agent.demo --scenario delay-5h --decision reject
uv run python -m layover.agent.demo --scenario cancelled
uv run python -m layover.agent.demo --scenario withdrawal-24h
uv run python -m layover.agent.demo --scenario delay-40min
```

| Scenario | What happens |
|---|---|
| `delay-5h` | A 5-hour delay. The first line already asks for the money back; the refund is above the limit, so the graph **pauses**; `--decision approve` (default) or `reject` is the human's answer, and the graph resumes. The second line asks how long the money takes (Art. 29) |
| `cancelled` | A cancelled flight. The agent lists free alternatives and rebooks on the first one |
| `withdrawal-24h` | A purchase made 20 hours ago. The first line is the request; the refund is below the limit and is paid without a human. The second line asks how long the money takes (Art. 29) |
| `delay-40min` | A 40-minute delay. The system denies the refund and the agent explains the right to information |

The output shows the passenger's lines, each tool the agent calls and what the system answered, and, in
`delay-5h`, the pause, the human's decision and the resume. Add `--steps` to also print what each node did in
every run (the model calls, the tools and the rule passages found, the policy's verdict, the approval and the
refund), one line per step.

With `--live` the same scenario runs on the real model, through the service the web app uses: it needs
`DATABASE_URL` (PostgreSQL with pgvector) and `OPENAI_API_KEY`, costs about US$ 0.001 per conversation, and
prints the conversation id, which is also its Langfuse session when the Langfuse keys are set. `--say "..."`
(repeatable) replaces the scenario's lines with your own.

```
uv run python -m layover.agent.demo --scenario delay-5h --live
uv run python -m layover.agent.demo --scenario delay-40min --live --say "Quanto posso levar de bagagem de mão?"
```

## Run it with a real model

Everything above runs on the scripted model. The same service runs on OpenAI's `gpt-6-luna` with
`LAYOVER_MODE=live` and an `OPENAI_API_KEY`: the agent then writes its own lines, chooses its tools and searches
Resolution 400 with OpenAI embeddings, while the refund policy, the limit and the pause stay in code.

1. `bootstrap` with `LAYOVER_MODE=live`, so the rules are embedded with the live embedder; the API refuses to
   start until they are ("Run it locally" lists the settings).
2. Start the API with `LAYOVER_MODE=live`, then play a scenario in the web app or in the terminal
   (`demo --live`, "Try the agent in the terminal").
3. Set the two Langfuse keys to see each conversation as a session, with the tokens and the cost of every call
   ([docs/observability.md](docs/observability.md)).

Measured on 2026-12-10: the `delay-5h` story with an approved refund made 5 model calls, 8,336 tokens, for
about US$ 0.001. A conversation made in one mode is read only by a server in the same mode (`mode_unavailable`).

![The same story on the real model, as a Langfuse session](docs/images/langfuse-session.png)

The agent's quality is measured on a fixed set of 30 passenger conversations ([docs/evals.md](docs/evals.md)).
`python -m layover.evals run [--langfuse]` runs them with the real model and the real judge (it spends cents),
prints the report and writes `results.json`; `python -m layover.evals gate results.json` fails when the numbers
are under the minimums in `evals/thresholds.json`. The evals also run in CI on every pull request that touches the agent, the rules or the evals themselves,
and the pull request turns red when the numbers drop ([docs/evals.md#ci](docs/evals.md#ci)); [pull request #6](https://github.com/cauedev30/layover/pull/6) is an example: a worse prompt that stops citing the Resolution, caught by the gate.

## Limits

- **The booking data is fictional.** The agent checks a claim against the booking (flight status, delay, fare, purchase date), not against what the passenger says. Here those bookings are four fixed scenarios in `src/layover/domain/scenarios.py`; a real airline would read them from its reservation and flight-status systems.
- **No identity check and no fraud detection.** The code decides whether the booking gives the right to a refund. It does not check who is asking.
