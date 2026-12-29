"""Exchange session boundaries and consistent client views."""

import asyncio
import struct
from datetime import timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from mockx.main import MockExchange
from mockx.models import Order, OrderType, Side, TimeInForce


def exchange(*, fix=False, itch=False):
    return MockExchange(
        {
            "instruments": {symbol: {"tick_size": "0.01", "lot_size": "1"} for symbol in ("X", "Y")},
            "scheduler": {"mode": "external"},
            "latency": {"network_ms": 0, "engine_ms": 1},
            "execution": {"random_seed": 42},
            "fix": {"enabled": fix},
            "feeds": {"itch": {"enabled": itch, "multicast_group": None}, "glimpse": {"enabled": False}},
        },
        fix_cfg=str(Path(__file__).resolve().parents[1] / "configs" / "fix.cfg") if fix else None,
    )


def submit(ex, cid, symbol="X", side=Side.BUY, ticks=10000):
    ex.engine.submit_order(Order(
        id=0, cl_ord_id=cid, symbol=symbol, side=side, order_type=OrderType.LIMIT,
        qty_lots=1, price_ticks=ticks, tif=TimeInForce.GTC, ts_submitted=ex.scheduler.current_time,
    ))


@pytest.mark.asyncio
async def test_queued_fix_command_cannot_enter_the_next_run():
    ex = exchange(fix=True)
    await ex.start_session("A")
    # Use the normal thread-to-loop dispatch, without starting a network acceptor.
    ex._loop = asyncio.get_running_loop()
    queue = ex._inbound_fix_queue = asyncio.Queue()
    ex.running = True
    bid = dict(action="new", session_id="S", session_alias="client", participant_id="maker",
               symbol="X", side=Side.BUY, qty_lots=1, price_ticks=10000,
               order_type=OrderType.LIMIT, tif=TimeInForce.GTC)
    ex.enqueue_fix_command(dict(bid, cl_ord_id="old"))
    await asyncio.sleep(0)
    assert queue.qsize() == 1
    await ex.start_session("B")
    ex.enqueue_fix_command(dict(bid, cl_ord_id="current"))
    await asyncio.sleep(0)
    worker = asyncio.create_task(ex._fix_queue_worker())
    try:
        await asyncio.wait_for(queue.join(), timeout=2)
        await ex.scheduler.run_until_idle()
        assert [o.cl_ord_id for o in ex.engine.books["X"].resting_orders()] == ["current"]
        assert [(r["symbols"]["run_id"], r["columns"]["cl_ord_id"]) for r in ex.recorder.orders_buffer] == [
            ("B", "current")
        ]
    finally:
        worker.cancel()
        await asyncio.gather(worker, return_exceptions=True)


def test_reset_clears_an_existing_websocket_even_when_only_another_symbol_updates():
    ex = exchange()
    with TestClient(ex.app) as client:
        client.post("/api/v1/session/start", json={"run_id": "A"}).raise_for_status()
        with client.websocket_connect("/ws/X") as ws:
            assert ws.receive_json()["bids"] == []
            submit(ex, "old")
            client.post("/admin/advance-time", json={"milliseconds": 1}).raise_for_status()
            old = ws.receive_json()
            assert old["sequence"] == 1 and old["bids"][0]["price"] == "100.00"

            client.post("/api/v1/session/start", json={"run_id": "B"}).raise_for_status()
            submit(ex, "other", symbol="Y")
            client.post("/admin/advance-time", json={"milliseconds": 1}).raise_for_status()
            fresh = client.get("/book/X").json()
            assert fresh["sequence"] == old["sequence"] and fresh["bids"] == []
            # A later X update also bounds the read if the reset notification is missing.
            submit(ex, "current", ticks=9900)
            client.post("/admin/advance-time", json={"milliseconds": 1}).raise_for_status()
            reset = ws.receive_json()
            assert reset["sequence"] == 0
            assert reset["bids"] == reset["asks"] == reset["trades"] == []
            current = ws.receive_json()
            assert current["sequence"] == 2 and current["bids"] == client.get("/book/X").json()["bids"]


@pytest.mark.asyncio
async def test_direct_session_rotation_closes_itch_at_the_old_clock(monkeypatch):
    ex = exchange(itch=True)
    packets = []
    monkeypatch.setattr(ex.feeds, "_send_packet", packets.append)
    await ex.start_session("A")
    submit(ex, "old")
    await ex.scheduler.run_until(ex.scheduler.current_time + timedelta(milliseconds=25))
    packets.clear()
    await ex.start_session("B")

    close, end, opening = packets
    assert struct.unpack_from(">10sQH", close) == (b"MX00000001", 7, 1)
    assert end[-2:] == b"\xff\xff"
    assert opening[:10] == b"MX00000002"
    # Mold header (20), message length (2), ITCH type/locate/tracking (5).
    assert close[22:23] == opening[22:23] == b"S"
    assert close[33:34] == b"C" and opening[33:34] == b"O"
    assert int.from_bytes(close[27:33], "big") == 25_000_000
    assert int.from_bytes(opening[27:33], "big") == 0
