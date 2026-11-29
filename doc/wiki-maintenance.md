# Maintaining and publishing the MockX wiki

The canonical Markdown is in `doc/wiki/`. Its **20 topic pages** plus `_Sidebar.md` and `_Footer.md` are published unchanged to the separate [GitHub wiki](https://github.com/lehajamb/mockx/wiki) Git repository. This maintenance document stays in the source repository.

This refresh documents published source `b0d8987db1022686b7114b92bdd226ff17e239e5`, reviewed on 29 November 2026. Source and hardware image links are pinned to that revision. Navigation and maintenance links intentionally follow the wiki or repository `main`. The `.ua` architecture analysis describes `e45c06f`, not the newer hardware merge; retain its analyzed-revision qualification.

## Update the source

1. Check the latest published revision with `gh api repos/lehajamb/mockx/commits/main --jq .sha`, fetch it over the authenticated Git transport, and work in a fresh isolated checkout. Preserve unrelated working-tree files.
2. Review every existing page against implementation, tests, configurations and current example READMEs. Keep filenames stable because they determine wiki URLs. Add new pages to Home and the sidebar and check cross-links in both directions.
3. Update pinned source/image links, Home's revision statement, this document, and the footer's review date together. Prefer current code and tests over stale prose. The combined `doc/mockx-engine-scheduler.html` is historical; use the separate guides as supporting material. Interactive GitHub Pages documentation follows its own deployment.
4. Use absolute wiki URLs for cross-page links. They work in the repository viewer and wiki. Use fenced Mermaid for diagrams and Markdown tables for references.
5. For hardware, reconcile the current appliance README with dated verification records. Do not turn recorded evidence into claims of fresh verification, successful physical tests, promotion approval, or fabrication readiness. Document deferred work explicitly.
6. Recheck remote `main` before publication. If it advanced, review the intervening changes and repin affected documentation before delivery. Open a documentation-only PR; never change implementation to fit prose.

## Validate before publishing

Check all 22 Markdown files for page destinations, anchors, balanced fences, Mermaid syntax, tables and navigation coverage. Resolve every pinned source and image path at its specified commit. Confirm copied CLI flags, ports, environment variables, API payloads, configuration keys and shell syntax against the implementation. Model validation complements, but does not replace, lifecycle and protocol regression tests.

Use the prescribed Windows Conda environment in the same PowerShell session as the tests:

```powershell
. "C:\Users\lehaj\anaconda3\shell\condabin\conda-hook.ps1"
conda activate mockx
python -m pytest -q tests/test_readme_examples.py tests/test_time_control_api.py tests/test_api_lifecycle.py tests/test_replay_session_api.py tests/test_fix_ingress_pipeline.py tests/test_fix_ingress_batching.py tests/test_initial_book_packetization.py tests/test_websocket_market_data.py tests/test_replay_websocket_performance.py tests/test_replay_metrics_performance.py tests/test_fix_delivery_accounting.py
$replayTests = @(Get-ChildItem tests/test_coinapi_*.py | Select-Object -ExpandProperty FullName)
python -m pytest -q @replayTests
python -m pytest -q
```

These environment paths describe the maintainer's workstation. Other contributors should use the installation guide. Report skips and unavailable prerequisites; a failed suite is not a passing suite.

Read-only hardware checks, from the repository root:

```powershell
python examples/sorx_appliance/tools/validate_bootstrap.py
python examples/sorx_appliance/tools/routing_status.py
python examples/sorx_appliance/tools/routing_status.py --net OE_JTAG_PU
python examples/sorx_appliance/tools/routing_status.py --inputs
python -m pytest -q examples/sorx_appliance/tools/test_routing_status.py
```

Use the [toolchain guide](https://github.com/lehajamb/mockx/wiki/SORX-Toolchain-and-Provenance) for native KiCad/CadQuery prerequisites and test commands. Python tests, native-client smoke tests and CAD-dependent checks are separate results. The native smoke files under `examples/cpp_market_feed/tests/live_smoke.py` and `examples/cpp_sor/tests/live_smoke.py` are real integration coverage, despite their filenames. Full replay qualification requires an external capture and native client. Do not generate manufacturing evidence, run board-changing repair steps, produce export packages, or close hardware gates for a documentation-only refresh.

## Access and concurrent edits

The wiki is initialized and enabled. Use existing GitHub CLI credentials for a repository writer. The connected application account and CLI account may have different permissions; verify the CLI without printing its token:

```powershell
gh auth status
gh api repos/lehajamb/mockx --jq '.permissions'
```

If a future maintainer lacks access, an owner must grant repository write permission or publish using an authorized account. Authenticate interactively with `gh auth login --hostname github.com --git-protocol https --web` only when needed. Never paste tokens into prose or Git history.

Clone a fresh wiki checkout **before editing**, and record its HEAD. Compare existing managed pages with the last published source version to identify independent wiki edits. Reconcile those into `doc/wiki` before copying. Preserve unrelated wiki pages. Do not assume a same-named page is disposable.

## Publish the reviewed pages

Run from the source checkout. These command-local credential settings avoid changing the repository's SSH remote or global Git configuration:

```powershell
$wikiSource = (Resolve-Path -LiteralPath 'doc/wiki').Path
$wikiCheckout = Join-Path $env:TEMP ("mockx-wiki-" + [guid]::NewGuid().ToString('N'))
git -c credential.helper= -c 'credential.helper=!gh auth git-credential' clone https://github.com/lehajamb/mockx.wiki.git $wikiCheckout
if ($LASTEXITCODE -ne 0) { throw 'Wiki clone failed; check access.' }
$wikiBase = (git -C $wikiCheckout rev-parse HEAD).Trim()
```

After reconciling any independent edits, fetch immediately before copying. If HEAD changed, review the new commits and reconcile first:

```powershell
git -C $wikiCheckout -c credential.helper= -c 'credential.helper=!gh auth git-credential' fetch origin
if ($LASTEXITCODE -ne 0) { throw 'Wiki fetch failed.' }
$wikiRemoteHead = (git -C $wikiCheckout rev-parse '@{upstream}').Trim()
if ($wikiRemoteHead -ne $wikiBase) { throw 'Wiki advanced; reconcile before publishing.' }

$wikiFiles = @(Get-ChildItem -LiteralPath $wikiSource -Filter '*.md' -File | Select-Object -ExpandProperty Name)
foreach ($name in $wikiFiles) {
    Copy-Item -LiteralPath (Join-Path $wikiSource $name) -Destination (Join-Path $wikiCheckout $name)
}
git -C $wikiCheckout diff --check
git -C $wikiCheckout diff --stat
git -C $wikiCheckout diff
```

Review the diff and all newly added files (untracked files do not appear in ordinary `git diff`). Removing a source file does not automatically delete its published page; handle intentional removals explicitly. Stage only the managed filenames:

```powershell
git -C $wikiCheckout add -- $wikiFiles
git -C $wikiCheckout diff --cached --check
if ($LASTEXITCODE -ne 0) { throw 'Fix staged whitespace errors.' }
git -C $wikiCheckout diff --cached --stat
git -C $wikiCheckout commit -m "docs: refresh MockX wiki from reviewed main"
if ($LASTEXITCODE -ne 0) { throw 'No wiki commit created; inspect the output.' }
git -C $wikiCheckout -c credential.helper= -c 'credential.helper=!gh auth git-credential' push origin HEAD
if ($LASTEXITCODE -ne 0) { throw 'Wiki push failed; do not force-push.' }
```

A rejected concurrent push requires fetch and reconciliation, then the same checks again. Never replace wiki history. Keep canonical source and published Markdown byte-identical after reconciliation.

## Verify the live result

Verify every topic URL and compare all 22 published Markdown files with `doc/wiki`. Inspect Home, sidebar, footer, REST examples, scheduler/replay diagrams, hardware images, tables and release gates in a browser. Report unavailable visual checks separately from HTTP or Markdown validation.

Record the source revision, source PR, wiki commit, current test results, skips and remaining limitations in the delivery. This is a manual workflow; no automatic synchronization is installed.
