# Deployment

The demo runs at <https://layoverproject.vercel.app>. One Vercel project serves the page and the API at the same address,
so there is no CORS between them. Every push to `main` publishes.

Production runs in `live` mode since 2026-12-14, on a database of its own. Preview deployments (pull requests) stay in
`scripted` mode on the test database, so a pull request never spends a token on Vercel.

| What | Where | Cost |
|---|---|---|
| Page (`web/`, static export) | Vercel, service `web` | Hobby plan, no card |
| API (`Dockerfile`) | Vercel, service `api`, a container in `gru1` (São Paulo) | Hobby plan, no card |
| PostgreSQL with pgvector | Neon, São Paulo | Free plan |
| Traces and eval scores | Langfuse Cloud (EU) | Free plan |
| Model and embeddings | OpenAI, one project with a monthly cap | Paid, capped |

[`vercel.json`](../vercel.json) describes both services and the rewrites: `/api/*` and `/health` go to the API, everything
else to the page. The container sleeps when idle; the first request after hours of silence took 5.3 s (measured once, on
2026-12-12, in scripted mode), and the next ones about 0.3 s.

## Variables of the API

They live in the Vercel project (Settings > Environment Variables), never in the repository.
The live values are set for Production only; Preview has its own `DATABASE_URL` and `LAYOVER_MODE`.

| Name | Scripted demo | Live demo |
|---|---|---|
| `DATABASE_URL` | required | required: a database of its own, indexed by `bootstrap` in `live` |
| `LAYOVER_MODE` | `scripted` | `live` |
| `PORT` | `8000` | `8000` |
| `OPENAI_API_KEY` | not used | required |
| `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY`, `LANGFUSE_BASE_URL` | optional | set, to trace each conversation |
| `LAYOVER_IP_HASH_SALT` | not used | a long random value: the visitor's IP is stored only as a salted hash |
| `LAYOVER_CLIENT_IP_HEADER` | not used | `x-vercel-forwarded-for` |
| `LAYOVER_CHAT_MAX_OUTPUT_TOKENS` | not used | `500` (the default is 4,000); the longest whole conversation of the evals used 298 |
| `LAYOVER_DAILY_CONVERSATION_CAP`, `LAYOVER_PER_IP_CONVERSATION_CAP`, `LAYOVER_MAX_TURNS` | not used | optional: 30, 15 and 12 by default |

A changed variable only takes effect in a new deployment.

## Prepare a database

```bash
DATABASE_URL=... OPENAI_API_KEY=... LAYOVER_MODE=live uv run python -m layover.bootstrap
```

It creates the tables and indexes Resolution 400 with OpenAI's embedder. Scripted and live modes use different embedders,
whose vectors cannot be compared, so **do not share one database between them**.

## Check a deployment

```bash
python scripts/smoke.py https://layoverproject.vercel.app
```

It reads `/health`, `/api/scenarios` and the two pages. It opens no conversation, so it spends nothing.

## Stop the spending, or everything

- **Stop the model, keep the demo:** `LAYOVER_DAILY_CONVERSATION_CAP=0` and redeploy. Every new conversation is scripted. A
  conversation already open in `live` mode keeps its remaining turns (12 at most).
- **Stop the model at once:** disable the OpenAI key. Open conversations then end with an error.
- **Take the demo down:** delete the Vercel project, the Neon database and the OpenAI key, in that order.
