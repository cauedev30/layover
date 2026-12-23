# The runs behind metrics.md

Each file is the `results.json` a CI run uploaded, unchanged. GitHub deletes the upload after 14 days, so it is kept here.

| File | CI run | Started by |
|---|---|---|
| `2026-12-23-28bf8c6-1.json` | [51393551708](https://github.com/cauedev30/layover/actions/runs/51393551708) | pull request #17, at `28bf8c6` |
| `2026-12-23-28bf8c6-2.json` | [51394816824](https://github.com/cauedev30/layover/actions/runs/51394816824) | by hand, for a second run of the same code |
| `2026-12-23-28bf8c6-3.json` | [51395890889](https://github.com/cauedev30/layover/actions/runs/51395890889) | by hand, for a third run of the same code |

The judge changed in `0074d75` (it now sees what the tools and the system told the agent), so the correctness and the
faithfulness of runs from `0074d75` on are not comparable with the runs of `c709a33`; the action and the citation are,
since code scores them. `77bc6a4` and `28bf8c6` use the same judge as `0074d75`, so all four are comparable between them.

`28bf8c6` has 34 cases (33 before), and its means are lower than those of `77bc6a4` (citation 98%, faithfulness 96%). What
the agent reads changed only in the two cases with a 40-minute delay, and two runs of the old code on the same day
([51377768571](https://github.com/cauedev30/layover/actions/runs/51377768571),
[51378974665](https://github.com/cauedev30/layover/actions/runs/51378974665)) also came out lower (citation 95%, faithfulness 92%):
the rest is the variation of the model and of the judge between runs.

To publish new numbers, replace all the files with runs of one newer commit and run `uv run python scripts/metrics.py`.
