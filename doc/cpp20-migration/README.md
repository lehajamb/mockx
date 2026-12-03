# MockX C++20 migration plan

MockX will run the same exchange from two hosts. A standalone C++20 executable will accept FIX orders, advance simulated time, match orders, deliver reports, publish market data, and persist metrics on a machine without Python. With REST enabled, the existing Python application will load the same native library in-process. Each venue has one clock, one lifecycle owner, and one authoritative book per instrument.

The goal is to reduce latency under testing load while preserving observable behavior. The migration covers the entire core, including components with little measurable speedup. REST routes and the browser UI stay in Python. Everything under `examples/` is outside implementation scope. Existing examples and the sibling SorX project serve as integration consumers. The Python behavior reference is pinned to [commit `c05b733`](https://github.com/lehajamb/mockx/commit/c05b733957a50da8f0bb71d05382e208abf802d0).

Use the [Python contract map](contract-map.md) to find the owner, observable outputs, and reference tests for each component. The [four-fill trace](four-fill.md) gives the order inputs, all eight reports, the final book, and the command to reproduce them.

![A standalone C++ venue and a Python REST host call the same C++20 library. FIX, ITCH and GLIMPSE clients connect to native sockets in either host.](images/end-state.png)

*End state.* The Python host serves REST and `/ui`. Its HTTP endpoints expose readiness, metrics, and book data. The standalone host provides local controls and a native WebSocket. “One book” means one authoritative book per instrument. The `pybind11` label illustrates one binding option. Standalone HTTP and a future REST port are review questions outside this migration. [Open the end-state illustration at full size](images/end-state.png).

## Order behavior to preserve

The four-fill fixture starts with a buy of **4.000 BTC-USDT at a limit of 100.02**. At 100.01 it fills A1 for 1.000 and A2 for 0.500. At 100.02 it fills A3 for 2.000 and A4 for 0.500. A4 keeps the head of its queue with 1.000 remaining. The engine creates four trades and eight execution reports, passive first on each fill. The buy fills immediately and receives its first report on the first trade.

| Boundary | Reference behavior |
|---|---|
| Worked example | The exact weighted average is **100.01625**. At three decimal places it displays as `100.016`. With the local configuration, the final FIX `AvgPx` is **100.02**. Matching ends because the buyer has **zero leaves** after A4. A4 still offers a crossing price. The passive orders in this scenario belong to participants other than the buyer. [Matching loop](https://github.com/lehajamb/mockx/blob/c05b733/src/mockx/engine.py#L482-L615) · [Price formatting](https://github.com/lehajamb/mockx/blob/c05b733/src/mockx/instruments.py#L177-L188) · [Local configuration](https://github.com/lehajamb/mockx/blob/c05b733/configs/mockx-local.yml) |
| Arrival, rejection and sequencing | Malformed session fields, malformed application messages, and invalid economic terms have different FIX rejection paths. A duplicate client order ID can be rejected at gateway receipt. Accepted ingress is ordered by simulated receive time, then gateway acceptance sequence. The seeded simulated rejection happens **before** traversal. Self-trade prevention happens **during** traversal and cancels both remaining quantities. Earlier fills stand. [Gateway](https://github.com/lehajamb/mockx/blob/c05b733/src/mockx/gateway.py#L1151-L1249) · [Order processing](https://github.com/lehajamb/mockx/blob/c05b733/src/mockx/engine.py#L293-L336) |
| Publication | **During each fill**, the engine commits both orders and the book, emits the trade, then emits the passive and aggressor reports. **After the loop**, it handles the remainder, checks invariants, publishes buffered displayed-order events, and emits the final market-data snapshot. Each report carries the cumulative quantity at its own fill. [Per-fill publication](https://github.com/lehajamb/mockx/blob/c05b733/src/mockx/engine.py#L527-L615) · [End-of-command publication](https://github.com/lehajamb/mockx/blob/c05b733/src/mockx/engine.py#L319-L330) |
| Clock and delivery | Domain events use simulated time. External mode advances on command. Realtime mode advances from elapsed monotonic time. The `t₀ + 1 ms` due time is correct for the local configuration. FIX delivery has bounded retry attempts per cycle, retains disconnected-session work, and can permanently fail on serialization. Delivery success means local QuickFIX acceptance. [Scheduler](https://github.com/lehajamb/mockx/blob/c05b733/src/mockx/latency.py#L327-L357) · [Realtime advancement](https://github.com/lehajamb/mockx/blob/c05b733/src/mockx/lifecycle.py#L782-L811) · [FIX delivery](https://github.com/lehajamb/mockx/blob/c05b733/src/mockx/gateway.py#L2086-L2160) |

```mermaid
sequenceDiagram
    participant C as FIX client
    participant G as Gateway and lifecycle
    participant S as Simulated clock
    participant E as Matching engine
    participant D as Outbound FIX queue
    participant Q as Local QuickFIX session
    participant M as Metrics and market data

    C->>G: NewOrderSingle
    G->>G: Validate, normalize, reserve ingress sequence
    G->>S: Enqueue by receive time and acceptance sequence
    S->>E: Submit and create PENDING_NEW order
    E->>S: Schedule arrival and processing
    S->>E: Process when due
    E->>E: Apply seeded rejection decision
    loop Each crossing FIFO head, while buyer has leaves
        E->>E: Check participant, then commit both orders and book
        E->>M: Trade
        E->>D: Passive report, then aggressor report
    end
    E->>E: Handle remainder and check invariants
    E->>M: Displayed-order events, then final snapshot
    S->>D: Outbound delivery due
    D->>Q: Hand report to the local QuickFIX session
```

## Migration tools and test method

| Tool or artifact | Proposed home and purpose |
|---|---|
| **Native build and tests** | Root CMake project and presets, with native implementation under `native/`. Build the core library, venue executable, and optional CPython extension from the same targets. Use CTest for native unit tests, pytest for functional tests, and scikit-build-core for editable installs and wheels. Pin native dependencies with vcpkg, starting from the registry revision already exercised by the repository’s C++ FIX client. [Existing dependency pin](https://github.com/lehajamb/mockx/blob/c05b733/examples/cpp_sor/vcpkg-configuration.json) · [CMake Python packaging](https://scikit-build-core.readthedocs.io/en/latest/guide/getting_started.html) |
| **Reference recorder and comparator** | Add a portable Python CLI under `tools/migration/` with `record`, `compare`, `bench`, and `qualify` commands. Run the pinned Python reference and the candidate in separate processes. Check small synthetic fixtures and expected results into `tests/`. Keep licensed captures, raw logs, and large results local. `compare` reports the first differing command, event, and field. Updating a reference requires an explicit `record` invocation. |
| **Replay and performance** | Promote the pilot’s useful comparison logic from the ignored build directory. Reuse the existing core and real-socket replay harnesses. Record revision, compiler, build flags, machine, configuration, seed, input hash, command mix, and trial results. Report isolated operation cost, whole-command p50/p95/p99 and CPU, and live scheduler and delivery lag separately. [Core harness](https://github.com/lehajamb/mockx/blob/c05b733/tests/perf_coinapi_core.py) · [Live qualification](https://github.com/lehajamb/mockx/blob/c05b733/tests/perf_coinapi_replay.py) |
| **Migration guide and CI** | Put the ownership map, order-flow and migration diagrams, issue checklist, and reproduction commands under `doc/`. Run MSVC/Windows and GCC/Linux release builds, with separate Linux Clang sanitizer jobs for memory, undefined behavior, and threading. Use controlled hardware for latency comparisons. CI checks correctness and exercises the benchmark commands. |

For each port, record the pinned Python behavior, run the same input against C++, compare at the observable boundary, and exercise failure and recovery. Once the full applicable suite passes through the normal entry point, move ownership and delete the superseded Python implementation. The pinned revision remains available for independent comparisons.

The reference corpus covers both the real capture and deliberate scenarios. The pilot’s first 10,000 capture commands contained 5,004 adds, 4,990 cancels, six IOC matches, and **zero replacements**. A separate mixed trace exercised 2,500 each of adds, reductions through replace, IOC matches, and cancels. The [four-fill test](../../tests/test_migration_four_fill.py) uses synthetic orders and runs without CoinAPI data.

## Milestones and issues

The roadmap has **six milestones and 29 planned issues**. M1 prepares the reference and tooling. M2 and M3 can then run in parallel. M4 and M5 each depend on both M2 and M3 and can proceed alongside one another. M6 brings both paths together. Within each milestone, the entries follow implementation order except where dependencies allow parallel work. The IDs in the tables are stable references for future GitHub issues.

![M1 establishes the baseline. M2 moves orders and M3 moves the clock. Both feed M4 for FIX and M5 for publication. M6 qualifies both hosts.](images/roadmap.png)

*Roadmap.* The solid issue labels correspond to the 29 entries below. The orange dashed labels are review notes. For example, E1 requires exact wide arithmetic across supported platforms. The suggested `int128` type is an implementation option. [Open the roadmap at full size](images/roadmap.png).

### M1 — Establish the migration baseline and toolchain

| ID | Planned issue | Done when |
|---|---|---|
| <a name="t1"></a>T1 | Freeze the Python reference and publish the contract map | A clean checkout identifies the reference SHA, the owner of every in-scope component, its observable outputs, and its tests. The corrected four-fill diagram and expected values are included. |
| <a name="t2"></a>T2 | Build and test a C++20 library on Windows and Linux | CMake builds an installable library, a native test executable, and an optional importable extension. A separate C++ consumer links the installed library without Python. CI builds the wheel and source distribution. |
| <a name="t3"></a>T3 | Add deterministic reference recording and field-level comparison | The runner compares ordered effects, intermediate reports, final depth, FIFO identities, and run-scoped IDs. A deliberately altered fill produces an actionable first difference. Exact integers survive serialization. |
| <a name="t4"></a>T4 | Add paired benchmarks and real-venue qualification | One documented command reproduces paired core measurements and another launches socket qualification. Results distinguish command timing, scheduler lag, FIX delivery, and market-data recovery. |

### M2 — Put all order and book state under native ownership

| ID | Planned issue | Done when |
|---|---|---|
| <a name="e1"></a>E1 | Port instruments, exact values, identifiers, and command types | Tick/lot normalization, bounds, wide notionals, decimal formatting, identifiers, and validation reasons match the reference, including rounding boundaries. |
| <a name="e2"></a>E2 | Land the price-ladder pilot on `main` | The reusable C++ ladder passes ordering, identity, insertion/removal, wide-price, and lifetime tests. Its native representation works without `PyObject` dependencies. The issue covers only the ladder and its tests. |
| <a name="e3"></a>E3 | Port resting orders, FIFO queues, indexes, aggregates, and depth | Native state owns every resting quantity and queue position. An independent audit recomputes quantities and indexes. A rejected mutation leaves state intact, and an old snapshot stays immutable. |
| <a name="e4"></a>E4 | Port new-order matching, self-trade prevention, and remainders | The four-fill trace matches after every fill. Tests cover no cross, partial rest, market/IOC cancellation, seeded rejection, and self-cross after an earlier valid fill. Seeded runs reproduce the Python rejection sequence. |
| <a name="e5"></a>E5 | Port cancellation and cancel rejects | Pending, resting, partial, already-terminal, wrong-owner, duplicate, and stale-generation cases yield the same state, reports, reject precedence, and displayed events. |
| <a name="e6"></a>E6 | Port replacement and priority rules | Quantity reductions retain FIFO position. Changes that lose priority re-enter correctly. Replace-to-filled, stale order versions, identifiers, rejects, and displayed references match `main`. |
| <a name="e7"></a>E7 | Switch the existing application to the native matching engine | Normal Python entry points and FIX-driven tests exercise one native book. Both 10,000-command traces match. Python matching and book mutation implementations are removed. Tests that intentionally corrupt private internals have equivalent native invariant coverage. |

### M3 — Move time, lifecycle, and run ownership to C++

| ID | Planned issue | Done when |
|---|---|---|
| <a name="r1"></a>R1 | Port venue configuration and startup validation | Both hosts consume the existing configuration and FIX settings. Defaults, validation failures, instrument definitions, session ownership, and enabled features agree. REST-specific presentation settings stay with the Python host. |
| <a name="r2"></a>R2 | Port the simulated clock and event scheduler | Equal-time events retain insertion order, advancement includes the target, and zero-delay follow-up work counts against the shared budget. Failure diagnostics, dead letters, and directional/session delays match. |
| <a name="r3"></a>R3 | Port session transitions, replay seeding, and run reset | Start, seed, end, reset, and failed-run handling have one serialized owner. Seed preparation is atomic, creates no fictitious fills, and preserves run generations, identifiers, feed bootstrap, and final statistics. |
| <a name="r4"></a>R4 | Connect external and realtime drivers to the native lifecycle | Manual advancement and monotonic realtime pacing operate the same native scheduler. Concurrent ingress, reads, reset, and shutdown respect the existing barriers. The hosted application retires the Python scheduler and lifecycle authority. |

### M4 — Move the complete FIX path to C++

| ID | Planned issue | Done when |
|---|---|---|
| <a name="f1"></a>F1 | Build the native QuickFIX acceptor and session registry | Real clients log on, disconnect, reconnect, and recover the configured message store and sequence numbers on Windows and Linux. The existing FIX dictionary and session settings work. |
| <a name="f2"></a>F2 | Port inbound FIX decoding, rejection, and deterministic sequencing | `35=D`, `35=F`, and `35=G` reach the native lifecycle. Tests distinguish session, business, order, and cancel rejects. Cross-session ties follow gateway acceptance order through a receive barrier. |
| <a name="f3"></a>F3 | Port outbound delivery queues and retry accounting | Per-session FIFO, due times, disconnect retention, bounded retries, permanent failures, reset behavior, and metrics match the reference. A blocked session leaves other sessions able to deliver. |
| <a name="f4"></a>F4 | Port FIX serialization and cut over the live gateway | Real clients receive the expected `35=8` and `35=9` fields, exact decimals, IDs, and per-fill report order. Verify QuickFIX C++ against the Python reference on the wire and through store recovery. Remove the Python gateway and delivery implementation. |

### M5 — Move publication, observability, and persistence to C++

These issues share an ordered event contract. Metrics, ITCH, and WebSocket work can proceed independently once that contract is available. Persistence depends on metrics. GLIMPSE depends on the ITCH sequence owner.

| ID | Planned issue | Done when |
|---|---|---|
| <a name="p1"></a>P1 | Port metrics, latency tracking, and Prometheus exposition | Run and lifetime counters, labels, gauges, buckets, and simulated durations match. Measured CPU durations are checked for units and accounting. The disabled-persistence path avoids formatting unused records. |
| <a name="p2"></a>P2 | Port persistence admission, buffering, retries, and shutdown | A fault-injecting sink verifies record and byte bounds including in-flight data, ordered retries, overflow behavior, failure propagation, and final drain. |
| <a name="p3"></a>P3 | Port the QuestDB sink and verify real persisted rows | A real QuestDB instance returns the expected schema, nanosecond timestamps, run IDs, and event sequences. Replaying a batch after an ambiguous acknowledgement produces one logical row per event. [QuestDB C/C++ client](https://questdb.com/docs/connect/clients/c-and-cpp/) |
| <a name="p4"></a>P4 | Port displayed-order encoding and ITCH/MoldUDP64 publication | Compare bytes, packet boundaries, sequences, bootstrap, heartbeat, and end-of-session. An independent receiver reconstructs the book after every command, including replace and self-trade prevention. |
| <a name="p5"></a>P5 | Port GLIMPSE/SoupBinTCP snapshots and recovery | A late client gets a frozen book and the correct next ITCH sequence. Cached resume is byte-exact. Tests cover expiry, reset, slow readers, and recovery after one deliberate multicast gap. |
| <a name="p6"></a>P6 | Port WebSocket projections, subscriptions, and delivery policy | Native code owns formatting, initial snapshots, generation and sequence checks, trade-bearing updates, conflation, heartbeat, bounded queues, and slow-client isolation. Deterministic flush barriers make comparison repeatable. |
| <a name="p7"></a>P7 | Serve the same WebSocket contract from both hosts | The standalone venue provides `/ws/{symbol}` through a native WebSocket transport. With REST enabled, a thin ASGI adapter keeps the current shared listener and delegates policy to C++. The same black-box client passes against both. [Existing WebSocket route](https://github.com/lehajamb/mockx/blob/c05b733/src/mockx/api.py#L1159) |

### M6 — Ship the standalone venue and retire the bilingual core

| ID | Planned issue | Done when |
|---|---|---|
| <a name="v1"></a>V1 | Ship the native executable and local operator controls | A clean machine without Python starts the venue in `STOPPED`. JSON Lines on stdin/stdout supports `start` with optional seed orders, `advance`, `status`, and `end`, through the same lifecycle API as the hosted application. Diagnostics go to stderr. Graceful shutdown drains the venue. |
| <a name="v2"></a>V2 | Finish the Python host cutover and remove superseded components | REST routes, schemas, statuses, and the shared address pass their existing tests. The Python package contains the host, binding, and transport glue required by consumers. An ownership audit finds one C++ implementation for every in-scope responsibility. Unchanged examples and SorX pass their applicable integration checks. |
| <a name="v3"></a>V3 | Qualify both distributions and publish the migration report | Install and exercise the standalone distribution and Python package on Windows and Linux. Publish deterministic parity, sanitizer results, real FIX and feed recovery, persistence evidence, and measured capacity against the baseline. Record each skipped or unavailable qualification explicitly. |

## Ownership and cutover criteria

![Ownership moves from Python to C++ in stages for matching, time and lifecycle, FIX, then publication. After M6, the standalone and Python hosts share the same core.](images/ownership-by-phase.png)

*Ownership by phase.* The M6 highlight on the REST row identifies which host serves it. The Python host keeps those routes and calls the native lifecycle for administrative commands as well as reads. The WebSocket transport row shows two transports sharing the same native delivery policy. [Open the ownership illustration at full size](images/ownership-by-phase.png).

| Checkpoint | Owner after cutover | Evidence |
|---|---|---|
| 1 · E7 | The native engine owns orders and books. Python observers receive reports, trades, displayed-order events and snapshots. | Drive the existing application through native matching. Compare every effect and final FIFO membership for the captured and mixed traces. |
| 2 · R4 and F4 | C++ owns the clock, lifecycle, FIX ingress and report delivery. Publication observers can consume events through the binding until M5. | Send a real FIX order through ingress, scheduling, matching and delivery. Check wire reports, reconnect behavior and store recovery. |
| 3 · V3 | Both hosts run one native core. In the hosted distribution Python serves REST and transports WebSocket messages through the ASGI adapter. | Run the same scenario in both installed distributions and verify each outbound consumer, reset and shutdown. |

**Migration completion** requires C++20 ownership of every in-scope component, passing functional and recovery tests, clean installations on Windows and Linux, and removal of duplicate Python implementations.

**Capacity qualification** uses the existing real-socket targets at 1× replay speed. Dispatch and scheduler lag must each have p99 ≤20 ms and maximum ≤250 ms. The first book must arrive within 5 s and drain must finish within 2 s. The Python reference exceeded the scheduler-lag target. Record measurements at each cutover and publish both the migration and capacity verdicts in V3. [Replay qualification and historical measurements](../../examples/coinapi_replay/VALIDATION.md)
