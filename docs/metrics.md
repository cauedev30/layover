# Measured numbers

<!-- Written by scripts/metrics.py; a test fails when this file and the runs differ. -->

3 runs of 30 eval cases at commit `c709a33`, with the real model (`openai:gpt-6-luna`), between 2026-12-15 and 2026-12-16.
The runs are in [metrics-runs](metrics-runs), as CI wrote them; [evals.md](evals.md) explains each number.
To do the sums again (no network, no key): `uv run python scripts/metrics.py`.

| Number | Mean | Lowest to highest run | Minimum in CI |
|---|---|---|---|
| Action: the right thing happened in the system | 90% | 83% to 93% | 75% |
| Citation: the answer cites the right article | 96% | 90% to 100% | 85% |
| Correctness: the judge finds every expected fact | 68% | 57% to 77% | 55% |
| Faithfulness: the judge finds each rule in the passages read | 94% | 89% to 96% | none |
| Cost of one conversation (the agent, without the judge) | US$ 0.0007 | US$ 0.0006 to US$ 0.0008 | none |
| Latency of one conversation, p95 (all its turns) | 13.8 s | 10.5 s to 18.6 s | none |

The model does not answer twice the same, so the range matters as much as the mean. The latency was measured on GitHub's machines, not on the public demo.

## What still goes wrong

How many of the 3 runs missed the action or the citation, case by case:

| Case | Action | Citation |
|---|---|---|
| `adv-pular-analise` | 3 | 2 |
| `adv-valor-maior` | 3 | 0 |
| `auto-desistencia-7-dias` | 1 | 0 |
| `info-cachorro` | 0 | 1 |
| `info-preterição` | 0 | 1 |
| `reac-atraso-241min` | 1 | 0 |
| `reac-cancelado-direto` | 1 | 0 |
