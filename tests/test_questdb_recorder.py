"""Architecture decoupling AST check and SessionRecorder / QuestDB ILP v2 tests."""

from __future__ import annotations

import ast
from pathlib import Path
from typing import Any, Dict, List

import numpy as np
import pytest
from questdb.ingress import Buffer

from mockx.engine import MatchingEngine
from mockx.latency import LatencyScheduler
from mockx.metrics import SessionRecorder
from mockx.models import ExecutionParams, Instrument, Order, OrderType, Side, TimeInForce
from mockx.questdb_writer import TABLE_DDLS, populate_ilp_buffer

SRC_DIR = Path(__file__).resolve().parents[1] / "src" / "mockx"


def _imported_names(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                names.add(alias.name)
        elif isinstance(node, ast.ImportFrom):
            if node.module:
                names.add(node.module)
    return names


def test_strict_module_decoupling():
    # Pure core must have zero protocol, feed, or telemetry imports
    forbidden_core = {
        "quickfix",
        "fastapi",
        "uvicorn",
        "httpx",
        "feeds",
        "mockx.feeds",
        "gateway",
        "mockx.gateway",
        "api",
        "mockx.api",
        "metrics",
        "mockx.metrics",
        "questdb",
        "questdb.ingress",
        "questdb_writer",
        "mockx.questdb_writer",
    }
    for core_file in ("models.py", "latency.py", "engine.py"):
        imports = _imported_names(SRC_DIR / core_file)
        assert not (imports & forbidden_core), f"{core_file} leaked imports: {imports & forbidden_core}"

    # Protocol adapters (gateway.py, feeds.py) must have zero metrics / QuestDB imports
    forbidden_telemetry = {
        "metrics",
        "mockx.metrics",
        "questdb",
        "questdb.ingress",
        "questdb_writer",
        "mockx.questdb_writer",
    }
    for proto_file in ("gateway.py", "feeds.py"):
        imports = _imported_names(SRC_DIR / proto_file)
        assert not (imports & forbidden_telemetry), f"{proto_file} leaked telemetry: {imports & forbidden_telemetry}"


class _CaptureWriter:
    def __init__(self) -> None:
        self.flushes: List[Dict[str, Any]] = []

    def flush_session(self, **batches: Any) -> int:
        snapshot = {k: list(v) for k, v in batches.items()}
        self.flushes.append(snapshot)
        buf = Buffer(protocol_version=2)
        return populate_ilp_buffer(buf, **snapshot)


@pytest.mark.asyncio
async def test_session_recorder_ram_buffering_and_ilp_v2_double_2d_arrays():
    ddls = dict(TABLE_DDLS)
    assert "bids DOUBLE[][]" in ddls["orderbook"]
    assert "asks DOUBLE[][]" in ddls["orderbook"]

    scheduler = LatencyScheduler(mode="external")
    instruments = {"BTC-USDT": Instrument.from_config("BTC-USDT", tick_size="0.01", lot_size="0.0001")}
    engine = MatchingEngine(
        ExecutionParams(network_latency_ms=4, engine_latency_ms=2), scheduler, instruments
    )
    writer = _CaptureWriter()
    recorder = SessionRecorder(
        exchange_name="MockX",
        instruments=instruments,
        scheduler=scheduler,
        writer=writer,  # type: ignore[arg-type]
        book_depth=20,
    )

    engine.on_execution_report = recorder.record_execution_report
    engine.on_trade = recorder.record_trade
    engine.on_market_data_update = recorder.record_orderbook

    recorder.start_session("bt-run-001")
    inst = instruments["BTC-USDT"]

    oid1 = engine.submit_order(
        Order(
            id=0,
            cl_ord_id="b1",
            symbol="BTC-USDT",
            side=Side.BUY,
            order_type=OrderType.LIMIT,
            qty_lots=inst.qty_to_lots("2.0000"),
            price_ticks=inst.price_to_ticks("50000.00"),
            tif=TimeInForce.GTC,
            ts_submitted=scheduler.current_time,
            session_id="S1",
            session_alias="maker",
            participant_id="p1",
        )
    )
    recorder.on_order_submitted(oid1)
    recorder.on_order_arrived(oid1)
    recorder.on_order_processing_start(oid1)
    await scheduler.run_until_idle()
    recorder.on_order_processing_end(oid1)
    recorder.on_report_sent(oid1)

    oid2 = engine.submit_order(
        Order(
            id=0,
            cl_ord_id="s1",
            symbol="BTC-USDT",
            side=Side.SELL,
            order_type=OrderType.LIMIT,
            qty_lots=inst.qty_to_lots("0.5000"),
            price_ticks=inst.price_to_ticks("50000.00"),
            tif=TimeInForce.GTC,
            ts_submitted=scheduler.current_time,
            session_id="S2",
            session_alias="taker",
            participant_id="p2",
        )
    )
    await scheduler.run_until_idle()

    # Zero flushes during matching!
    assert len(writer.flushes) == 0
    assert len(recorder.orderbook_buffer) == 2
    assert len(recorder.trades_buffer) == 1
    assert len(recorder.orders_buffer) == 3
    assert len(recorder.latency_buffer) >= 3

    first_ob = recorder.orderbook_buffer[0]["columns"]
    assert first_ob["bids"].dtype == np.float64
    assert first_ob["bids"].shape == (2, 1)
    assert first_ob["bids"][0, 0] == 50000.00
    assert first_ob["bids"][1, 0] == 2.0
    # Empty ask side uses valid (2, 0) float64 empty matrix
    assert first_ob["asks"].shape == (2, 0)

    # End session flushes once in batch and serializes cleanly via QuestDB ILP v2 Buffer
    counts = recorder.end_session()
    assert counts["orderbook"] == 2
    assert counts["trades"] == 1
    assert counts["orders"] == 3
    assert len(writer.flushes) == 1
    assert recorder.run_id is None
