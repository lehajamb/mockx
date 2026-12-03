# Python reference and contract map

The behavior reference is [`c05b733957a50da8f0bb71d05382e208abf802d0`](https://github.com/lehajamb/mockx/commit/c05b733957a50da8f0bb71d05382e208abf802d0). Source and test links below are fixed at that commit. To inspect the same files locally in a clone with its history, run `git show c05b733:src/mockx/engine.py` or `git ls-tree -r --name-only c05b733 tests`. The [four-fill trace](four-fill.md) gives the ordered reports and final book for one crossing buy.

Each row names the Python owner at the reference, the effects its consumers see, and the planned owner after cutover. The tests exercise the Python behavior. Native implementation and cross-host qualification are tracked in the [migration plan](README.md).

## Orders and books

After [E7](README.md#e7), one native matching engine owns all order and book mutations for both hosts. Python observers can consume its ordered effects until their own cutovers.

| Responsibility | Python reference owner | Effects to compare | Reference tests |
|---|---|---|---|
| E1 · Instruments and commands | [`instruments.py`][instruments.py], [`numeric.py`][numeric.py], [`validation.py`][validation.py], [`identifiers.py`][identifiers.py], command types in [`models.py`][models.py] | The same raw terms produce the same ticks, lots or rejection reason. Preserve wide notionals, rounding at the instrument’s display precision, session-scoped client order keys and generation-scoped exchange IDs. | [`test_exact_numeric_core.py`][test_exact_numeric_core.py], [`test_pr8_validation.py`][test_pr8_validation.py], [`test_atomic_session_lifecycle.py`][test_atomic_session_lifecycle.py] |
| E2–E3 · Price levels, FIFO and lookup | `OrderBook`, `BookLevel` and `OrderQueue` in [`models.py`][models.py], order lookup in [`engine.py`][engine.py] | Given a committed command, compare price order, queue members in priority order, leaves, category and level totals, best prices and lookup membership. Old snapshots retain their contents after later mutations. | [`test_order_book.py`][test_order_book.py], [`test_order_book_invariants.py`][test_order_book_invariants.py], [`test_market_data_snapshots.py`][test_market_data_snapshots.py] |
| E4 · Matching and publication | `MatchingEngine` in [`engine.py`][engine.py] and report, trade and displayed-event types in [`models.py`][models.py] | Seeded rejection precedes traversal. Each fill commits both orders and the book before the trade, passive report and aggressor report. A self-cross cancels both remainders and preserves earlier fills. Market and IOC remainders cancel. Displayed events and the final snapshot follow traversal and invariant checks. | [`test_execution_reports.py`][test_execution_reports.py], [`test_pr8_self_trade_prevention.py`][test_pr8_self_trade_prevention.py], [`test_market_orders.py`][test_market_orders.py], [`test_time_in_force.py`][test_time_in_force.py], [`test_displayed_order_events.py`][test_displayed_order_events.py] |
| E5–E6 · Cancel and replace | Command processing in [`engine.py`][engine.py] and order mutations in [`models.py`][models.py] | Compare cancel or reject for pending, resting, terminal, stale and wrong-owner requests. A quantity reduction keeps FIFO position. An increase or reprice loses priority. Compare revision IDs, displayed references, the replace acknowledgement and any resulting fill reports. | [`test_cancellations.py`][test_cancellations.py], [`test_replace_core.py`][test_replace_core.py], [`test_replace_feeds.py`][test_replace_feeds.py], [`test_replace_properties.py`][test_replace_properties.py] |
| E7 · Application entry and observers | [`main.py`][main.py] wires engine, gateway and observers | FIX and local lifecycle commands reach the same book. A trace consumer sees ordered reports, trades, displayed events and depth, including final FIFO membership. E7 validates both capture and mixed traces at cutover. | [`test_fix_ingress_pipeline.py`][test_fix_ingress_pipeline.py], [`test_itch_integration.py`][test_itch_integration.py], [`test_coinapi_integration.py`][test_coinapi_integration.py] |

## Time and run ownership

[R4](README.md#r4) moves the clock and lifecycle authority to the shared native library. Replay seeding is a venue command. The replay driver under `examples/` is a client of that command.

| Responsibility | Python reference owner | Effects to compare | Reference tests |
|---|---|---|---|
| R1 · Venue configuration and startup | [`configuration.py`][configuration.py], instrument catalog in [`instruments.py`][instruments.py], FIX session settings in [`gateway.py`][gateway.py] | Compare validated YAML and environment defaults, instrument definitions, enabled features, participant mappings and validation paths/codes. Native startup consumes the same settings. The Python host owns REST presentation settings. | [`test_pr8_validation.py`][test_pr8_validation.py], [`test_glimpse_configuration.py`][test_glimpse_configuration.py] |
| R2 · Clock and scheduler | `LatencyScheduler` in [`latency.py`][latency.py], event and failure types in [`models.py`][models.py] | Equal-time events run in insertion order, including events scheduled by a handler. Advancement includes the target. Compare simulated timestamps, session and directional latencies, shared event budget, dead letters and failure state. | [`test_latency.py`][test_latency.py], [`test_scheduler_failures.py`][test_scheduler_failures.py], [`test_scheduler_clock_monotonicity.py`][test_scheduler_clock_monotonicity.py], [`test_fix_ingress_pipeline.py`][test_fix_ingress_pipeline.py] |
| R3 · Session, seed and reset | [`lifecycle.py`][lifecycle.py], initial-book preparation in [`engine.py`][engine.py], [`identifiers.py`][identifiers.py] | Start validates the seed before mutation. Resting seed orders are addressable and bootstrap the feed without synthetic fills or acknowledgements. Compare run generations, public IDs, final stats and settlement of pending work on failure. | [`test_replay_session_api.py`][test_replay_session_api.py], [`test_atomic_session_lifecycle.py`][test_atomic_session_lifecycle.py], [`test_failed_run_commands.py`][test_failed_run_commands.py], [`test_initial_book_packetization.py`][test_initial_book_packetization.py] |
| R4 · External and realtime drivers | [`lifecycle.py`][lifecycle.py] and [`main.py`][main.py] | Manual advancement and elapsed monotonic time drive the same scheduler. Compare ingress barriers, serialized reads and transitions, bounded realtime catch-up, cancellation and shutdown. | [`test_time_control_api.py`][test_time_control_api.py], [`test_replay_session_api.py`][test_replay_session_api.py], [`test_atomic_session_lifecycle.py`][test_atomic_session_lifecycle.py], [`test_lifecycle_cancellation.py`][test_lifecycle_cancellation.py] |

## FIX sessions and reports

At [F4](README.md#f4) the native QuickFIX gateway owns the acceptor, session registry, ingress, delivery queues and wire serialization in both hosts.

| Responsibility | Python reference owner | Effects to compare | Reference tests |
|---|---|---|---|
| F1 · Session and store | `FIXGateway` and `SessionRegistry` in [`gateway.py`][gateway.py], QuickFIX file store and [FIX dictionary](https://github.com/lehajamb/mockx/blob/c05b733957a50da8f0bb71d05382e208abf802d0/configs/FIX44.xml) | Participant identity and report destination survive transport reconnect. Compare logon, disconnect, reconnect and sequence recovery with the configured store during F1. | [`test_session_routing.py`][test_session_routing.py], [`test_coinapi_integration.py`][test_coinapi_integration.py] |
| F2 · Ingress and rejects | `FIXApplication` in [`gateway.py`][gateway.py], [`validation.py`][validation.py] | New, cancel and replace (35=D/F/G) yield distinct session, business, order and cancel rejection paths. Duplicate IDs and receive barriers are observable. Cross-session ties follow gateway acceptance order at equal simulated receive time. | [`test_fix_ingress_pipeline.py`][test_fix_ingress_pipeline.py], [`test_pr9_operational_contracts.py`][test_pr9_operational_contracts.py], [`test_replace_fix.py`][test_replace_fix.py] |
| F3 · Outbound delivery | [`delivery.py`][delivery.py] plus send/retry in [`gateway.py`][gateway.py] | Each destination has a FIFO queue. A down session retains work and other sessions progress. Compare due times, bounded retries, permanent failures, backlog across reset and delivery accounting. Success records local QuickFIX acceptance. | [`test_fix_delivery_queue.py`][test_fix_delivery_queue.py], [`test_fix_delivery_reliability.py`][test_fix_delivery_reliability.py], [`test_fix_retry_correctness.py`][test_fix_retry_correctness.py] |
| F4 · Report serialization | [`fix_fields.py`][fix_fields.py] plus QuickFIX message construction in [`gateway.py`][gateway.py] | Compare tags, exact decimal strings, IDs and ordered 35=8 execution reports and 35=9 cancel rejects. Replacement and partial fills retain their own execution-time snapshots. | [`test_fix_execution_reports.py`][test_fix_execution_reports.py], [`test_fix_report_templates.py`][test_fix_report_templates.py], [`test_replace_live_fix.py`][test_replace_live_fix.py] |

## Publication, observability and persistence

[P1–P7](README.md#p1) move the following owners to the shared native library. Each consumer sees a different projection of a committed command. For example, a feed client sees displayed quantity while the two FIX participants receive their own execution reports.

| Responsibility | Python reference owner | Effects to compare | Reference tests |
|---|---|---|---|
| P1 · Metrics, latency and Prometheus | `MetricsCollector` and `LatencyTracker` in [`metrics.py`][metrics.py], HTTP exposition in [`api.py`][api.py] | Compare run and lifetime counters, labels, gauges, buckets and simulated durations. For measured CPU time compare units, boundaries and sample counts. Python still serves the HTTP route after cutover. | [`test_latency_metrics.py`][test_latency_metrics.py], [`test_observability_api.py`][test_observability_api.py], [`test_pr9_operational_contracts.py`][test_pr9_operational_contracts.py] |
| P2 · Persistence admission and delivery | `MetricRecord` and `BufferedMetricsWriter` in [`metrics.py`][metrics.py], run failure handling in [`lifecycle.py`][lifecycle.py] | Preserve logical event identity, FIFO retry order, record and byte bounds including in-flight data, overflow outcomes, failure propagation and final drain. | [`test_metric_identity.py`][test_metric_identity.py], [`test_pr9_persistence_hardening.py`][test_pr9_persistence_hardening.py], [`test_persistence_retry_backoff.py`][test_persistence_retry_backoff.py], [`test_persistence_run_failure.py`][test_persistence_run_failure.py] |
| P3 · QuestDB sink | [`questdb_writer.py`][questdb_writer.py] | Compare table schema, nanosecond timestamps, run ID and event sequence. The adapter tests use controlled clients. P3 adds a real QuestDB query after an ambiguous acknowledgement and retry to verify one row per logical event. | [`test_questdb_writer.py`][test_questdb_writer.py], [`test_metric_identity.py`][test_metric_identity.py] |
| P4 · ITCH over MoldUDP64 | [`itch_encoder.py`][itch_encoder.py], [`itch_delivery.py`][itch_delivery.py], [`moldudp64_transport.py`][moldudp64_transport.py] | Compare bootstrap and incremental message bytes, displayed references, packet boundaries, per-message sequence, heartbeat and end-of-session. A receiver must reconstruct the same displayed book after each command, including replace. | [`test_itch_integration.py`][test_itch_integration.py], [`test_moldudp64_transport.py`][test_moldudp64_transport.py], [`test_initial_book_packetization.py`][test_initial_book_packetization.py], [`test_replace_feeds.py`][test_replace_feeds.py] |
| P5 · GLIMPSE over SoupBinTCP | [`glimpse_encoder.py`][glimpse_encoder.py], [`glimpse_service.py`][glimpse_service.py], [`soupbintcp_transport.py`][soupbintcp_transport.py] and lifecycle capture in [`lifecycle.py`][lifecycle.py] | A snapshot captures FIFO membership and the next ITCH sequence at one cut. Compare snapshot bytes, login outcomes, cached resume, reset, expiry and slow-reader isolation. P5 qualifies recovery across a deliberate multicast gap. | [`test_glimpse_encoder.py`][test_glimpse_encoder.py], [`test_glimpse_service.py`][test_glimpse_service.py], [`test_soupbintcp_transport.py`][test_soupbintcp_transport.py] |
| P6–P7 · WebSocket policy and transports | Projection and ASGI route in [`api.py`][api.py], connection registry and buffers in [`websocket_delivery.py`][websocket_delivery.py] | Subscribers to `/ws/{symbol}` see the initial book, ordered generation/sequence, trade-bearing updates, conflation, heartbeat and slow-client isolation. C++ owns projection, subscriptions and delivery policy. At P7 a native listener and the Python host’s ASGI adapter expose this contract to the same black-box client. | [`test_websocket_market_data.py`][test_websocket_market_data.py], [`test_websocket_delivery.py`][test_websocket_delivery.py], [`test_atomic_session_lifecycle.py`][test_atomic_session_lifecycle.py] |

## Hosts and consumers

| Responsibility | Reference entry point | Observable boundary and qualification |
|---|---|---|
| V1 · Standalone C++ executable | The Python reference exposes lifecycle operations through [`lifecycle.py`][lifecycle.py] and [`api.py`][api.py]. | V1 introduces a Python-free process. It starts in `STOPPED`, accepts JSON Lines `start` (optional seed), `advance`, `status` and `end` on stdin, emits replies on stdout and diagnostics on stderr, and drains on shutdown. Compare domain outcomes with [`test_api_lifecycle.py`][test_api_lifecycle.py], [`test_time_control_api.py`][test_time_control_api.py] and [`test_replay_session_api.py`][test_replay_session_api.py]. V1 needs process-level tests for its new interface. |
| V2 · Python host and binding | [`cli.py`][cli.py], [`main.py`][main.py], [`api.py`][api.py], [browser UI](https://github.com/lehajamb/mockx/blob/c05b733957a50da8f0bb71d05382e208abf802d0/templates/book.html) | Python retains REST routes, schemas, statuses, `/ui` and the shared HTTP/WebSocket listener. Administrative mutations and reads go through the binding to the same native lifecycle and book. Compare [`test_readiness.py`][test_readiness.py], [`test_observability_api.py`][test_observability_api.py], [`test_api_lifecycle.py`][test_api_lifecycle.py], [`test_websocket_market_data.py`][test_websocket_market_data.py] and the [browser midpoint test](https://github.com/lehajamb/mockx/blob/c05b733957a50da8f0bb71d05382e208abf802d0/tests/test_exact_numeric_metrics.py#L257). |
| V3 · Both installed distributions | [Synthetic socket replay](https://github.com/lehajamb/mockx/blob/c05b733957a50da8f0bb71d05382e208abf802d0/tests/test_coinapi_integration.py), [core workload](https://github.com/lehajamb/mockx/blob/c05b733957a50da8f0bb71d05382e208abf802d0/tests/perf_coinapi_core.py), [socket workload](https://github.com/lehajamb/mockx/blob/c05b733957a50da8f0bb71d05382e208abf802d0/tests/perf_coinapi_replay.py), [feed client smoke](https://github.com/lehajamb/mockx/blob/c05b733957a50da8f0bb71d05382e208abf802d0/examples/cpp_market_feed/tests/live_smoke.py), [SOR client smoke](https://github.com/lehajamb/mockx/blob/c05b733957a50da8f0bb71d05382e208abf802d0/examples/cpp_sor/tests/live_smoke.py) | The examples and sibling SorX consume the venue contracts. Run identical scenarios through both hosts, verify FIX and feed recovery, persisted rows, and installation on Windows and Linux. Report functional parity independently of measured capacity. |

The [M1 tooling issues](README.md#t2) establish the native build (T2), the recorder and comparator (T3), and the paired benchmarks and socket qualification (T4). Those tools will use this reference to identify the first divergent command, event and field.

[api.py]: https://github.com/lehajamb/mockx/blob/c05b733957a50da8f0bb71d05382e208abf802d0/src/mockx/api.py
[cli.py]: https://github.com/lehajamb/mockx/blob/c05b733957a50da8f0bb71d05382e208abf802d0/src/mockx/cli.py
[configuration.py]: https://github.com/lehajamb/mockx/blob/c05b733957a50da8f0bb71d05382e208abf802d0/src/mockx/configuration.py
[delivery.py]: https://github.com/lehajamb/mockx/blob/c05b733957a50da8f0bb71d05382e208abf802d0/src/mockx/delivery.py
[engine.py]: https://github.com/lehajamb/mockx/blob/c05b733957a50da8f0bb71d05382e208abf802d0/src/mockx/engine.py
[fix_fields.py]: https://github.com/lehajamb/mockx/blob/c05b733957a50da8f0bb71d05382e208abf802d0/src/mockx/fix_fields.py
[gateway.py]: https://github.com/lehajamb/mockx/blob/c05b733957a50da8f0bb71d05382e208abf802d0/src/mockx/gateway.py
[glimpse_encoder.py]: https://github.com/lehajamb/mockx/blob/c05b733957a50da8f0bb71d05382e208abf802d0/src/mockx/glimpse_encoder.py
[glimpse_service.py]: https://github.com/lehajamb/mockx/blob/c05b733957a50da8f0bb71d05382e208abf802d0/src/mockx/glimpse_service.py
[identifiers.py]: https://github.com/lehajamb/mockx/blob/c05b733957a50da8f0bb71d05382e208abf802d0/src/mockx/identifiers.py
[instruments.py]: https://github.com/lehajamb/mockx/blob/c05b733957a50da8f0bb71d05382e208abf802d0/src/mockx/instruments.py
[itch_delivery.py]: https://github.com/lehajamb/mockx/blob/c05b733957a50da8f0bb71d05382e208abf802d0/src/mockx/itch_delivery.py
[itch_encoder.py]: https://github.com/lehajamb/mockx/blob/c05b733957a50da8f0bb71d05382e208abf802d0/src/mockx/itch_encoder.py
[latency.py]: https://github.com/lehajamb/mockx/blob/c05b733957a50da8f0bb71d05382e208abf802d0/src/mockx/latency.py
[lifecycle.py]: https://github.com/lehajamb/mockx/blob/c05b733957a50da8f0bb71d05382e208abf802d0/src/mockx/lifecycle.py
[main.py]: https://github.com/lehajamb/mockx/blob/c05b733957a50da8f0bb71d05382e208abf802d0/src/mockx/main.py
[metrics.py]: https://github.com/lehajamb/mockx/blob/c05b733957a50da8f0bb71d05382e208abf802d0/src/mockx/metrics.py
[models.py]: https://github.com/lehajamb/mockx/blob/c05b733957a50da8f0bb71d05382e208abf802d0/src/mockx/models.py
[moldudp64_transport.py]: https://github.com/lehajamb/mockx/blob/c05b733957a50da8f0bb71d05382e208abf802d0/src/mockx/moldudp64_transport.py
[numeric.py]: https://github.com/lehajamb/mockx/blob/c05b733957a50da8f0bb71d05382e208abf802d0/src/mockx/numeric.py
[questdb_writer.py]: https://github.com/lehajamb/mockx/blob/c05b733957a50da8f0bb71d05382e208abf802d0/src/mockx/questdb_writer.py
[soupbintcp_transport.py]: https://github.com/lehajamb/mockx/blob/c05b733957a50da8f0bb71d05382e208abf802d0/src/mockx/soupbintcp_transport.py
[test_api_lifecycle.py]: https://github.com/lehajamb/mockx/blob/c05b733957a50da8f0bb71d05382e208abf802d0/tests/test_api_lifecycle.py
[test_atomic_session_lifecycle.py]: https://github.com/lehajamb/mockx/blob/c05b733957a50da8f0bb71d05382e208abf802d0/tests/test_atomic_session_lifecycle.py
[test_cancellations.py]: https://github.com/lehajamb/mockx/blob/c05b733957a50da8f0bb71d05382e208abf802d0/tests/test_cancellations.py
[test_coinapi_integration.py]: https://github.com/lehajamb/mockx/blob/c05b733957a50da8f0bb71d05382e208abf802d0/tests/test_coinapi_integration.py
[test_displayed_order_events.py]: https://github.com/lehajamb/mockx/blob/c05b733957a50da8f0bb71d05382e208abf802d0/tests/test_displayed_order_events.py
[test_exact_numeric_core.py]: https://github.com/lehajamb/mockx/blob/c05b733957a50da8f0bb71d05382e208abf802d0/tests/test_exact_numeric_core.py
[test_execution_reports.py]: https://github.com/lehajamb/mockx/blob/c05b733957a50da8f0bb71d05382e208abf802d0/tests/test_execution_reports.py
[test_failed_run_commands.py]: https://github.com/lehajamb/mockx/blob/c05b733957a50da8f0bb71d05382e208abf802d0/tests/test_failed_run_commands.py
[test_fix_delivery_queue.py]: https://github.com/lehajamb/mockx/blob/c05b733957a50da8f0bb71d05382e208abf802d0/tests/test_fix_delivery_queue.py
[test_fix_delivery_reliability.py]: https://github.com/lehajamb/mockx/blob/c05b733957a50da8f0bb71d05382e208abf802d0/tests/test_fix_delivery_reliability.py
[test_fix_execution_reports.py]: https://github.com/lehajamb/mockx/blob/c05b733957a50da8f0bb71d05382e208abf802d0/tests/test_fix_execution_reports.py
[test_fix_ingress_pipeline.py]: https://github.com/lehajamb/mockx/blob/c05b733957a50da8f0bb71d05382e208abf802d0/tests/test_fix_ingress_pipeline.py
[test_fix_report_templates.py]: https://github.com/lehajamb/mockx/blob/c05b733957a50da8f0bb71d05382e208abf802d0/tests/test_fix_report_templates.py
[test_fix_retry_correctness.py]: https://github.com/lehajamb/mockx/blob/c05b733957a50da8f0bb71d05382e208abf802d0/tests/test_fix_retry_correctness.py
[test_glimpse_configuration.py]: https://github.com/lehajamb/mockx/blob/c05b733957a50da8f0bb71d05382e208abf802d0/tests/test_glimpse_configuration.py
[test_glimpse_encoder.py]: https://github.com/lehajamb/mockx/blob/c05b733957a50da8f0bb71d05382e208abf802d0/tests/test_glimpse_encoder.py
[test_glimpse_service.py]: https://github.com/lehajamb/mockx/blob/c05b733957a50da8f0bb71d05382e208abf802d0/tests/test_glimpse_service.py
[test_initial_book_packetization.py]: https://github.com/lehajamb/mockx/blob/c05b733957a50da8f0bb71d05382e208abf802d0/tests/test_initial_book_packetization.py
[test_itch_integration.py]: https://github.com/lehajamb/mockx/blob/c05b733957a50da8f0bb71d05382e208abf802d0/tests/test_itch_integration.py
[test_latency_metrics.py]: https://github.com/lehajamb/mockx/blob/c05b733957a50da8f0bb71d05382e208abf802d0/tests/test_latency_metrics.py
[test_latency.py]: https://github.com/lehajamb/mockx/blob/c05b733957a50da8f0bb71d05382e208abf802d0/tests/test_latency.py
[test_lifecycle_cancellation.py]: https://github.com/lehajamb/mockx/blob/c05b733957a50da8f0bb71d05382e208abf802d0/tests/test_lifecycle_cancellation.py
[test_market_data_snapshots.py]: https://github.com/lehajamb/mockx/blob/c05b733957a50da8f0bb71d05382e208abf802d0/tests/test_market_data_snapshots.py
[test_market_orders.py]: https://github.com/lehajamb/mockx/blob/c05b733957a50da8f0bb71d05382e208abf802d0/tests/test_market_orders.py
[test_metric_identity.py]: https://github.com/lehajamb/mockx/blob/c05b733957a50da8f0bb71d05382e208abf802d0/tests/test_metric_identity.py
[test_moldudp64_transport.py]: https://github.com/lehajamb/mockx/blob/c05b733957a50da8f0bb71d05382e208abf802d0/tests/test_moldudp64_transport.py
[test_observability_api.py]: https://github.com/lehajamb/mockx/blob/c05b733957a50da8f0bb71d05382e208abf802d0/tests/test_observability_api.py
[test_order_book_invariants.py]: https://github.com/lehajamb/mockx/blob/c05b733957a50da8f0bb71d05382e208abf802d0/tests/test_order_book_invariants.py
[test_order_book.py]: https://github.com/lehajamb/mockx/blob/c05b733957a50da8f0bb71d05382e208abf802d0/tests/test_order_book.py
[test_persistence_retry_backoff.py]: https://github.com/lehajamb/mockx/blob/c05b733957a50da8f0bb71d05382e208abf802d0/tests/test_persistence_retry_backoff.py
[test_persistence_run_failure.py]: https://github.com/lehajamb/mockx/blob/c05b733957a50da8f0bb71d05382e208abf802d0/tests/test_persistence_run_failure.py
[test_pr8_self_trade_prevention.py]: https://github.com/lehajamb/mockx/blob/c05b733957a50da8f0bb71d05382e208abf802d0/tests/test_pr8_self_trade_prevention.py
[test_pr8_validation.py]: https://github.com/lehajamb/mockx/blob/c05b733957a50da8f0bb71d05382e208abf802d0/tests/test_pr8_validation.py
[test_pr9_operational_contracts.py]: https://github.com/lehajamb/mockx/blob/c05b733957a50da8f0bb71d05382e208abf802d0/tests/test_pr9_operational_contracts.py
[test_pr9_persistence_hardening.py]: https://github.com/lehajamb/mockx/blob/c05b733957a50da8f0bb71d05382e208abf802d0/tests/test_pr9_persistence_hardening.py
[test_questdb_writer.py]: https://github.com/lehajamb/mockx/blob/c05b733957a50da8f0bb71d05382e208abf802d0/tests/test_questdb_writer.py
[test_readiness.py]: https://github.com/lehajamb/mockx/blob/c05b733957a50da8f0bb71d05382e208abf802d0/tests/test_readiness.py
[test_replace_core.py]: https://github.com/lehajamb/mockx/blob/c05b733957a50da8f0bb71d05382e208abf802d0/tests/test_replace_core.py
[test_replace_feeds.py]: https://github.com/lehajamb/mockx/blob/c05b733957a50da8f0bb71d05382e208abf802d0/tests/test_replace_feeds.py
[test_replace_fix.py]: https://github.com/lehajamb/mockx/blob/c05b733957a50da8f0bb71d05382e208abf802d0/tests/test_replace_fix.py
[test_replace_live_fix.py]: https://github.com/lehajamb/mockx/blob/c05b733957a50da8f0bb71d05382e208abf802d0/tests/test_replace_live_fix.py
[test_replace_properties.py]: https://github.com/lehajamb/mockx/blob/c05b733957a50da8f0bb71d05382e208abf802d0/tests/test_replace_properties.py
[test_replay_session_api.py]: https://github.com/lehajamb/mockx/blob/c05b733957a50da8f0bb71d05382e208abf802d0/tests/test_replay_session_api.py
[test_scheduler_clock_monotonicity.py]: https://github.com/lehajamb/mockx/blob/c05b733957a50da8f0bb71d05382e208abf802d0/tests/test_scheduler_clock_monotonicity.py
[test_scheduler_failures.py]: https://github.com/lehajamb/mockx/blob/c05b733957a50da8f0bb71d05382e208abf802d0/tests/test_scheduler_failures.py
[test_session_routing.py]: https://github.com/lehajamb/mockx/blob/c05b733957a50da8f0bb71d05382e208abf802d0/tests/test_session_routing.py
[test_soupbintcp_transport.py]: https://github.com/lehajamb/mockx/blob/c05b733957a50da8f0bb71d05382e208abf802d0/tests/test_soupbintcp_transport.py
[test_time_control_api.py]: https://github.com/lehajamb/mockx/blob/c05b733957a50da8f0bb71d05382e208abf802d0/tests/test_time_control_api.py
[test_time_in_force.py]: https://github.com/lehajamb/mockx/blob/c05b733957a50da8f0bb71d05382e208abf802d0/tests/test_time_in_force.py
[test_websocket_delivery.py]: https://github.com/lehajamb/mockx/blob/c05b733957a50da8f0bb71d05382e208abf802d0/tests/test_websocket_delivery.py
[test_websocket_market_data.py]: https://github.com/lehajamb/mockx/blob/c05b733957a50da8f0bb71d05382e208abf802d0/tests/test_websocket_market_data.py
[validation.py]: https://github.com/lehajamb/mockx/blob/c05b733957a50da8f0bb71d05382e208abf802d0/src/mockx/validation.py
[websocket_delivery.py]: https://github.com/lehajamb/mockx/blob/c05b733957a50da8f0bb71d05382e208abf802d0/src/mockx/websocket_delivery.py
