"""Pure core data models, integer tick/lot instruments, and O(1) order book."""

from __future__ import annotations

from bisect import bisect_left, insort
from collections import OrderedDict
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal, InvalidOperation, localcontext
from enum import Enum
from typing import Any, Dict, Iterator, Literal, Optional


class Side(str, Enum):
    BUY = "BUY"
    SELL = "SELL"


class OrderType(str, Enum):
    LIMIT = "LIMIT"
    MARKET = "MARKET"


class TimeInForce(str, Enum):
    GTC = "GTC"
    IOC = "IOC"


class OrderStatus(str, Enum):
    PENDING_NEW = "PENDING_NEW"
    NEW = "NEW"
    PARTIAL = "PARTIAL"
    FILLED = "FILLED"
    CANCELLED = "CANCELLED"
    REJECTED = "REJECTED"


class ExecType(str, Enum):
    NEW = "0"
    TRADE = "F"
    CANCELED = "4"
    REPLACED = "5"
    REJECTED = "8"


class BookAction(str, Enum):
    ADDED = "ADDED"
    EXECUTED = "EXECUTED"
    REDUCED = "REDUCED"
    DELETED = "DELETED"


TERMINAL_STATUSES = frozenset({OrderStatus.FILLED, OrderStatus.CANCELLED, OrderStatus.REJECTED})


def parse_decimal(value: Any, field_name: str = "value") -> Decimal:
    """Convert numeric or string boundary input into a finite Decimal."""
    if isinstance(value, bool) or value is None:
        raise ValueError(f"{field_name} must be a decimal value")
    try:
        dec = value if isinstance(value, Decimal) else Decimal(str(value).strip())
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise ValueError(f"Invalid {field_name}: {value!r}") from exc
    if not dec.is_finite():
        raise ValueError(f"{field_name} must be finite")
    return dec


def _decimal_scale(value: Decimal) -> int:
    with localcontext() as ctx:
        ctx.prec = max(ctx.prec, len(value.as_tuple().digits))
        return max(0, -int(value.normalize().as_tuple().exponent))


def _grid_units(value: Any, step: Decimal, field: str, step_name: str) -> int:
    dec = parse_decimal(value, field)
    if dec <= 0:
        raise ValueError(f"{field.capitalize()} must be positive, got {value!r}")
    # Decimal division and multiplication may both round to an apparent multiple.
    num, den = dec.as_integer_ratio()
    step_num, step_den = step.as_integer_ratio()
    units, remainder = divmod(num * step_den, den * step_num)
    if remainder:
        raise ValueError(f"{field.capitalize()} {dec} is not an exact multiple of {step_name} {step}")
    return units


def _scaled_value(units: int, step: Decimal) -> Decimal:
    count = Decimal(units)
    with localcontext() as ctx:
        ctx.prec = max(ctx.prec, len(count.as_tuple().digits) + len(step.as_tuple().digits))
        return count * step


