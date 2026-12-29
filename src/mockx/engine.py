"""Pure deterministic matching engine (zero FIX, HTTP, ITCH, or DB imports)."""

from __future__ import annotations

import logging
from pathlib import Path
from random import Random
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

from .config_io import load_data_file
from .latency import LatencyScheduler
from .models import (
    TERMINAL_STATUSES, BookAction, BookEvent, ExecType, ExecutionParams, ExecutionReport,
    Instrument, MarketDataSnapshot, Order, OrderBook, OrderCancelReject, OrderStatus,
    OrderType, Side, TimeInForce, Trade, parse_decimal,
)

logger = logging.getLogger(__name__)


def _seed_count(row: Dict[str, Any], field: str) -> int:
    value = parse_decimal(row[field], field)
    if value <= 0 or value != value.to_integral_value():
        raise ValueError(f"{field} must be a positive integer")
    return int(value)


class MatchingEngine:
    """Deterministic price-time matching engine with 35=G replace, STP, and seeding."""

    def __init__(
        self,
        exec_params: ExecutionParams,
        scheduler: LatencyScheduler,
        instruments: Optional[Dict[str, Instrument]] = None,
        initial_orders_file: Optional[str] = None,
    ) -> None:
        self.exec_params = exec_params
        self.scheduler = scheduler
        self.rng = Random(exec_params.rand_seed)

        self.instruments: Dict[str, Instrument] = {}
        self.books: Dict[str, OrderBook] = {}
        for symbol, inst in (instruments or {}).items():
            self.add_instrument(inst if isinstance(inst, Instrument) else Instrument.from_config(symbol, **inst))

        self.orders: Dict[int, Order] = {}
        self.cl_ord_index: Dict[Tuple[str, str], int] = {}
        self._claimed_cl_ord_ids: set[Tuple[str, str]] = set()
        self.next_order_id, self.next_trade_id, self.next_exec_seq = 1, 1, 1
        self.market_data_sequence = 0

        self.initial_orders_file = initial_orders_file
        self._seed_specs: List[Dict[str, Any]] = (
            self._load_seed_specs(initial_orders_file) if initial_orders_file else []
        )

        self.on_execution_report: Optional[Callable[[ExecutionReport], None]] = None
        self.on_cancel_reject: Optional[Callable[[OrderCancelReject], None]] = None
        self.on_book_event: Optional[Callable[[BookEvent], None]] = None
        self.on_market_data_update: Optional[Callable[[MarketDataSnapshot], None]] = None
        self.on_trade: Optional[Callable[[Trade], None]] = None

        if "command_process" not in self.scheduler.event_handlers:
            self.scheduler.register_handler("command_process", self.handle_scheduled_command)
        if self._seed_specs:
            self.apply_initial_orders(emit_events=False)

    def add_instrument(self, instrument: Instrument) -> None:
        self.instruments[instrument.symbol] = instrument
        if instrument.symbol not in self.books:
            self.books[instrument.symbol] = OrderBook(symbol=instrument.symbol)

    def add_symbol(self, symbol: str, tick_size: Any = "0.01", lot_size: Any = "0.0001") -> Instrument:
        inst = self.instruments.get(symbol)
        if inst is None:
            inst = Instrument.from_config(symbol, tick_size=tick_size, lot_size=lot_size)
            self.add_instrument(inst)
        return inst

    def _load_seed_specs(self, path_str: str) -> List[Dict[str, Any]]:
        path = Path(path_str)
        if not path.is_file():
            raise FileNotFoundError(f"initial_orders_file not found: {path_str}")
        payload = load_data_file(path, seed=True)
        rows = payload.get("orders", []) if isinstance(payload, dict) else payload
        if not isinstance(rows, list):
            raise ValueError("initial_orders_file must contain a list of order mappings")

        preview_books = {sym: OrderBook(sym) for sym in self.instruments}
        seen_keys: set[Tuple[str, str]] = set()
        normalized: List[Dict[str, Any]] = []
        for idx, row in enumerate(rows, start=1):
            symbol = str(row["symbol"]).strip()
            inst = self.instruments.get(symbol)
            if inst is None:
                raise ValueError(f"Seed row #{idx} references unknown symbol {symbol!r}")
            side = Side(str(row["side"]).upper())
            price_ticks = _seed_count(row, "price_ticks") if "price_ticks" in row else inst.price_to_ticks(row["price"])
            qty_lots = _seed_count(row, "qty_lots") if "qty_lots" in row else inst.qty_to_lots(row["qty"])
            session_id = str(row.get("session_id", "SEED"))
            session_alias = str(row.get("session_alias", "seed"))
            participant_id = str(row.get("participant_id", session_alias))
            cl_ord_id = str(row.get("cl_ord_id", f"seed-{idx}"))
            key = (session_id, cl_ord_id)
            if key in seen_keys:
                raise ValueError(f"Duplicate seeded (session_id, cl_ord_id): {key}")
            seen_keys.add(key)
            normalized.append({
                "symbol": symbol, "side": side, "price_ticks": price_ticks, "qty_lots": qty_lots,
                "session_id": session_id, "session_alias": session_alias,
                "participant_id": participant_id, "cl_ord_id": cl_ord_id,
            })
            preview_books[symbol].add_order(Order(
                id=idx, cl_ord_id=cl_ord_id, symbol=symbol, side=side, order_type=OrderType.LIMIT,
                qty_lots=qty_lots, price_ticks=price_ticks, tif=TimeInForce.GTC,
                ts_submitted=self.scheduler.current_time, session_id=session_id,
                session_alias=session_alias, participant_id=participant_id, status=OrderStatus.NEW,
            ))
        for book in preview_books.values():
            book.assert_invariants()
        return normalized

    def apply_initial_orders(self, *, emit_events: bool = True) -> None:
        if not self._seed_specs:
            return
        touched: list[str] = []
        now = self.scheduler.current_time
        for spec in self._seed_specs:
            oid = self.next_order_id
            self.next_order_id += 1
            order = Order(
                id=oid, cl_ord_id=spec["cl_ord_id"], symbol=spec["symbol"], side=spec["side"],
                order_type=OrderType.LIMIT, qty_lots=spec["qty_lots"], price_ticks=spec["price_ticks"],
                tif=TimeInForce.GTC, ts_submitted=now, session_id=spec["session_id"],
                session_alias=spec["session_alias"], participant_id=spec["participant_id"],
                status=OrderStatus.NEW,
            )
            self.orders[oid] = order
            key = (order.session_id, order.cl_ord_id)
            self.cl_ord_index[key] = oid
            self._claimed_cl_ord_ids.add(key)
            self.books[order.symbol].add_order(order)
            if order.symbol not in touched:
                touched.append(order.symbol)
            if emit_events:
                self._emit_book_event(BookEvent(
                    BookAction.ADDED, order.symbol, order.id, order.side,
                    order.price_ticks or 0, order.leaves_qty_lots, now,
                ))
        if emit_events:
            for sym in touched:
                self._send_market_data_update(sym)

    def reset(self, *, apply_seed: bool = True, emit_seed_events: bool = False) -> None:
        for symbol in list(self.books.keys()):
            self.books[symbol] = OrderBook(symbol=symbol)
        self.orders.clear()
        self.cl_ord_index.clear()
        self._claimed_cl_ord_ids.clear()
        self.next_order_id, self.next_trade_id, self.next_exec_seq = 1, 1, 1
        self.market_data_sequence = 0
        self.rng = Random(self.exec_params.rand_seed)
        self.scheduler.reset()
        if apply_seed and self._seed_specs:
            self.apply_initial_orders(emit_events=emit_seed_events)

    def submit_order(self, order: Order) -> int:
        order.id = self.next_order_id
        self.next_order_id += 1
        order.status = OrderStatus.PENDING_NEW
        order.ts_submitted = self.scheduler.current_time
        self.orders[order.id] = order

        self.scheduler.schedule_command(
            "new",
            {"order_id": order.id, "expected_version": order.version, "session_alias": order.session_alias},
            self.exec_params.network_latency_ms,
            self.exec_params.engine_latency_ms,
            session_alias=order.session_alias,
        )
        return order.id

    def submit_cancel(
        self, *, session_id: str, session_alias: str, participant_id: str,
        cl_ord_id: str, orig_cl_ord_id: str, symbol: Optional[str] = None, side: Optional[Side] = None,
    ) -> None:
        self.scheduler.schedule_command(
            "cancel",
            {"session_id": session_id, "session_alias": session_alias, "participant_id": participant_id,
             "cl_ord_id": cl_ord_id, "orig_cl_ord_id": orig_cl_ord_id, "symbol": symbol, "side": side},
            self.exec_params.network_latency_ms,
            self.exec_params.engine_latency_ms,
            session_alias=session_alias,
        )

    def submit_replace(
        self, *, session_id: str, session_alias: str, participant_id: str,
        cl_ord_id: str, orig_cl_ord_id: str, symbol: str, side: Side,
        order_type: OrderType, qty_lots: int, price_ticks: Optional[int], tif: TimeInForce = TimeInForce.GTC,
    ) -> None:
        self.scheduler.schedule_command(
            "replace",
            {"session_id": session_id, "session_alias": session_alias, "participant_id": participant_id,
             "cl_ord_id": cl_ord_id, "orig_cl_ord_id": orig_cl_ord_id, "symbol": symbol, "side": side,
             "order_type": order_type, "qty_lots": qty_lots, "price_ticks": price_ticks, "tif": tif},
            self.exec_params.network_latency_ms,
            self.exec_params.engine_latency_ms,
            session_alias=session_alias,
        )

    def handle_scheduled_command(self, data: Dict[str, Any]) -> None:
        kind = data.get("kind")
        if kind == "new":
            self.process_order(data["order_id"], expected_version=data.get("expected_version"))
        elif kind == "cancel":
            self.process_cancel(data)
        elif kind == "replace":
            self.process_replace(data)

    def claim_cl_ord_id(self, session_id: str, cl_ord_id: str) -> bool:
        """Claim a request ID in processing order, including for rejected commands."""
        key = (session_id, cl_ord_id)
        if key in self._claimed_cl_ord_ids:
            return False
        self._claimed_cl_ord_ids.add(key)
        return True

    def _claim_new_order(self, order: Order) -> bool:
        key = (order.session_id, order.cl_ord_id)
        if not self.claim_cl_ord_id(*key):
            return self.cl_ord_index.get(key) == order.id
        self.cl_ord_index[key] = order.id
        return True

    def process_order(self, order_id: int, *, expected_version: Optional[int] = None) -> None:
        order = self.orders.get(order_id)
        if order is None or order.status != OrderStatus.PENDING_NEW:
            return
        if expected_version is not None and order.version != expected_version:
            return
        if not self._claim_new_order(order):
            return self._reject_order(order, f"DUPLICATE_CL_ORD_ID: Duplicate ClOrdID {order.cl_ord_id}")
        if self.rng.random() < self.exec_params.reject_prob:
            return self._reject_order(order, "SIMULATED_REJECTION: Simulated rejection")
        if order.symbol not in self.books:
            return self._reject_order(order, f"UNKNOWN_SYMBOL: Unknown symbol {order.symbol}")
        if order.qty_lots <= 0:
            return self._reject_order(order, "INVALID_QTY: Quantity must be positive")
        if order.order_type == OrderType.LIMIT and (order.price_ticks is None or order.price_ticks <= 0):
            return self._reject_order(order, "INVALID_PRICE: Limit order requires positive price")

        book = self.books[order.symbol]
        if order.order_type == OrderType.MARKET:
            if book.best_level(Side.SELL if order.side == Side.BUY else Side.BUY) is None:
                return self._reject_order(order, "NO_LIQUIDITY: No liquidity available")

        trades = self._match_aggressive_order(order, book)
        book_changed = bool(trades) or (order.status == OrderStatus.CANCELLED)
        if self._finalize_remainder(order, book):
            book_changed = True
        if book_changed:
            self._send_market_data_update(order.symbol, trades)

    def _validate_target_order(
        self, data: Dict[str, Any], response_to: str
    ) -> Tuple[Optional[Order], Tuple[str, str]]:
        session_id, session_alias = data["session_id"], data["session_alias"]
        cl_ord_id, orig_cl_ord_id = data["cl_ord_id"], data["orig_cl_ord_id"]
        req_key = (session_id, cl_ord_id)
        order_id = self.cl_ord_index.get((session_id, orig_cl_ord_id))
        order = self.orders.get(order_id) if order_id is not None else None
        if not self.claim_cl_ord_id(*req_key):
            self._emit_cancel_reject(
                session_id, session_alias, cl_ord_id, orig_cl_ord_id, order, response_to, 6,
                f"Duplicate ClOrdID: {cl_ord_id}",
            )
            return None, req_key
        if order is None:
            self._emit_cancel_reject(
                session_id, session_alias, cl_ord_id, orig_cl_ord_id, None, response_to, 1,
                f"Unknown order: {orig_cl_ord_id}",
            )
            return None, req_key
        if order.cl_ord_id != orig_cl_ord_id or order.participant_id != data["participant_id"]:
            self._emit_cancel_reject(
                session_id, session_alias, cl_ord_id, orig_cl_ord_id, order, response_to, 1,
                "Stale OrigClOrdID or participant mismatch",
            )
            return None, req_key
        return order, req_key

    def process_cancel(self, data: Dict[str, Any]) -> None:
        order, req_key = self._validate_target_order(data, "1")
        if order is None:
            return
        session_id, session_alias = data["session_id"], data["session_alias"]
        cl_ord_id, orig_cl_ord_id = data["cl_ord_id"], data["orig_cl_ord_id"]

        if (data.get("symbol") and data["symbol"] != order.symbol) or (
            data.get("side") and data["side"] != order.side
        ):
            return self._emit_cancel_reject(
                session_id, session_alias, cl_ord_id, orig_cl_ord_id, order, "1", 99,
                "Cancel symbol/side mismatch",
            )
        if order.status in TERMINAL_STATUSES or order.leaves_qty_lots <= 0:
            return self._emit_cancel_reject(
                session_id, session_alias, cl_ord_id, orig_cl_ord_id, order, "1", 0,
                f"Order already in terminal state: {order.status.value}",
            )

        removed_lots = order.leaves_qty_lots
        # A pending order cannot be resting and its symbol may not yet be validated.
        was_resting = False
        if order.status != OrderStatus.PENDING_NEW:
            was_resting = self.books[order.symbol].remove_order(order.id) is not None

        old_cl_ord_id = order.cl_ord_id
        order.canceled_qty_lots += removed_lots
        order.status = OrderStatus.CANCELLED
        order.version += 1
        order.orig_cl_ord_id, order.cl_ord_id = old_cl_ord_id, cl_ord_id
        self.cl_ord_index[req_key] = order.id

        if was_resting:
            self._emit_book_event(BookEvent(
                BookAction.DELETED, order.symbol, order.id, order.side,
                order.price_ticks or 0, removed_lots, self.scheduler.current_time,
            ))
        self._emit_execution_report(self._make_report(
            order, exec_type=ExecType.CANCELED, orig_cl_ord_id=old_cl_ord_id, text="Order cancelled by request"
        ))
        if was_resting:
            self._send_market_data_update(order.symbol)

    def process_replace(self, data: Dict[str, Any]) -> None:
        order, req_key = self._validate_target_order(data, "2")
        if order is None:
            return
        session_id, session_alias = data["session_id"], data["session_alias"]
        cl_ord_id, orig_cl_ord_id = data["cl_ord_id"], data["orig_cl_ord_id"]
        book = self.books.get(order.symbol)

        if (
            book is None
            or order.status not in {OrderStatus.NEW, OrderStatus.PARTIAL}
            or order.order_type != OrderType.LIMIT
            or order.tif != TimeInForce.GTC
            or not book.is_resting(order.id)
            or order.leaves_qty_lots <= 0
        ):
            return self._emit_cancel_reject(
                session_id, session_alias, cl_ord_id, orig_cl_ord_id, order, "2", 0,
                "Order has no live resting GTC limit remainder",
            )

        new_qty_lots, new_price_ticks = data["qty_lots"], data["price_ticks"]
        if (
            data["symbol"] != order.symbol or data["side"] != order.side
            or data["order_type"] != OrderType.LIMIT or data["tif"] != TimeInForce.GTC
            or not isinstance(new_qty_lots, int) or new_qty_lots <= 0
            or not isinstance(new_price_ticks, int) or new_price_ticks <= 0
        ):
            return self._emit_cancel_reject(
                session_id, session_alias, cl_ord_id, orig_cl_ord_id, order, "2", 99,
                "Replacement cannot alter immutable fields or use non-positive price/qty",
            )

        now = self.scheduler.current_time
        old_cl_ord_id, old_qty_lots = order.cl_ord_id, order.qty_lots
        old_price_ticks, old_leaves = order.price_ticks or 0, order.leaves_qty_lots
        effective_qty_lots = max(new_qty_lots, order.filled_qty_lots)
        retains_priority = (new_price_ticks == old_price_ticks and effective_qty_lots <= old_qty_lots)
        changed = (effective_qty_lots != old_qty_lots or new_price_ticks != old_price_ticks)

        if retains_priority or effective_qty_lots == order.filled_qty_lots:
            reduced = old_qty_lots - effective_qty_lots
            order.qty_lots, order.price_ticks = effective_qty_lots, new_price_ticks
            order.orig_cl_ord_id, order.cl_ord_id = old_cl_ord_id, cl_ord_id
            order.version += 1
            self.cl_ord_index[req_key] = order.id

            if order.qty_lots == order.filled_qty_lots:
                book.remove_order(order.id)
                order.status = OrderStatus.FILLED
                self._emit_book_event(BookEvent(
                    BookAction.DELETED, order.symbol, order.id, order.side, old_price_ticks, old_leaves, now
                ))
            elif reduced > 0:
                book.reduce_order_lots(order.id, reduced)
                self._emit_book_event(BookEvent(
                    BookAction.REDUCED, order.symbol, order.id, order.side, old_price_ticks, reduced, now
                ))
            self._emit_execution_report(self._make_report(
                order, exec_type=ExecType.REPLACED, orig_cl_ord_id=old_cl_ord_id, text="Order replaced by request"
            ))
            if changed:
                self._send_market_data_update(order.symbol)
            return

        book.remove_order(order.id)
        self._emit_book_event(BookEvent(
            BookAction.DELETED, order.symbol, order.id, order.side, old_price_ticks, old_leaves, now
        ))
        order.qty_lots, order.price_ticks = effective_qty_lots, new_price_ticks
        order.orig_cl_ord_id, order.cl_ord_id = old_cl_ord_id, cl_ord_id
        order.version += 1
        self.cl_ord_index[req_key] = order.id

        self._emit_execution_report(self._make_report(
            order, exec_type=ExecType.REPLACED, orig_cl_ord_id=old_cl_ord_id, text="Order replaced by request"
        ))
        trades = self._match_aggressive_order(order, book)
        self._finalize_remainder(order, book, emit_new_ack=False)
        self._send_market_data_update(order.symbol, trades)

    def _match_aggressive_order(self, aggressor: Order, book: OrderBook) -> List[Trade]:
        trades: List[Trade] = []
        remaining_lots = aggressor.leaves_qty_lots
        if remaining_lots <= 0:
            return trades

        max_new_fill = remaining_lots
        if (
            self.exec_params.partial_fill_prob > 0.0
            and aggressor.filled_qty_lots == 0
            and self.rng.random() < self.exec_params.partial_fill_prob
        ):
            max_new_fill = max(1, min(remaining_lots, int(remaining_lots * self.rng.uniform(0.3, 0.9))))

        filled_this_pass, level_idx = 0, 0
        passive_side = Side.SELL if aggressor.side == Side.BUY else Side.BUY

        while remaining_lots > 0:
            best_level = book.best_level(passive_side)
            if best_level is None:
                break
            if aggressor.price_ticks is not None:
                if aggressor.side == Side.BUY and best_level.price_ticks > aggressor.price_ticks:
                    break
                if aggressor.side == Side.SELL and best_level.price_ticks < aggressor.price_ticks:
                    break

            while remaining_lots > 0 and best_level.orders:
                capped = filled_this_pass >= max_new_fill
                if capped and (aggressor.order_type == OrderType.MARKET or aggressor.tif == TimeInForce.IOC):
                    return trades
                passive = next(iter(best_level.orders.values()))

                if aggressor.participant_id and aggressor.participant_id == passive.participant_id:
                    passive_rem = passive.leaves_qty_lots
                    book.remove_order(passive.id)
                    passive.canceled_qty_lots += passive_rem
                    passive.status, passive.version = OrderStatus.CANCELLED, passive.version + 1
                    self._emit_book_event(BookEvent(
                        BookAction.DELETED, passive.symbol, passive.id, passive.side,
                        passive.price_ticks or best_level.price_ticks, passive_rem, self.scheduler.current_time,
                    ))
                    self._emit_execution_report(self._make_report(
                        passive, exec_type=ExecType.CANCELED, text="Self-trade prevention: passive cancelled"
                    ))
                    self._cancel_remainder(aggressor, "Self-trade prevention: aggressor cancelled")
                    return trades

                # Check the next executable price before discarding a capped GTC remainder.
                # If liquidity ran out or the next level is outside the limit, it can rest.
                if capped:
                    self._cancel_remainder(aggressor, "Partial fill limit: crossing remainder cancelled")
                    return trades

                match_lots = min(remaining_lots, passive.leaves_qty_lots, max_new_fill - filled_this_pass)
                exec_px = best_level.price_ticks
                level_removed = book.reduce_order_lots(passive.id, match_lots)
                self._apply_fill(passive, exec_px, match_lots)
                self._apply_fill(aggressor, exec_px, match_lots)
                remaining_lots -= match_lots
                filled_this_pass += match_lots

                trade = self._create_trade(aggressor, passive, exec_px, match_lots, level_idx)
                trades.append(trade)

                self._emit_book_event(BookEvent(
                    BookAction.EXECUTED, passive.symbol, passive.id, passive.side,
                    passive.price_ticks or exec_px, match_lots, self.scheduler.current_time,
                    match_number=trade.id, execution_price_ticks=exec_px,
                ))
                self._emit_execution_report(self._make_report(
                    passive, exec_type=ExecType.TRADE, last_px_ticks=exec_px,
                    last_qty_lots=match_lots, trade_id=trade.id,
                ))
                self._emit_execution_report(self._make_report(
                    aggressor, exec_type=ExecType.TRADE, last_px_ticks=exec_px,
                    last_qty_lots=match_lots, trade_id=trade.id,
                ))
                if self.on_trade is not None:
                    self.on_trade(trade)
                if level_removed:
                    level_idx += 1
                    break

        return trades

    @staticmethod
    def _apply_fill(order: Order, price_ticks: int, qty_lots: int) -> None:
        order.filled_qty_lots += qty_lots
        order.filled_notional_tick_lots += price_ticks * qty_lots
        order.status = OrderStatus.FILLED if order.filled_qty_lots >= order.qty_lots else OrderStatus.PARTIAL

    def _cancel_remainder(self, order: Order, text: str) -> None:
        order.canceled_qty_lots += order.leaves_qty_lots
        order.status, order.version = OrderStatus.CANCELLED, order.version + 1
        self._emit_execution_report(self._make_report(order, exec_type=ExecType.CANCELED, text=text))

    def _finalize_remainder(self, order: Order, book: OrderBook, *, emit_new_ack: bool = True) -> bool:
        if order.leaves_qty_lots == 0 or order.status in TERMINAL_STATUSES:
            return False
        if order.order_type == OrderType.MARKET or order.tif == TimeInForce.IOC:
            kind = "Market" if order.order_type == OrderType.MARKET else "IOC"
            self._cancel_remainder(order, f"{kind} order unfilled remainder cancelled")
            return False

        send_ack = emit_new_ack and order.filled_qty_lots == 0
        if order.filled_qty_lots == 0:
            order.status = OrderStatus.NEW
        book.add_order(order)
        self._emit_book_event(BookEvent(
            BookAction.ADDED, order.symbol, order.id, order.side,
            order.price_ticks or 0, order.leaves_qty_lots, self.scheduler.current_time,
        ))
        if send_ack:
            self._emit_execution_report(self._make_report(order, exec_type=ExecType.NEW))
        return True

    def _reject_order(self, order: Order, reason: str) -> None:
        order.status, order.reject_reason, order.version = OrderStatus.REJECTED, reason, order.version + 1
        self._emit_execution_report(self._make_report(order, exec_type=ExecType.REJECTED, text=reason))

    def _create_trade(self, aggressor: Order, passive: Order, price_ticks: int, qty_lots: int, level: int) -> Trade:
        buyer = aggressor if aggressor.side == Side.BUY else passive
        seller = passive if passive.side == Side.SELL else aggressor
        tid = self.next_trade_id
        self.next_trade_id += 1
        return Trade(
            id=tid, symbol=aggressor.symbol, price_ticks=price_ticks, qty_lots=qty_lots,
            aggressor_side=aggressor.side, aggressor_order_id=aggressor.id, passive_order_id=passive.id,
            buyer_order_id=buyer.id, seller_order_id=seller.id,
            buyer_session_alias=buyer.session_alias, seller_session_alias=seller.session_alias,
            buyer_participant_id=buyer.participant_id, seller_participant_id=seller.participant_id,
            level=level, timestamp=self.scheduler.current_time,
        )

    def _make_report(
        self, order: Order, *, exec_type: ExecType, last_px_ticks: Optional[int] = None,
        last_qty_lots: Optional[int] = None, trade_id: Optional[int] = None,
        orig_cl_ord_id: Optional[str] = None, text: Optional[str] = None,
    ) -> ExecutionReport:
        exec_id = f"EX{self.next_exec_seq:08d}"
        self.next_exec_seq += 1
        return ExecutionReport(
            exec_id=exec_id, order_id=order.id, session_id=order.session_id,
            session_alias=order.session_alias, participant_id=order.participant_id,
            cl_ord_id=order.cl_ord_id,
            orig_cl_ord_id=orig_cl_ord_id if orig_cl_ord_id is not None else order.orig_cl_ord_id,
            symbol=order.symbol, side=order.side, order_type=order.order_type, tif=order.tif,
            exec_type=exec_type, ord_status=order.status, order_qty_lots=order.qty_lots,
            order_price_ticks=order.price_ticks, leaves_qty_lots=order.leaves_qty_lots,
            cum_qty_lots=order.filled_qty_lots, canceled_qty_lots=order.canceled_qty_lots,
            filled_notional_tick_lots=order.filled_notional_tick_lots,
            timestamp=self.scheduler.current_time, last_px_ticks=last_px_ticks,
            last_qty_lots=last_qty_lots, trade_id=trade_id,
            text=text if text is not None else order.reject_reason, ts_submitted=order.ts_submitted,
        )

    def _emit_execution_report(self, report: ExecutionReport) -> None:
        if self.on_execution_report is not None:
            self.on_execution_report(report)
        self.scheduler.schedule_outbound({"kind": "execution_report", "report": report}, self.exec_params.network_latency_ms)

    def _emit_cancel_reject(
        self, session_id: str, session_alias: str, cl_ord_id: str, orig_cl_ord_id: str,
        order: Optional[Order], response_to: str, reason: int, text: str,
    ) -> None:
        reject = OrderCancelReject(
            session_id=session_id, session_alias=session_alias, cl_ord_id=cl_ord_id,
            orig_cl_ord_id=orig_cl_ord_id, order_id=order.id if order is not None else None,
            ord_status=order.status if order is not None else OrderStatus.REJECTED,
            response_to="2" if response_to == "2" else "1", cxl_rej_reason=reason,
            text=text, timestamp=self.scheduler.current_time,
        )
        if self.on_cancel_reject is not None:
            self.on_cancel_reject(reject)
        self.scheduler.schedule_outbound({"kind": "cancel_reject", "reject": reject}, self.exec_params.network_latency_ms)

    def _emit_book_event(self, event: BookEvent) -> None:
        if self.on_book_event is not None:
            self.on_book_event(event)

    def _send_market_data_update(self, symbol: str, trades: Iterable[Trade] = ()) -> None:
        book = self.books.get(symbol)
        if book is None:
            return
        self.market_data_sequence += 1
        snapshot = MarketDataSnapshot(
            symbol=symbol, sequence=self.market_data_sequence, timestamp=self.scheduler.current_time,
            bid_levels=book.snapshot_levels(Side.BUY), ask_levels=book.snapshot_levels(Side.SELL),
            trades=tuple(trades),
        )
        if self.on_market_data_update is not None:
            self.on_market_data_update(snapshot)

    def get_order_book_snapshot(self, symbol: str) -> Optional[OrderBook]:
        return self.books.get(symbol)

    def cancel_order(self, order_id: int) -> None:
        order = self.orders.get(order_id)
        if order is not None:
            # Direct cancellation by internal ID may fence an unprocessed new order.
            if order.status == OrderStatus.PENDING_NEW and not self._claim_new_order(order):
                return
            # A rejected duplicate shares a client ID with a different order.
            if self.cl_ord_index.get((order.session_id, order.cl_ord_id)) != order_id:
                return
            # Parse rejects reserve IDs without adding them to cl_ord_index.
            # Leave the actual claim to process_cancel, as for a client request.
            suffix = order.version + 1
            cancel_id = f"cxl-{order.cl_ord_id}-{suffix}"
            while (order.session_id, cancel_id) in self._claimed_cl_ord_ids:
                suffix += 1
                cancel_id = f"cxl-{order.cl_ord_id}-{suffix}"
            self.process_cancel({
                "session_id": order.session_id, "session_alias": order.session_alias,
                "participant_id": order.participant_id,
                "cl_ord_id": cancel_id,
                "orig_cl_ord_id": order.cl_ord_id, "symbol": order.symbol, "side": order.side,
            })
