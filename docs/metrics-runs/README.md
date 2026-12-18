# The runs behind metrics.md

Each file is the `results.json` a CI run uploaded, unchanged. GitHub deletes the upload after 14 days, so it is kept here.

| File | CI run | Started by |
|---|---|---|
| `2026-12-18-77bc6a4-1.json` | [50393960710](https://github.com/cauedev30/layover/actions/runs/50393960710) | pull request #16, at `77bc6a4` |
| `2026-12-18-77bc6a4-2.json` | [50394895999](https://github.com/cauedev30/layover/actions/runs/50394895999) | by hand, for a second run of the same code |
| `2026-12-18-77bc6a4-3.json` | [50395818659](https://github.com/cauedev30/layover/actions/runs/50395818659) | by hand, for a third run of the same code |

The judge changed in `0074d75` (it now sees what the tools and the system told the agent), so the correctness and the
faithfulness of runs from `0074d75` on are not comparable with the runs of `c709a33`; the action and the citation are,
since code scores them. `77bc6a4` uses the same judge as `0074d75`, so all four are comparable between those two.

To publish new numbers, replace all the files with runs of one newer commit and run `uv run python scripts/metrics.py`.