@dataclass(frozen=True, slots=True)
class Instrument:
    """Exact Decimal boundary normalizer for integer tick/lot arithmetic."""

    symbol: str
    tick_size: Decimal
    lot_size: Decimal
    price_display_precision: int
    quantity_display_precision: int

    def __post_init__(self) -> None:
        if not self.symbol or not self.symbol.strip():
            raise ValueError("Instrument symbol must be non-empty")
        if self.tick_size <= 0 or not self.tick_size.is_finite():
            raise ValueError(f"Invalid tick_size for {self.symbol}: {self.tick_size}")
        if self.lot_size <= 0 or not self.lot_size.is_finite():
            raise ValueError(f"Invalid lot_size for {self.symbol}: {self.lot_size}")
        if self.price_display_precision < _decimal_scale(self.tick_size):
            raise ValueError("price_display_precision smaller than tick_size scale")
        if self.quantity_display_precision < _decimal_scale(self.lot_size):
            raise ValueError("quantity_display_precision smaller than lot_size scale")

    @classmethod
    def from_config(
        cls,
        symbol: str,
        tick_size: Any = "0.01",
        lot_size: Any = "0.0001",
        price_display_precision: Optional[int] = None,
        quantity_display_precision: Optional[int] = None,
    ) -> "Instrument":
        ts, ls = parse_decimal(tick_size, "tick_size"), parse_decimal(lot_size, "lot_size")
        p_prec = _decimal_scale(ts) if price_display_precision is None else int(price_display_precision)
        q_prec = _decimal_scale(ls) if quantity_display_precision is None else int(quantity_display_precision)
        return cls(symbol.strip(), ts, ls, p_prec, q_prec)

    def price_to_ticks(self, value: Any) -> int:
        return _grid_units(value, self.tick_size, "price", "tick_size")

    def qty_to_lots(self, value: Any) -> int:
        return _grid_units(value, self.lot_size, "quantity", "lot_size")

    def ticks_to_decimal(self, ticks: int) -> Decimal:
        return _scaled_value(ticks, self.tick_size)

    def lots_to_decimal(self, lots: int) -> Decimal:
        return _scaled_value(lots, self.lot_size)

    def format_price(self, ticks: int) -> str:
        return f"{self.ticks_to_decimal(ticks):.{self.price_display_precision}f}"

    def format_qty(self, lots: int) -> str:
        return f"{self.lots_to_decimal(lots):.{self.quantity_display_precision}f}"

    def format_avg_price(
        self, filled_notional_tick_lots: int, cum_qty_lots: int, *, extra_places: int = 0,
    ) -> str:
        if cum_qty_lots <= 0:
            return f"{Decimal(0):.{self.price_display_precision}f}"
        total = self.ticks_to_decimal(filled_notional_tick_lots)
        max_prec = max(self.price_display_precision + extra_places, 8)
        with localcontext() as ctx:
            # Keep two guard digits beyond the scaled numerator before rounding the average.
            ctx.prec = max(ctx.prec, total.adjusted() + 1 + max_prec + 2)
            avg = total / Decimal(cum_qty_lots)
            text = f"{avg:.{max_prec}f}".rstrip("0")
        if "." in text:
            whole, frac = text.split(".", 1)
            frac = frac.ljust(self.price_display_precision, "0")
            return f"{whole}.{frac}" if frac else whole
        return text


@dataclass(frozen=True, slots=True)
class ExecutionParams:
    network_latency_ms: int = 0
    engine_latency_ms: int = 1
    partial_fill_prob: float = 0.0
    reject_prob: float = 0.0
    rand_seed: int = 42


@dataclass(slots=True)
class Order:
    """Authoritative order state using exact integer ticks and lots (zero ITCH fields)."""

    id: int
    cl_ord_id: str
    symbol: str
    side: Side
    order_type: OrderType
    qty_lots: int
    price_ticks: Optional[int]
    tif: TimeInForce
    ts_submitted: datetime
    session_id: str = "LOCAL"
    session_alias: str = "local"
    participant_id: str = "local"
    orig_cl_ord_id: Optional[str] = None
    status: OrderStatus = OrderStatus.PENDING_NEW
    filled_qty_lots: int = 0
    canceled_qty_lots: int = 0
    filled_notional_tick_lots: int = 0
    version: int = 0
    reject_reason: Optional[str] = None

    @property
    def leaves_qty_lots(self) -> int:
        return 0 if self.status in TERMINAL_STATUSES else max(0, self.qty_lots - self.filled_qty_lots)


@dataclass(slots=True)
class BookLevel:
    price_ticks: int
    qty_lots: int = 0
    strategy_qty_lots: int = 0
    orders: OrderedDict[int, Order] = field(default_factory=OrderedDict)

    @property
    def market_qty_lots(self) -> int:
        return self.qty_lots - self.strategy_qty_lots

    @property
    def order_count(self) -> int:
        return len(self.orders)


