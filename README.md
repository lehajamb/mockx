# MockX

Deterministic, Dockerized mock exchange simulator speaking **FIX 4.4**, **Nasdaq ITCH 5.0 (MoldUDP64)**, **GLIMPSE 5.0 (SoupBinTCP 4.1)**, and **FastAPI REST / WebSocket**, paired with **QuestDB 9.4.3** end-of-session telemetry.

## Architecture (`src/mockx/`)

| Module | Role |
| --- | --- |
| `models.py` | `Instrument` exact `Decimal` ↔ integer `price_ticks`/`qty_lots`, `Order`, `O(1)` indexed `OrderBook`, frozen `ExecutionReport`, `OrderCancelReject`, `Trade`, and `BookEvent` |
| `latency.py` | `(timestamp, sequence)` FIFO `LatencyScheduler` supporting `external` and `realtime` (`rate` in `(0, 1]`) clock modes |
| `engine.py` | Pure `MatchingEngine` (`35=D` New, `35=F` Cancel, `35=G` Cancel/Replace, `participant_id` STP, static `initial_orders_file` book seeding) |
| `gateway.py` | QuickFIX 4.4 `SocketAcceptor` (`:4001`) with session-scoped `ClOrdID`s and exact decimal string serialization |
| `feeds.py` | Passive `on_book_event` observer publishing ITCH 5.0 over MoldUDP64 (`:18000/udp`) and GLIMPSE 5.0 recovery spins over SoupBinTCP (`:18001/tcp`) |
| `api.py` | FastAPI endpoints (`/healthz`, `/readyz`, `/symbols`, `/book/{symbol}`, `/stats`, `/ui/{symbol}`, `WS /ws/{symbol}`, `/api/v1/session/start`, `/api/v1/session/end`, `/admin/advance-time`) |
| `main.py` | `MockExchange` composition root and single `asyncio.Lock` |
| `cli.py` | Flat YAML/JSON config loader and process entrypoint |
| `metrics.py` | Decoupled `SessionRecorder` (RAM buffers + `/stats` counters, zero hot-path DB I/O) |
| `questdb_writer.py` | QuestDB 9.4.3 schema DDL and `/api/v1/session/end` ILP v2 batch flush (`orderbook` top-20 `DOUBLE[][]` arrays, `trades`, `orders`, `latency`) |

## Quick Start (Docker)

```powershell
docker compose up -d --build
```

- **FIX 4.4 Acceptor**: `localhost:4001`
- **REST / WebSocket / Live Book UI**: `http://localhost:8001` (`http://localhost:8001/ui/BTC-USDT`)
- **ITCH 5.0 MoldUDP64**: `239.192.0.1:18000/udp` (plus optional `unicast_targets`)
- **GLIMPSE 5.0 SoupBinTCP**: `localhost:18001/tcp`
- **QuestDB 9.4.3 Web Console & SQL / PGWire**: `http://localhost:9000` / `localhost:8812`

## Local Tests (Windows PowerShell 5.1 + Conda)

```powershell
. "C:\Users\lehaj\anaconda3\shell\condabin\conda-hook.ps1"; conda activate mockx
$env:PYTHONPATH = "src"
python -m pytest -q
```
