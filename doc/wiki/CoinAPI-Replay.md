# CoinAPI Replay

Replay a local Coinbase L3 capture through MockX's matching engine and real FIX sockets. The launcher installs the first snapshot as native initial state, then sends historical increments as ordinary FIX requests. A separate strategy can trade against that liquidity. Functional completion has been demonstrated; the original realtime performance qualification targets remain unmet.

## Start a local replay

From the repository root, activate the Python environment described in [Getting Started](https://github.com/lehajamb/mockx/wiki/Getting-Started). On the maintainer's Windows installation:

```powershell
. 'C:/Users/lehaj/anaconda3/shell/condabin/conda-hook.ps1'
conda activate mockx
python -m pip install -r requirements.txt
python -m examples.coinapi_replay --input C:/captures/coinbase.csv.gz --date 2026-07-10 --duration 60
```

Replace the capture path and date with your own. No CoinAPI account or download integration is involved. Omit `--date` when the filename contains `D-YYYYMMDD` or the timestamps include their dates; omit `--duration` to consume the entire file. Duration is measured in historical seconds.

The launcher creates a fresh directory under `replay-runs/`, starts its own exchange, verifies the exchange identity, logs on the FIX actors, seeds the book, and prints the viewer URL. `--output` must name a directory that does not yet exist. Do not start a second simulation or manually advance its realtime clock while the launcher owns the run.

| Setting | Default and meaning |
|---|---|
| Instrument | `BTC-USDT`; expected source identity `COINBASE_SPOT_BTC_USDT` |
| Units | Price tick `0.01`; quantity lot `0.00000001` BTC |
| Latency | Inbound/outbound `0` ms; engine `1` simulated ms |
| HTTP / FIX | `127.0.0.1:8001` / port `4001` |
| MoldUDP64 / GLIMPSE | Port `18000` / `18001` |
| Clock | Realtime, rate `1.0`, wake interval `1` ms |
| WebSocket publication | Trade-free snapshot interval `50` ms; the general exchange default is `0` |

Use `--api-port`, `--fix-port`, `--md-port`, and `--glimpse-port` when these ports are occupied. A custom `--config` must keep `admin_api.host: 127.0.0.1` and contain exactly the selected instrument. For a custom `--symbol`, also supply an explicit `--source-symbol`; filename or `symbol_id` metadata must agree. The launcher loads effective YAML without inherited `QUESTDB_*` overrides, so configure persistence explicitly in the supplied YAML.

## Capture format and validation

The reader streams `.csv` or `.csv.gz` with comma or semicolon delimiters. Required columns are:

| Column | Meaning |
|---|---|
| `time_exchange` | Source event time; controls playback pacing |
| `time_coinapi` | Capture metadata; does not introduce another delivery delay |
| `update_type` | `SNAPSHOT`; numeric increment type `0` through `4` or the corresponding `ADD`, `SUB`, `SET`, `DELETE`, `MATCH` name |
| `is_buy` | Source resting side: `0` for SELL, `1` for BUY |
| `entry_px` | Exact decimal price on the configured tick grid |
| `entry_sx` | Exact decimal quantity on the configured lot grid |
| `order_id` | Source order identity within a lifetime |

The input must begin with a contiguous `SNAPSHOT` block whose exchange and capture timestamps both agree across rows, then contain increments. A later snapshot denotes another segment and is rejected; select a single segment before playback. Source timestamps retain up to nine fractional digits, while engine timestamps have microsecond resolution. Equal timestamps retain file order. `source_start_ns` and `simulation_anchor_ns` in the result record the mapping onto the exchange's simulated-clock origin.

Malformed decimals, off-grid values, crossed reference books, duplicate live IDs, unknown deletes, quantity underflow, and time reversal fail with source-row context. The reader does not silently repair these inputs. Initial row order defines FIFO within an equal-price level; it cannot recover unknown historical arrival priority.

## One executable book

```mermaid
flowchart LR
    Capture[Local capture] --> Snapshot[Initial snapshot]
    Snapshot --> Start[REST session start with initial_orders]
    Start --> Book[MockX matching book]
    Capture --> Increments[Released increments]
    Increments --> FIX[Real FIX actors]
    Strategy[Strategy client] --> FIX
    FIX --> Book
    Book --> Reports[FIX reports]
    Book --> Feed[Public market data]
    Capture --> Reference[Historical reference state]
    Reference --> Targets[Released targets]
    Targets --> Controller[Midpoint controller]
    Feed --> Controller
    Controller --> FIX
```

The reference state is used for comparison and controller targets; it is not a second execution engine.

| Source event | Exchange action |
|---|---|
| Initial `SNAPSHOT` | Atomic native seed owned by the configured historical FIX sessions |
| `0` / ADD | FIX GTC limit NEW |
| `1` / SUB or `2` / SET | FIX amendment of historical total quantity, or cancel when no executable leaves remain |
| `3` / DELETE | FIX cancel if the simulated order remains live |
| `4` / MATCH | One opposite, price-capped FIX IOC; normal price-time matching chooses counterparties |

Session start validates the entire seed before destructive reset; a start while another run is active is rejected. The returned `seed_orders` reserve ordinary FIX identities for later cancel/replace. Seeding emits no synthetic NEW acknowledgments, historical inbound latency, or fabricated trades. It contributes resting/active gauges without increasing submitted/accepted counters; subsequent trading is accounted normally. ITCH seed Add events and a coherent GLIMPSE snapshot expose the same initial state. See [Sessions and Simulated Time](https://github.com/lehajamb/mockx/wiki/Sessions-and-Simulated-Time), [REST API](https://github.com/lehajamb/mockx/wiki/REST-API), and [ITCH and GLIMPSE](https://github.com/lehajamb/mockx/wiki/ITCH-and-GLIMPSE).

Historical MATCH never also subtracts directly from a chosen simulated passive order. The historical total budget combines remaining source quantity with cumulative historical MATCH quantity; actual exchange fills reduce executable leaves. Strategy fills are not restored by later historical amendments. A reused source ID starts another lifetime. This preserves one authoritative book while allowing simulated executions to diverge from history.

Requests pipeline across independent orders. NEW can be followed immediately by cancel; amendments that depend on an unresolved replacement identity wait locally. FIX reports settle requests and accepted replacement IDs.

## Connect a strategy

The run directory contains `strategy.cfg`, a real QuickFIX initiator configuration for `strategy_bot -> MOCKX_COINAPI`. Use it from a separate process when `--probe` is absent. The strategy participant differs from the historical buyer, historical seller, and controller, so ordinary self-trade prevention remains enabled.

Use the exact tick and lot units above. Execution reports and cancel/replace responses use normal [FIX Trading](https://github.com/lehajamb/mockx/wiki/FIX-Trading) contracts and simulated latencies. FIX SendingTime and heartbeat handling retain wall-clock protocol semantics. There is no REST live-order entry endpoint.

For the built-in strategy probe:

```powershell
python -m examples.coinapi_replay --input C:/captures/coinbase.csv.gz --date 2026-07-10 --duration 60 --probe
```

The probe sends real FIX IOC orders and resting-order cancellations, then stops automatically. Stop an external strategy before the final drain: continued submissions can prevent the quiet-book check from completing. The example does not modify or certify a separate SorX adapter. The [C++ Smart Order Router](https://github.com/lehajamb/mockx/wiki/Cpp-Smart-Order-Router) remains a separate two-venue, one-parent demonstration.

## Midpoint controller and pacing

The controller is enabled by default. It reads the public WebSocket book and targets already released by the replay clock, with no future-target or private-depth access. Every 100 simulated ms it may choose an improving sweep within the first ten observed levels. It caps the IOC at the worst consumed price, preserves the opposite level, permits one request in flight, and waits for a fresh revision before another action. A one-tick deadband, stale-data/lag checks, and request budgets bound intervention.

| CLI option | Effect |
|---|---|
| `--no-controller` | Measure divergence without midpoint correction |
| `--controller-order-quantity 0.1` | Maximum requested instrument quantity in one corrective IOC |
| `--controller-total-quantity 100` | Whole-run controller request quantity budget |
| `--speed 0.25` | Run historical timing and simulated latency at one quarter of wall speed |
| `--timeout 15` | Wall-second request/verification timeout |
| `--max-pending 4096` | Bound unsettled requests |
| `--max-lag-seconds 1` | Abort cutoff for pacing lag in wall seconds and scheduler lag in simulated seconds |
| `--audit` | Write source events, requests, and reports to `events.jsonl`; adds disk and serialization work |

`--speed` must be finite and in `(0, 1]`; accelerated replay is unavailable. With rate `0.25`, one simulated second lasts four wall seconds. Realtime targets follow elapsed monotonic time; the scheduler wake interval controls checking frequency. Bounded catch-up yields to other work. Exceeding a lag or pending limit fails visibly rather than skipping data or substituting another execution path.

The controller can reduce drift but does not guarantee identical historical midpoint, depth, fills, or queue priority. Strategies compete with historical liquidity under MockX matching, latency, and ownership rules. Trade-free WebSocket states may coalesce before formatting; trade-bearing states bypass that timer, but the downstream queue can still replace frames for a slow subscriber, including trade-bearing frames. FIX reports and native ITCH provide the execution/event paths.

## Completion, results, and cleanup

Successful playback must settle requests, drain FIX reports through a heartbeat fence, and match the final public WebSocket book to the REST cut. Cleanup sends session end with the run's `expected_run_generation`; a newer generation receives `409 RUN_GENERATION_MISMATCH` and remains untouched. This guard applies to session end, not advance-time.

The launcher then allows its child process 60 wall seconds to stop, independently of request and lag settings. An expired shutdown allowance terminates the child and records a cleanup failure even if playback finished. Read `result.json`, the printed exit status, and `exchange.log` together.

| Result area | Interpretation |
|---|---|
| Input/options | SHA-256, source identity, effective run options and time anchors establish what was replayed |
| Source counts and actor reports | Distinguish source increments, FIX requests, fills, cancels, and controller interventions |
| Actor fill lots | Each participating side is counted; summing actors double-counts a two-sided trade |
| Dispatch/release/scheduler/frame lag | Distinct observations with different clocks and sample populations; not interchangeable wire latency |
| Histograms | Half-millisecond buckets; p99 is an upper bucket bound, while count, mean, and maximum are preserved |
| Quality samples | Compare latest released reference with latest received public book, including transport/publication delay |
| `first_book_seconds` | Runner setup through first seeded book |
| `command_to_first_book_seconds` | Launcher entry through first book, including input preparation and child startup; module import is excluded |
| `drain_seconds` | Final FIX and feed verification; session end and process shutdown occur afterward |
| `command_elapsed_seconds` | Includes cleanup phases |

Replay input buffers, dependency queues, report diagnostics, and formatting caches are bounded. Exchange order/terminal history grows within a run; stable-session FIX client-order-ID claims survive run reset until process restart. Audit and QuickFIX file logs grow on disk. This is not an unlimited constant-memory design. Memory samples run from after seeding to before session end; lifetime OS peaks and private committed bytes have different meanings, and endpoint growth alone does not establish a leak.

## Native feed checks and qualification limits

Build the [C++ Market Feed Client](https://github.com/lehajamb/mockx/wiki/Cpp-Market-Feed-Client). With the Windows C++20 toolchain available, the following creates the path used by the replay checks, then passes its executable:

```powershell
cmake -S examples/cpp_market_feed -B examples/cpp_market_feed/build-replay
cmake --build examples/cpp_market_feed/build-replay --config Release
ctest --test-dir examples/cpp_market_feed/build-replay -C Release --output-on-failure
python -m examples.coinapi_replay --input C:/captures/coinbase.csv.gz --date 2026-07-10 --duration 60 --probe --native-client examples/cpp_market_feed/build-replay/Release/mockx_market_feed.exe
```

The helper forwards native bytes; the C++ client decodes them and reconstructs the book. Qualification joins after seeding, deliberately drops one later packet, requires a coherent GLIMPSE recovery, compares exact final top-ten ticks/lots, and verifies End-of-Session. Unexpected upstream gaps or additional native gaps fail. The maintained client book is complete; the final displayed comparison covers ten levels.

For the original performance gates, with a local capture and built native executable:

```powershell
python tests/perf_coinapi_replay.py --input C:/captures/coinbase.csv.gz --native-client examples/cpp_market_feed/build-replay/Release/mockx_market_feed.exe
```

The helper runs three 60-second windows with the controller off and three on, using actual strategy fills, a full-book WebSocket observer, and native recovery. It retains the original limits: first seeded book within 5 seconds of runner start; dispatch and sampled scheduler lag p99 at most 20 ms and maximum at most 250 ms; final drain at most 2 seconds. It writes `qualification.json` and stops at the first failure. Add `--full-hour` for a sustained run with at least 3,590 seconds of actual playback. The independent `tests/perf_coinapi_core.py` microbenchmark cannot substitute for this socket-based qualification.

The archived **13 November 2026** full-hour run completed 550,205 increments after 3,007 seeds, with strategy/controller activity, final public/native book agreement, recovery, and clean shutdown. It used `--max-lag-seconds 500`, a relaxed abort cutoff rather than new performance targets:

| Archived measurement | Observed | Original target | Result |
|---|---:|---:|---|
| Dispatch lag p99 upper bound | 9.0 ms | 20 ms | Pass |
| Dispatch lag maximum | 126.017 ms | 250 ms | Pass |
| HTTP-sampled scheduler lag p99 upper bound | 370.0 ms | 20 ms | Fail |
| HTTP-sampled scheduler lag maximum | 1,493.908 ms | 250 ms | Fail |

Dispatch had 542,572 observations; scheduler lag had 3,594 HTTP samples. These are not continuous-time maxima or comparable sample populations. The capture and generated FIX logs are not distributed. Functional success and the completed hour do not establish six consecutive passing windows or realtime performance qualification. See the pinned [validation record](https://github.com/lehajamb/mockx/blob/b0d8987db1022686b7114b92bdd226ff17e239e5/examples/coinapi_replay/VALIDATION.md) for host, input hash, other measurements, and prior failures.

## Troubleshooting

| Symptom | Check |
|---|---|
| Output directory exists | Choose a fresh `--output` or let the launcher allocate one |
| Readiness timeout or wrong exchange identity | Inspect `exchange.log`; stop the conflicting service or choose unused ports |
| Source parse or grid error | Check the reported row, source symbol, date, initial snapshot segment, tick and lot settings |
| Strategy cannot log on | Use this run's `strategy.cfg`; do not reuse `strategy_bot` while `--probe` owns it |
| FIX rejects or mismatched quantities | Check exact units, ownership, original/replacement identities, and report fields |
| Lag threshold exceeded | Read dispatch and scheduler statistics separately; reduce host load or slow `--speed`; relaxed abort limits do not qualify performance |
| Final drain times out | Stop external submissions; inspect unsettled FIX requests, public-book equality, and native recovery |
| Completed playback but failed cleanup | Inspect `cleanup_error`, generation ownership, exchange exit code, and shutdown log |

Multi-venue replay, other CoinAPI formats, accelerated external backtesting, checkpoint/resume, and full historical-fill identity reproduction are not implemented. The persistent hardware appliance service, multi-venue integration lab, and QEMU profile are also deferred; see [SORX Appliance](https://github.com/lehajamb/mockx/wiki/SORX-Appliance).

## Sources and regression coverage

Pinned sources: [replay guide](https://github.com/lehajamb/mockx/blob/b0d8987db1022686b7114b92bdd226ff17e239e5/examples/coinapi_replay/README.md), [launcher and CLI](https://github.com/lehajamb/mockx/blob/b0d8987db1022686b7114b92bdd226ff17e239e5/examples/coinapi_replay/__main__.py), [runner](https://github.com/lehajamb/mockx/blob/b0d8987db1022686b7114b92bdd226ff17e239e5/examples/coinapi_replay/runner.py), [source reader](https://github.com/lehajamb/mockx/blob/b0d8987db1022686b7114b92bdd226ff17e239e5/examples/coinapi_replay/source.py), [replay YAML](https://github.com/lehajamb/mockx/blob/b0d8987db1022686b7114b92bdd226ff17e239e5/examples/coinapi_exchange.yml), and [performance driver](https://github.com/lehajamb/mockx/blob/b0d8987db1022686b7114b92bdd226ff17e239e5/tests/perf_coinapi_replay.py).

Focused checks complement the full suite:

```powershell
python -m pytest -q tests/test_coinapi_source.py tests/test_coinapi_tracker.py tests/test_coinapi_controller.py tests/test_coinapi_runner.py tests/test_coinapi_runner_pacing.py tests/test_coinapi_runner_reports.py tests/test_coinapi_launcher.py tests/test_coinapi_integration.py
python -m pytest -q tests/test_replay_session_api.py tests/test_initial_book_packetization.py tests/test_replay_websocket_performance.py tests/test_replay_metrics_performance.py
```

Native-dependent integration checks require the built client at the expected Windows `build-replay/Release` path or an explicit `MOCKX_NATIVE_FEED_CLIENT` environment variable. Report skipped prerequisites separately from functional test results; performance checks also need the external capture.