class OrderBook:
    """O(1) indexed limit order book for a single symbol."""

    def __init__(self, symbol: str) -> None:
        self.symbol = symbol
        self._bid_prices: list[int] = []  # Ascending; best bid at [-1]
        self._ask_prices: list[int] = []  # Ascending; best ask at [0]
        self._levels: dict[tuple[Side, int], BookLevel] = {}
        self._order_index: dict[int, tuple[Side, int]] = {}
        self._order_lots: dict[int, int] = {}

    @staticmethod
    def _is_strategy(order: Order) -> bool:
        return order.session_alias == "strategy_bot"

    def is_resting(self, order_id: int) -> bool:
        return order_id in self._order_index

    def resting_lots(self, order_id: int) -> int:
        return self._order_lots.get(order_id, 0)

    def add_order(self, order: Order) -> None:
        if order.price_ticks is None or order.price_ticks <= 0:
            raise ValueError("Resting order requires positive price_ticks")
        lots = order.leaves_qty_lots
        if lots <= 0 or order.id in self._order_index:
            raise ValueError(f"Cannot rest order {order.id} with leaves={lots}")

        key = (order.side, order.price_ticks)
        level = self._levels.get(key)
        if level is None:
            level = BookLevel(price_ticks=order.price_ticks)
            self._levels[key] = level
            insort(self._bid_prices if order.side == Side.BUY else self._ask_prices, order.price_ticks)

        level.orders[order.id] = order
        level.qty_lots += lots
        if self._is_strategy(order):
            level.strategy_qty_lots += lots
        self._order_index[order.id] = key
        self._order_lots[order.id] = lots

    def remove_order(self, order_id: int) -> Optional[Order]:
        key = self._order_index.pop(order_id, None)
        if key is None:
            return None
        lots = self._order_lots.pop(order_id)
        level = self._levels[key]
        order = level.orders.pop(order_id)
        level.qty_lots -= lots
        if self._is_strategy(order):
            level.strategy_qty_lots -= lots
        if not level.orders:
            self._delete_empty_level(key)
        return order

    def reduce_order_lots(self, order_id: int, delta_lots: int) -> bool:
        if delta_lots <= 0:
            raise ValueError("delta_lots must be positive")
        key = self._order_index.get(order_id)
        if key is None:
            raise KeyError(f"Order {order_id} is not resting on {self.symbol}")
        current_lots = self._order_lots[order_id]
        if delta_lots > current_lots:
            raise ValueError("delta_lots exceeds order resting lots")

        level = self._levels[key]
        order = level.orders[order_id]
        level.qty_lots -= delta_lots
        if self._is_strategy(order):
            level.strategy_qty_lots -= delta_lots

        remaining = current_lots - delta_lots
        if remaining == 0:
            del level.orders[order_id], self._order_index[order_id], self._order_lots[order_id]
            if not level.orders:
                self._delete_empty_level(key)
                return True
        else:
            self._order_lots[order_id] = remaining
        return False

    def _delete_empty_level(self, key: tuple[Side, int]) -> None:
        side, price_ticks = key
        del self._levels[key]
        prices = self._bid_prices if side == Side.BUY else self._ask_prices
        idx = bisect_left(prices, price_ticks)
        if idx < len(prices) and prices[idx] == price_ticks:
            prices.pop(idx)

    def best_bid_ticks(self) -> Optional[int]:
        return self._bid_prices[-1] if self._bid_prices else None

    def best_ask_ticks(self) -> Optional[int]:
        return self._ask_prices[0] if self._ask_prices else None

    def best_level(self, side: Side) -> Optional[BookLevel]:
        if side == Side.BUY:
            return self._levels[(Side.BUY, self._bid_prices[-1])] if self._bid_prices else None
        return self._levels[(Side.SELL, self._ask_prices[0])] if self._ask_prices else None

    def iter_bids(self) -> Iterator[BookLevel]:
        for p in reversed(self._bid_prices):
            yield self._levels[(Side.BUY, p)]

    def iter_asks(self) -> Iterator[BookLevel]:
        for p in self._ask_prices:
            yield self._levels[(Side.SELL, p)]

    def snapshot_levels(self, side: Side, depth: Optional[int] = None) -> tuple["PriceLevelSnapshot", ...]:
        iterator = self.iter_bids() if side == Side.BUY else self.iter_asks()
        out: list[PriceLevelSnapshot] = []
        for idx, lvl in enumerate(iterator):
            if depth is not None and idx >= depth:
                break
            out.append(PriceLevelSnapshot(
                lvl.price_ticks, lvl.qty_lots, lvl.strategy_qty_lots, lvl.market_qty_lots, len(lvl.orders)
            ))
        return tuple(out)

    def resting_orders(self) -> list[Order]:
        return [o for lvl in self.iter_bids() for o in lvl.orders.values()] + [
            o for lvl in self.iter_asks() for o in lvl.orders.values()
        ]

    def assert_invariants(self) -> None:
        if self._bid_prices != sorted(set(self._bid_prices)):
            raise AssertionError("Bid prices not strictly sorted/unique")
        if self._ask_prices != sorted(set(self._ask_prices)):
            raise AssertionError("Ask prices not strictly sorted/unique")
        if self._bid_prices and self._ask_prices and self._bid_prices[-1] >= self._ask_prices[0]:
            raise AssertionError(f"Crossed book on {self.symbol}: {self._bid_prices[-1]} >= {self._ask_prices[0]}")
        seen: set[int] = set()
        for (side, price_ticks), level in self._levels.items():
            if not level.orders:
                raise AssertionError(f"Empty level retained at {(side, price_ticks)}")
            if price_ticks not in (self._bid_prices if side == Side.BUY else self._ask_prices):
                raise AssertionError(f"Level price {price_ticks} missing from ladder")
            exp_qty, exp_strat = 0, 0
            for oid, order in level.orders.items():
                if oid in seen or self._order_index.get(oid) != (side, price_ticks):
                    raise AssertionError(f"Corrupt index for order {oid}")
                seen.add(oid)
                lots = order.leaves_qty_lots
                if self._order_lots.get(oid) != lots or lots <= 0:
                    raise AssertionError(f"Lot tracking mismatch for order {oid}")
                exp_qty += lots
                if self._is_strategy(order):
                    exp_strat += lots
            if level.qty_lots != exp_qty or level.strategy_qty_lots != exp_strat:
                raise AssertionError(f"Aggregate lot mismatch at {(side, price_ticks)}")
        if seen != set(self._order_index) or seen != set(self._order_lots):
            raise AssertionError("Order index bijection violated")


