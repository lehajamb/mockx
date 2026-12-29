"""Tests for FastAPI REST/WS endpoints and live QuickFIX 4.4 35=D/F/G wire exchange."""

from __future__ import annotations

from pathlib import Path
import queue
import socket
import time
from typing import Any, Dict, List

from fastapi.testclient import TestClient
import pytest
import quickfix as fix

from mockx.main import MockExchange
from mockx.models import Order, OrderType, Side, TimeInForce


def _free_tcp_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.mark.parametrize("symbols", [["MÜNICH-01"], ["Δ", "Σ"]])
def test_rest_only_venue_accepts_unicode_symbols_requiring_itch_aliases(symbols):
    ex = MockExchange({
        "symbols": symbols,
        "feeds": {"itch": {"enabled": False}, "glimpse": {"enabled": False}},
    })
    with TestClient(ex.app) as client:
        directory = client.get("/symbols").json()
        assert directory["symbols"] == symbols
        aliases = {directory["instruments"][sym]["itch_symbol"] for sym in symbols}
        assert len(aliases) == len(symbols)
        assert all(alias.isascii() and len(alias) == 8 for alias in aliases)


def test_rest_lifecycle_stats_and_websocket():
    config = {
        "exchange_name": "MockX-Test",
        "instruments": {
            "BTC-USDT": {"tick_size": "0.01", "lot_size": "0.0001"},
            "O:AAPL270319C00250000": {"tick_size": "0.01", "lot_size": "1"},
        },
        "scheduler": {"mode": "external", "rate": 1.0, "interval_ms": 10},
        "latency": {"network_ms": 10, "engine_ms": 5},
        "execution": {"partial_fill_prob": 0.0, "reject_prob": 0.0, "random_seed": 42},
        "fix": {"enabled": False},
        "feeds": {"itch": {"enabled": False}, "glimpse": {"enabled": False}},
        "questdb": {"enabled": False},
    }
    ex = MockExchange(config)

    with TestClient(ex.app) as client:
        assert client.get("/healthz").json() == {"status": "healthy"}
        assert client.get("/readyz").status_code == 200
        syms = client.get("/symbols").json()
        assert "BTC-USDT" in syms["symbols"]
        assert len(syms["instruments"]["O:AAPL270319C00250000"]["itch_symbol"]) == 8

        # Session start
        started = client.post("/api/v1/session/start", json={"run_id": "run-alpha"}).json()
        assert started["status"] == "session_started_and_reset"
        assert started["run_id"] == "run-alpha"
        assert started["run_generation"] == 1

        inst = ex.engine.instruments["BTC-USDT"]
        ex.engine.submit_order(
            Order(
                id=0,
                cl_ord_id="rest-b1",
                symbol="BTC-USDT",
                side=Side.BUY,
                order_type=OrderType.LIMIT,
                qty_lots=inst.qty_to_lots("1.2500"),
                price_ticks=inst.price_to_ticks("50000.05"),
                tif=TimeInForce.GTC,
                ts_submitted=ex.scheduler.current_time,
                session_id="S1",
                session_alias="strategy_bot",
                participant_id="p1",
            )
        )
        ex.engine.submit_order(
            Order(
                id=0,
                cl_ord_id="rest-a1",
                symbol="BTC-USDT",
                side=Side.SELL,
                order_type=OrderType.LIMIT,
                qty_lots=inst.qty_to_lots("0.5000"),
                price_ticks=inst.price_to_ticks("50000.05"),
                tif=TimeInForce.GTC,
                ts_submitted=ex.scheduler.current_time,
                session_id="S2",
                session_alias="taker",
                participant_id="p2",
            )
        )

        # Advance time via relative milliseconds
        adv = client.post("/admin/advance-time", json={"milliseconds": 20})
        assert adv.status_code == 200

        #Backward timestamp returns 400
        bad_adv = client.post("/admin/advance-time", json={"timestamp": "1970-01-01T00:00:00.005Z"})
        assert bad_adv.status_code == 400

        book = client.get("/book/BTC-USDT").json()
        assert book["bids"] == [
            {
                "price": "50000.05",
                "qty": "0.7500",
                "strategy_qty": "0.7500",
                "market_qty": "0.0000",
                "order_count": 1,
            }
        ]
        assert book["best_bid"] == "50000.05"

        # Working /stats endpoint (Defect #9 regression check)
        stats = client.get("/stats").json()
        assert stats["run_id"] == "run-alpha"
        assert stats["orders"] == 2
        assert stats["trades"] == 1
        assert stats["active_orders"] == 1

        # UI HTML render
        ui_resp = client.get("/ui/BTC-USDT")
        assert ui_resp.status_code == 200
        assert "BTC-USDT Order Book" in ui_resp.text

        # WebSocket initial market_data snapshot
        with client.websocket_connect("/ws/BTC-USDT") as ws:
            snap = ws.receive_json()
            assert snap["type"] == "market_data"
            assert snap["bids"][0]["price"] == "50000.05"

        # Session end works both with JSON body and empty body
        ended = client.post(
            "/api/v1/session/end", json={"expected_run_generation": started["run_generation"]}
        )
        assert ended.status_code == 200
        assert ended.json()["status"] == "session_ended_and_flushed"

        ended_empty = client.post("/api/v1/session/end")
        assert ended_empty.status_code == 200


