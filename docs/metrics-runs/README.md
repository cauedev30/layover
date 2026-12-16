# The runs behind metrics.md

Each file is the `results.json` a CI run uploaded, unchanged. GitHub deletes the upload after 14 days, so it is kept here.

| File | CI run | Started by |
|---|---|---|
| `2026-12-15-c709a33-1.json` | [49642093541](https://github.com/cauedev30/layover/actions/runs/49642093541) | pull request #12, at `4c57389` (its files are identical to the merge `c709a33`) |
| `2026-12-15-c709a33-2.json` | [49643297375](https://github.com/cauedev30/layover/actions/runs/49643297375) | the merge to `main` |
| `2026-12-16-c709a33-3.json` | [49799657380](https://github.com/cauedev30/layover/actions/runs/49799657380) | by hand, for a third run of the same code |

To publish new numbers, replace all the files with runs of one newer commit and run `uv run python scripts/metrics.py`.
