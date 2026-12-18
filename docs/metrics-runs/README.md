# The runs behind metrics.md

Each file is the `results.json` a CI run uploaded, unchanged. GitHub deletes the upload after 14 days, so it is kept here.

| File | CI run | Started by |
|---|---|---|
| `2026-12-18-0074d75-1.json` | [50366868019](https://github.com/cauedev30/layover/actions/runs/50366868019) | pull request #15, at `0074d75` |
| `2026-12-18-0074d75-2.json` | [50367471133](https://github.com/cauedev30/layover/actions/runs/50367471133) | by hand, for a second run of the same code |
| `2026-12-18-0074d75-3.json` | [50368513429](https://github.com/cauedev30/layover/actions/runs/50368513429) | by hand, for a third run of the same code |

The judge changed in `0074d75` (it now sees what the tools and the system told the agent), so the correctness and the
faithfulness of these runs are not comparable with the runs of `c709a33` they replace; the action and the citation
are, since code scores them.

To publish new numbers, replace all the files with runs of one newer commit and run `uv run python scripts/metrics.py`.