class _TestInitiatorApp(fix.Application):
    def __init__(self) -> None:
        super().__init__()
        self.logged_on = False
        self.session_id: Any = None
        self.messages: "queue.Queue[Dict[int, str]]" = queue.Queue()

    def onCreate(self, sessionID: Any) -> None:
        self.session_id = fix.SessionID(
            sessionID.getBeginString().getValue(),
            sessionID.getSenderCompID().getValue(),
            sessionID.getTargetCompID().getValue(),
        )

    def onLogon(self, sessionID: Any) -> None:
        self.logged_on = True

    def onLogout(self, sessionID: Any) -> None:
        self.logged_on = False

    def toAdmin(self, message: Any, sessionID: Any) -> None:
        pass

    def fromAdmin(self, message: Any, sessionID: Any) -> None:
        pass

    def toApp(self, message: Any, sessionID: Any) -> None:
        pass

    def fromApp(self, message: Any, sessionID: Any) -> None:
        raw = message.toString()
        parsed: Dict[int, str] = {}
        for part in raw.split("\x01"):
            if "=" in part:
                k, v = part.split("=", 1)
                if k.isdigit():
                    parsed[int(k)] = v
        self.messages.put(parsed)


def test_quickfix_wire_35d_35g_35f_and_35_9(tmp_path: Path):
    port = _free_tcp_port()
    dict_path = (Path(__file__).resolve().parents[1] / "configs" / "FIX44.xml").as_posix()
    acc_store = (tmp_path / "acc_store").as_posix()
    acc_log = (tmp_path / "acc_log").as_posix()
    ini_store = (tmp_path / "ini_store").as_posix()
    ini_log = (tmp_path / "ini_log").as_posix()

    acceptor_cfg = tmp_path / "acceptor.cfg"
    acceptor_cfg.write_text(
        f"""[DEFAULT]
ConnectionType=acceptor
SenderCompID=MOCKX
SocketAcceptPort={port}
StartTime=00:00:00
EndTime=00:00:00
UseDataDictionary=Y
DataDictionary={dict_path}
FileStorePath={acc_store}
FileLogPath={acc_log}
HeartBtInt=30
ResetOnLogon=Y
ResetOnLogout=Y
ResetOnDisconnect=Y

[SESSION]
BeginString=FIX.4.4
TargetCompID=CLIENT1
""",
        encoding="utf-8",
    )

    initiator_cfg = tmp_path / "initiator.cfg"
    initiator_cfg.write_text(
        f"""[DEFAULT]
ConnectionType=initiator
SenderCompID=CLIENT1
TargetCompID=MOCKX
SocketConnectHost=127.0.0.1
SocketConnectPort={port}
StartTime=00:00:00
EndTime=00:00:00
HeartBtInt=30
ReconnectInterval=1
UseDataDictionary=Y
DataDictionary={dict_path}
FileStorePath={ini_store}
FileLogPath={ini_log}
ResetOnLogon=Y

[SESSION]
BeginString=FIX.4.4
""",
        encoding="utf-8",
    )

    config = {
        "exchange_name": "MockX-FIX",
        "instruments": {"BTC-USDT": {"tick_size": "0.01", "lot_size": "0.0001"}},
        "scheduler": {"mode": "external", "rate": 1.0, "interval_ms": 10},
        "latency": {"network_ms": 0, "engine_ms": 1},
        "execution": {"partial_fill_prob": 0.0, "reject_prob": 0.0, "random_seed": 42},
        "fix": {"enabled": True, "session_participants": {"CLIENT1": "desk1"}},
        "feeds": {"itch": {"enabled": False}, "glimpse": {"enabled": False}},
        "questdb": {"enabled": False},
    }
    ex = MockExchange(config, fix_cfg=str(acceptor_cfg))
    assert ex.fix_gateway is not None
    # Direct synchronous dispatch for TestClient + live QuickFIX socket test
    ex.fix_gateway.application.inbound_dispatcher = ex.fix_gateway.application.execute_inbound_command

    client_app = _TestInitiatorApp()
    settings = fix.SessionSettings(str(initiator_cfg))
    store = fix.FileStoreFactory(settings)
    logs = fix.FileLogFactory(settings)
    initiator = fix.SocketInitiator(client_app, store, settings, logs)

    ex.fix_gateway.start()
    initiator.start()
    try:
        deadline = time.monotonic() + 10.0
        while not client_app.logged_on and time.monotonic() < deadline:
            time.sleep(0.05)
        assert client_app.logged_on

        with TestClient(ex.app) as http:
            # 1. Send 35=D NewOrderSingle
            nos = fix.Message()
            nos.getHeader().setField(fix.MsgType("D"))
            nos.setField(fix.StringField(11, "fix-ord-1"))
            nos.setField(fix.StringField(55, "BTC-USDT"))
            nos.setField(fix.StringField(54, "1"))
            nos.setField(fix.StringField(38, "1.0000"))
            nos.setField(fix.StringField(40, "2"))
            nos.setField(fix.StringField(44, "50000.00"))
            nos.setField(fix.StringField(59, "1"))
            nos.setField(fix.StringField(60, "20260101-00:00:00.000"))
            fix.Session.sendToTarget(nos, client_app.session_id)

            time.sleep(0.1)
            http.post("/admin/advance-time", json={"milliseconds": 5})
            ack = client_app.messages.get(timeout=5.0)
            assert (ack[35], ack[11], ack[150], ack[39], ack[44]) == (
                "8",
                "fix-ord-1",
                "0",
                "0",
                "50000.00",
            )

            # 2. Send 35=G OrderCancelReplaceRequest
            rep = fix.Message()
            rep.getHeader().setField(fix.MsgType("G"))
            rep.setField(fix.StringField(11, "fix-ord-1r"))
            rep.setField(fix.StringField(41, "fix-ord-1"))
            rep.setField(fix.StringField(55, "BTC-USDT"))
            rep.setField(fix.StringField(54, "1"))
            rep.setField(fix.StringField(40, "2"))
            rep.setField(fix.StringField(38, "0.5000"))
            rep.setField(fix.StringField(44, "50000.00"))
            rep.setField(fix.StringField(60, "20260101-00:00:00.000"))
            fix.Session.sendToTarget(rep, client_app.session_id)

            time.sleep(0.1)
            http.post("/admin/advance-time", json={"milliseconds": 5})
            rep_ack = client_app.messages.get(timeout=5.0)
            assert (rep_ack[35], rep_ack[11], rep_ack[41], rep_ack[150], rep_ack[151]) == (
                "8",
                "fix-ord-1r",
                "fix-ord-1",
                "5",
                "0.5000",
            )

            # 3. Send 35=F OrderCancelRequest
            cxl = fix.Message()
            cxl.getHeader().setField(fix.MsgType("F"))
            cxl.setField(fix.StringField(11, "fix-cxl-1"))
            cxl.setField(fix.StringField(41, "fix-ord-1r"))
            cxl.setField(fix.StringField(55, "BTC-USDT"))
            cxl.setField(fix.StringField(54, "1"))
            cxl.setField(fix.StringField(38, "0.5000"))
            cxl.setField(fix.StringField(60, "20260101-00:00:00.000"))
            fix.Session.sendToTarget(cxl, client_app.session_id)

            time.sleep(0.1)
            http.post("/admin/advance-time", json={"milliseconds": 5})
            cxl_ack = client_app.messages.get(timeout=5.0)
            assert (cxl_ack[35], cxl_ack[11], cxl_ack[150], cxl_ack[39]) == (
                "8",
                "fix-cxl-1",
                "4",
                "4",
            )

            # 4. Duplicate cancel on already-cancelled order -> valid 35=9 OrderCancelReject
            cxl2 = fix.Message()
            cxl2.getHeader().setField(fix.MsgType("F"))
            cxl2.setField(fix.StringField(11, "fix-cxl-2"))
            cxl2.setField(fix.StringField(41, "fix-cxl-1"))
            cxl2.setField(fix.StringField(55, "BTC-USDT"))
            cxl2.setField(fix.StringField(54, "1"))
            cxl2.setField(fix.StringField(38, "0.5000"))
            cxl2.setField(fix.StringField(60, "20260101-00:00:00.000"))
            fix.Session.sendToTarget(cxl2, client_app.session_id)

            time.sleep(0.1)
            http.post("/admin/advance-time", json={"milliseconds": 5})
            rej = client_app.messages.get(timeout=5.0)
            assert (rej[35], rej[11], rej[39], rej[434], rej[102]) == (
                "9",
                "fix-cxl-2",
                "4",
                "1",
                "0",
            )
            assert rej[37].startswith("ORD")
    finally:
        initiator.stop()
        ex.fix_gateway.stop()
