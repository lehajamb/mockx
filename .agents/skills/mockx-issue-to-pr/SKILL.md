---
name: mockx-issue-to-pr
description: Implement one MockX C++20 migration issue from its GitHub URL, update its project status, validate behavior through real consumers, and publish one PR for the maintainer to review and merge.
---

# MockX issue to PR

Start with `$mockx-issue-to-pr https://github.com/lehajamb/mockx/issues/<number>`. Follow [AGENTS.md](../../../AGENTS.md) and the issue’s entry in the [migration plan](../../../doc/cpp20-migration/README.md). If asked for a plan or dry run, perform read-only checks and describe the next actions. Leave GitHub, branches and working files untouched in that mode.

## Check, then claim

1. Before editing, verify the authenticated GitHub login, repository and write access, default branch `main`, and the current remote main SHA. Read the open issue, acceptance criteria, milestone and prerequisite milestones in the plan. Check open blockers, including GitHub’s `issues/<number>/dependencies/blocked_by` endpoint. Check the issue’s item in [project 1](https://github.com/users/lehajamb/projects/1), permission to update it, and its actual Status options. Report an access failure or an unmet prerequisite before claiming the issue.
2. Find existing work through the issue’s closing PR links (GitHub GraphQL `closedByPullRequestsReferences`), local worktrees, and remote branches and PR heads with the `codex/<number>-` prefix. A draft can exist before its closing link is set. On retry, read outstanding review threads and check the matching PR’s latest commits and CI. Resume that same branch and PR. If its worktree is gone, recreate one from the existing remote head. If ownership is ambiguous or the issue is already closed, report what you found before changing anything.
3. Set the **issue’s project item** to `In Progress` and read it back. For new work, fetch the verified remote and create an isolated worktree on `codex/<number>-<short-name>` from the fetched `main` commit. Leave other branches and uncommitted changes intact. If a write gives an uncertain result, read back the item, branch or PR before retrying.

## Decide from the consumer’s point of view

For each consequential choice, identify who consumes the behavior, what they need to learn from MockX, and which choice could mislead them. Inspect the contract, trace the real consumer, or run the smallest experiment that distinguishes the alternatives. If that evidence settles a choice inside the agreed scope, make it and record the evidence in the PR.

For example, a strategy may already have FIFO priority when a historical trade arrives. A price-capped IOC lets the live book award that fill. A test placing a strategy order ahead of the historical passive order distinguishes that behavior from forcibly filling the recorded counterparty. Use this same reasoning to identify what a port must preserve.

REST and `/ui` stay Python-hosted. Both hosts expose the agreed WebSocket contract. Preserve protocol behavior, order and report sequencing, simulation time, recovery, and persistence semantics. Implement new capabilities where the plan or issue specifies them. If a choice would change the agreed architecture, functionality, contract or scope, explain the evidence, recommended change and consequence for users. Obtain explicit maintainer approval **before implementing the deviation**.

## Implement and qualify

- Map every acceptance criterion to an observable result. For a port, record the pinned Python reference identified in the plan, run identical inputs against the candidate, and compare ordered effects, including relevant failure and recovery cases. Use the migration tooling as it lands. For a reported defect, first demonstrate it with a failing regression test.
- Keep existing component boundaries. Prefer straightforward C++20, RAII and explicit ownership. Comment the reason for a priority rule, lifetime or synchronization boundary where a later edit could break it. Use [the native market-feed client](../../../examples/cpp_market_feed/README.md) as a performance reference. Profile a suspected bottleneck before adding complexity. Remove superseded Python behavior at its agreed cutover.
- Run targeted tests, the full `python -m pytest -q` suite, and applicable native CTests from the issue worktree. Exercise an unchanged example every time. The small default is `python -m pytest -q -rs tests/test_coinapi_integration.py` with synthetic data and real sockets. Confirm the smoke executed. Apply the repository’s Conda instructions and verify imports resolve to the candidate worktree.
- At an affected FIX/SOR or ITCH/GLIMPSE boundary, exercise real consumers. The [SOR](../../../examples/cpp_sor/README.md) and [feed](../../../examples/cpp_market_feed/README.md) live CTests require `MOCKX_SOR_ENABLE_LIVE_TEST` and `MOCKX_FEED_ENABLE_LIVE_TEST` respectively. For hot-path changes compare base and head Release builds on the same machine and workload. Report functional parity and measured capacity separately.
- If an example fails, reproduce the mismatch and check the venue first. Fix a venue regression in the venue. If an edit under `examples/` is necessary, put the reproduction, expected/actual behavior, proposed edit and rationale in the **same draft PR**. Use an in-scope regression test to show the failure. Wait for the maintainer’s explicit approval of that proposal **before editing the example**.

## Publish and hand off

Use the [PR body template](assets/pull-request.md). Replace its prompts with evidence from this issue, including a Mermaid diagram that explains the actual change. Check the full diff for the issue and run `trail check` before committing and publishing. Fix recoverable test or CI failures. Keep the PR in draft while a required check fails, cannot run, or a proposed deviation awaits approval. Report optional skips with their reasons. Once the implementation checks pass and any deviation has been approved, open the PR ready for review or mark the existing draft ready.

Open or update one PR against `main`. Put exactly one standalone `Closes #<number>` line in its body. Read back the base branch, head, draft state and `closingIssuesReferences` (for example with `gh pr view`), and verify the link identifies only the requested issue. Check available CI results for the published head and verify the board still shows `In Progress`. Give the maintainer the PR URL, results, and remaining limitations. The maintainer reviews and merges. Leave auto-merge off and leave issue closure to the merge.
