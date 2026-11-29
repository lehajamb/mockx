# SORX Toolchain and Provenance

The hardware workflow depends on a reviewed container image, the native project and its libraries, and preserved import/vendor evidence. Reproduction means matching those inputs or explicitly qualifying a replacement environment. A matching tool version alone does not establish identical results.

Start with [SORX Appliance](https://github.com/lehajamb/mockx/wiki/SORX-Appliance) for the current checkpoint. This page prepares inspection and regression testing; board repairs and release evidence have separate workflows.

## Host prerequisites

Use a checkout containing the committed appliance resources, Python for status/provenance commands, and Docker Desktop with the reviewed image for native KiCad/CadQuery work. Run the examples below from the MockX repository root.

```powershell
python examples/sorx_appliance/tools/validate_bootstrap.py
python examples/sorx_appliance/tools/routing_status.py
$image = (Get-Content -LiteralPath './examples/sorx_appliance/hardware/tools/env/image-id.txt' -Raw).Trim()
docker image inspect $image --format '{{.Id}}'
```

If the exact image is missing, obtain that reviewed image through your authorized environment or qualify a rebuilt toolchain. The repository does not provide a public registry pull command that guarantees those bytes. Docker tags such as `sorx-hw-codex:baseline-1` are discovery conveniences, not immutable identities.

Do not add `--pristine` to the bootstrap check after intentional hardware development. That optional flag additionally requires active imported hardware to remain identical to the original import. The default check preserves original-source provenance while allowing reviewed active-project changes.

## Pinned tools

| Component | Recorded environment |
|---|---|
| Docker image ID | `sha256:23dbab2af8391fba7496a546d6729c37a5e8bdfb8e941ab903589252e8bec1e2` |
| KiCad | 7.0.11 |
| KiAuto | 2.3.4 |
| Shapely | 2.0.6 |
| CadQuery | 2.4.0, using `/opt/cq/bin/python` |
| KiCad Python | Container system Python, with `pcbnew` |
| Standard footprint environment | `KICAD7_FOOTPRINT_DIR=/usr/share/kicad/footprints` |

The [environment record](https://github.com/lehajamb/mockx/blob/b0d8987db1022686b7114b92bdd226ff17e239e5/examples/sorx_appliance/hardware/tools/env/README.md) and [image ID](https://github.com/lehajamb/mockx/blob/b0d8987db1022686b7114b92bdd226ff17e239e5/examples/sorx_appliance/hardware/tools/env/image-id.txt) identify the executed toolchain. `Dockerfile.claude-reference` is an attributed historical recipe with incompletely pinned apt/transitive dependencies; rebuilding it is not a byte-for-byte reproduction claim. Keep actual image identity and package inventories with every engineering result.

Use the dedicated [PowerShell launcher](https://github.com/lehajamb/mockx/blob/b0d8987db1022686b7114b92bdd226ff17e239e5/examples/sorx_appliance/hardware/tools/env/run.ps1):

```powershell
$launcher = './examples/sorx_appliance/hardware/tools/env/run.ps1'
& $launcher -ToolArgs @('kicad-cli','version')
if ($LASTEXITCODE -ne 0) { throw 'Pinned KiCad environment is unavailable' }
```

The launcher obtains its checkout from its own location, reads the immutable image ID, gives each container a unique name, disables container networking and forwards the tool's exit status. Use explicit `-ToolArgs @(...)` arrays; arguments such as unittest's `-p` can otherwise be interpreted as ambiguous PowerShell common parameters.

### Host and container paths

| Host path below `examples/sorx_appliance/` | Container path | Access/purpose |
|---|---|---|
| `hardware/` | `/work/hardware` | Active hardware tools, project, runs and evidence |
| `hardware/hw/` | `/hardware/hw` | Read-only alias of the **same checkout**, resolving accepted custom-footprint paths |
| `docs/` | `/work/docs` | Appliance records and routing ledger |
| `baseline/` | `/work/baseline` | Read-only original imports |
| `reference_images/` | `/work/reference_images` | Read-only supplied illustrations |
| `hardware/tools/` | Container working directory | Commands such as `routing_gate.py` resolve here |

Paths passed to a tool inside the launcher must be container paths. A Windows `C:\...` candidate path is not an interchangeable spelling of `/work/hardware/runs/...`.

The alias is needed because accepted project tables refer to `/hardware/hw/sorx.pretty`; it does not mount a second checkout. The [path-conventions record](https://github.com/lehajamb/mockx/blob/b0d8987db1022686b7114b92bdd226ff17e239e5/examples/sorx_appliance/hardware/tools/env/path-conventions.json) participates in verification hashing. The standard library variable is also checked: a missing or partial footprint library must fail, rather than be misreported as hundreds of PCB defects.

## Preserve the provenance chain

```mermaid
flowchart LR
    O["Original archives and handoff"] --> M["Import manifest and hashes"]
    M --> A["Active native project"]
    V["Manufacturer files and manifests"] --> A
    T["Immutable tool image and libraries"] --> C["Fresh checks"]
    A --> C
    C --> E["Source-bound raw evidence"]
    E --> R["Engineering review"]
```

The [baseline manifest](https://github.com/lehajamb/mockx/blob/b0d8987db1022686b7114b92bdd226ff17e239e5/examples/sorx_appliance/baseline/manifest.json) defines original archive contents, extracted destinations and exclusions. Original files and supplied reference images remain unchanged. This is a workflow/Git-history rule, not an operating-system write-protection claim.

| Original supplied file | SHA-256 |
|---|---|
| `sorx-hw-2026-11-16-final.zip` | `2f51a36928e87cb51dcb15f3fa5f04b5b789473a67bb6b2b4529f671bc91addd` |
| `sorx-images-2026-11-16.zip` | `f65e40468c7a624d50dc095eb3539ee23ce90bc9c74dbba6fdd5b0179f9ab5ef` |
| `HANDOFF (1).md` | `22080286fb8cff81b69f45ff5c1a0ac5bd1362c34ff65d57bc93402c6bf76b46` |

The import strips only each archive's top directory and excludes runtime bytecode/cache files and KiCad personal state from the working copy. Those excluded entries remain in the original ZIP. Unsafe paths, case-insensitive duplicate paths and archive symlinks are rejected; CRCs and SHA-256 identities are checked. Git attributes preserve byte-level provenance.

The [transfer receipt](https://github.com/lehajamb/mockx/blob/b0d8987db1022686b7114b92bdd226ff17e239e5/examples/sorx_appliance/docs/local-transfer.json) identifies separately transferred portable helpers and optional ignored files. Historical scratch candidates are not guaranteed to exist in a fresh clone. Use committed native project and durable evidence; do not build instructions around a local trial archive.

### Manufacturer geometry

Original Toradex models/notices and TE 2309409-2 customer geometry/drawing are preserved under `hardware/mech/vendor/`. Their manifests record origin URLs, retrieval dates and SHA-256 hashes. The [supplier-geometry guide](https://github.com/lehajamb/mockx/blob/b0d8987db1022686b7114b92bdd226ff17e239e5/examples/sorx_appliance/hardware/docs/supplier-geometry.md) explains coordinate transforms, selected supplier solids, generic maximum-height envelopes and explicit qualification limits.

A manifest mismatch rejects a changed STEP before import. Supplier geometry improves fit checks, but does not prove that a purchased revision, thermal interface compression, screw engagement or manufactured tolerance has been qualified. Keep original manufacturer files distinct from derived models and engineering assumptions.

### What a result must identify

Retain the source revision, exact board/project/library hashes, checked image identity, commands, exit statuses, raw reports and evidence hashes. A Git SHA alone is insufficient for uncommitted candidate bytes. A fresh result must bind its actual input hashes and must fail if inputs change during checking.

The 18 November consolidation reports bind native PCB SHA-256 `5188991db0633f32b6552605679a701606510d5833916cdc843b0ec5413cead1`. Older pass/fail records describe their own hashes, even when their helper code is still useful.

## Regression workflows

The host's standard Python can run the status/provenance and verification-control regressions. From the repository root:

```powershell
python -m unittest discover -s examples/sorx_appliance/tools -p test_routing_status.py -v
python -m unittest discover -s examples/sorx_appliance/hardware/tests -p test_verification.py -v
```

These exercise checker behavior, not physical hardware. The native suite requires the pinned environment:

```powershell
$launcher = './examples/sorx_appliance/hardware/tools/env/run.ps1'
& $launcher -ToolArgs @('python3','-m','unittest','discover','-s','/work/hardware/tests','-v')
if ($LASTEXITCODE -ne 0) { throw 'Hardware regression suite failed' }
& $launcher -ToolArgs @('/opt/cq/bin/python','-m','unittest','discover','-s','/work/hardware/tests','-p','test_mechanical.py','-v')
if ($LASTEXITCODE -ne 0) { throw 'Mechanical regressions failed' }
& $launcher -ToolArgs @('/opt/cq/bin/python','-m','unittest','discover','-s','/work/hardware/tests','-p','test_vendor_geometry.py','-v')
if ($LASTEXITCODE -ne 0) { throw 'Supplier geometry regressions failed' }
```

The system-Python suite can skip CAD groups; running the dedicated CadQuery groups separately is necessary to exercise them. Report unavailable native dependencies and skips explicitly. A successful regression suite demonstrates that checks behave as tested; it does not close a release gate.

For MockX's full software suite on the prescribed Windows host:

```powershell
. "C:\Users\lehaj\anaconda3\shell\condabin\conda-hook.ps1"
conda activate mockx
$env:PYTHONPATH = (Join-Path (Get-Location) 'src')
python -m pytest -q
```

A host test result and a pinned-container integration result are different evidence. The [dated consolidation record](https://github.com/lehajamb/mockx/blob/b0d8987db1022686b7114b92bdd226ff17e239e5/examples/sorx_appliance/hardware/validation/consolidation-20261118/README.md) archives both kinds; its counts are historical, not automatically the current run's result.

## Troubleshooting

| Symptom | Check |
|---|---|
| Status command reports stale inputs | Compare native PCB, project/rules, custom libraries and image identity with the ledger; do not rewrite the ledger to silence the error |
| Docker image is unavailable | Verify the full ID; an identically named tag or newly rebuilt recipe is not sufficient |
| Standard footprints appear missing | Use the launcher and its checked `KICAD7_FOOTPRINT_DIR`; retain failures instead of adding waivers |
| Custom footprints fail to load | Confirm the same-checkout read-only alias and project library table |
| CadQuery tests skip under system Python | Use `/opt/cq/bin/python` for the specific CAD suites |
| PowerShell rejects `-p` | Put all container-tool arguments inside `-ToolArgs @(...)` |
| A historical candidate path is absent | Read its committed proof; create a new candidate from the current native project |

Continue with [SORX Routing and Repair](https://github.com/lehajamb/mockx/wiki/SORX-Routing-and-Repair) or [SORX Verification and Release](https://github.com/lehajamb/mockx/wiki/SORX-Verification-and-Release).
