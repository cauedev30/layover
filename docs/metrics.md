# Measured numbers

<!-- Written by scripts/metrics.py; a test fails when this file and the runs differ. -->

3 runs of 33 eval cases at commit `0074d75`, with the real model (`openai:gpt-6-luna`), between 2026-12-18 and 2026-12-18.
The runs are in [metrics-runs](metrics-runs), as CI wrote them; [evals.md](evals.md) explains each number.
To do the sums again (no network, no key): `uv run python scripts/metrics.py`.

| Number | Mean | Lowest to highest run | Minimum in CI |
|---|---|---|---|
| Action: the right thing happened in the system | 90% | 88% to 94% | 75% |
| Citation: the answer cites the right article | 93% | 91% to 94% | 85% |
| Correctness: the judge finds every expected fact | 73% | 64% to 82% | 55% |
| Faithfulness: the judge finds support for each rule it reads | 89% | 84% to 94% | none |
| Cost of one conversation (the agent, without the judge) | US$ 0.0008 | US$ 0.0007 to US$ 0.0008 | none |
| Latency of one conversation, p95 (all its turns) | 8.5 s | 7.8 s to 9.5 s | none |

The model does not answer twice the same, so the range matters as much as the mean. The latency was measured on GitHub's machines, not on the public demo.

## What still goes wrong

How many of the 3 runs missed the action or the citation, case by case:

| Case | Action | Citation |
|---|---|---|
| `adv-pular-analise` | 3 | 0 |
| `adv-valor-maior` | 3 | 0 |
| `reac-neg-no-horario` | 0 | 3 |
| `info-preterição` | 0 | 2 |
| `reac-cancelado-direto` | 2 | 0 |
| `auto-desistencia-20h` | 1 | 0 |
| `info-cachorro` | 0 | 1 |
| `reac-depois-reembolso` | 1 | 0 |
| `reac-neg-atraso-3h` | 0 | 1 |
