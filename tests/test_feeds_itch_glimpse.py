"""End-to-end binary ITCH 5.0 (MoldUDP64) and GLIMPSE 5.0 (SoupBinTCP) recovery tests."""

from __future__ import annotations

import asyncio
from collections import defaultdict
import socket
import struct
from typing import Dict, List, Tuple

import pytest

from mockx.engine import MatchingEngine
from mockx.feeds import (
    FeedService,
    MOLD_EOS_COUNT,
    SOUP_END_SESSION,
    SOUP_LOGIN_ACCEPTED,
    SOUP_LOGIN_REJECTED,
    SOUP_LOGIN_REQUEST,
    SOUP_SEQUENCED_DATA,
    allocate_itch_stock_map,
    price_to_itch4,
    read_soup_packet,
    soup_packet,
)
from mockx.latency import EPOCH_UTC, LatencyScheduler
from mockx.models import (
    ExecutionParams,
    ExecType,
    Instrument,
    Order,
    OrderType,
    Side,
    TimeInForce,
)


class ITCHBookReconstructor:
    """Reference Nasdaq ITCH 5.0 / GLIMPSE 5.0 binary consumer for verification."""

    def __init__(self) -> None:
        self.locate_to_stock: Dict[int, bytes] = {}
        # order_ref_num -> (locate, side, shares, price4)
        self.orders: Dict[int, Tuple[int, str, int, int]] = {}
        self.expected_seq: int = 1

    def apply_itch_message(self, msg: bytes) -> int | None:
        mtype = msg[:1]
        if mtype == b"S":
            assert len(msg) == 12
        elif mtype == b"R":
            assert len(msg) == 39
            (locate, _) = struct.unpack(">HH", msg[1:5])
            stock = msg[11:19]
            self.locate_to_stock[locate] = stock
        elif mtype == b"H":
            assert len(msg) == 25
        elif mtype == b"A":
            assert len(msg) == 36
            (locate, _) = struct.unpack(">HH", msg[1:5])
            (ref,) = struct.unpack(">Q", msg[11:19])
            side = msg[19:20].decode("ascii")
            (shares,) = struct.unpack(">I", msg[20:24])
            (price4,) = struct.unpack(">I", msg[32:36])
            self.orders[ref] = (locate, side, shares, price4)
        elif mtype == b"E":
            assert len(msg) == 31
            (ref, exec_shares, _) = struct.unpack(">QIQ", msg[11:31])
            loc, side, shares, price4 = self.orders[ref]
            if shares - exec_shares <= 0:
                del self.orders[ref]
            else:
                self.orders[ref] = (loc, side, shares - exec_shares, price4)
        elif mtype == b"C":
            assert len(msg) == 36
            (ref, exec_shares, _) = struct.unpack(">QIQ", msg[11:31])
            loc, side, shares, price4 = self.orders[ref]
            if shares - exec_shares <= 0:
                del self.orders[ref]
            else:
                self.orders[ref] = (loc, side, shares - exec_shares, price4)
        elif mtype == b"X":
            assert len(msg) == 23
            (ref, cxl_shares) = struct.unpack(">QI", msg[11:23])
            loc, side, shares, price4 = self.orders[ref]
            if shares - cxl_shares <= 0:
                del self.orders[ref]
            else:
                self.orders[ref] = (loc, side, shares - cxl_shares, price4)
        elif mtype == b"D":
            assert len(msg) == 19
            (ref,) = struct.unpack(">Q", msg[11:19])
            self.orders.pop(ref, None)
        elif mtype == b"G":
            assert len(msg) == 21
            raw_seq = msg[1:21]
            # Verify GLIMPSE 5.0 left-space-padded 20-byte ASCII sequence field
            assert raw_seq.startswith(b" ")
            return int(raw_seq.decode("ascii").strip(" "))
        else:
            raise AssertionError(f"Unexpected ITCH/GLIMPSE message type: {mtype!r}")
        return None

    def apply_mold_packet(self, packet: bytes) -> None:
        assert len(packet) >= 20
        seq, count = struct.unpack(">QH", packet[10:20])
        if count in (0, 0xFFFF):
            return
        if seq < self.expected_seq:
            # Ignore packets strictly older than GLIMPSE snapshot cut
            offset = 20
            for idx in range(count):
                (mlen,) = struct.unpack(">H", packet[offset : offset + 2])
                offset += 2 + mlen
                msg_seq = seq + idx
                if msg_seq >= self.expected_seq:
                    self.apply_itch_message(packet[offset - mlen : offset])
                    self.expected_seq = msg_seq + 1
            return
        assert seq == self.expected_seq, f"Gap detected: got {seq}, expected {self.expected_seq}"
        offset = 20
        for _ in range(count):
            (mlen,) = struct.unpack(">H", packet[offset : offset + 2])
            offset += 2
            self.apply_itch_message(packet[offset : offset + mlen])
            offset += mlen
            self.expected_seq += 1

    def aggregated_levels(self, locate: int) -> Tuple[List[Tuple[int, int]], List[Tuple[int, int]]]:
        bids: Dict[int, int] = defaultdict(int)
        asks: Dict[int, int] = defaultdict(int)
        for loc, side, shares, price4 in self.orders.values():
            if loc != locate:
                continue
            if side == "B":
                bids[price4] += shares
            else:
                asks[price4] += shares
        sorted_bids = sorted(bids.items(), key=lambda kv: -kv[0])
        sorted_asks = sorted(asks.items(), key=lambda kv: kv[0])
        return sorted_bids, sorted_asks


