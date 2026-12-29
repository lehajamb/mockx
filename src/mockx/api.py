"""FastAPI REST API, live order-book UI, and WebSocket endpoints."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta
import logging
from pathlib import Path
from typing import TYPE_CHECKING, Any, Dict, Optional, Set

from fastapi import Body, FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel

from .models import Instrument, MarketDataSnapshot, OrderBook, PriceLevelSnapshot, Side

if TYPE_CHECKING:
    from .main import MockExchange

logger = logging.getLogger(__name__)


class SessionStartBody(BaseModel):
    run_id: str


class SessionEndBody(BaseModel):
    expected_run_generation: Optional[int] = None


class AdvanceTimeBody(BaseModel):
    timestamp: Optional[datetime] = None
    milliseconds: Optional[int] = None


def _format_level(inst: Instrument, level: PriceLevelSnapshot) -> Dict[str, Any]:
    return {
        "price": inst.format_price(level.price_ticks),
        "qty": inst.format_qty(level.qty_lots),
        "strategy_qty": inst.format_qty(level.strategy_qty_lots),
        "market_qty": inst.format_qty(level.market_qty_lots),
        "order_count": level.order_count,
    }


def _format_depth(
    inst: Instrument,
    bids: tuple[PriceLevelSnapshot, ...],
    asks: tuple[PriceLevelSnapshot, ...],
) -> Dict[str, Any]:
    bid_rows = [_format_level(inst, lvl) for lvl in bids]
    ask_rows = [_format_level(inst, lvl) for lvl in asks]
    mid_price = spread = None
    if bids and asks:
        bid, ask = bids[0].price_ticks, asks[0].price_ticks
        # A half tick can require one more decimal place than either quote.
        mid_price = inst.format_avg_price(bid + ask, 2, extra_places=1)
        spread = f"{inst.ticks_to_decimal(ask - bid):.{max(2, inst.price_display_precision)}f}"
    return {
        "bids": bid_rows,
        "asks": ask_rows,
        "best_bid": bid_rows[0]["price"] if bids else None,
        "best_ask": ask_rows[0]["price"] if asks else None,
        "mid_price": mid_price,
        "spread": spread,
    }


def _format_book_payload(
    symbol: str,
    inst: Instrument,
    book: OrderBook,
    sequence: int,
    timestamp: datetime,
    depth: Optional[int] = None,
) -> Dict[str, Any]:
    return {
        "symbol": symbol,
        "sequence": sequence,
        "timestamp": timestamp.isoformat(),
        **_format_depth(inst, book.snapshot_levels(Side.BUY, depth), book.snapshot_levels(Side.SELL, depth)),
    }


class ExchangeAPI:
    """FastAPI adapter serialized through MockExchange.lock."""

    def __init__(self, exchange: "MockExchange") -> None:
        self.exchange = exchange
        self.app = FastAPI(title="MockX Exchange API", version="2.0.0")
        templates_dir = Path(__file__).resolve().parents[2] / "templates"
        if not templates_dir.is_dir():
            templates_dir = Path("templates")
        self.templates = Jinja2Templates(directory=str(templates_dir))
        self.websocket_connections: Dict[str, Set[WebSocket]] = {}
        self._setup_routes()

    def _setup_routes(self) -> None:
        @self.app.get("/")
        async def root() -> Dict[str, Any]:
            return {
                "exchange": self.exchange.exchange_name,
                "status": "running",
                "mode": self.exchange.scheduler.mode,
                "run_id": self.exchange.recorder.run_id,
            }

        @self.app.get("/healthz")
        async def health_check() -> Dict[str, str]:
            return {"status": "healthy"}

        @self.app.get("/readyz")
        async def readiness_check() -> Any:
            if not self.exchange.engine.books:
                return JSONResponse(
                    status_code=503,
                    content={"status": "not_ready", "reason": "No instruments loaded"},
                )
            return {
                "status": "ready",
                "symbols": len(self.exchange.engine.books),
                "run_id": self.exchange.recorder.run_id,
            }

        @self.app.get("/symbols")
        async def get_symbols() -> Dict[str, Any]:
            feed_dir = self.exchange.feeds.instrument_directory()
            instruments_meta = {
                sym: {
                    "tick_size": str(inst.tick_size),
                    "lot_size": str(inst.lot_size),
                    "price_display_precision": inst.price_display_precision,
                    "quantity_display_precision": inst.quantity_display_precision,
                    **feed_dir.get(sym, {}),
                }
                for sym, inst in self.exchange.engine.instruments.items()
            }
            return {
                "symbols": list(self.exchange.engine.books.keys()),
                "instruments": instruments_meta,
            }

        @self.app.get("/book/{symbol}")
        async def get_order_book(symbol: str) -> Dict[str, Any]:
            async with self.exchange.lock:
                book = self.exchange.engine.get_order_book_snapshot(symbol)
                inst = self.exchange.engine.instruments.get(symbol)
                if book is None or inst is None:
                    raise HTTPException(status_code=404, detail=f"Symbol {symbol} not found")
                return _format_book_payload(
                    symbol,
                    inst,
                    book,
                    self.exchange.engine.market_data_sequence,
                    self.exchange.scheduler.current_time,
                )

        @self.app.get("/stats")
        async def get_stats() -> Dict[str, Any]:
            async with self.exchange.lock:
                active_resting = sum(
                    len(book.resting_orders()) for book in self.exchange.engine.books.values()
                )
                return {
                    "exchange": self.exchange.exchange_name,
                    "run_id": self.exchange.recorder.run_id,
                    "run_generation": self.exchange.run_generation,
                    "run_active": self.exchange.recorder.run_id is not None,
                    "mode": self.exchange.scheduler.mode,
                    "rate": self.exchange.scheduler.rate,
                    "current_time": self.exchange.scheduler.current_time.isoformat(),
                    "realtime_lag_ms": round(self.exchange.scheduler.realtime_lag_ms(), 3),
                    "orders": self.exchange.recorder.get_orders_total(),
                    "trades": self.exchange.recorder.get_trades_total(),
                    "volume": self.exchange.recorder.get_volume_total(),
                    "active_orders": active_resting,
                    "pending_events": self.exchange.scheduler.get_pending_count(),
                    "itch_session": self.exchange.feeds.session_name,
                    "itch_next_sequence": self.exchange.feeds.next_sequence,
                }

        @self.app.get("/ui/{symbol}", response_class=HTMLResponse)
        async def book_ui(request: Request, symbol: str) -> Any:
            async with self.exchange.lock:
                book = self.exchange.engine.get_order_book_snapshot(symbol)
                inst = self.exchange.engine.instruments.get(symbol)
                if book is None or inst is None:
                    raise HTTPException(status_code=404, detail=f"Symbol {symbol} not found")
                payload = _format_book_payload(
                    symbol,
                    inst,
                    book,
                    self.exchange.engine.market_data_sequence,
                    self.exchange.scheduler.current_time,
                    depth=20,
                )
            return self.templates.TemplateResponse(
                request=request,
                name="book.html",
                context={
                    "symbol": symbol,
                    "bids": payload["bids"],
                    "asks": payload["asks"],
                    "best_bid": payload["best_bid"],
                    "best_ask": payload["best_ask"],
                    "mid_price": payload["mid_price"],
                    "spread": payload["spread"],
                },
            )

        @self.app.websocket("/ws/{symbol}")
        async def websocket_endpoint(websocket: WebSocket, symbol: str) -> None:
            if symbol not in self.exchange.engine.books:
                await websocket.close(code=1008)
                return
            await websocket.accept()
            try:
                async with self.exchange.lock:
                    self.websocket_connections.setdefault(symbol, set()).add(websocket)
                    book = self.exchange.engine.books[symbol]
                    inst = self.exchange.engine.instruments[symbol]
                    initial = _format_book_payload(
                        symbol,
                        inst,
                        book,
                        self.exchange.engine.market_data_sequence,
                        self.exchange.scheduler.current_time,
                        depth=20,
                    )
                initial["type"] = "market_data"
                initial["trades"] = []
                await websocket.send_json(initial)

                while True:
                    await asyncio.sleep(15.0)
                    await websocket.send_json(
                        {
                            "type": "heartbeat",
                            "symbol": symbol,
                            "timestamp": self.exchange.scheduler.current_time.isoformat(),
                            "last_sequence": self.exchange.engine.market_data_sequence,
                        }
                    )
            except (WebSocketDisconnect, RuntimeError):
                pass
            finally:
                conns = self.websocket_connections.get(symbol)
                if conns is not None:
                    conns.discard(websocket)
                    if not conns:
                        del self.websocket_connections[symbol]

        @self.app.post("/api/v1/session/start")
        async def start_session(body: SessionStartBody) -> Dict[str, Any]:
            run_id = body.run_id.strip()
            if not run_id:
                raise HTTPException(status_code=400, detail="run_id must be non-empty")
            return await self.exchange.start_session(run_id)

        @self.app.post("/api/v1/session/end")
        async def end_session(
            body: Optional[SessionEndBody] = Body(default=None),
        ) -> Dict[str, Any]:
            expected = body.expected_run_generation if body is not None else None
            return await self.exchange.end_session(expected_run_generation=expected)

        @self.app.post("/admin/advance-time")
        async def advance_time(body: AdvanceTimeBody) -> Any:
            if self.exchange.scheduler.mode != "external":
                return JSONResponse(
                    status_code=409,
                    content={
                        "status": "error",
                        "reason": "Manual advance-time is only allowed when scheduler.mode == 'external'",
                    },
                )
            async with self.exchange.lock:
                current = self.exchange.scheduler.current_time
                if body.timestamp is not None:
                    target = body.timestamp
                elif body.milliseconds is not None:
                    if body.milliseconds < 0:
                        return JSONResponse(
                            status_code=400,
                            content={"status": "error", "reason": "milliseconds must be non-negative"},
                        )
                    target = current + timedelta(milliseconds=body.milliseconds)
                else:
                    return JSONResponse(
                        status_code=400,
                        content={"status": "error", "reason": "Provide timestamp or milliseconds"},
                    )

                try:
                    processed = await self.exchange.scheduler.run_until(target)
                except ValueError as exc:
                    return JSONResponse(
                        status_code=400,
                        content={"status": "error", "reason": str(exc)},
                    )
                return {
                    "status": "time_advanced",
                    "processed_events": processed,
                    "current_time": self.exchange.scheduler.current_time.isoformat(),
                }

    def notify_empty_books(self) -> None:
        """Seeded books already emitted updates. Clear other subscriptions without
        incrementing the engine sequence or recording synthetic book events.
        """
        engine = self.exchange.engine
        for symbol in self.websocket_connections:
            book = engine.books[symbol]
            if book.best_bid_ticks() is None and book.best_ask_ticks() is None:
                snapshot = MarketDataSnapshot(
                    symbol=symbol, sequence=engine.market_data_sequence,
                    timestamp=self.exchange.scheduler.current_time, bid_levels=(), ask_levels=(),
                )
                asyncio.create_task(self.broadcast_market_data(snapshot, self.exchange.run_generation))

    async def broadcast_market_data(self, snapshot: MarketDataSnapshot, generation: int) -> None:
        conns = self.websocket_connections.get(snapshot.symbol)
        if not conns:
            return
        inst = self.exchange.engine.instruments.get(snapshot.symbol)
        if inst is None:
            return
        message: Dict[str, Any] = {
            "type": "market_data",
            "symbol": snapshot.symbol,
            "sequence": snapshot.sequence,
            "timestamp": snapshot.timestamp.isoformat(),
            **_format_depth(inst, snapshot.bid_levels[:20], snapshot.ask_levels[:20]),
            "trades": [
                {
                    "trade_id": f"TRD{t.id:08d}",
                    "price": inst.format_price(t.price_ticks),
                    "qty": inst.format_qty(t.qty_lots),
                    "aggressor_side": t.aggressor_side.value,
                    "timestamp": t.timestamp.isoformat(),
                }
                for t in snapshot.trades
            ],
        }
        stale: list[WebSocket] = []
        for ws in list(conns):
            if generation != self.exchange.run_generation:
                break
            try:
                await ws.send_json(message)
            except Exception:
                stale.append(ws)
        for ws in stale:
            conns.discard(ws)


def create_app(exchange: "MockExchange") -> FastAPI:
    return ExchangeAPI(exchange).app
