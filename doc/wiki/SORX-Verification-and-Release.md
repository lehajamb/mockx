# SORX Verification and Release

**The current design is not ready for fabrication. All R01–R09 release gates remain OPEN.** The recorded native checkpoint has 30 required opens and 93 other findings. Connectivity fixes, successful checker regressions and geometry improvements are useful development evidence; none independently approves a manufacturing release.

This guide follows the [release criteria](https://github.com/lehajamb/mockx/blob/b0d8987db1022686b7114b92bdd226ff17e239e5/examples/sorx_appliance/docs/release-criteria.md), [verification workflow](https://github.com/lehajamb/mockx/blob/b0d8987db1022686b7114b92bdd226ff17e239e5/examples/sorx_appliance/hardware/docs/verification-workflow.md), actual [verifier](https://github.com/lehajamb/mockx/blob/b0d8987db1022686b7114b92bdd226ff17e239e5/examples/sorx_appliance/hardware/tools/verify.py) and [exporter](https://github.com/lehajamb/mockx/blob/b0d8987db1022686b7114b92bdd226ff17e239e5/examples/sorx_appliance/hardware/tools/export.py). Current status comes from the [dated consolidation record](https://github.com/lehajamb/mockx/blob/b0d8987db1022686b7114b92bdd226ff17e239e5/examples/sorx_appliance/hardware/validation/consolidation-20261118/README.md) and [release-gate file](https://github.com/lehajamb/mockx/blob/b0d8987db1022686b7114b92bdd226ff17e239e5/examples/sorx_appliance/hardware/validation/release-gates.json), not historical generated fabrication files.

## Separate the decisions

```mermaid
flowchart LR
    C["Candidate copper"] --> G["Connectivity-only gate"]
    G --> E["Engineering review and exact native recheck"]
    E --> V["Fresh complete verification"]
    V --> R["All R01-R09 evidence current and passed"]
    R --> X["Coherent fabrication candidate export"]
    X --> P["Physical bring-up and acceptance"]
```

The routing gate never promotes or manufactures a board. Full verification combines automatic checks with separately recorded engineering gates. A fabrication candidate still awaits physical acceptance. No manufacturing order follows automatically from any of these steps.

## What the verifier actually does

The verifier snapshots active inputs into a fresh temporary project and retains byte-exact inputs and raw evidence. It does not regenerate the active PCB or schematic.

| Stage | Required result |
|---|---|
| Environment | Immutable image identity and valid standard-footprint environment recorded |
| ERC | KiAuto command status and actual raw findings inspected |
| Fresh netlist | Newly exported schematic netlist agrees with the live design model |
| Board/model | Pads, nets, values and footprints agree; required pads exist; no duplicate via/drill sites |
| Stored and refilled DRC | Both reports generated and checked against exact permitted waivers |
| Mechanical | Fresh PCB-bound placements, model inputs and fit report; errors and unmet requirements remain failures |
| Source/evidence binding | Inputs unchanged during checks; source identity, raw outputs and evidence hashes retained |
| Engineering gates | Complete current review evidence for every R01–R09 gate |

A failed subprocess, missing output, malformed report or source change blocks release. A valid fresh mechanical report that identifies unmet design requirements is classified as a design failure, not silently ignored because geometry generation ran.

| Exit code | Meaning |
|---|---|
| `0` | Automatic checks and engineering gates passed for a fabrication candidate |
| `1` | Design failures or engineering-gate failures |
| `2` | Execution errors, including unavailable or failed required tools |

The lower-level `verification_worker.py` has a different contract: exit zero means it successfully produced the requested report. The report can still contain opens, model mismatches or other findings. Always inspect its contents.

### Evidence-producing commands

These are engineering workflows, not read-only status commands. They create new verification/export artifacts and were **not** required to refresh this wiki. Use the [pinned environment](https://github.com/lehajamb/mockx/wiki/SORX-Toolchain-and-Provenance).

```powershell
$launcher = './examples/sorx_appliance/hardware/tools/env/run.ps1'
& $launcher -ToolArgs @('python3','verify.py')
$verificationExit = $LASTEXITCODE
if ($verificationExit -ne 0) {
    throw "Verification did not qualify a fabrication candidate (exit $verificationExit)"
}
```

Each run creates `hardware/validation/<run-id>/`. The verifier accepts `--run-id` for a new single-directory name and `--cadquery-python` (default `/opt/cq/bin/python`). It writes `verification.json`, source snapshots, exact commands/statuses and raw evidence; `validation/latest.json` stores the report path and hash, and `docs/verification-report.md` is a readable summary. Do not reuse an existing run directory or substitute a saved report for fresh evidence.

## All nine release gates

All entries below are **OPEN** at this source revision. Some defects have corrected implementations and bounded proofs; that does not complete the gate's wider qualification.

| Gate | Closure evidence required |
|---|---|
| **R01 — Complete connectivity** | Fresh final-board DRC has zero required opens, including ground. Resolve every required connection with object-level evidence; do not delete required pins or invent no-connect markings to suppress failures. |
| **R02 — FRAM and electrical model** | Exact orderable FRAM MPN, package, land, pin map and voltage tolerance agree; critical active parts' pin mappings and supply ranges match manufacturer references. Retain failing baseline and corrected evidence. |
| **R03 — Exact socket and retention** | All TE 2309409-2 pads, pegs, hold-downs, orientation and seating geometry agree with the exact drawing and Toradex land pattern. Qualify module retention and selected heatsink mounting. |
| **R04 — High-speed layout** | Actual interface paths, coupling, symmetry, length/skew, vias, reference continuity and connector transitions meet documented requirements. Resolve interface/reference issues and agree a controlled-impedance stackup with a fabricator. |
| **R05 — Power and protection** | Rail tolerance/current/drop, regulator layout, decoupling, startup/shutdown, PD policy, eFuse thresholds and transient coordination have justified calculations, datasheets and available validated-model evidence. |
| **R06 — Mechanical and thermal** | Complete assembly uses qualified bodies/heights, heatsink/mounting solution and accumulated tolerances. Final-PCB fit/access checks succeed; CAD errors fail. Material, thermal and later measurement limits remain explicit. |
| **R07 — Trustworthy automation** | Required subprocess, electrical, netlist and mechanical failures propagate. No duplicate drills; retained exceptions are specific and reviewed. Negative tests and raw failures are reproduced and archived. |
| **R08 — Coherent manufacturing candidate** | Schematic, PCB, BOM, Gerbers, drills, placements, assembly and mechanical outputs describe one revision and agree with their manifest. Failed exports cannot look like complete releases. |
| **R09 — Sourceability and programming** | Every required BOM line has exact MPN/package, dated availability and quantities; alternates are qualified. Approved PD/I210 assets, licensing/access dependencies, programming and read-back procedures are established. |

Gate states use `OPEN`, `PASS` or `BLOCKED`; a blocker names missing evidence or an external dependency and work already completed. A completed gate record needs the current verification `source_identity`, a reviewer, reason and nonempty hash-bound evidence entries. Missing, stale or changed evidence blocks release. Changing a status to enable export is not evidence.

### Evidence must stay independent

Keep these classes distinguishable:

- Independently executed calculations/checks and their raw outputs.
- Dated manufacturer specifications and fabricator/assembler confirmations.
- Engineering assumptions requiring justification or measurement.
- Physical tests that cannot be performed before boards exist.

Two generated artifacts agreeing with the same model do not independently validate that model. Source revision, exact input bytes, tool/image versions, command statuses and artifact hashes belong with each conclusion.

## Engineering work beyond ordinary DRC

| Area | Current evidence and remaining limits |
|---|---|
| High-speed | [Path audit](https://github.com/lehajamb/mockx/blob/b0d8987db1022686b7114b92bdd226ff17e239e5/examples/sorx_appliance/hardware/docs/high-speed-path-audit.md) and [resume record](https://github.com/lehajamb/mockx/blob/b0d8987db1022686b7114b92bdd226ff17e239e5/examples/sorx_appliance/hardware/docs/high-speed-resume.md) distinguish integrated PCIe work from isolated RX proof. Improved planar skew does not qualify coupling, impedance, reference continuity, full timing or signal integrity. Review actual current six-layer paths; original four-layer stackup text is historical. |
| Power | [Electrical resume](https://github.com/lehajamb/mockx/blob/b0d8987db1022686b7114b92bdd226ff17e239e5/examples/sorx_appliance/hardware/docs/electrical-resume.md), [power-network review](https://github.com/lehajamb/mockx/blob/b0d8987db1022686b7114b92bdd226ff17e239e5/examples/sorx_appliance/hardware/docs/power-network-review.md), [routing audit](https://github.com/lehajamb/mockx/blob/b0d8987db1022686b7114b92bdd226ff17e239e5/examples/sorx_appliance/hardware/docs/power-routing-audit.md) and [PD decoupling](https://github.com/lehajamb/mockx/blob/b0d8987db1022686b7114b92bdd226ff17e239e5/examples/sorx_appliance/hardware/docs/pd-decoupling-layout.md) preserve supply/protection reasoning and unresolved constraints. A connection alone proves neither load capacity nor transient behavior. |
| Socket and body geometry | [Exact socket land check](https://github.com/lehajamb/mockx/blob/b0d8987db1022686b7114b92bdd226ff17e239e5/examples/sorx_appliance/hardware/docs/te-socket-land-validation.md), [supplier geometry](https://github.com/lehajamb/mockx/blob/b0d8987db1022686b7114b92bdd226ff17e239e5/examples/sorx_appliance/hardware/docs/supplier-geometry.md) and [connector review](https://github.com/lehajamb/mockx/blob/b0d8987db1022686b7114b92bdd226ff17e239e5/examples/sorx_appliance/hardware/docs/connector-land-review.md) bind manufacturer evidence. Exact purchased revisions, worst-case dimensions and fit tolerances still require qualification. |
| Mechanical/thermal | [Mechanical validation](https://github.com/lehajamb/mockx/blob/b0d8987db1022686b7114b92bdd226ff17e239e5/examples/sorx_appliance/hardware/docs/mechanical-validation.md) explains corrected checker defects, source-bound geometry and remaining mounting/TIM/fan/enclosure/access requirements. Geometry pass and overall success are separate fields. |
| Sourcing | [17 November review](https://github.com/lehajamb/mockx/blob/b0d8987db1022686b7114b92bdd226ff17e239e5/examples/sorx_appliance/hardware/docs/critical-sourcing-review.md) is a dated targeted record, not a current complete orderable BOM. Stock and price observations are not allocations or approved alternates. |
| Programming/recovery | [Programming guide](https://github.com/lehajamb/mockx/blob/b0d8987db1022686b7114b92bdd226ff17e239e5/examples/sorx_appliance/hardware/docs/programming-and-recovery.md) retains PD policy, I210 flash/MAC requirements and an unqualified recovery fixture. No approved NVM asset or executed programming/recovery qualification is claimed. |

The historical J9 enclosure collision was traced to a CadQuery aliasing defect, not simply an undersized opening. The corrected checker and supplier solids improve evidence, but they do not close R06: dimensional limits, mounting, thermal interface load/compression and physical acceptance remain open. Similarly, small or zero modeled interference does not prove usable plug/latch/service access.

### Programming and manufacturing readiness

STUSB4500 configuration requires an approved board-specific NVM image, a qualified independent 1.8 V I2C fixture, read-back and power-cycle verification. The initial programming process cannot depend on the unqualified module already booting. The proposed PD policy is not a supplied production binary.

The I210-AT uses external SPI flash. An approved binary NVM image, supported programming tool, lawful access, flash geometry, unique authorized MAC allocation and read-back/cold-boot validation are required. An iNVM text file is not an interchangeable flash image; generic network-driver tooling does not demonstrate blank-device programming.

USB-C DEBUG is a UART interface. The proposed SoM recovery path uses a qualified J9/J14 fixture, physical host-VBUS isolation, documented shunts and a hardware source interlock. **Do not use an ordinary USB A-to-A cable.** The exact fixture and recovery sequence remain governed by the [programming and recovery record](https://github.com/lehajamb/mockx/blob/b0d8987db1022686b7114b92bdd226ff17e239e5/examples/sorx_appliance/hardware/docs/programming-and-recovery.md), including power-off shunt handling and cold-power-on recovery requirements.

Three selected debug power-pad vias require filled, planarized, copper-capped manufacturing treatment and assembler approval. The [via-fill record](https://github.com/lehajamb/mockx/blob/b0d8987db1022686b7114b92bdd226ff17e239e5/examples/sorx_appliance/hardware/docs/debug-power-and-via-fill.md) identifies exact native coordinates and the separate `export_filled_vias.py` manifest helper. The main `export.py` does **not** integrate that helper. A generic export therefore does not complete this manufacturing requirement; a native-coordinate JSON manifest is not an NC drill file. Thermal exposed-pad vias have [separate process requirements](https://github.com/lehajamb/mockx/blob/b0d8987db1022686b7114b92bdd226ff17e239e5/examples/sorx_appliance/hardware/docs/thermal-ground-vias.md).

## Development exports and release exports

These commands generate output packages; do not run them just to inspect status.

| Mode | Command through the pinned launcher | Contract |
|---|---|---|
| Development | `& $launcher -ToolArgs @('python3','export.py','--development')` | Explicitly unapproved archive; no current passing verification required |
| Release candidate | `& $launcher -ToolArgs @('python3','export.py')` | Refuses without current passing verification, unchanged source/raw evidence, closed gates and the same checked image/footprint environment |

Development output is marked `NOT READY FOR FABRICATION — DEVELOPMENT EXPORT`, with `fabrication_approval: false` and archive name `sorx-DEVELOPMENT-NOT-FOR-FAB.zip`. Source-bound mechanical outputs are included only when suitable current verification exists; their absence must remain explicit.

Each export uses a unique directory below `validation/exports/`, preserving imported fabrication files. It generates and checks Gerbers, drills, placement, assembly/copper drawings, board outline/STEP, schematic/netlist and source/evidence files, then records artifact hashes. Required BOM and assembly consistency remain R08 review obligations; the presence of copied source files alone does not establish them.

Every external command must succeed and produce required outputs. Failure retains an incomplete result with a nonzero exit and no successful archive. Release mode rechecks source/evidence binding and only produces `FABRICATION CANDIDATE — PHYSICAL BRING-UP PENDING` after its requirements pass. The present open gates do not satisfy this condition.

## Physical acceptance is a later phase

A fabrication candidate must still pass measured power sequencing/fault tests, boot/recovery, all Ethernet/USB interfaces, storage/FRAM, watchdog/indicators, PPS/timestamps, sustained workload and thermal soak. Define equipment, measured values and pass thresholds before claiming acceptance.

The [bring-up checklist](https://github.com/lehajamb/mockx/blob/b0d8987db1022686b7114b92bdd226ff17e239e5/examples/sorx_appliance/hardware/docs/bring-up-checklist.md) and [manufacturing test plan](https://github.com/lehajamb/mockx/blob/b0d8987db1022686b7114b92bdd226ff17e239e5/examples/sorx_appliance/hardware/docs/manufacturing-test-plan.md) are proposed procedures, not executed results. Their provisional limits depend on electrical, programming, fixture and mechanical qualification. Retain physical test records separately from CAD and software checks.

Neither CAD, unit tests, replay nor a future QEMU profile establishes physical boot, measured signal integrity, EMC compliance, real thermal behavior or SOR wire-to-wire latency. The persistent appliance service, coordinated multi-venue lab and QEMU profile themselves remain [deferred](https://github.com/lehajamb/mockx/blob/b0d8987db1022686b7114b92bdd226ff17e239e5/examples/sorx_appliance/docs/future-lab.md).

Return to [SORX Appliance](https://github.com/lehajamb/mockx/wiki/SORX-Appliance), [Toolchain and Provenance](https://github.com/lehajamb/mockx/wiki/SORX-Toolchain-and-Provenance), or [Routing and Repair](https://github.com/lehajamb/mockx/wiki/SORX-Routing-and-Repair).