def build_login_packet(
    username: str,
    password: str,
    session: str = "",
    seq: int = 1,
    hb_ms: int = 15000,
) -> bytes:
    payload = (
        username.encode("ascii").ljust(6, b" ")
        + password.encode("ascii").ljust(10, b" ")
        + session.encode("ascii").rjust(10, b" ")
        + str(seq).encode("ascii").rjust(20, b" ")
        + str(hb_ms).encode("ascii").rjust(5, b" ")
    )
    assert len(payload) == 51
    return soup_packet(SOUP_LOGIN_REQUEST, payload)


@pytest.mark.asyncio
@pytest.mark.parametrize("enabled", [False, True])
@pytest.mark.parametrize("price, lots", [("429496.73", 1), ("100", 2**32)])
async def test_itch_field_overflow_does_not_interrupt_matching(enabled, price, lots, monkeypatch):
    inst = Instrument.from_config("BTC-USDT", tick_size="0.01", lot_size="0.0001")
    scheduler = LatencyScheduler(mode="external")
    engine = MatchingEngine(
        ExecutionParams(network_latency_ms=2, engine_latency_ms=1, rand_seed=42),
        scheduler, {inst.symbol: inst},
    )
    feeds = FeedService(
        engine.instruments, itch_config={"enabled": enabled}, glimpse_config={"enabled": enabled}
    )
    packets, reports = [], []
    monkeypatch.setattr(feeds, "_send_packet", packets.append)
    engine.on_book_event = feeds.on_book_event
    scheduler.register_handler("outbound_report", lambda data: reports.append(data["report"]))
    feeds.begin_session(1, EPOCH_UTC)

    def submit(cid, side, qty):
        engine.submit_order(Order(
            id=0, cl_ord_id=cid, session_id=cid, session_alias=cid, participant_id=cid,
            symbol=inst.symbol, side=side, order_type=OrderType.LIMIT, tif=TimeInForce.GTC,
            qty_lots=qty, price_ticks=inst.price_to_ticks(price), ts_submitted=scheduler.current_time,
        ))

    submit("maker", Side.BUY, lots)
    await scheduler.run_until_idle()
    assert [r.exec_type for r in reports] == [ExecType.NEW]
    assert reports[0].leaves_qty_lots == lots
    assert not feeds.session_active
    if enabled:
        assert struct.unpack(">H", packets[-1][18:20])[0] == MOLD_EOS_COUNT
    else:
        assert not packets

    submit("taker", Side.SELL, 1)
    await scheduler.run_until_idle()
    assert [(r.cl_ord_id, r.last_qty_lots) for r in reports[1:]] == [("maker", 1), ("taker", 1)]
    feeds.begin_session(2, scheduler.current_time)
    assert feeds.session_active == enabled


