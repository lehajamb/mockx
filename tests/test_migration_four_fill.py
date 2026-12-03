"""Executable four-fill contract from the C++20 migration plan."""

from datetime import timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from src.mockx.configuration import load_config
from src.mockx.engine import MatchingEngine
from src.mockx.fix_fields import execution_report_fields
from src.mockx.instruments import InstrumentCatalog
from src.mockx.latency import LatencyScheduler
from src.mockx.models import (
    DisplayedOrderAdded,
    DisplayedOrderExecuted,
    ExecutionParams,
    ExecutionReport,
    MarketDataSnapshot,
    NewOrderCommand,
    OrderType,
    Side,
    TimeInForce,
    Trade,
)


@pytest.mark.asyncio
async def test_four_fill_contract():
    local_config = Path(__file__).resolve().parents[1] / "configs/mockx-local.yml"
    config = load_config(local_config, environ={})
    symbol = "BTC-USDT"
    scheduler = LatencyScheduler()
    engine = MatchingEngine(
        ExecutionParams(
            network_latency_ms=config.latency.total_network_ms,
            engine_latency_ms=config.latency.engine_ms,
            reject_prob=config.execution.reject_prob,
            rand_seed=config.execution.random_seed,
        ),
        scheduler,
        InstrumentCatalog.from_config(config),
    )
    scheduler.register_handler("order_arrived", lambda command: None)
    scheduler.register_handler("order_process", engine.process_order)
    events = []
    engine.on_trade = events.append
    engine.on_execution_report = events.append
    engine.on_displayed_order_event = events.append
    engine.on_market_data_update = events.append

    def submit(name, side, lots, ticks):
        command = NewOrderCommand(
            cl_ord_id=name,
            participant_id=name,
            symbol=symbol,
            side=side,
            order_type=OrderType.LIMIT,
            tif=TimeInForce.GTC,
            order_qty_lots=lots,
            price_ticks=ticks,
            submitted_at=scheduler.current_time,
        )
        return engine.submit_order(command)

    submit("A1", Side.SELL, 1000, 10001)
    submit("A2", Side.SELL, 500, 10001)
    submit("A3", Side.SELL, 2000, 10002)
    submit("A4", Side.SELL, 1500, 10002)
    await scheduler.run_until_idle()
    added = [event for event in events if isinstance(event, DisplayedOrderAdded)]
    events.clear()

    submitted = scheduler.current_time
    buyer_id = submit("B", Side.BUY, 4000, 10002)
    await scheduler.run_until(submitted)
    assert events == []
    due = submitted + timedelta(milliseconds=1)
    await scheduler.run_until(due)

    assert [type(event) for event in events] == (
        [Trade, ExecutionReport, ExecutionReport] * 4
        + [DisplayedOrderExecuted] * 4
        + [MarketDataSnapshot]
    )
    assert all(event.timestamp == due for event in events)
    trades = [event for event in events if isinstance(event, Trade)]
    fills = [(10001, 1000), (10001, 500), (10002, 2000), (10002, 500)]
    assert [(trade.price_ticks, trade.qty_lots) for trade in trades] == fills
    assert [trade.passive_order_id for trade in trades] == [event.order_id for event in added]
    assert all(trade.aggressor_order_id == buyer_id for trade in trades)

    reports = [event for event in events if isinstance(event, ExecutionReport)]
    fields = [execution_report_fields(report) for report in reports]
    columns = ("ClOrdID", "OrdStatus", "LastPx", "LastQty", "CumQty", "LeavesQty", "AvgPx")
    assert [tuple(row[key] for key in columns) for row in fields] == [
        ("A1", "2", "100.01", "1.000", "1.000", "0.000", "100.01"),
        ("B",  "1", "100.01", "1.000", "1.000", "3.000", "100.01"),
        ("A2", "2", "100.01", "0.500", "0.500", "0.000", "100.01"),
        ("B",  "1", "100.01", "0.500", "1.500", "2.500", "100.01"),
        ("A3", "2", "100.02", "2.000", "2.000", "0.000", "100.02"),
        ("B",  "1", "100.02", "2.000", "3.500", "0.500", "100.02"),
        ("A4", "1", "100.02", "0.500", "0.500", "1.000", "100.02"),
        ("B",  "2", "100.02", "0.500", "4.000", "0.000", "100.02"),
    ]
    assert all(row["ExecType"] == "F" for row in fields)
    # The four resting acknowledgements consumed execution IDs 1–4.
    expected_exec_ids = [f"G00000000-E{i:08d}" for i in range(5, 13)]
    assert [row["ExecID"] for row in fields] == expected_exec_ids
    trade_ids = [f"G00000000-T{i:08d}" for i in range(1, 5)]
    assert [trade.exchange_trade_id for trade in trades] == trade_ids
    assert [row["TradeID"] for row in fields] == [
        trade_id for trade_id in trade_ids for _ in range(2)
    ]
    assert reports[-1].average_fill_price == Decimal("100.01625")

    executed = [event for event in events if isinstance(event, DisplayedOrderExecuted)]
    assert [event.order_ref_num for event in executed] == [event.order_ref_num for event in added]
    assert [event.match_number for event in executed] == [trade.id for trade in trades]
    assert [(event.execution_price_ticks, event.executed_qty_lots) for event in executed] == fills
    snapshot = events[-1]
    assert snapshot.sequence == 5
    assert [trade.trade_id for trade in snapshot.trades] == trade_ids
    assert snapshot.bids == ()
    ask, = snapshot.asks
    assert (ask.price_ticks, ask.level_qty_lots, ask.order_count) == (10002, 1000, 1)
    survivor, = engine.get_order_book_snapshot(symbol).asks[0].orders
    assert (survivor.cl_ord_id, survivor.leaves_qty_lots) == ("A4", 1000)
