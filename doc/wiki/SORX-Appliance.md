# SORX Appliance

SORX is an intended smart order routing appliance built around a Verdin iMX8M Plus Linux compute module and a custom carrier. Market data enters through MD-IN; software chooses venues and sends child orders through OE. The carrier supplies physical interfaces, power, timing signals and supervision. Routing decisions belong to software on the module.

**Hardware design is in progress and is not ready for fabrication.** At the source revision documented by this wiki, the saved native checkpoint has **30 required opens and 93 other findings**. The persistent appliance service, multi-venue replay integration lab and QEMU profile are deferred.

## Intended architecture

![Intended SORX routing architecture: market data enters the Linux module and child orders leave through a separate port](https://raw.githubusercontent.com/lehajamb/mockx/b0d8987db1022686b7114b92bdd226ff17e239e5/examples/sorx_appliance/docs/images/sorx-order-routing.png)

```mermaid
flowchart LR
    V["Trading venues"] -->|"Market data through MD-IN"| B["Per-venue books on Linux module"]
    C["Parent-order client"] --> S["SOR software on Linux module"]
    B --> S
    S -->|"Child orders through OE"| V
    V -->|"Fills through OE"| S
    S -->|"Aggregated reports"| C
    M["Management and operations"] <-->|"MGMT"| S
    P["Carrier power, PPS and supervision"] --> S
```

This diagram describes the intended system. It does not imply that a continuous appliance service or its client-ingress API has been implemented. The future service still needs parent/child accounting, backpressure, recovery, orderly drain and a defined client-ingress network interface. The [future lab design](https://github.com/lehajamb/mockx/blob/b0d8987db1022686b7114b92bdd226ff17e239e5/examples/sorx_appliance/docs/future-lab.md) separates these tasks from the existing examples.

### Ports and responsibilities

The [circuit block diagram](https://github.com/lehajamb/mockx/blob/b0d8987db1022686b7114b92bdd226ff17e239e5/examples/sorx_appliance/hardware/docs/block-diagram.md) identifies the modeled interfaces:

| Interface | Carrier connection | Intended role |
|---|---|---|
| MD-IN | Verdin ETH_1 onboard PHY to J4 magnetics/RJ45 | Receive venue market data |
| OE | Verdin PCIe to Intel I210-AT and J6 magnetics/RJ45 | Send child orders and receive execution reports |
| MGMT | Verdin ETH_2 RGMII to KSZ9131 and J7 magnetics/RJ45 | Management network |
| PPS | SMA input, protection and buffers to I210 SDP0 and selected SoM inputs | Timing input; alternate functions and accuracy require validation |
| USB1 front label | J8 SuperSpeed host on SoM USB_2 | USB host interface |
| USB2 front label | J9 USB 2.0 host on SoM USB_1 | Host interface; recovery needs a separately qualified isolated fixture |
| USB-C DEBUG | FT230X UART, host-powered debug island | Console, not the module's USB recovery port |
| RJ45 CONSOLE | RS232 transceiver and UART logic | Serial console |
| Storage and supervision | Module eMMC, microSD, SPI FRAM, watchdog, sensors, LEDs, fan and RTC backup | State, service and monitoring functions |

These are circuit-model connections, not measured hardware functionality. The carrier does not implement venue selection in copper, and a PPS connection does not establish measured timestamp accuracy.

## Inspect the current checkpoint

Run from the repository root with Python; Docker and KiCad are not needed for these read-only commands:

```powershell
python examples/sorx_appliance/tools/validate_bootstrap.py
python examples/sorx_appliance/tools/routing_status.py
python examples/sorx_appliance/tools/routing_status.py --net OE_JTAG_PU
python examples/sorx_appliance/tools/routing_status.py --inputs
```

The bootstrap command checks the preserved import and reference provenance. The status command verifies that active board, rules, libraries and image identity match the routing ledger, verifies the saved report hash, then summarizes its findings. It does **not** run a fresh CAD analysis. `--net` shows reported endpoints and recorded decisions for one net; `--inputs` prints current hashes and does not bless an old report.

An *open* is a required electrical connection the copper does not complete. A *net* is the collection of pins intended to connect. An *island* is a subset actually connected by copper. An open's displayed endpoint may move between equivalent report runs; it is not a permanent island identifier.

| Archived evidence | Recorded result |
|---|---|
| Consolidation date | 18 November 2026 |
| Native PCB SHA-256 | `5188991db0633f32b6552605679a701606510d5833916cdc843b0ec5413cead1` |
| Required opens | 30: 16 ground, 14 other |
| Other DRC findings | 93 |
| Model inventory | 371 footprints; 1,588 pads |
| Board/model discrepancies and duplicate via sites | None found in that recorded check |
| Release status | All R01–R09 gates OPEN; not ready for fabrication |

These numbers come from the [dated consolidation record](https://github.com/lehajamb/mockx/blob/b0d8987db1022686b7114b92bdd226ff17e239e5/examples/sorx_appliance/hardware/validation/consolidation-20261118/README.md), including stored and refilled DRC. They are not a new manufacturing qualification performed for this wiki. The same record explains imported work, source hashes and historical test results.

![SORX outer copper layers at the reviewed six-layer checkpoint](https://raw.githubusercontent.com/lehajamb/mockx/b0d8987db1022686b7114b92bdd226ff17e239e5/examples/sorx_appliance/docs/images/sorx-pcb-routing.webp)

The committed routing illustration shows the outer layers of the reviewed **six-layer** checkpoint. Inner layers and solid copper areas are hidden. It is an orientation image; use the native PCB, rules and source-bound reports for a repair.

## Relationship to runnable MockX examples

| Resource | What exists | Boundary |
|---|---|---|
| [C++ Market Feed Client](https://github.com/lehajamb/mockx/wiki/Cpp-Market-Feed-Client) | Native feed decoding, local-book reconstruction and GLIMPSE recovery | Does not qualify appliance hardware |
| [C++ Smart Order Router](https://github.com/lehajamb/mockx/wiki/Cpp-Smart-Order-Router) | One parent order routed against two venues, with FIX and native-feed integration | Processes one parent and exits; not a persistent appliance endpoint |
| [CoinAPI Replay](https://github.com/lehajamb/mockx/wiki/CoinAPI-Replay) | One owned local exchange, native initial seeding and real FIX historical increments; external strategy connection | Does not implement a coordinated multi-venue appliance lab |
| SORX hardware resources | Editable native project, provenance, checkers, repair records and engineering requirements | No qualified assembled appliance or approved fabrication package |
| Future appliance service and lab | Design proposal and reuse plan | Deferred, including QEMU profile |

The C++ demo uses 0.001 BTC per lot; CoinAPI replay defaults to 0.00000001 BTC per lot and a $0.01 tick. Future integration must align units and identities deliberately. Copying a capture into two venues produces a synthetic scenario, not independent market histories.

The proposed lab requires a readiness/seeding barrier, a shared pacing policy and coordinated shutdown. The SOR must consume public feeds and ordinary FIX reports, not future capture events or privileged engine state. QEMU may later help check ARM/Linux compatibility; it cannot establish physical connectivity, signal integrity, regulator behavior, PPS accuracy or wire-to-wire latency.

## Continue by task

- Reproduce the environment and trace imported files: [SORX Toolchain and Provenance](https://github.com/lehajamb/mockx/wiki/SORX-Toolchain-and-Provenance).
- Close one named connection: [SORX Routing and Repair](https://github.com/lehajamb/mockx/wiki/SORX-Routing-and-Repair).
- Understand qualification and package requirements: [SORX Verification and Release](https://github.com/lehajamb/mockx/wiki/SORX-Verification-and-Release).

The [current appliance README](https://github.com/lehajamb/mockx/blob/b0d8987db1022686b7114b92bdd226ff17e239e5/examples/sorx_appliance/README.md) and dated consolidation evidence govern this checkpoint. Older supporting READMEs and original four-layer descriptions record earlier states; do not interpret their counts or “not started” wording as the present design state.
