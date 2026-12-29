# MockX correctness review archive

Each review records a specific code revision. The animations illustrate observed failures. The downloadable archives include the reproduction evidence.

| Reviewed revision | Review | Evidence |
| --- | --- | --- |
| `a3e192b6` → `7313bb07` | [Ten original scenarios and follow-up checks](reviews/a3e192b/README.md) | [Open findings](reviews/a3e192b/open-findings.md) · [Download ZIP](reviews/a3e192b/mockx-review-a3e192b.zip) |
| `df4b6a7` | [PR #3](https://github.com/lehajamb/mockx/pull/3) | [Coverage](coverage.txt) · [Observations](observations.txt) · [FIX traces](wire-results.txt) · [GIF checks](gif-checks.txt) · [Download ZIP](MockX-review-df4b6a7.zip) |

**Merge hold for `7313bb07`** — Round 06 found that a cancel can remove a quote on another instrument (06-C01) and that equal configured owners can trade against each other (06-C02). Both findings remain open.