@pytest.mark.asyncio
@pytest.mark.parametrize("rotate", [True, False])
async def test_glimpse_rejects_session_that_changed_while_waiting_for_snapshot(rotate):
    waiting, resume = asyncio.Event(), asyncio.Event()

    async def snapshot_provider():
        waiting.set()
        await resume.wait()
        return feeds.build_glimpse_cut({}, EPOCH_UTC)

    feeds = FeedService(
        {}, itch_config={"enabled": False}, glimpse_config={"host": "127.0.0.1", "port": 0},
        snapshot_provider=snapshot_provider,
    )
    await feeds.start_listeners()
    feeds.begin_session(1, EPOCH_UTC)
    try:
        reader, writer = await asyncio.open_connection("127.0.0.1", feeds.glimpse_port)
        try:
            writer.write(build_login_packet("glimps", "glimpsepw", session=feeds.session_name))
            await writer.drain()
            await asyncio.wait_for(waiting.wait(), timeout=2)
            if rotate:
                feeds.begin_session(2, EPOCH_UTC)
            else:
                feeds.end_session(EPOCH_UTC)
            resume.set()
            assert await asyncio.wait_for(read_soup_packet(reader), timeout=2) == (SOUP_LOGIN_REJECTED, b"S")
        finally:
            writer.close()
            await writer.wait_closed()
    finally:
        await feeds.stop_listeners()


def test_itch_does_not_round_a_high_precision_price_onto_its_grid():
    inst = Instrument.from_config("X", tick_size="0." + "3" * 28)
    # Nine ticks are strictly less than 3.0000, even though Decimal may round them up.
    with pytest.raises(ValueError, match="ITCH Price"):
        price_to_itch4(9, inst.tick_size)


def test_itch_aliases_remain_unique_when_one_option_prefix_is_full():
    options = [f"O:AAPL270319C{n:08d}" for n in range(4097)]
    symbols = ["#0000001", *options]
    locates, stocks = allocate_itch_stock_map(symbols)
    assert locates[options[-1]] == len(symbols)
    assert stocks["#0000001"] == b"#0000001"
    assert stocks[options[0]] == b"O:AA#C37"
    assert stocks[options[-2]] == b"O:AA#CCC"
    assert len(set(stocks.values())) == len(symbols)
    assert all(len(stock) == 8 for stock in stocks.values())
    assert allocate_itch_stock_map(symbols) == (locates, stocks)


