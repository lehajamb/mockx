# MockX

Deterministic, Dockerized mock exchange simulator for testing and backtesting trading strategies, market makers, historical L3 replays, and smart order routers — speaking **FIX 4.4**, **Nasdaq TotalView-ITCH 5.0 (MoldUDP64)**, **GLIMPSE 5.0 (SoupBinTCP 4.1)**, and **FastAPI REST / WebSocket**, paired with **QuestDB 9.4.3** end-of-session telemetry.

![MockX Live Docker Topology, Protocol Fan-Out, GLIMPSE Spin, and QuestDB Flush](docs/assets/docker-fanout.svg)

- **Exact Integer Matching Kernel**: Price-time FIFO `O(1)` indexed `OrderBook` using integer `price_ticks` and `qty_lots` (`Decimal` conversion strictly at `Instrument` boundaries), supporting `35=D` New, `35=F` Cancel, `35=G` Cancel/Replace priority rules, cancel-both `participant_id` Self-Trade Prevention (STP), and static `initial_orders_file` book seeding.
- **Two Deterministic Clock Modes**: Drive simulated time explicitly via `POST /admin/advance-time` (`external` mode for faster-than-real-time backtests) or run continuously at `wall_clock * rate` (`realtime` mode with `rate` in `(0, 1]`).
- **Binary Market Feeds Without Core Pollution**: `feeds.py` observes `BookEvent`s passively to publish ITCH 5.0 over MoldUDP64 (`:18000/udp`) and atomic GLIMPSE 5.0 recovery spins over SoupBinTCP (`:18001/tcp`), automatically aliasing `>8`-character option tickers into 8-byte ITCH `Stock` codes.
- **Zero-Hot-Path-I/O Telemetry**: `metrics.py` buffers L2 top-20 `(2, K)` depth matrices, trades, orders, and stage latencies purely in RAM during a run and flushes once on `POST /api/v1/session/end` to QuestDB 9.4.3 (`DOUBLE[][]` arrays).

---

## Quick Start

### 1. Start the Docker Stack

```bash
docker compose up -d --build
```

| Endpoint | Protocol | Purpose |
| --- | --- | --- |
| `localhost:4001` | **FIX 4.4** (`TCP`) | Order entry acceptor (`SenderCompID=MOCKX`; `35=D`, `35=F`, `35=G` ↔ `35=8`, `35=9`) |
| `http://localhost:8001` | **REST & WS** (`HTTP`) | Session lifecycle, `/admin/advance-time`, `/book/{sym}`, `/stats`, `WS /ws/{sym}` |
| `http://localhost:8001/ui/BTC-USDT` | **HTML UI** (`HTTP`) | Live browser L2 order book & trade tape |
| `239.192.0.1:18000` | **ITCH 5.0** (`UDP`) | MoldUDP64 L3 stream (`S, R, H, A, E, C, X, D`) + optional Docker `unicast_targets` |
| `localhost:18001` | **GLIMPSE 5.0** (`TCP`) | SoupBinTCP 4.1 late-joiner L3 book snapshot + `next_itch_sequence` (`glimps` / `glimpsepw`) |
| `http://localhost:9000` · `:8812` | **QuestDB 9.4.3** | Web SQL Console & ILP v2 (`:9000`) + PostgreSQL wire (`:8812`) (`mockx-user` / `mockx-password`) |

### 2. Run a Deterministic Session

```bash
# 1. Start a clean recorded run (resets books/clock, rotates ITCH session, re-seeds initial book if configured)
curl -X POST http://localhost:8001/api/v1/session/start -H "Content-Type: application/json" -d '{"run_id": "bt_001"}'

# 2. Submit FIX 4.4 orders (35=D / 35=F / 35=G) to localhost:4001, then step the clock (in external mode)
curl -X POST http://localhost:8001/admin/advance-time -H "Content-Type: application/json" -d '{"milliseconds": 50}'

# 3. Inspect L2 order book or exchange counters
curl http://localhost:8001/book/BTC-USDT
curl http://localhost:8001/stats

# 4. End session & batch-flush RAM buffers (orderbook DOUBLE[][], trades, orders, latency) to QuestDB
curl -X POST http://localhost:8001/api/v1/session/end
```

Query flushed top-of-book depth directly in QuestDB (`http://localhost:9000`):

```sql
SELECT timestamp, symbol, best_bid, best_ask, bids[1][1] AS bid_px_1, bids[2][1] AS bid_sz_1
FROM orderbook
WHERE run_id = 'bt_001';
```

---

## Architecture

### Clean 11-Module Blueprint (`src/mockx/`)

MockX separates its **100% pure matching & scheduling core** from network protocols and end-of-session telemetry. `models.py`, `latency.py`, and `engine.py` have **zero imports** of QuickFIX, FastAPI, ITCH/GLIMPSE, or QuestDB.

![MockX 11-Module Architecture Blueprint](docs/assets/architecture-blueprint.svg)

### Deterministic Order Pipeline & Passive Observer Taps

Every inbound FIX command (`35=D` New, `35=F` Cancel, `35=G` Cancel/Replace) follows the same `(timestamp, sequence)` FIFO scheduled path (`network_ms / 2 + session_delay` → `+ engine_ms` → `+ network_ms / 2`), while market data feeds and RAM telemetry tap `engine.py` via non-blocking one-way callbacks:

![MockX Deterministic Order Pipeline and Burst Flow](docs/assets/order-pipeline.svg)

> **Interactive Playground**: Open [docs/interactive-visualizer.html](docs/interactive-visualizer.html) in any browser to click through all 11 modules, fire live **⚡ Order Bursts**, and trigger individual FIX, GLIMPSE, and QuestDB flush flows.

---

## Configuration (`configs/mockx.yml`)

Configuration is **immutable for the container's lifetime** — each client stack mounts its own `mockx.yml`, `fix.cfg`, and optional `initial_orders_file` into `mockx:local`:

```yaml
exchange_name: "MockX"
instruments:
  BTC-USDT: { tick_size: "0.01", lot_size: "0.0001" }
  ETH-USDT: { tick_size: "0.01", lot_size: "0.001" }
# initial_orders_file: "/etc/mockx/seed_orders.yml"   # Optional static L3 book seed applied on reset

scheduler:
  mode: "external"     # "external" (POST /admin/advance-time) or "realtime" (wall-clock * rate)
  rate: 1.0            # (0, 1] speed multiplier in realtime mode

latency:
  network_ms: 0
  engine_ms: 1
  session_delays:      # Per-TargetCompID inbound latency overrides (ms)
    liquidity_bot: 100
    strategy_bot: 500

execution:
  partial_fill_prob: 0.0
  reject_prob: 0.0
  random_seed: 42

questdb:
  enabled: true
  url: "http://questdb:9000"
  book_depth: 20       # Top-N levels stored in bids/asks DOUBLE[][] matrices
```

---

## Local Development & Tests

Requires Python 3.11+ in any virtual environment:

```bash
pip install -r requirements.txt -e .
pytest -q
```
