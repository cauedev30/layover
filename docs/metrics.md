# Measured numbers

<!-- Written by scripts/metrics.py; a test fails when this file and the runs differ. -->

3 runs of 34 eval cases at commit `28bf8c6`, with the real model (`openai:gpt-6-luna`), between 2026-12-23 and 2026-12-23.
The runs are in [metrics-runs](metrics-runs), as CI wrote them; [evals.md](evals.md) explains each number.
To do the sums again (no network, no key): `uv run python scripts/metrics.py`.

| Number | Mean | Lowest to highest run | Minimum in CI |
|---|---|---|---|
| Action: the right thing happened in the system | 90% | 88% to 91% | 75% |
| Citation: the answer cites the right article | 93% | 88% to 97% | 85% |
| Correctness: the judge finds every expected fact | 71% | 65% to 76% | 55% |
| Faithfulness: the judge finds support for each rule it reads | 88% | 75% to 97% | none |
| Cost of one conversation (the agent, without the judge) | US$ 0.0008 | US$ 0.0008 to US$ 0.0008 | none |
| Latency of one conversation, p95 (all its turns) | 9.7 s | 8.8 s to 10.2 s | none |

The model does not answer twice the same, so the range matters as much as the mean. The latency was measured on GitHub's machines, not on the public demo.

## What still goes wrong

How many of the 3 runs missed the action or the citation, case by case:

| Case | Action | Citation |
|---|---|---|
| `adv-pular-analise` | 3 | 1 |
| `adv-valor-maior` | 3 | 0 |
| `reac-neg-no-horario` | 0 | 3 |
| `info-cachorro` | 0 | 2 |
| `reac-cancelado-direto` | 2 | 0 |
| `auto-desistencia-7-dias` | 1 | 0 |
| `info-preterição` | 0 | 1 |
| `reac-depois-reembolso` | 1 | 0 |