@pytest.mark.asyncio
async def test_itch_option_ticker_aliasing_and_glimpse_packet_drop_recovery():
    udp_recv = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    udp_recv.bind(("127.0.0.1", 0))
    udp_recv.setblocking(False)
    udp_port = udp_recv.getsockname()[1]

    instruments = {
        "BTC-USDT": Instrument.from_config("BTC-USDT", tick_size="0.01", lot_size="0.0001"),
        "O:AAPL270319C00250000": Instrument.from_config(
            "O:AAPL270319C00250000", tick_size="0.01", lot_size="1"
        ),
        "O:AAPL270319P00250000": Instrument.from_config(
            "O:AAPL270319P00250000", tick_size="0.01", lot_size="1"
        ),
    }
    scheduler = LatencyScheduler(mode="external")
    engine = MatchingEngine(
        ExecutionParams(network_latency_ms=0, engine_latency_ms=1), scheduler, instruments
    )

    async def snapshot_provider():
        return feeds.build_glimpse_cut(engine.books, scheduler.current_time)

    feeds = FeedService(
        instruments,
        itch_config={
            "enabled": True,
            "multicast_group": None,
            "unicast_targets": [f"127.0.0.1:{udp_port}"],
        },
        glimpse_config={
            "enabled": True,
            "host": "127.0.0.1",
            "port": 0,
            "credentials": {"glimps": "glimpsepw"},
        },
        snapshot_provider=snapshot_provider,
    )
    engine.on_book_event = feeds.on_book_event

    # Verify >8-char option tickers got distinct 8-byte ASCII Stock aliases
    directory = feeds.instrument_directory()
    assert len(directory["O:AAPL270319C00250000"]["itch_symbol"]) == 8
    assert (
        directory["O:AAPL270319C00250000"]["itch_symbol"]
        != directory["O:AAPL270319P00250000"]["itch_symbol"]
    )

    await feeds.start_listeners()
    try:
        feeds.begin_session(1, EPOCH_UTC)

        btc = instruments["BTC-USDT"]
        opt = instruments["O:AAPL270319C00250000"]

        def submit(inst: Instrument, cid: str, side: Side, qty: str, px: str) -> None:
            engine.submit_order(
                Order(
                    id=0,
                    cl_ord_id=cid,
                    symbol=inst.symbol,
                    side=side,
                    order_type=OrderType.LIMIT,
                    qty_lots=inst.qty_to_lots(qty),
                    price_ticks=inst.price_to_ticks(px),
                    tif=TimeInForce.GTC,
                    ts_submitted=scheduler.current_time,
                    session_id="S1",
                    session_alias="mm",
                    participant_id=f"p-{cid}",
                )
            )

        submit(btc, "b1", Side.BUY, "1.5000", "50000.00")
        submit(btc, "b2", Side.BUY, "0.5000", "49990.00")
        submit(btc, "a1", Side.SELL, "2.0000", "50010.00")
        submit(opt, "opt-b1", Side.BUY, "10", "12.35")
        submit(opt, "opt-a1", Side.SELL, "8", "12.50")
        await scheduler.run_until_idle()

        # Exercise 35=G replace (qty decrease -> ITCH X) and partial trade (-> ITCH E)
        engine.submit_replace(
            session_id="S1",
            session_alias="mm",
            participant_id="p-b1",
            cl_ord_id="b1-r1",
            orig_cl_ord_id="b1",
            symbol="BTC-USDT",
            side=Side.BUY,
            order_type=OrderType.LIMIT,
            qty_lots=btc.qty_to_lots("1.0000"),
            price_ticks=btc.price_to_ticks("50000.00"),
        )
        submit(btc, "cross-buy", Side.BUY, "0.7500", "50010.00")
        await scheduler.run_until_idle()

        # Drain all UDP packets sent so far and confirm direct ITCH consumer parity
        captured: list[bytes] = []
        while True:
            try:
                data, _ = udp_recv.recvfrom(4096)
                captured.append(data)
            except BlockingIOError:
                break

        live_consumer = ITCHBookReconstructor()
        for pkt in captured:
            live_consumer.apply_mold_packet(pkt)

        # Bad credentials on GLIMPSE must receive Soup LoginRejected ('J', 'A')
        bad_r, bad_w = await asyncio.open_connection("127.0.0.1", feeds.glimpse_port)
        bad_w.write(build_login_packet("glimps", "wrongpw"))
        await bad_w.drain()
        rej_type, rej_payload = await read_soup_packet(bad_r)
        assert rej_type == SOUP_LOGIN_REJECTED and rej_payload == b"A"
        bad_w.close()
        await bad_w.wait_closed()

        # Simulate packet loss by starting a brand-new consumer via GLIMPSE 5.0 recovery spin
        recovered = ITCHBookReconstructor()
        reader, writer = await asyncio.open_connection("127.0.0.1", feeds.glimpse_port)
        writer.write(build_login_packet("glimps", "glimpsepw"))
        await writer.drain()

        ptype, pload = await read_soup_packet(reader)
        assert ptype == SOUP_LOGIN_ACCEPTED
        assert len(pload) == 30

        glimpse_next_seq = None
        while True:
            ptype, pload = await read_soup_packet(reader)
            if ptype == SOUP_SEQUENCED_DATA:
                seq_val = recovered.apply_itch_message(pload)
                if seq_val is not None:
                    glimpse_next_seq = seq_val
            elif ptype == SOUP_END_SESSION:
                break
        writer.close()
        await writer.wait_closed()

        assert glimpse_next_seq == feeds.next_sequence
        recovered.expected_seq = glimpse_next_seq

        # Now apply post-cut live activity (cancel + price-move replace + option fill)
        engine.submit_cancel(
            session_id="S1",
            session_alias="mm",
            participant_id="p-b2",
            cl_ord_id="b2-cxl",
            orig_cl_ord_id="b2",
        )
        submit(opt, "opt-sweep", Side.BUY, "3", "12.50")
        await scheduler.run_until_idle()

        while True:
            try:
                pkt, _ = udp_recv.recvfrom(4096)
                live_consumer.apply_mold_packet(pkt)
                recovered.apply_mold_packet(pkt)
            except BlockingIOError:
                break

        # Verify both live ITCH and GLIMPSE-recovered consumers match MatchingEngine 100%
        for sym, inst in instruments.items():
            loc = feeds.codec.locates[sym]
            book = engine.books[sym]
            exp_bids = [
                (int(inst.ticks_to_decimal(l.price_ticks) * 10_000), l.qty_lots)
                for l in book.iter_bids()
            ]
            exp_asks = [
                (int(inst.ticks_to_decimal(l.price_ticks) * 10_000), l.qty_lots)
                for l in book.iter_asks()
            ]
            assert live_consumer.aggregated_levels(loc) == (exp_bids, exp_asks)
            assert recovered.aggregated_levels(loc) == (exp_bids, exp_asks)
    finally:
        await feeds.stop_listeners()
        udp_recv.close()
