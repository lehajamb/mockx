"""Core engine invariant, bug regression, 35=G replace, STP, and seeding tests."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
import json
from pathlib import Path
from random import Random
from typing import List

import pytest

from mockx.engine import MatchingEngine
from mockx.latency import EPOCH_UTC, LatencyScheduler
from mockx.models import (
    BookAction,
    BookEvent,
    ExecType,
    ExecutionParams,
    ExecutionReport,
    Instrument,
    Order,
    OrderCancelReject,
    OrderStatus,
    OrderType,
    Side,
    TimeInForce,
)


def make_engine(
    *,
    network_ms: int = 10,
    engine_ms: int = 5,
    partial_fill_prob: float = 0.0,
    initial_orders_file: str | None = None,
) -> tuple[MatchingEngine, LatencyScheduler, List[ExecutionReport], List[OrderCancelReject], List[BookEvent]]:
    scheduler = LatencyScheduler(mode="external")
    params = ExecutionParams(
        network_latency_ms=network_ms,
        engine_latency_ms=engine_ms,
        partial_fill_prob=partial_fill_prob,
        reject_prob=0.0,
        rand_seed=42,
    )
    instruments = {
        "BTC-USDT": Instrument.from_config("BTC-USDT", tick_size="0.01", lot_size="0.0001"),
        "O:AAPL270319C00250000": Instrument.from_config(
            "O:AAPL270319C00250000", tick_size="0.01", lot_size="1"
        ),
    }
    engine = MatchingEngine(
        params,
        scheduler,
        instruments=instruments,
        initial_orders_file=initial_orders_file,
    )
    reports: List[ExecutionReport] = []
    rejects: List[OrderCancelReject] = []
    book_events: List[BookEvent] = []
    engine.on_execution_report = reports.append
    engine.on_cancel_reject = rejects.append
    engine.on_book_event = book_events.append
    return engine, scheduler, reports, rejects, book_events


def new_order(
    inst: Instrument,
    cl_ord_id: str,
    side: Side,
    qty: str,
    price: str | None = None,
    *,
    tif: TimeInForce = TimeInForce.GTC,
    session_id: str = "S1",
    session_alias: str = "client1",
    participant_id: str = "p1",
) -> Order:
    return Order(
        id=0,
        cl_ord_id=cl_ord_id,
        symbol=inst.symbol,
        side=side,
        order_type=OrderType.MARKET if price is None else OrderType.LIMIT,
        qty_lots=inst.qty_to_lots(qty),
        price_ticks=None if price is None else inst.price_to_ticks(price),
        tif=tif,
        ts_submitted=EPOCH_UTC,
        session_id=session_id,
        session_alias=session_alias,
        participant_id=participant_id,
    )


def test_instrument_exact_decimal_boundaries_and_order_purity():
    inst = Instrument.from_config("BTC-USDT", tick_size="0.01", lot_size="0.0001")
    assert inst.price_to_ticks("50000.05") == 5_000_005
    assert inst.qty_to_lots("0.1234") == 1234
    assert inst.format_price(5_000_005) == "50000.05"
    assert inst.format_qty(1234) == "0.1234"
    # Multi-level weighted average: 1 lot @ 100.00 (10000 ticks) + 1 lot @ 100.01 (10001 ticks)
    assert inst.format_avg_price(10000 + 10001, 2) == "100.005"

    with pytest.raises(ValueError):
        inst.price_to_ticks("50000.005")
    with pytest.raises(ValueError):
        inst.qty_to_lots("0.00001")
    with pytest.raises(ValueError):
        inst.price_to_ticks(True)

    order = new_order(inst, "o1", Side.BUY, "1.0000", "50000.00")
    assert not hasattr(order, "displayed_order_ref")


@pytest.mark.parametrize("places", [28, 29])
def test_high_precision_grid_rejects_rounded_multiples_and_round_trips_exact_values(places):
    step = "0." + "3" * places
    inst = Instrument.from_config("X", tick_size=step, lot_size=step)
    nine_steps = "2." + "9" * (places - 1) + "7"
    for convert, display in [(inst.price_to_ticks, inst.format_price), (inst.qty_to_lots, inst.format_qty)]:
        with pytest.raises(ValueError, match="not an exact multiple"):
            convert("3")
        assert convert(nine_steps) == 9
        assert display(9) == nine_steps
    assert inst.format_avg_price(18, 2) == nine_steps


@pytest.mark.asyncio
async def test_per_fill_frozen_reports_and_atomic_book_levels():
    engine, scheduler, reports, _, _ = make_engine(network_ms=10, engine_ms=5)
    inst = engine.instruments["BTC-USDT"]

    # Passive asks at 100.00 (strategy_bot) and 101.00 (maker2)
    engine.submit_order(
        new_order(
            inst,
            "ask-1",
            Side.SELL,
            "1.0000",
            "100.00",
            session_id="S_STRAT",
            session_alias="strategy_bot",
            participant_id="strat",
        )
    )
    engine.submit_order(
        new_order(
            inst,
            "ask-2",
            Side.SELL,
            "2.0000",
            "101.00",
            session_id="S_M2",
            session_alias="maker2",
            participant_id="m2",
        )
    )
    # Inclusive run_until at exact processing timestamp (5 + 5 = 10ms)
    await scheduler.run_until(EPOCH_UTC + timedelta(milliseconds=10))
    book = engine.books["BTC-USDT"]
    book.assert_invariants()
    assert len(reports) == 2

    reports.clear()
    # Aggressor sweeps 1.0 @ 100.00 and 0.5 @ 101.00
    engine.submit_order(
        new_order(
            inst,
            "buy-sweep",
            Side.BUY,
            "1.5000",
            "101.00",
            session_id="S_TAKER",
            session_alias="taker",
            participant_id="taker",
        )
    )
    await scheduler.run_until(EPOCH_UTC + timedelta(milliseconds=20))
    book.assert_invariants()

    # Must produce 4 per-fill immutable reports:
    # Fill 1: passive ask-1 FILLED, aggressor buy-sweep PARTIAL
    # Fill 2: passive ask-2 PARTIAL, aggressor buy-sweep FILLED
    assert [(r.cl_ord_id, r.exec_type, r.ord_status, r.last_px_ticks, r.cum_qty_lots) for r in reports] == [
        ("ask-1", ExecType.TRADE, OrderStatus.FILLED, 10_000, 10_000),
        ("buy-sweep", ExecType.TRADE, OrderStatus.PARTIAL, 10_000, 10_000),
        ("ask-2", ExecType.TRADE, OrderStatus.PARTIAL, 10_100, 5_000),
        ("buy-sweep", ExecType.TRADE, OrderStatus.FILLED, 10_100, 15_000),
    ]
    # First aggressor report remained frozen at PARTIAL even after second fill completed the order
    assert reports[1].leaves_qty_lots == 5_000
    assert reports[3].leaves_qty_lots == 0
    assert book.best_ask_ticks() == 10_100
    assert book.best_level(Side.SELL).qty_lots == 15_000


@pytest.mark.asyncio
async def test_ioc_and_market_remainder_cancellation():
    engine, scheduler, reports, _, _ = make_engine(network_ms=0, engine_ms=1)
    inst = engine.instruments["BTC-USDT"]
    book = engine.books["BTC-USDT"]

    # 1. Zero-fill IOC limit order must cancel immediately and NEVER rest on book
    engine.submit_order(new_order(inst, "ioc-empty", Side.BUY, "1.0000", "100.00", tif=TimeInForce.IOC))
    await scheduler.run_until_idle()
    assert book.best_bid_ticks() is None
    assert reports[-1].exec_type == ExecType.CANCELED
    assert reports[-1].ord_status == OrderStatus.CANCELLED

    # 2. Market order against empty book rejects
    engine.submit_order(new_order(inst, "mkt-empty", Side.BUY, "1.0000", None))
    await scheduler.run_until_idle()
    assert reports[-1].exec_type == ExecType.REJECTED

    # 3. Partial-fill Market order cancels unfilled remainder
    engine.submit_order(
        new_order(inst, "rest-ask", Side.SELL, "0.4000", "100.00", session_id="S2", participant_id="p2")
    )
    await scheduler.run_until_idle()
    reports.clear()

    engine.submit_order(new_order(inst, "mkt-part", Side.BUY, "1.0000", None))
    await scheduler.run_until_idle()
    book.assert_invariants()
    assert [(r.cl_ord_id, r.exec_type, r.ord_status, r.cum_qty_lots, r.canceled_qty_lots) for r in reports] == [
        ("rest-ask", ExecType.TRADE, OrderStatus.FILLED, 4_000, 0),
        ("mkt-part", ExecType.TRADE, OrderStatus.PARTIAL, 4_000, 0),
        ("mkt-part", ExecType.CANCELED, OrderStatus.CANCELLED, 4_000, 6_000),
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize("ask_lots", [10, 7])
async def test_forced_partial_fill_only_cancels_crossing_gtc_remainder(ask_lots):
    engine, scheduler, reports, _, _ = make_engine(partial_fill_prob=1)
    inst = engine.instruments["BTC-USDT"]
    ask = engine.submit_order(new_order(
        inst, "ask", Side.SELL, inst.format_qty(ask_lots), "100", session_id="S2", participant_id="p2"
    ))
    await scheduler.run_until_idle()
    bid = engine.submit_order(new_order(inst, "bid", Side.BUY, inst.format_qty(10), "101"))
    await scheduler.run_until_idle()

    # Seed 42 limits the aggressor to 7 lots. A non-crossing remainder must still rest.
    book = engine.books[inst.symbol]
    book.assert_invariants()
    assert book.resting_lots(ask) == ask_lots - 7
    assert book.resting_lots(bid) == (0 if ask_lots > 7 else 3)
    assert reports[-1].cl_ord_id == "bid"
    assert reports[-1].cum_qty_lots == 7
    assert reports[-1].canceled_qty_lots == (3 if ask_lots > 7 else 0)
    assert reports[-1].ord_status == (OrderStatus.CANCELLED if ask_lots > 7 else OrderStatus.PARTIAL)


@pytest.mark.asyncio
@pytest.mark.parametrize("price,tif", [("101", TimeInForce.IOC), (None, TimeInForce.GTC)])
async def test_capped_ioc_and_market_stop_before_next_passive_order(price, tif):
    engine, scheduler, reports, _, _ = make_engine(partial_fill_prob=1)
    inst = engine.instruments["BTC-USDT"]
    # Seed 42 caps the third order at 5 lots. Only a GTC limit could rest across the next offer.
    engine.submit_order(new_order(
        inst, "first", Side.SELL, inst.format_qty(5), "100", session_id="S2", participant_id="p2"
    ))
    own = engine.submit_order(new_order(inst, "own", Side.SELL, inst.format_qty(5), "101"))
    engine.submit_order(new_order(inst, "buy", Side.BUY, inst.format_qty(10), price, tif=tif))
    await scheduler.run_until_idle()
    assert reports[-1].cum_qty_lots == reports[-1].canceled_qty_lots == 5
    assert engine.books[inst.symbol].resting_lots(own) == 5


@pytest.mark.asyncio
async def test_cancel_cannot_see_a_later_new_at_the_same_timestamp():
    engine, scheduler, reports, rejects, _ = make_engine()
    inst = engine.instruments["BTC-USDT"]
    engine.submit_cancel(
        session_id="S1", session_alias="client1", participant_id="p1", cl_ord_id="C", orig_cl_ord_id="A"
    )
    oid = engine.submit_order(new_order(inst, "A", Side.BUY, "1", "100"))
    await scheduler.run_until_idle()

    assert [(r.cl_ord_id, r.cxl_rej_reason, r.order_id) for r in rejects] == [("C", 1, None)]
    assert [(r.cl_ord_id, r.ord_status) for r in reports] == [("A", OrderStatus.NEW)]
    assert engine.books[inst.symbol].is_resting(oid)


@pytest.mark.asyncio
async def test_earlier_cancel_claims_id_before_duplicate_new():
    engine, scheduler, reports, rejects, _ = make_engine()
    inst = engine.instruments["BTC-USDT"]
    oid = engine.submit_order(new_order(inst, "A", Side.BUY, "1", "100"))
    await scheduler.run_until_idle()
    engine.submit_cancel(
        session_id="S1", session_alias="client1", participant_id="p1", cl_ord_id="C", orig_cl_ord_id="A"
    )
    duplicate = engine.submit_order(new_order(inst, "C", Side.BUY, "2", "99"))
    await scheduler.run_until_idle()

    assert not rejects
    assert [(r.order_id, r.ord_status) for r in reports[-2:]] == [
        (oid, OrderStatus.CANCELLED), (duplicate, OrderStatus.REJECTED)
    ]
    assert engine.cl_ord_index[("S1", "C")] == oid
    assert not engine.books[inst.symbol].resting_orders()


@pytest.mark.asyncio
async def test_version_fenced_pending_cancel_and_terminal_cancel_reject():
    engine, scheduler, reports, rejects, _ = make_engine(network_ms=20, engine_ms=10)
    inst = engine.instruments["BTC-USDT"]
    # Give slow_bot an extra 50ms session delay so cancel can overtake or fence PENDING_NEW
    scheduler.session_delays["slow_bot"] = 50

    oid = engine.submit_order(
        new_order(
            inst,
            "slow-1",
            Side.BUY,
            "1.0000",
            "100.00",
            session_id="S_SLOW",
            session_alias="slow_bot",
            participant_id="slow",
        )
    )
    assert engine.orders[oid].status == OrderStatus.PENDING_NEW

    # Cancel processed directly while order is still PENDING_NEW in scheduler queue
    engine.cancel_order(oid)
    assert engine.orders[oid].status == OrderStatus.CANCELLED

    # Draining scheduler must NOT resurrect or rest the cancelled PENDING_NEW order
    await scheduler.run_until_idle()
    assert engine.books["BTC-USDT"].best_bid_ticks() is None
    assert engine.orders[oid].status == OrderStatus.CANCELLED

    # Cancelling an already-terminal order via scheduled 35=F emits 35=9 OrderCancelReject
    engine.submit_cancel(
        session_id="S_SLOW",
        session_alias="slow_bot",
        participant_id="slow",
        cl_ord_id="cxl-again",
        orig_cl_ord_id=engine.orders[oid].cl_ord_id,
    )
    await scheduler.run_until_idle()
    assert len(rejects) == 1
    assert rejects[0].cl_ord_id == "cxl-again"
    assert rejects[0].response_to == "1"
    assert rejects[0].cxl_rej_reason == 0
    assert rejects[0].ord_status == OrderStatus.CANCELLED


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "symbol, prior_ids, cancel_id",
    [
        ("X", (), "cxl-A-1"),
        ("X", ("cxl-A-1",), "cxl-A-2"),
        ("MISSING", (), "cxl-A-1"),
        ("MISSING", ("cxl-A-1",), "cxl-A-2"),
        ("MISSING", ("cxl-A-1", "cxl-A-2"), "cxl-A-3"),
    ],
)
async def test_internal_cancel_pending_order_before_symbol_validation(symbol, prior_ids, cancel_id):
    engine, scheduler, reports, rejects, events = make_engine(network_ms=2, engine_ms=1)
    inst = engine.add_symbol("X", lot_size="1")
    prior = {
        cid: engine.submit_order(new_order(inst, cid, Side.BUY, "4", "100"))
        for cid in prior_ids
    }
    await scheduler.run_until_idle()
    reports.clear()
    events.clear()
    delivered = []
    scheduler.register_handler("outbound_report", delivered.append)

    target = Instrument.from_config(symbol, lot_size="1")
    order = new_order(target, "A", Side.BUY, "4", "100")
    oid = engine.submit_order(order)
    assert order.status == OrderStatus.PENDING_NEW
    engine.cancel_order(oid)

    assert (order.status, order.version) == (OrderStatus.CANCELLED, 1)
    (report,) = reports
    assert (report.exec_type, report.ord_status) == (ExecType.CANCELED, OrderStatus.CANCELLED)
    assert (report.order_id, report.symbol, report.orig_cl_ord_id, report.cl_ord_id) == (oid, symbol, "A", cancel_id)
    assert (report.order_qty_lots, report.cum_qty_lots) == (4, 0)
    assert (report.canceled_qty_lots, report.leaves_qty_lots) == (4, 0)
    assert not delivered
    await scheduler.run_until(scheduler.current_time + timedelta(milliseconds=1))
    assert delivered == [{"kind": "execution_report", "report": report}]

    # The queued new command must neither resurrect the order nor reject its symbol.
    await scheduler.run_until_idle()
    assert (order.status, order.version) == (OrderStatus.CANCELLED, 1)
    assert (order.filled_qty_lots, order.canceled_qty_lots, order.leaves_qty_lots) == (0, 4, 0)
    assert reports == [report] and len(delivered) == 1 and not rejects
    assert not events and engine.market_data_sequence == len(prior)
    assert "MISSING" not in engine.books
    book = engine.books["X"]
    assert [(o.id, o.leaves_qty_lots) for o in book.resting_orders()] == [(i, 4) for i in prior.values()]
    for cid, owner in {**prior, "A": oid, cancel_id: oid}.items():
        assert engine.cl_ord_index[("S1", cid)] == owner

    duplicate = new_order(inst, cancel_id, Side.BUY, "1", "99")
    engine.submit_order(duplicate)
    live = engine.submit_order(new_order(inst, "B", Side.BUY, "1", "99"))
    await scheduler.run_until_idle()
    assert duplicate.status == OrderStatus.REJECTED
    assert "DUPLICATE_CL_ORD_ID" in duplicate.reject_reason
    assert engine.cl_ord_index[("S1", cancel_id)] == oid
    assert book.resting_lots(live) == 1


@pytest.mark.asyncio
async def test_cancel_by_internal_id_cannot_cancel_the_owner_of_a_rejected_duplicate():
    engine, scheduler, reports, _, events = make_engine(network_ms=2, engine_ms=1)
    inst = engine.instruments["BTC-USDT"]
    live = engine.submit_order(new_order(inst, "A", Side.BUY, "4", "100"))
    duplicate = engine.submit_order(new_order(inst, "A", Side.BUY, "1", "99"))
    await scheduler.run_until_idle()
    assert engine.orders[duplicate].status == OrderStatus.REJECTED
    assert "DUPLICATE_CL_ORD_ID" in reports[-1].text

    engine.cancel_order(duplicate)
    await scheduler.run_until_idle()

    assert engine.orders[live].status == OrderStatus.NEW
    assert engine.books[inst.symbol].resting_lots(live) == inst.qty_to_lots("4")
    assert [event.action for event in events] == [BookAction.ADDED]
    assert engine.market_data_sequence == 1


@pytest.mark.asyncio
async def test_replace_after_unknown_symbol_rejection_does_not_interrupt_next_order():
    engine, scheduler, _, _, _ = make_engine(network_ms=2, engine_ms=1)
    inst = engine.instruments["BTC-USDT"]
    delivered = []
    scheduler.register_handler("outbound_report", delivered.append)
    unknown = new_order(Instrument.from_config("MISSING"), "A", Side.BUY, "4")
    engine.submit_order(unknown)
    await scheduler.run_until_idle()
    assert unknown.status == OrderStatus.REJECTED
    assert unknown.reject_reason.startswith("UNKNOWN_SYMBOL")

    engine.submit_replace(
        session_id="S1", session_alias="client1", participant_id="p1",
        cl_ord_id="R", orig_cl_ord_id="A", symbol=inst.symbol, side=Side.BUY,
        order_type=OrderType.LIMIT, qty_lots=inst.qty_to_lots("4"), price_ticks=inst.price_to_ticks("100"),
    )
    live = engine.submit_order(new_order(inst, "B", Side.BUY, "4", "100"))
    await scheduler.run_until(EPOCH_UTC + timedelta(milliseconds=6))

    assert [msg["kind"] for msg in delivered] == ["execution_report", "cancel_reject", "execution_report"]
    reject = delivered[1]["reject"]
    assert (reject.cl_ord_id, reject.ord_status, reject.response_to) == ("R", OrderStatus.REJECTED, "2")
    assert delivered[2]["report"].order_id == live
    assert engine.books[inst.symbol].is_resting(live)
    assert scheduler.get_pending_count() == 0


@pytest.mark.asyncio
async def test_session_scoped_cl_ord_id_and_duplicate_protection():
    engine, scheduler, reports, rejects, _ = make_engine(network_ms=0, engine_ms=1)
    inst = engine.instruments["BTC-USDT"]

    # Two distinct sessions can both use ClOrdID="ORD-1"
    engine.submit_order(
        new_order(inst, "ORD-1", Side.BUY, "1.0000", "99.00", session_id="S1", participant_id="p1")
    )
    engine.submit_order(
        new_order(inst, "ORD-1", Side.BUY, "2.0000", "98.00", session_id="S2", participant_id="p2")
    )
    # Duplicate ClOrdID within S1 is rejected without clobbering S1's live order
    engine.submit_order(
        new_order(inst, "ORD-1", Side.BUY, "5.0000", "97.00", session_id="S1", participant_id="p1")
    )
    await scheduler.run_until_idle()

    rejected = [r for r in reports if r.exec_type == ExecType.REJECTED]
    assert len(rejected) == 1
    assert "DUPLICATE_CL_ORD_ID" in (rejected[0].text or "")

    # Session S2 cannot cancel S1's order when S2 cancels its own ORD-1; S1 remains intact
    engine.submit_cancel(
        session_id="S2",
        session_alias="c2",
        participant_id="p2",
        cl_ord_id="CXL-S2",
        orig_cl_ord_id="ORD-1",
    )
    await scheduler.run_until_idle()
    assert engine.books["BTC-USDT"].best_bid_ticks() == 9_900
    assert len(rejects) == 0


@pytest.mark.asyncio
async def test_cancel_replace_35g_priority_retention_and_loss():
    engine, scheduler, reports, rejects, book_events = make_engine(network_ms=0, engine_ms=1)
    inst = engine.instruments["BTC-USDT"]
    book = engine.books["BTC-USDT"]

    # Two resting bids at 100.00: b1 (1.0) ahead of b2 (1.0)
    id1 = engine.submit_order(
        new_order(inst, "b1", Side.BUY, "1.0000", "100.00", session_id="S1", participant_id="p1")
    )
    id2 = engine.submit_order(
        new_order(inst, "b2", Side.BUY, "1.0000", "100.00", session_id="S2", participant_id="p2")
    )
    await scheduler.run_until_idle()

    # 1. Same-price quantity decrease on b1 (1.0 -> 0.6) MUST keep b1 at FIFO head
    book_events.clear()
    engine.submit_replace(
        session_id="S1",
        session_alias="client1",
        participant_id="p1",
        cl_ord_id="b1-r1",
        orig_cl_ord_id="b1",
        symbol="BTC-USDT",
        side=Side.BUY,
        order_type=OrderType.LIMIT,
        qty_lots=inst.qty_to_lots("0.6000"),
        price_ticks=inst.price_to_ticks("100.00"),
    )
    await scheduler.run_until_idle()
    book.assert_invariants()
    level = book.best_level(Side.BUY)
    assert list(level.orders.keys()) == [id1, id2]
    assert [e.action for e in book_events] == [BookAction.REDUCED]
    assert reports[-1].exec_type == ExecType.REPLACED

    # 2. Same-price quantity increase on b1-r1 (0.6 -> 0.8) MUST move b1 behind b2
    book_events.clear()
    engine.submit_replace(
        session_id="S1",
        session_alias="client1",
        participant_id="p1",
        cl_ord_id="b1-r2",
        orig_cl_ord_id="b1-r1",
        symbol="BTC-USDT",
        side=Side.BUY,
        order_type=OrderType.LIMIT,
        qty_lots=inst.qty_to_lots("0.8000"),
        price_ticks=inst.price_to_ticks("100.00"),
    )
    await scheduler.run_until_idle()
    book.assert_invariants()
    assert list(book.best_level(Side.BUY).orders.keys()) == [id2, id1]
    assert [e.action for e in book_events] == [BookAction.DELETED, BookAction.ADDED]

    # 3. Stale OrigClOrdID ("b1" instead of "b1-r2") is rejected with 35=9 response_to='2'
    engine.submit_replace(
        session_id="S1",
        session_alias="client1",
        participant_id="p1",
        cl_ord_id="b1-stale",
        orig_cl_ord_id="b1",
        symbol="BTC-USDT",
        side=Side.BUY,
        order_type=OrderType.LIMIT,
        qty_lots=inst.qty_to_lots("0.5000"),
        price_ticks=inst.price_to_ticks("100.00"),
    )
    await scheduler.run_until_idle()
    assert len(rejects) == 1
    assert rejects[0].response_to == "2"


@pytest.mark.asyncio
@pytest.mark.parametrize("price", ["100", "99"])
async def test_replace_reducing_to_cumulative_fills_is_terminal_even_when_repriced(price):
    engine, scheduler, reports, rejects, _ = make_engine()
    inst = engine.instruments["BTC-USDT"]
    oid = engine.submit_order(new_order(inst, "bid", Side.BUY, "10", "100"))
    engine.submit_order(new_order(inst, "ask", Side.SELL, "4", "100", session_id="S2", participant_id="p2"))
    await scheduler.run_until_idle()
    assert engine.orders[oid].status == OrderStatus.PARTIAL

    engine.submit_replace(
        session_id="S1", session_alias="client1", participant_id="p1", cl_ord_id="R", orig_cl_ord_id="bid",
        symbol=inst.symbol, side=Side.BUY, order_type=OrderType.LIMIT,
        qty_lots=inst.qty_to_lots("4"), price_ticks=inst.price_to_ticks(price),
    )
    await scheduler.run_until_idle()
    report = reports[-1]
    assert report.exec_type == ExecType.REPLACED
    assert report.cum_qty_lots == report.order_qty_lots == inst.qty_to_lots("4")
    assert report.leaves_qty_lots == 0
    assert not engine.books[inst.symbol].is_resting(oid)
    assert report.ord_status == engine.orders[oid].status == OrderStatus.FILLED

    engine.submit_cancel(
        session_id="S1", session_alias="client1", participant_id="p1", cl_ord_id="C", orig_cl_ord_id="R"
    )
    await scheduler.run_until_idle()
    assert rejects[-1].ord_status == OrderStatus.FILLED


@pytest.mark.asyncio
async def test_replace_changing_side_rejects_as_other_not_broker_credit():
    engine, scheduler, _, rejects, _ = make_engine()
    inst = engine.instruments["BTC-USDT"]
    oid = engine.submit_order(new_order(inst, "bid", Side.BUY, "1", "100"))
    await scheduler.run_until_idle()
    engine.submit_replace(
        session_id="S1", session_alias="client1", participant_id="p1", cl_ord_id="R", orig_cl_ord_id="bid",
        symbol=inst.symbol, side=Side.SELL, order_type=OrderType.LIMIT,
        qty_lots=inst.qty_to_lots("1"), price_ticks=inst.price_to_ticks("100"),
    )
    await scheduler.run_until_idle()
    assert [(r.order_id, r.response_to, r.cxl_rej_reason) for r in rejects] == [(oid, "2", 99)]
    assert engine.orders[oid].cl_ord_id == "bid"
    assert engine.books[inst.symbol].is_resting(oid)


@pytest.mark.asyncio
async def test_self_trade_prevention_cancels_both():
    engine, scheduler, reports, _, book_events = make_engine(network_ms=0, engine_ms=1)
    inst = engine.instruments["BTC-USDT"]

    # Two distinct FIX sessions mapped to the SAME participant_id ("firm_alpha")
    engine.submit_order(
        new_order(
            inst,
            "passive-sell",
            Side.SELL,
            "1.0000",
            "100.00",
            session_id="S_DESK_A",
            participant_id="firm_alpha",
        )
    )
    await scheduler.run_until_idle()
    reports.clear()
    book_events.clear()

    engine.submit_order(
        new_order(
            inst,
            "agg-buy",
            Side.BUY,
            "1.5000",
            "100.00",
            session_id="S_DESK_B",
            participant_id="firm_alpha",
        )
    )
    await scheduler.run_until_idle()

    engine.books["BTC-USDT"].assert_invariants()
    assert engine.books["BTC-USDT"].best_ask_ticks() is None
    assert engine.books["BTC-USDT"].best_bid_ticks() is None
    assert [e.action for e in book_events] == [BookAction.DELETED]
    assert [(r.cl_ord_id, r.exec_type, r.ord_status) for r in reports] == [
        ("passive-sell", ExecType.CANCELED, OrderStatus.CANCELLED),
        ("agg-buy", ExecType.CANCELED, OrderStatus.CANCELLED),
    ]


@pytest.mark.parametrize("field", ["price_ticks", "qty_lots"])
def test_seed_rejects_fractional_grid_counts(tmp_path: Path, field):
    row = {"symbol": "BTC-USDT", "side": "BUY", "price_ticks": 100, "qty_lots": 2}
    row[field] += 0.75
    seed = tmp_path / "seed.json"
    seed.write_text(json.dumps([row]), encoding="utf-8")
    with pytest.raises(ValueError, match=field):
        make_engine(initial_orders_file=str(seed))


@pytest.mark.parametrize("suffix", [".json", ".yml"])
def test_seed_count_is_validated_before_float_rounding(tmp_path, suffix):
    seed = tmp_path / ("seed" + suffix)
    seed.write_text(
        '[{"symbol":"BTC-USDT","side":"BUY","price_ticks":100,"qty_lots":2.00000000000000001}]',
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="qty_lots"):
        make_engine(initial_orders_file=str(seed))


@pytest.mark.asyncio
async def test_static_initial_orders_seeding_and_randomized_invariants(tmp_path: Path):
    seed_file = tmp_path / "seed.json"
    seed_file.write_text(
        json.dumps(
            [
                {
                    "symbol": "BTC-USDT",
                    "side": "BUY",
                    "price": "99.50",
                    "qty": "1.0000",
                    "session_id": "S_SEED",
                    "participant_id": "seed_mm",
                    "cl_ord_id": "seed-b1",
                },
                {
                    "symbol": "BTC-USDT",
                    "side": "SELL",
                    "price": "100.50",
                    "qty": "1.2500",
                    "session_id": "S_SEED",
                    "participant_id": "seed_mm",
                    "cl_ord_id": "seed-a1",
                },
            ]
        ),
        encoding="utf-8",
    )

    engine, scheduler, _, _, _ = make_engine(
        network_ms=0, engine_ms=1, initial_orders_file=str(seed_file)
    )
    book = engine.books["BTC-USDT"]
    book.assert_invariants()
    assert book.best_bid_ticks() == 9_950
    assert book.best_ask_ticks() == 10_050

    # Randomized invariant stress test across 150 operations
    rng = Random(2026)
    inst = engine.instruments["BTC-USDT"]
    live_keys: list[tuple[str, str, str, Side]] = []

    for step in range(1, 151):
        choice = rng.random()
        if choice < 0.6 or not live_keys:
            sess = f"S{rng.randint(1, 4)}"
            part = f"P{rng.randint(1, 3)}"
            side = Side.BUY if rng.random() < 0.5 else Side.SELL
            tif = TimeInForce.IOC if rng.random() < 0.15 else TimeInForce.GTC
            px = f"{rng.randint(98, 102)}.{rng.choice(['00', '25', '50', '75'])}"
            qty = f"0.{rng.randint(1, 9)}000"
            cid = f"ord-{step}"
            engine.submit_order(
                new_order(
                    inst,
                    cid,
                    side,
                    qty,
                    px,
                    tif=tif,
                    session_id=sess,
                    participant_id=part,
                )
            )
            if tif == TimeInForce.GTC:
                live_keys.append((sess, part, cid, side))
        elif choice < 0.8:
            sess, part, orig_cid, side = live_keys.pop(rng.randrange(len(live_keys)))
            engine.submit_cancel(
                session_id=sess,
                session_alias=sess,
                participant_id=part,
                cl_ord_id=f"cxl-{step}",
                orig_cl_ord_id=orig_cid,
            )
        else:
            idx = rng.randrange(len(live_keys))
            sess, part, orig_cid, side = live_keys[idx]
            new_cid = f"rep-{step}"
            px = f"{rng.randint(98, 102)}.{rng.choice(['00', '50'])}"
            qty = f"0.{rng.randint(1, 9)}000"
            engine.submit_replace(
                session_id=sess,
                session_alias=sess,
                participant_id=part,
                cl_ord_id=new_cid,
                orig_cl_ord_id=orig_cid,
                symbol="BTC-USDT",
                side=side,
                order_type=OrderType.LIMIT,
                qty_lots=inst.qty_to_lots(qty),
                price_ticks=inst.price_to_ticks(px),
            )
            order_id = engine.cl_ord_index.get((sess, orig_cid))
            await scheduler.run_until_idle()
            if order_id and book.is_resting(order_id) and engine.orders[order_id].cl_ord_id == new_cid:
                live_keys[idx] = (sess, part, new_cid, side)
            book.assert_invariants()
            continue

        await scheduler.run_until_idle()
        book.assert_invariants()

    # Reset re-installs initial seeded book cleanly
    engine.reset()
    book = engine.books["BTC-USDT"]
    book.assert_invariants()
    assert book.best_bid_ticks() == 9_950
    assert book.best_ask_ticks() == 10_050
