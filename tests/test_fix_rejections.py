from datetime import timedelta
from pathlib import Path

import pytest
import quickfix as fix

from mockx.main import MockExchange


@pytest.fixture
def venue(monkeypatch):
    exchange = MockExchange(
        {
            "instruments": {symbol: {"tick_size": "0.01", "lot_size": "1"} for symbol in ("X", "UNKNOWN")},
            "scheduler": {"mode": "external"},
            "latency": {"network_ms": 20, "engine_ms": 5, "session_delays": {"CLIENT1": 3}},
            "fix": {"enabled": True},
            "feeds": {"itch": {"enabled": False}, "glimpse": {"enabled": False}},
        },
        fix_cfg=str(Path(__file__).resolve().parents[1] / "configs" / "fix.cfg"),
    )
    app = exchange.fix_gateway.application
    sent = []
    monkeypatch.setattr(fix.Session, "sendToTarget", lambda msg, sid: sent.append(msg))

    def submit(kind, cl_ord_id, *, orig=None, side="1", price="100.00", client="CLIENT1", overrides=None):
        msg = fix.Message()
        msg.getHeader().setField(fix.MsgType(kind))
        fields = {11: cl_ord_id, 55: "X", 54: side}
        if kind != "H":
            fields.update({38: "1", 60: "20260101-00:00:00.000"})
        if kind in ("D", "G"):
            fields.update({40: "2", 44: price, 59: "1"})
        if orig:
            fields[41] = orig
        fields.update(overrides or {})
        for tag, value in fields.items():
            if value is not None:
                msg.setField(fix.StringField(tag, value))
        app.fromApp(msg, fix.SessionID("FIX.4.4", "MOCKX", client))

    return exchange, submit, sent


async def test_missing_symbol_cannot_trade_on_the_literal_unknown_instrument(venue):
    exchange, submit, sent = venue
    submit("D", "P", side="2", client="CLIENT2", overrides={55: "UNKNOWN"})
    await exchange.scheduler.run_until_idle()
    assert sent[0].getField(39) == "0"

    # SecurityID and SecurityIDSource identify X, but Symbol is absent.
    submit("D", "A", overrides={55: None, 48: "X", 22: "8"})
    await exchange.scheduler.run_until_idle()
    assert exchange.recorder.get_trades_total() == 0
    assert exchange.engine.books["UNKNOWN"].resting_lots(1) == 1
    assert len(sent) == 2
    assert (sent[1].getField(39), sent[1].getField(103)) == ("8", "1")
    assert not sent[1].isSetField(55)
    assert (sent[1].getField(48), sent[1].getField(22)) == ("X", "8")


@pytest.mark.parametrize("kind", ["D", "F", "G"])
async def test_parse_reject_claims_id_before_next_new_in_same_session(venue, kind):
    exchange, submit, sent = venue
    submit("D", "A")
    if kind == "D":
        submit(kind, "B", price="100.005")
    elif kind == "F":
        submit(kind, "B", orig="A", side="5")
    else:
        submit(kind, "B", orig="A", side="2", price="100.005")
    submit("D", "B")
    await exchange.scheduler.run_until_idle()

    ack, rejected, duplicate = sent
    assert ack.getField(39) == "0"
    assert rejected.getField(103 if kind == "D" else 102) == "99"
    assert duplicate.getField(39) == "8"
    assert duplicate.getField(103) == "6"
    assert exchange.engine.market_data_sequence == 1


@pytest.mark.parametrize("retry, response_to", [("G", "2"), ("F", "1")])
async def test_blank_request_id_cannot_cross_or_cancel_after_rejected_replace(venue, retry, response_to):
    exchange, submit, sent = venue
    submit("D", "P", side="2", price="101.00", client="CLIENT2")
    submit("D", "A", price="100.00")
    submit("G", " ", orig="A", price="100.005")
    submit(retry, " ", orig="A", price="101.00")
    await exchange.scheduler.run_until_idle()

    assert exchange.recorder.get_trades_total() == 0
    assert exchange.engine.market_data_sequence == 2
    offer, bid, first, second = sent
    assert [m.getField(11) for m in (offer, bid)] == ["P", "A"]
    for msg, response in ((first, "2"), (second, response_to)):
        assert msg.getHeader().getField(35) == "9"
        assert msg.getField(434) == response
        assert msg.getField(102) == "99"
        assert msg.getField(37) == bid.getField(37)
        assert msg.getField(39) == "0"
        assert "ClOrdID" in msg.getField(58)


async def test_padded_request_id_is_distinct_and_reserved_on_parse_reject(venue):
    exchange, submit, sent = venue
    submit("D", "A")
    submit("G", " B ", orig="A", price="100.005")
    submit("F", " B ", orig="A")
    submit("G", "B", orig="A", price="99.00")
    await exchange.scheduler.run_until_idle()

    _, first, duplicate, replaced = sent
    assert (first.getField(11), first.getField(102)) == (" B ", "99")
    assert (duplicate.getField(11), duplicate.getField(102)) == (" B ", "6")
    assert (replaced.getField(11), replaced.getField(150)) == ("B", "5")


