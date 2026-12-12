"""Decoupled passive SessionRecorder buffering session telemetry in RAM."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import logging
import time
from typing import TYPE_CHECKING, Any, Dict, List, Optional, Tuple

import numpy as np

from .latency import EPOCH_UTC, LatencyScheduler
from .models import ExecutionReport, Instrument, MarketDataSnapshot, PriceLevelSnapshot, Trade

if TYPE_CHECKING:
    from .questdb_writer import QuestDBWriter

logger = logging.getLogger(__name__)


def datetime_to_ns(ts: datetime) -> int:
    utc = ts.astimezone(timezone.utc) if ts.tzinfo else ts.replace(tzinfo=timezone.utc)
    delta = utc - EPOCH_UTC
    return max(1, (delta.days * 86400 + delta.seconds) * 1_000_000_000 + delta.microseconds * 1000)


def levels_to_matrix(inst: Instrument, levels: Tuple[PriceLevelSnapshot, ...], depth: int) -> np.ndarray:
    """Convert top-N depth levels into a (2, K) float64 matrix [prices, quantities]."""
    sliced = levels[:depth]
    if not sliced:
        return np.empty((2, 0), dtype=np.float64)
    prices = [float(inst.ticks_to_decimal(lvl.price_ticks)) for lvl in sliced]
    qtys = [float(inst.lots_to_decimal(lvl.qty_lots)) for lvl in sliced]
    return np.array([prices, qtys], dtype=np.float64)


@dataclass(slots=True)
class OrderTiming:
    submitted_sim: Optional[datetime] = None
    submitted_real_ns: int = 0
    arrived_sim: Optional[datetime] = None
    arrived_real_ns: int = 0
    proc_start_sim: Optional[datetime] = None
    proc_start_real_ns: int = 0
    proc_end_sim: Optional[datetime] = None
    proc_end_real_ns: int = 0


class SessionRecorder:
    """Passive in-RAM observer for /stats and end-of-session QuestDB batch flushes."""

    def __init__(
        self,
        *,
        exchange_name: str,
        instruments: Dict[str, Instrument],
        scheduler: LatencyScheduler,
        writer: Optional["QuestDBWriter"] = None,
        book_depth: int = 20,
    ) -> None:
        self.exchange_name = exchange_name
        self.instruments = instruments
        self.scheduler = scheduler
        self.writer = writer
        self.book_depth = max(1, int(book_depth))

        self.run_id: Optional[str] = None
        self._seen_orders: set[int] = set()
        self._trades_total, self._volume_total = 0, 0.0
        self._fix_connections, self._fix_messages_in, self._fix_messages_out = 0, 0, 0

        self._timings: Dict[int, OrderTiming] = {}
        self.orderbook_buffer: List[Dict[str, Any]] = []
        self.trades_buffer: List[Dict[str, Any]] = []
        self.orders_buffer: List[Dict[str, Any]] = []
        self.latency_buffer: List[Dict[str, Any]] = []

    def get_orders_total(self) -> int:
        return len(self._seen_orders)

    def get_trades_total(self) -> int:
        return self._trades_total

    def get_volume_total(self) -> float:
        return round(self._volume_total, 8)

    def get_fix_connections(self) -> int:
        return self._fix_connections

    def start_session(self, run_id: str) -> None:
        self.run_id = run_id
        self._seen_orders.clear()
        self._trades_total, self._volume_total = 0, 0.0
        self._timings.clear()
        self.clear_buffers()

    def clear_buffers(self) -> None:
        self.orderbook_buffer.clear()
        self.trades_buffer.clear()
        self.orders_buffer.clear()
        self.latency_buffer.clear()

    def flush(self) -> Dict[str, int]:
        counts = {
            "orderbook": len(self.orderbook_buffer),
            "trades": len(self.trades_buffer),
            "orders": len(self.orders_buffer),
            "latency": len(self.latency_buffer),
        }
        if self.writer is not None and any(counts.values()):
            self.writer.flush_session(
                orderbook=self.orderbook_buffer,
                trades=self.trades_buffer,
                orders=self.orders_buffer,
                latency=self.latency_buffer,
            )
        self.clear_buffers()
        return counts

    def end_session(self) -> Dict[str, int]:
        counts = self.flush()
        self.run_id = None
        self._timings.clear()
        return counts

    def record_fix_connection(self, delta: int) -> None:
        self._fix_connections = max(0, self._fix_connections + delta)

    def record_fix_message(self, msg_type: str, direction: str) -> None:
        if direction == "received":
            self._fix_messages_in += 1
        else:
            self._fix_messages_out += 1

    def record_orderbook(self, snapshot: MarketDataSnapshot) -> None:
        if self.run_id is None or snapshot.symbol not in self.instruments:
            return
        inst = self.instruments[snapshot.symbol]
        bids_mat = levels_to_matrix(inst, snapshot.bid_levels, self.book_depth)
        asks_mat = levels_to_matrix(inst, snapshot.ask_levels, self.book_depth)
        best_bid = float(bids_mat[0, 0]) if bids_mat.shape[1] > 0 else None
        best_ask = float(asks_mat[0, 0]) if asks_mat.shape[1] > 0 else None

        columns: Dict[str, Any] = {"sequence": int(snapshot.sequence), "bids": bids_mat, "asks": asks_mat}
        if best_bid is not None:
            columns["best_bid"] = best_bid
        if best_ask is not None:
            columns["best_ask"] = best_ask
        if best_bid is not None and best_ask is not None:
            columns["mid_price"] = (best_bid + best_ask) / 2.0
            columns["spread"] = best_ask - best_bid

        self.orderbook_buffer.append({
            "symbols": {"run_id": self.run_id, "exchange": self.exchange_name, "symbol": snapshot.symbol},
            "columns": columns,
            "timestamp_ns": datetime_to_ns(snapshot.timestamp),
        })

    def record_trade(self, trade: Trade) -> None:
        inst = self.instruments.get(trade.symbol)
        price_val = float(inst.ticks_to_decimal(trade.price_ticks)) if inst else float(trade.price_ticks)
        qty_val = float(inst.lots_to_decimal(trade.qty_lots)) if inst else float(trade.qty_lots)
        vol_val = price_val * qty_val
        self._trades_total += 1
        self._volume_total += vol_val
        if self.run_id is None:
            return

        self.trades_buffer.append({
            "symbols": {
                "run_id": self.run_id, "exchange": self.exchange_name, "symbol": trade.symbol,
                "aggressor_side": trade.aggressor_side.value,
                "buyer_session_alias": trade.buyer_session_alias,
                "seller_session_alias": trade.seller_session_alias,
            },
            "columns": {
                "trade_id": int(trade.id), "price": price_val, "qty": qty_val, "volume": vol_val,
                "buyer_order_id": int(trade.buyer_order_id),
                "seller_order_id": int(trade.seller_order_id), "level": int(trade.level),
            },
            "timestamp_ns": datetime_to_ns(trade.timestamp),
        })

    def record_execution_report(self, report: ExecutionReport) -> None:
        if report.order_id > 0:
            self._seen_orders.add(report.order_id)
        if self.run_id is None:
            return
        inst = self.instruments.get(report.symbol)
        qty_val = float(inst.lots_to_decimal(report.order_qty_lots)) if inst else float(report.order_qty_lots)
        filled_val = float(inst.lots_to_decimal(report.cum_qty_lots)) if inst else float(report.cum_qty_lots)
        leaves_val = float(inst.lots_to_decimal(report.leaves_qty_lots)) if inst else float(report.leaves_qty_lots)
        avg_val = (
            float(inst.format_avg_price(report.filled_notional_tick_lots, report.cum_qty_lots))
            if inst and report.cum_qty_lots > 0 else 0.0
        )

        columns: Dict[str, Any] = {
            "order_id": int(report.order_id), "cl_ord_id": report.cl_ord_id,
            "qty": qty_val, "filled_qty": filled_val, "leaves_qty": leaves_val, "avg_px": avg_val,
        }
        if report.orig_cl_ord_id is not None:
            columns["orig_cl_ord_id"] = report.orig_cl_ord_id
        if report.order_price_ticks is not None and inst is not None:
            columns["price"] = float(inst.ticks_to_decimal(report.order_price_ticks))

        self.orders_buffer.append({
            "symbols": {
                "run_id": self.run_id, "exchange": self.exchange_name, "symbol": report.symbol,
                "side": report.side.value, "status": report.ord_status.value,
                "exec_type": report.exec_type.value, "tif": report.tif.value,
                "session_alias": report.session_alias,
            },
            "columns": columns,
            "timestamp_ns": datetime_to_ns(report.timestamp),
        })

    def on_order_submitted(self, order_id: int) -> None:
        self._timings[order_id] = OrderTiming(self.scheduler.current_time, time.perf_counter_ns())

    def on_order_arrived(self, order_id: int) -> None:
        timing = self._timings.get(order_id)
        if timing is not None:
            timing.arrived_sim, timing.arrived_real_ns = self.scheduler.current_time, time.perf_counter_ns()
            if timing.submitted_sim is not None:
                sim_ms = (timing.arrived_sim - timing.submitted_sim).total_seconds() * 1000.0
                self._append_latency("inbound", order_id, sim_ms, datetime_to_ns(timing.arrived_sim))

    def on_order_processing_start(self, order_id: int) -> None:
        timing = self._timings.get(order_id)
        if timing is not None:
            timing.proc_start_sim, timing.proc_start_real_ns = self.scheduler.current_time, time.perf_counter_ns()

    def on_order_processing_end(self, order_id: int) -> None:
        timing = self._timings.get(order_id)
        if timing is None:
            return
        timing.proc_end_sim, timing.proc_end_real_ns = self.scheduler.current_time, time.perf_counter_ns()
        ts_ns = datetime_to_ns(timing.proc_end_sim)
        if timing.arrived_sim is not None:
            self._append_latency("engine", order_id, (timing.proc_end_sim - timing.arrived_sim).total_seconds() * 1000.0, ts_ns)
        if timing.proc_start_real_ns > 0:
            self._append_latency("real_engine", order_id, (timing.proc_end_real_ns - timing.proc_start_real_ns) / 1_000_000.0, ts_ns)

    def on_report_sent(self, order_id: int) -> None:
        timing = self._timings.get(order_id)
        if timing is None:
            return
        now_sim, now_real_ns = self.scheduler.current_time, time.perf_counter_ns()
        ts_ns = datetime_to_ns(now_sim)
        if timing.submitted_sim is not None:
            self._append_latency("e2e", order_id, (now_sim - timing.submitted_sim).total_seconds() * 1000.0, ts_ns)
        if timing.submitted_real_ns > 0:
            self._append_latency("real_e2e", order_id, (now_real_ns - timing.submitted_real_ns) / 1_000_000.0, ts_ns)

    def _append_latency(self, stage: str, order_id: int, duration_ms: float, timestamp_ns: int) -> None:
        if self.run_id is None:
            return
        self.latency_buffer.append({
            "symbols": {"run_id": self.run_id, "exchange": self.exchange_name, "stage": stage},
            "columns": {"order_id": int(order_id), "duration_ms": float(duration_ms)},
            "timestamp_ns": timestamp_ns,
        })
