# Architecture

MockX is a deterministic exchange simulator for strategy tests. Its public trading boundary is FIX 4.4; REST controls the simulation and inspects state, while WebSocket and optional ITCH/GLIMPSE services distribute market data. Start with [Getting Started](https://github.com/lehajamb/mockx/wiki/Getting-Started) for a runnable walkthrough.

## Component ownership

`MockExchange` constructs and retains the components. `ExchangeLifecycle` owns one asynchronous lock that serializes startup/shutdown, simulation start/end, scheduler advancement, run reset, and committed FIX ingress.

```mermaid
flowchart LR
    Client[FIX client] --> Gateway[QuickFIX adapter and normalizer]
    Gateway --> Ingress[Central ingress sequencer]
    Ingress --> Scheduler[Latency scheduler]
    Admin[REST administration] --> Lifecycle[Lifecycle coordinator]
    Lifecycle --> Scheduler
    Scheduler --> Engine[Matching engine and books]
    Engine --> Reports[Immutable execution reports]
    Reports --> Delivery[Per-session FIX delivery queue]
    Delivery --> Client
    Engine --> Snapshots[Immutable market data]
    Snapshots --> API[REST and WebSocket]
    Engine --> Displayed[Displayed-order events]
    Displayed --> ITCH[ITCH over MoldUDP64]
    Engine --> Metrics[Metrics collector]
    Metrics --> Stats[Stats and Prometheus]
    Metrics --> Buffer[Optional persistence buffer]
    Buffer --> QuestDB[QuestDB]
```

GLIMPSE adds atomic resting-order snapshots and bounded interrupted-spin recovery alongside the ITCH feed. It reads the authoritative book and captures a matching feed sequence boundary; it is not a second matching engine.

| Component | Responsibility | Main source |
|---|---|---|
| `MockExchange` | Wiring, callbacks, process startup/shutdown | `main.py` |
| `ExchangeLifecycle` | Run transitions, generation identity, serialized mutations | `lifecycle.py` |
| `FIXApplication`, `SessionRegistry` | FIX validation, stable session identity, participant ownership, ingress | `gateway.py` |
| `LatencyScheduler` | Simulated clock, ordered events, failure diagnostics | `latency.py` |
| `MatchingEngine`, `OrderBook` | Exact matching, indexed FIFO levels, cached immutable snapshots, seed/accounting validation | `engine.py`, `models.py` |
| `OutboundFixDeliveryQueue` | Immutable application records and per-session retry order | `delivery.py` |
| `ExchangeAPI` | FastAPI routes, readiness, book UI, WebSocket subscriptions | `api.py` |
| `MetricsCollector`, `BufferedMetricsWriter` | Scoped measurements, bounded persistence, run integrity | `metrics.py` |
| Feed publishers and transports | ITCH encoding, multicast, GLIMPSE/SoupBinTCP | `itch_delivery.py`, `glimpse_service.py` |

The retained API is available as `exchange.api`, and the FastAPI app as `exchange.app`. App state exposes the same owned engine, scheduler, metrics, and session registry. Tests do not need to recover these objects by inspecting route closures.

## Startup and shutdown

Construction validates configuration without starting external traffic. FastAPI lifespan startup keeps readiness false while it:

1. Starts enabled persistence and its health check/background writer.
2. Captures the asyncio loop and hands it to the QuickFIX adapter.
3. Confirms engine callback registration and binds the optional GLIMPSE listener.
4. Starts the FIX acceptor and optional realtime clock task.
5. Enables administration and marks startup complete.

`/readyz` still evaluates component, lifecycle, and required persistence health after startup. `/healthz` only answers whether the process is alive.

Shutdown disables readiness/administration, stops new GLIMPSE connections and active spins, stops FIX and the realtime task, closes the ITCH run, stops the scheduler and WebSockets, then flushes/closes persistence. It clears adapter loop references and is idempotent. Persistence close failure is recorded with its unflushed count; remaining teardown still proceeds.

## Two clocks

| Clock | Purpose | Units and behavior |
|---|---|---|
| Simulated UTC | Event order, fill/report timestamps, configured transport and engine latency | Scheduler timestamps; configured delays in milliseconds |
| Real monotonic time | Elapsed processing measurements, realtime pacing, persistence retries and buffered-record age | Processing durations in microseconds include descheduling/GIL waits; they are neither CPU usage nor wire latency |

The default external clock moves only when explicitly advanced. Realtime mode derives its target from elapsed monotonic time multiplied by `scheduler.rate` in `(0, 1]`. `interval_ms` controls wake frequency, and catch-up advances in bounded chunks with cooperative yields. Machine scheduling remains variable even though equal-time event ordering is deterministic. FIX ingress is ordered by simulated receive time, then the gateway acceptance sequence; session names and FIX message numbers do not break cross-session ties. See [Sessions and Simulated Time](https://github.com/lehajamb/mockx/wiki/Sessions-and-Simulated-Time).

## Initial state and replay

Session start may atomically install `initial_orders` after validating the entire batch's exact grids, ownership, identities, and uncrossed book. Returned `seed_orders` map client identities to public order IDs. Seeds become resting GTC liquidity owned by ordinary FIX sessions, with no synthetic NEW reports, fabricated fills, or historical inbound latency. They populate active/resting gauges without counting as submitted/accepted orders. ITCH publishes the seeded displayed orders; GLIMPSE captures the same authoritative state.

[CoinAPI Replay](https://github.com/lehajamb/mockx/wiki/CoinAPI-Replay) uses that boundary once, then submits increments and strategy activity through real FIX sockets. Its historical reference state only supplies comparisons and released controller targets. It does not bypass matching or create a second executable book.

## Efficient state projections

Book levels retain indexed FIFO orders and a price index. Immutable level projections are cached until the relevant book state changes; active/resting counters avoid scanning terminal history. Command-boundary checks validate local changes, with independent exhaustive book audits used at initialization and by invariant/property tests. This does not mean a full-book scan occurs after every command.

Optional `websocket.snapshot_interval_ms` coalesces trade-free states before formatting. Trade-bearing snapshots publish immediately and final run snapshots are flushed, while the existing per-client outbound queue can still conflate frames. FIX reports, metric observation, and native ITCH events do not use that publication interval.

Private bounded FIX serialization templates copy constant fields into independent messages; they do not share mutable wire messages between deliveries. Diagnostic latency history is bounded, but run order history and process-lifetime identity claims still grow. See [Metrics and Persistence](https://github.com/lehajamb/mockx/wiki/Metrics-and-Persistence) for the distinct retention limits.

## Ownership and identity boundaries

Each order belongs to a configured participant and stable QuickFIX `SessionID`. A display alias is not an ownership credential. Several sessions can belong to one participant; self-trade prevention applies across those sessions.

Public order, execution, and trade IDs include the run generation. Successful start resets run-local books, counters, scheduling state, and random seed. It also closes old WebSockets and starts a fresh feed generation. Process-lifetime FIX delivery backlog and stable-session `ClOrdID` duplicate history survive these run resets. A transport disconnect replaces no business identity. Session end accepts an optional `expected_run_generation`; a mismatch returns `409 RUN_GENERATION_MISMATCH` before altering another run. This guard does not change the advance-time request shape.

This separation prevents a delayed report from an earlier run from being mistaken for a new run's order. It does not provide durable application recovery after a process restart.

## Failure boundaries

| Failure | Result |
|---|---|
| Unexpected scheduler handler failure | Scheduler becomes `FAILED`; the dead-lettered event is not retried, later events stay queued, and time cannot advance |
| Permanent metric admission loss | The current engine command finishes; lifecycle becomes `RUN_FAILED`, blocks further trading, and permits delivery/feed servicing |
| Transient QuestDB write failure with every row retained | Persistence retries; run integrity remains complete, but enabled unhealthy persistence prevents traffic readiness |
| FIX transport failure | The stable session retains its immutable delivery head and retries; other sessions can progress |
| ITCH runtime failure | Feed degrades for that generation; an otherwise healthy matching run remains active |
| Destructive session-reset failure | Lifecycle becomes `FAILED`; process restart is required |

An unexpected engine/scheduler exception is not transactionally rolled back. Inspect the failed run and rerun inputs after recovery; do not replay an arbitrary dead-lettered command against partially changed state.

## Further reading and sources

- [Matching Engine and Scheduler](https://github.com/lehajamb/mockx/wiki/Matching-Engine-and-Scheduler)
- [Metrics and Persistence](https://github.com/lehajamb/mockx/wiki/Metrics-and-Persistence)
- [CoinAPI Replay](https://github.com/lehajamb/mockx/wiki/CoinAPI-Replay) and [SORX Appliance](https://github.com/lehajamb/mockx/wiki/SORX-Appliance)
- [Interactive system architecture](https://lehajamb.github.io/mockx/mockx-architecture.html), deployed separately from the wiki; implementation and tests govern current contracts.
- [Architecture analysis report](https://github.com/lehajamb/mockx/blob/b0d8987db1022686b7114b92bdd226ff17e239e5/.ua/analysis-report.md), [knowledge graph](https://github.com/lehajamb/mockx/blob/b0d8987db1022686b7114b92bdd226ff17e239e5/.ua/knowledge-graph.json), and [code lessons](https://github.com/lehajamb/mockx/blob/b0d8987db1022686b7114b92bdd226ff17e239e5/.ua/code-lessons.json) are supplementary artifacts analyzed on 16 November 2026 at [`e45c06f1bb6d8bddade3b89ed462f036354a8a19`](https://github.com/lehajamb/mockx/commit/e45c06f1bb6d8bddade3b89ed462f036354a8a19). They predate the hardware merge and are not a fresh analysis of this wiki's source revision. Their historical “CPU duration” wording should be read as elapsed processing duration.
- Pinned implementation: [application ownership](https://github.com/lehajamb/mockx/blob/b0d8987db1022686b7114b92bdd226ff17e239e5/src/mockx/main.py), [lifecycle](https://github.com/lehajamb/mockx/blob/b0d8987db1022686b7114b92bdd226ff17e239e5/src/mockx/lifecycle.py), [architecture guide](https://github.com/lehajamb/mockx/blob/b0d8987db1022686b7114b92bdd226ff17e239e5/doc/mockx-architecture.html).