@pytest.mark.parametrize("kind", ["F", "G"])
async def test_blank_orig_id_reject_still_reserves_request_id(venue, kind):
    exchange, submit, sent = venue
    submit(kind, "B", orig=" ")
    submit("D", "B")
    await exchange.scheduler.run_until_idle()

    rejected, duplicate = sent
    assert rejected.getField(102) == "99"
    assert "OrigClOrdID" in rejected.getField(58)
    assert duplicate.getField(103) == "6"
    assert exchange.engine.market_data_sequence == 0


async def test_parse_reject_claims_only_real_ids_in_processing_order(venue):
    exchange, submit, sent = venue
    submit("D", "A")
    submit("G", "A", orig="A", price="100.005")
    submit("D", None)
    submit("D", "UNKNOWN")
    await exchange.scheduler.run_until_idle()

    first, duplicate, missing, literal = sent
    assert first.getField(39) == "0"
    assert duplicate.getField(102) == "6"
    assert missing.getField(39) == "8"
    assert literal.getField(39) == "0"


@pytest.mark.parametrize("fields", [{54: "5"}, {40: "4", 99: "99.99"}, {59: "4"}])
async def test_rejected_new_echoes_unsupported_fix_attributes(venue, fields):
    exchange, submit, sent = venue
    submit("D", "A", overrides=fields)
    await exchange.scheduler.run_until_idle()

    (reject,) = sent
    assert reject.getField(39) == "8"
    assert [reject.getField(tag) for tag in (54, 40, 59)] == [
        fields.get(54, "1"), fields.get(40, "2"), fields.get(59, "1")
    ]


async def test_parse_rejects_keep_fifo_latency_and_target_state_at_processing(venue):
    exchange, submit, sent = venue
    scheduler = exchange.scheduler
    start = scheduler.current_time
    submit("D", "A")
    submit("G", "replace", orig="A", price="100.005")
    submit("F", "cancel", orig="A", side="5")
    submit("D", "bad", price="100.005")
    submit("F", "close", orig="A")

    # Arrival at 13ms, processing at 18ms, outbound delivery at 28ms.
    await scheduler.run_until(start + timedelta(milliseconds=27))
    assert not sent
    await scheduler.run_until(start + timedelta(milliseconds=28))
    assert [m.getField(11) for m in sent] == ["A", "replace", "cancel", "bad", "close"]
    assert [m.getField(39) for m in sent] == ["0", "0", "0", "8", "4"]
    assert [m.getField(434) for m in sent[1:3]] == ["2", "1"]
    assert all(m.getField(37) == "ORD00000001" for m in sent[1:3])
    assert [sent[i].getField(17) for i in (0, 3, 4)] == ["EX00000001", "EX00000002", "EX00000003"]
    assert all(m.getField(60).endswith(".018") for m in sent)


async def test_reset_discards_in_flight_parse_reject(venue):
    exchange, submit, sent = venue
    await exchange.start_session("first")
    submit("D", "bad", price="100.005")
    scheduler = exchange.scheduler
    await scheduler.run_until(scheduler.current_time + timedelta(milliseconds=18))
    assert not sent and scheduler.get_pending_count() == 1
    await exchange.start_session("second")
    await scheduler.run_until_idle()
    assert not sent


def test_unsupported_request_reject_identifies_message_type(venue):
    _, submit, sent = venue
    submit("H", "A")
    (reply,) = sent
    assert reply.getHeader().getField(35) == "j"
    assert reply.getField(380) == "3"
    assert reply.isSetField(372) and reply.getField(372) == "H"


async def test_literal_unknown_is_a_valid_client_order_id(venue):
    exchange, submit, sent = venue
    submit("D", "UNKNOWN")
    await exchange.scheduler.run_until_idle()
    (reply,) = sent
    assert (reply.getField(11), reply.getField(39)) == ("UNKNOWN", "0")
    assert exchange.engine.books["X"].is_resting(1)

    # A missing OrigClOrdID must not accidentally resolve to that live order.
    sent.clear()
    submit("F", "missing")
    await exchange.scheduler.run_until_idle()
    (reject,) = sent
    assert (reject.getField(37), reject.getField(39)) == ("NONE", "8")


@pytest.mark.parametrize("pending", [True, False], ids=["pending", "resting"])
async def test_internal_cancel_skips_ids_reserved_by_parse_rejects(venue, pending):
    exchange, submit, sent = venue
    reserved = ("cxl-A-1", "cxl-A-2")
    for request_id in reserved:
        submit("D", request_id, price="100.005")
    await exchange.scheduler.run_until_idle()
    assert [msg.getField(103) for msg in sent] == ["99", "99"]

    sent.clear()
    submit("D", "A")
    if not pending:
        await exchange.scheduler.run_until_idle()
    exchange.engine.cancel_order(1)
    await exchange.scheduler.run_until_idle()

    assert [msg.getField(39) for msg in sent] == (["4"] if pending else ["0", "4"])
    cancel_id = sent[-1].getField(11)
    assert cancel_id not in reserved and sent[-1].getField(41) == "A"
    assert exchange.engine.books["X"].best_bid_ticks() is None
    assert exchange.engine.market_data_sequence == (0 if pending else 2)

    # Both the earlier rejected IDs and the generated cancel ID remain claimed.
    sent.clear()
    for request_id in (*reserved, cancel_id):
        submit("D", request_id)
    await exchange.scheduler.run_until_idle()
    assert [msg.getField(103) for msg in sent] == ["6", "6", "6"]
