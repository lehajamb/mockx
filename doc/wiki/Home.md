# MockX Wiki

MockX is a deterministic mock exchange for strategy tests and simulation. It combines a price-time-priority order book with FIX 4.4 order entry, a controllable simulated clock, REST administration, WebSocket market data, and optional QuestDB persistence.

This wiki documents published `main` at [b0d8987](https://github.com/lehajamb/mockx/tree/b0d8987db1022686b7114b92bdd226ff17e239e5), reviewed on 29 November 2026. Commands assume that revision. Unmerged development features are outside this documentation.

MockX is a simulator, not a production trading venue.

## Choose a starting point

| Goal | Read next |
|---|---|
| Run the exchange and submit your first FIX orders | [Getting Started](https://github.com/lehajamb/mockx/wiki/Getting-Started) |
| Watch a continuously populated book with QuestDB | [Docker and Live Demo](https://github.com/lehajamb/mockx/wiki/Docker-and-Live-Demo) |
| Connect a strategy or test client | [FIX Trading](https://github.com/lehajamb/mockx/wiki/FIX-Trading), then [Sessions and Simulated Time](https://github.com/lehajamb/mockx/wiki/Sessions-and-Simulated-Time) |
| Read a book or consume market data | [REST API](https://github.com/lehajamb/mockx/wiki/REST-API) and [WebSocket Market Data](https://github.com/lehajamb/mockx/wiki/WebSocket-Market-Data) |
| Explore a native binary market-data client | [ITCH and GLIMPSE](https://github.com/lehajamb/mockx/wiki/ITCH-and-GLIMPSE) and [C++ Market Feed Client](https://github.com/lehajamb/mockx/wiki/Cpp-Market-Feed-Client) |
| Replay a captured CoinAPI order book with a strategy | [CoinAPI Replay](https://github.com/lehajamb/mockx/wiki/CoinAPI-Replay) |
| Explore the SORX carrier design and verification workflow | [SORX Appliance](https://github.com/lehajamb/mockx/wiki/SORX-Appliance) |
| Route orders across two simulated venues | [C++ Smart Order Router](https://github.com/lehajamb/mockx/wiki/Cpp-Smart-Order-Router) |
| Understand or change the implementation | [Architecture](https://github.com/lehajamb/mockx/wiki/Architecture), [Matching Engine and Scheduler](https://github.com/lehajamb/mockx/wiki/Matching-Engine-and-Scheduler), and [Development and Troubleshooting](https://github.com/lehajamb/mockx/wiki/Development-and-Troubleshooting) |

## Interface map

```mermaid
flowchart LR
    Client["Strategy / FIX client"] -->|FIX 4.4 orders| Gateway["FIX gateway"]
    Gateway --> Engine["Deterministic engine and scheduler"]
    Engine -->|Execution reports| Gateway
    Gateway --> Client
    Admin["Test controller"] -->|REST sessions and time| Engine
    Engine -->|REST / WebSocket snapshots| Observer["Book viewer / data consumer"]
    Engine -->|Optional ITCH / GLIMPSE| Native["Native feed client"]
    Engine -->|Optional buffered writes| QuestDB["QuestDB"]
```

| Surface | Responsibility |
|---|---|
| FIX 4.4 | New orders, cancellations, replacements, execution reports, and rejects |
| REST | Session lifecycle with optional initial book, external clock advancement, book inspection, health, and stats |
| WebSocket | Immutable book snapshots, trades, and application heartbeats |
| ITCH 5.0 over MoldUDP64 | Experimental downstream displayed-order feed |
| GLIMPSE 5.0 over SoupBinTCP | Optional snapshot and bounded interrupted-spin recovery for the binary feed |

REST can seed resting orders atomically when a session starts; subsequent order entry, cancellation, and replacement use FIX. WebSocket does not submit orders. A Market Data Request over FIX is rejected; use the documented market-data surfaces.

## Behavior to know before integrating

- Prices and quantities are validated against exact instrument ticks and lots. Public decimal values are strings where specified by the protocol; preserve their precision.
- Limit and market orders support GTC and IOC. IOC and market remainders never rest.
- Every order belongs to a configured participant. Self-trade prevention is mandatory and cancels both remainders at the first same-participant crossing encounter.
- A replacement uses a new client ID and the latest accepted original client ID. Price changes and quantity increases lose queue priority.
- External time advancement is inclusive: events exactly at the target are processed. Equal-time scheduler events retain FIFO ordering.
- Equal-time FIX commands follow the gateway acceptance sequence after simulated receive time. Live network arrival order is not a repeatability guarantee.
- Realtime pacing follows monotonic elapsed time multiplied by `scheduler.rate`; the wake interval does not determine simulated elapsed time.
- Optional initial orders reserve real FIX identities without synthetic NEW acknowledgments or historical inbound latency. Guard replay cleanup with `expected_run_generation` on session end.
- Session lifecycle, FIX delivery, and scheduler failure states are separate. Use the recovery guidance for the component that failed.
- FIX delivery queues live in process memory. The exchange does not promise durable, end-to-end exactly-once delivery.
- WebSocket sequence numbers are global to the exchange and snapshots may be conflated. A gap alone does not prove that a subscriber lost a trade.

## Configure and operate

[Configuration](https://github.com/lehajamb/mockx/wiki/Configuration) explains instrument grids, latency, participant ownership, delivery bounds, feeds, and persistence settings.

[Metrics and Persistence](https://github.com/lehajamb/mockx/wiki/Metrics-and-Persistence) explains readiness, process metrics, clock units, QuestDB buffering, and failure recovery.

[Development and Troubleshooting](https://github.com/lehajamb/mockx/wiki/Development-and-Troubleshooting) collects test workflows, operational symptoms, and wiki maintenance guidance.

## Replay and hardware status

[CoinAPI Replay](https://github.com/lehajamb/mockx/wiki/CoinAPI-Replay) seeds the capture's opening book, then submits increments through real FIX clients alongside a strategy. Functional full-hour replay has been demonstrated; the original realtime performance qualification targets remain unmet. Its result files describe measured execution, not guaranteed historical fills.

The [SORX Appliance](https://github.com/lehajamb/mockx/wiki/SORX-Appliance) guides cover the committed carrier design, [toolchain and provenance](https://github.com/lehajamb/mockx/wiki/SORX-Toolchain-and-Provenance), [routing and repair](https://github.com/lehajamb/mockx/wiki/SORX-Routing-and-Repair), and [verification and release](https://github.com/lehajamb/mockx/wiki/SORX-Verification-and-Release). The 18 November checkpoint records **30 required opens and 93 other findings**, with release gates still open. `PASS_CONNECTIVITY_ONLY` is a limited routing check, not promotion or fabrication approval. The persistent appliance service, multi-venue integration lab, and QEMU profile remain deferred.

## Related resources

- [Source repository](https://github.com/lehajamb/mockx)
- [README at the documented revision](https://github.com/lehajamb/mockx/blob/b0d8987db1022686b7114b92bdd226ff17e239e5/README.md)
- [Interactive architecture, engine, and scheduler documentation](https://lehajamb.github.io/mockx/) — follows its own deployment and may advance beyond this wiki's pinned source revision.
- [Documentation changelog](https://github.com/lehajamb/mockx/blob/b0d8987db1022686b7114b92bdd226ff17e239e5/doc/CHANGELOG.md)
