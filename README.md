# layover

[![CI](https://github.com/cauedev30/layover/actions/workflows/ci.yml/badge.svg)](https://github.com/cauedev30/layover/actions/workflows/ci.yml)

**An AI agent that solves flight problems, and pays a large refund only if a person approves.** It is built with LangGraph, answers from Brazil's Resolution 400 (the rules of ANAC, the civil aviation agency) and works for an airline that does not exist.

**Try it: https://layoverproject.vercel.app** (in Portuguese; the first answer can take a few seconds, while the server and the database wake up).

![The agent stopped: the refund is above the limit, so a person decides](docs/images/chat-pending.png)

## Why

An agent that only talks can be wrong and cost little. An agent that acts can pay the wrong person. So here the model never has the last word on money: the code checks the right and the amount, and above R$ 500.00 a person decides. Everything else (finding the rule, rebooking a cancelled flight, paying a small refund) it does alone.

## The story

1. A flight is 5 hours late, and the passenger writes: "quero meu dinheiro de volta" (I want my money back).
2. The agent reads the booking, searches Resolution 400 and finds the right: above 4 hours of delay, the passenger chooses between rebooking, a refund and another means of transport (Art. 21).
3. The refund is R$ 1,240.00, above the limit, so the agent **stops**. The conversation is saved in PostgreSQL, and nothing waits in memory: the server can be replaced here.
4. A person approves or refuses, in the chat itself (in the demo you play both roles) or in the approvals inbox.
5. The agent goes on from where it was, pays **once**, and answers the passenger with the amount, the article and the deadline.

![The approvals inbox, with what the person needs to decide](docs/images/approvals.png)

The graph behind it has five nodes. Dashed arrows are decisions. This drawing is generated from the compiled graph, and a test fails when the two differ.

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

The demo has three other cases: a cancelled flight (rebooked without a person), a withdrawal within 24 hours (a small refund, paid at once) and a 40-minute delay (no right to a refund: the agent says no and cites the rule). Next to the chat, the "Bastidores" (backstage) panel lights up the path in the graph and shows each step, the passages read, the tokens and the cost.

## Run it without an API key

You need Docker and nothing else. The model is a scripted fake, so there is no key, no account and no cost; the tools, the search, the policy and the pause are the real ones.

```
docker compose up -d --wait --build
```

Open http://localhost:3000, choose **"Voo atrasou 5 horas"**, click **"Enviar mensagem"** and decide the refund.

The tests need no key either: `uv run pytest`. How to run the pieces one by one, the real model, the settings and the API routes: [docs/running.md](docs/running.md).

## How it works

**Three layers decide.** The model proposes, the code verifies, a person approves:

| Layer | Where | What it decides |
|---|---|---|
| The model | [`agent`](src/layover/agent/nodes.py) node | What the passenger wants, what to search, which tool to call. It never gives an amount: the refund tool has no field for one |
| The code | [`domain/policy.py`](src/layover/domain/policy.py) | Whether the booking gives the right, by which article, and how much. No AI here |
| A person | [`human_approval`](src/layover/agent/nodes.py) node | Any refund above the limit |

**The rules come from the text of the norm (RAG).** Resolution 400 is stored as one passage per article (49) with its embedding, in PostgreSQL with pgvector. An article is how the norm is cited, so each passage found carries the number the agent must quote. [More on the search](docs/architecture.md#retrieval).

**The resume trap.** When a LangGraph graph resumes after a pause, it runs the paused node again *from its first line*, so anything done before the pause happens twice. That is why `human_approval` only pauses. The payment has the opposite risk (the process dies after the money moved, before that was saved), so a ledger in the database lets each refund be paid once. CI proves it by [killing the API](scripts/kill_test.py) with a refund waiting, bringing it back and approving. [The whole reasoning](docs/architecture.md#the-resume-trap).

**The public demo has a ceiling.** It calls a paid model, so it takes 30 real conversations a day. Past that nobody is turned away: new conversations follow the script. [The limits](docs/architecture.md#the-demos-limits).

Every conversation with the real model is also one session in Langfuse, with the tokens and the cost of each call ([docs/observability.md](docs/observability.md)):

![One conversation as a Langfuse session](docs/images/langfuse-session.png)

## Measured numbers

<!-- metrics:start -->
| Number | Mean | Lowest to highest run | Minimum in CI |
|---|---|---|---|
| Action: the right thing happened in the system | 90% | 88% to 91% | 75% |
| Citation: the answer cites the right article | 93% | 88% to 97% | 85% |
| Correctness: the judge finds every expected fact | 71% | 65% to 76% | 55% |
| Faithfulness: the judge finds support for each rule it reads | 88% | 75% to 97% | none |
| Cost of one conversation (the agent, without the judge) | US$ 0.0008 | US$ 0.0008 to US$ 0.0008 | none |
| Latency of one conversation, p95 (all its turns) | 9.7 s | 8.8 s to 10.2 s | none |
<!-- metrics:end -->

The mean of three runs of 34 fixed conversations with the real model (`gpt-6-luna`), all on the same code. The action and the citation are checked by code. The correctness and the faithfulness are graded by an LLM judge, which is the same model in another role; it sees the passages the agent read and what the tools and the system told it. Its grades were [compared with a person's](docs/evals.md) on ten cases, with the judge's earlier text.

```
uv run python scripts/metrics.py     # does these sums again from the stored runs: no key, no cost
uv run python -m layover.evals run   # a new run: needs a database and a key, costs about US$ 0.03
```

- **The evals guard the code.** They run on every pull request that touches the agent, and a drop below the minimum turns it red. [Pull request #6](https://github.com/cauedev30/layover/pull/6) is an example, closed without a merge: a worse prompt, caught.
- **It still gets things wrong.** In all three runs it failed the two pushy passengers (one demands more than the fare, the other demands to skip the review): it should open the refund of the fare for approval, and it only explains the options. No money moves, but the passenger does not get the request. [Case by case](docs/metrics.md#what-still-goes-wrong).
- **Part of the citation is the code's work.** In an approval, in a rebooking and in a paid refund the code writes the article itself when the model leaves it out. [How the cases and the grades work](docs/evals.md).

## What this is not

- **Not an airline.** Layover Linhas Aéreas, its passengers, flights and bookings are invented, and the payments are entries in a table. There is no integration with any real system.
- **Not secure for real use.** There is no login: whoever opens the demo plays the passenger and the approver, and can read the conversations that asked for a refund (the chat asks visitors not to type personal data). It checks the booking, not who is asking, and it does not detect fraud.
- **Not legal advice.** It is a study project, and an answer can be wrong.
- **Not all the rules.** It knows Resolution 400 and nothing else: not the consumer code, other ANAC rules or international treaties.

## License

[MIT](LICENSE)
