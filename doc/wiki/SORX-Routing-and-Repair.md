# SORX Routing and Repair

A routing ticket joins two named groups of already assigned pads without breaking any connection that existed before. It starts from the accepted native board, creates an isolated candidate and checks the exact candidate bytes. **A `PASS_CONNECTIVITY_ONLY` result does not approve promotion or fabrication.** Applicable electrical, high-speed, power and mechanical reviews still apply.

This workflow follows the current [one-connection runbook](https://github.com/lehajamb/mockx/blob/b0d8987db1022686b7114b92bdd226ff17e239e5/examples/sorx_appliance/docs/routing-runbook.md) and [routing gate implementation](https://github.com/lehajamb/mockx/blob/b0d8987db1022686b7114b92bdd226ff17e239e5/examples/sorx_appliance/hardware/tools/routing_gate.py). Use a fresh branch from the source revision documented in this wiki; the runbook's original development branch name is historical.

## Read the bound queue first

From the repository root:

```powershell
python examples/sorx_appliance/tools/routing_status.py
python examples/sorx_appliance/tools/routing_status.py --net OE_JTAG_PU
python examples/sorx_appliance/tools/routing_status.py --inputs
```

The queue binds saved refilled DRC to the native PCB, project/rules, custom libraries and tool-image identity. If a hash or report is missing or stale, stop using those counts as current evidence. Reproduce native checks and investigate the discrepancy; do not change the ledger merely to make the warning disappear.

At the recorded checkpoint there are 30 required opens and 93 other findings. The purpose of a ticket is a verified connection, not merely a lower total. A DRC endpoint may identify a track or zone on an island instead of a pad. Resolve it against the native PCB and schematic.

## Define one repair

Record these fields before editing:

| Ticket field | Required detail |
|---|---|
| Accepted parent | Native PCB SHA-256 from the bound queue |
| Target | Net and two specific component pads on separate same-net islands |
| Protected neighbors | Adjacent nets and already connected pad groups |
| Edit area | Local allowed geometry and layers |
| Allowed detours | Named neighboring nets with a reviewed reason, if any |
| Success | Target pads join, existing groups stay connected, no new findings and fewer required opens |
| Engineering class | Low-speed, ground, power, high-speed, analog/timing or another explicitly reviewed class |

For example, `OE_JTAG_PU` includes R49.2, U10.18 and U10.29. Those names do not prove which pair is still open: inspect the present islands before selecting endpoints. If a label is ambiguous, the gate accepts the unique pad UUID.

Choose a local low-speed connection or ground pin with a clear continuous return path first. The U13.4 supply and U13.19 Ethernet transmit line require coordinated, class-specific fanout work. Ordinary signal routing is not an acceptable substitute for power or high-speed review.

## Create an isolated candidate

The following prepares a unique scratch directory without altering the active project. It does not route or approve anything:

```powershell
$hw = 'examples/sorx_appliance/hardware'
$ticket = 'route-' + [guid]::NewGuid().ToString('N')
$hostJob = Join-Path "$hw/runs" $ticket
New-Item -ItemType Directory -Path $hostJob -ErrorAction Stop | Out-Null
Copy-Item -LiteralPath "$hw/hw/sorx.kicad_pcb" -Destination "$hostJob/candidate.kicad_pcb"
Copy-Item -LiteralPath "$hw/hw/sorx.kicad_pro" -Destination "$hostJob/candidate.kicad_pro"
if (Test-Path -LiteralPath "$hw/hw/sorx.kicad_dru") {
    Copy-Item -LiteralPath "$hw/hw/sorx.kicad_dru" -Destination "$hostJob/candidate.kicad_dru"
}
$parentSha = (Get-FileHash -LiteralPath "$hw/hw/sorx.kicad_pcb" -Algorithm SHA256).Hash.ToLowerInvariant()
$job = "/work/hardware/runs/$ticket"
```

Keep the candidate's project and optional custom rules at the same basename as its PCB. Preserve footprint resolution through the pinned launcher's same-checkout library alias. Make the scoped edit on `candidate.kicad_pcb`, not the active board. Keep scratch boards out of Git.

A routing helper produces proposals. For ground, `ground_stitch.py` accepts `--target REF.PAD --trace-escapes`; its remaining-ground status is global. `route_completion.py left` omits ground and is not an acceptance check. Try at most one alternative that addresses a different cause, then retain the rejected evidence and reconsider the ticket.

## Gate exact connectivity

Set `$fromPad` and `$toPad` to the two inspected endpoints; `$parentSha` must agree with the accepted ticket, not just an arbitrary current file. The gate output directory must not already exist.

```powershell
$launcher = './examples/sorx_appliance/hardware/tools/env/run.ps1'
$pcb = '/work/hardware/hw/sorx.kicad_pcb'
# Set $fromPad and $toPad from the reviewed ticket before running.
& $launcher -ToolArgs @('python3','routing_gate.py',$pcb,"$job/candidate.kicad_pcb",
    '--parent-sha256',$parentSha,'--join',$fromPad,$toPad,'--out',"$job/gate")
if ($LASTEXITCODE -ne 0) { throw 'Connection check failed; do not promote' }
```

The gate uses fresh native KiCad processes for parent and candidate, refills zones and compares actual same-net pad groups with native DRC. It refuses stale parent hashes, different/missing project rules, mismatched custom rules, altered checked inputs or an active native project that differs from the routing ledger.

| Check | What must hold |
|---|---|
| Fixed geometry and pads | Non-routing geometry and pad inventories unchanged |
| Existing connected groups | Every previous pad group remains connected on the same net |
| Requested join | Two previously separate same-net islands become one |
| Copper ownership | Retained copper keeps its net; locked copper is unchanged |
| Scope | Changed copper touches only target nets and explicitly allowed detours |
| Native agreement | Geometric pad-island counts agree with native DRC |
| Findings | No new non-open fingerprints, including increased multiplicity |
| Opens and holes | No net gains opens; total required opens decreases; no duplicate via sites |
| Evidence binding | Input hashes remain unchanged and worker reports match inspected board bytes |

The gate supports repeated `--join PAD_A PAD_B` and repeated `--allow-net NAME`. Add an allowed neighboring net only when the ticket already documents that detour. It is not a blanket waiver.

Success writes `comparison.json` with `PASS_CONNECTIVITY_ONLY`, image identity, parent/candidate hashes, touched nets and report hashes. Failure retains diagnostic output where available. The command never modifies or promotes either PCB.

```mermaid
flowchart LR
    A["Accepted board and bound queue"] --> T["Named connection ticket"]
    T --> C["Isolated candidate"]
    C --> G{"Connectivity gate"}
    G -->|"Fail"| D["Keep rejection evidence"]
    G -->|"PASS_CONNECTIVITY_ONLY"| E["Class-specific engineering review"]
    E -->|"Pass"| P["Promote exact bytes and native recheck"]
    P --> L["Update accepted ledger bindings"]
    L --> R["Release gates remain separate"]
```

## Review the electrical consequences

A zero-new-DRC result does not establish engineering suitability.

| Changed area | Additional review |
|---|---|
| Power or ground | Required current, conductor width, voltage drop, supply/return path, decoupling and protection |
| PCIe, Ethernet or USB | Actual path lengths/skew, coupling, spacing, layer transitions, reference continuity and connector transitions |
| Timing or analog | Signal integrity, return/reference integrity and the applicable measurement or noise constraints |
| Component-adjacent routing | Pad geometry, soldering/process constraints and mechanical access affected by the route |

Use the [electrical resume](https://github.com/lehajamb/mockx/blob/b0d8987db1022686b7114b92bdd226ff17e239e5/examples/sorx_appliance/hardware/docs/electrical-resume.md), [power-routing audit](https://github.com/lehajamb/mockx/blob/b0d8987db1022686b7114b92bdd226ff17e239e5/examples/sorx_appliance/hardware/docs/power-routing-audit.md) and [high-speed resume](https://github.com/lehajamb/mockx/blob/b0d8987db1022686b7114b92bdd226ff17e239e5/examples/sorx_appliance/hardware/docs/high-speed-resume.md) as source-bound engineering records. They distinguish integrated stages from isolated proofs. A historical candidate that passed its own limited checks is not automatically suitable for today's parent.

## Promote once, then recheck native bytes

Promotion is a deliberate engineering action after both connectivity and applicable class-specific checks pass. Copy only the exact passing candidate to the active PCB and verify its SHA-256 before and after. Do not regenerate or reroute it during that step.

Reopen and check the native project through the pinned launcher, using a new durable evidence directory. This command **produces new evidence** and belongs to an engineering repair, not routine read-only wiki/status inspection:

```powershell
$hw = 'examples/sorx_appliance/hardware'
$review = 'native-recheck-' + [guid]::NewGuid().ToString('N')
New-Item -ItemType Directory -Path "$hw/validation/$review" -ErrorAction Stop | Out-Null
$out = "/work/hardware/validation/$review"
& $launcher -ToolArgs @('python3','verification_worker.py','board',$pcb,
    "$out/board-check.json",'--drc',"$out/drc-stored.txt")
if ($LASTEXITCODE -ne 0) { throw 'Native recheck failed; retain the previous accepted board' }
```

Worker exit zero means reports were produced. Inspect model mismatches, duplicate-via lists, stored DRC and the newly produced `drc-refilled.txt`. Compare finding fingerprints, existing pad groups and per-net counts with the passing candidate. An equivalent endpoint choice on a still-open island is acceptable; a newly separated group is not. If source bytes or results disagree, promotion has failed and the previous accepted board must remain authoritative.

Keep exact commands/statuses, image ID, parent/candidate hashes and class-specific evidence paths. The [release guide](https://github.com/lehajamb/mockx/wiki/SORX-Verification-and-Release) explains how full verification differs from this routing check.

## Record the decision

Only after an exact native recheck:

1. For an accepted repair, replace the ledger's `inputs` with current `routing_status.py --inputs` output. Set `report` to the durable appliance-relative refilled DRC path and `report_sha256` to its SHA-256.
2. Append a decision using the existing fields: ID, result, parent/candidate hashes, nets, concise lesson and evidence path.
3. For a rejected attempt, append only the decision. Leave active board and report bindings untouched; use a null candidate hash if no candidate was produced.
4. Rerun the queue. Commit the accepted change plus its evidence, or the rejected decision plus its evidence. Keep scratch candidates outside tracked source.

The [routing ledger](https://github.com/lehajamb/mockx/blob/b0d8987db1022686b7114b92bdd226ff17e239e5/examples/sorx_appliance/docs/routing-ledger.json) is a decision record, not an authorization bypass.

### Why total opens are insufficient

The historical ordinary-21 candidate reduced opens from 36 to 31 but split ground to C64.2. The [pad-group audit](https://github.com/lehajamb/mockx/blob/b0d8987db1022686b7114b92bdd226ff17e239e5/examples/sorx_appliance/hardware/validation/ordinary-completion-proof-01/ground-split-audit.json) exposes that regression; all 25 sampled local via positions in its [feasibility grid](https://github.com/lehajamb/mockx/blob/b0d8987db1022686b7114b92bdd226ff17e239e5/examples/sorx_appliance/hardware/validation/ordinary-completion-proof-01/c64-via-feasibility-grid.json) failed. Repeating those offsets or replacing today's board with the old candidate is not a new hypothesis.

The [power-bridge proof](https://github.com/lehajamb/mockx/blob/b0d8987db1022686b7114b92bdd226ff17e239e5/examples/sorx_appliance/hardware/validation/power-bridge-proof-01/strong-gate-review.json) instead removed three opens without increasing any other net's count. These are specific development results, not general waivers. The [consolidation record](https://github.com/lehajamb/mockx/blob/b0d8987db1022686b7114b92bdd226ff17e239e5/examples/sorx_appliance/hardware/validation/consolidation-20261118/README.md) also reran both historical cases through the final checker without promoting either board.
