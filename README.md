# layover

[![CI](https://github.com/cauedev30/layover/actions/workflows/ci.yml/badge.svg)](https://github.com/cauedev30/layover/actions/workflows/ci.yml)

A LangGraph agent for a fictional airline, "Layover Linhas Aéreas", that answers passengers based on ANAC Resolution 400, rebooks on its own, and waits for a human to approve refunds above a limit.

**Work in progress.**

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
| `delay-5h` | A 5-hour delay. The refund is above the limit, so the graph **pauses**; `--decision approve` (default) or `reject` is the human's answer, and the graph resumes |
| `cancelled` | A cancelled flight. The agent lists free alternatives and rebooks on the first one |
| `withdrawal-24h` | A purchase made 20 hours ago. The refund is below the limit and is paid without a human |
| `delay-40min` | A 40-minute delay. The system denies the refund and the agent explains the right to information |

The output shows the passenger's lines, each tool the agent calls and what the system answered, and, in
`delay-5h`, the pause, the human's decision and the resume.

## Limits

- **The booking data is fictional.** The agent checks a claim against the booking (flight status, delay, fare, purchase date), not against what the passenger says. Here those bookings are four fixed scenarios in `src/layover/domain/scenarios.py`; a real airline would read them from its reservation and flight-status systems.
- **No identity check and no fraud detection.** The code decides whether the booking gives the right to a refund. It does not check who is asking.
