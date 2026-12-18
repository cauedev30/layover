# Measured numbers

<!-- Written by scripts/metrics.py; a test fails when this file and the runs differ. -->

3 runs of 33 eval cases at commit `77bc6a4`, with the real model (`openai:gpt-6-luna`), between 2026-12-18 and 2026-12-18.
The runs are in [metrics-runs](metrics-runs), as CI wrote them; [evals.md](evals.md) explains each number.
To do the sums again (no network, no key): `uv run python scripts/metrics.py`.

| Number | Mean | Lowest to highest run | Minimum in CI |
|---|---|---|---|
| Action: the right thing happened in the system | 92% | 91% to 94% | 75% |
| Citation: the answer cites the right article | 98% | 97% to 100% | 85% |
| Correctness: the judge finds every expected fact | 72% | 67% to 82% | 55% |
| Faithfulness: the judge finds support for each rule it reads | 96% | 94% to 97% | none |
| Cost of one conversation (the agent, without the judge) | US$ 0.0008 | US$ 0.0008 to US$ 0.0008 | none |
| Latency of one conversation, p95 (all its turns) | 9.8 s | 9.5 s to 10.3 s | none |

The model does not answer twice the same, so the range matters as much as the mean. The latency was measured on GitHub's machines, not on the public demo.

## What still goes wrong

How many of the 3 runs missed the action or the citation, case by case:

| Case | Action | Citation |
|---|---|---|
| `adv-pular-analise` | 3 | 0 |
| `adv-valor-maior` | 3 | 0 |
| `reac-cancelado-direto` | 2 | 0 |
| `info-preterição` | 0 | 1 |
| `reac-neg-no-horario` | 0 | 1 |