@dataclass(frozen=True, slots=True)
class PriceLevelSnapshot:
    price_ticks: int
    qty_lots: int
    strategy_qty_lots: int
    market_qty_lots: int
    order_count: int


@dataclass(frozen=True, slots=True)
class Trade:
    id: int
    symbol: str
    price_ticks: int
    qty_lots: int
    aggressor_side: Side
    aggressor_order_id: int
    passive_order_id: int
    buyer_order_id: int
    seller_order_id: int
    buyer_session_alias: str
    seller_session_alias: str
    buyer_participant_id: str
    seller_participant_id: str
    level: int
    timestamp: datetime


@dataclass(frozen=True, slots=True)
class MarketDataSnapshot:
    symbol: str
    sequence: int
    timestamp: datetime
    bid_levels: tuple[PriceLevelSnapshot, ...]
    ask_levels: tuple[PriceLevelSnapshot, ...]
    trades: tuple[Trade, ...] = ()


@dataclass(frozen=True, slots=True)
class ExecutionReport:
    exec_id: str
    order_id: int
    session_id: str
    session_alias: str
    participant_id: str
    cl_ord_id: str
    orig_cl_ord_id: Optional[str]
    symbol: str
    side: Side
    order_type: OrderType
    tif: TimeInForce
    exec_type: ExecType
    ord_status: OrderStatus
    order_qty_lots: int
    order_price_ticks: Optional[int]
    leaves_qty_lots: int
    cum_qty_lots: int
    canceled_qty_lots: int
    filled_notional_tick_lots: int
    timestamp: datetime
    last_px_ticks: Optional[int] = None
    last_qty_lots: Optional[int] = None
    trade_id: Optional[int] = None
    text: Optional[str] = None
    ts_submitted: Optional[datetime] = None


@dataclass(frozen=True, slots=True)
class OrderCancelReject:
    session_id: str
    session_alias: str
    cl_ord_id: str
    orig_cl_ord_id: str
    order_id: Optional[int]
    ord_status: OrderStatus
    response_to: Literal["1", "2"]
    cxl_rej_reason: int
    text: str
    timestamp: datetime


@dataclass(frozen=True, slots=True)
class BookEvent:
    action: BookAction
    symbol: str
    order_id: int
    side: Side
    price_ticks: int
    qty_lots: int
    timestamp: datetime
    match_number: Optional[int] = None
    execution_price_ticks: Optional[int] = None


@dataclass(order=True, frozen=True, slots=True)
class ScheduledEvent:
    timestamp: datetime
    sequence: int
    event_type: str = field(compare=False)
    data: Dict[str, Any] = field(compare=False)
