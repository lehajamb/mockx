"""QuickFIX 4.4 acceptor gateway (zero metrics or QuestDB imports)."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import logging
from typing import Any, Callable, Dict, Optional

import quickfix as fix

from .engine import MatchingEngine
from .models import (
    ExecType, ExecutionReport, Instrument, Order, OrderCancelReject,
    OrderStatus, OrderType, Side, TimeInForce,
)

logger = logging.getLogger(__name__)

ORD_STATUS_MAP: Dict[OrderStatus, str] = {
    OrderStatus.PENDING_NEW: "A", OrderStatus.NEW: "0", OrderStatus.PARTIAL: "1",
    OrderStatus.FILLED: "2", OrderStatus.CANCELLED: "4", OrderStatus.REJECTED: "8",
}
SIDE_TO_FIX = {Side.BUY: "1", Side.SELL: "2"}
FIX_TO_SIDE = {"1": Side.BUY, "2": Side.SELL}
ORD_TYPE_TO_FIX = {OrderType.MARKET: "1", OrderType.LIMIT: "2"}
FIX_TO_ORD_TYPE = {"1": OrderType.MARKET, "2": OrderType.LIMIT}
TIF_TO_FIX = {TimeInForce.GTC: "1", TimeInForce.IOC: "3"}
FIX_TO_TIF = {"0": TimeInForce.GTC, "1": TimeInForce.GTC, "3": TimeInForce.IOC}


def _has_order_id(value: Optional[str]) -> bool:
    """Check for a nonblank ID without normalizing the client's identifier."""
    return bool(value and value.strip())


def _format_fix_utc(ts: datetime) -> str:
    utc = ts.astimezone(timezone.utc) if ts.tzinfo else ts.replace(tzinfo=timezone.utc)
    return utc.strftime("%Y%m%d-%H:%M:%S.%f")[:-3]


def _clone_session_id(session_id: Any) -> Any:
    return fix.SessionID(
        session_id.getBeginString().getValue(),
        session_id.getSenderCompID().getValue(),
        session_id.getTargetCompID().getValue(),
    )


class FIXApplication(fix.Application):
    """QuickFIX 4.4 application handling 35=D, 35=F, 35=G, and 35=V."""

    def __init__(
        self, engine: MatchingEngine, session_participants: Optional[Dict[str, str]] = None
    ) -> None:
        super().__init__()
        self.engine = engine
        self.session_participants: Dict[str, str] = dict(session_participants or {})
        self.sessions: Dict[str, Any] = {}
        self.loop: Optional[asyncio.AbstractEventLoop] = None
        self.inbound_dispatcher: Optional[Callable[[Dict[str, Any]], None]] = None

        self.on_fix_connection: Optional[Callable[[int], None]] = None
        self.on_fix_message: Optional[Callable[[str, str], None]] = None
        self.on_order_submitted: Optional[Callable[[int], None]] = None
        self.on_report_sent: Optional[Callable[[int], None]] = None

    def reset(self) -> None:
        logger.info("FIXApplication per-session state reset")

    def resolve_participant(self, session_key: str, session_alias: str) -> str:
        return (
            self.session_participants.get(session_key)
            or self.session_participants.get(session_alias)
            or session_alias
        )

    def onCreate(self, sessionID: Any) -> None:
        key = sessionID.toString()
        self.sessions[key] = _clone_session_id(sessionID)
        logger.info("FIX session created: %s", key)

    def onLogon(self, sessionID: Any) -> None:
        key = sessionID.toString()
        self.sessions[key] = _clone_session_id(sessionID)
        logger.info("FIX session logon: %s", key)
        if self.on_fix_connection is not None:
            self.on_fix_connection(1)

    def onLogout(self, sessionID: Any) -> None:
        logger.info("FIX session logout: %s", sessionID.toString())
        if self.on_fix_connection is not None:
            self.on_fix_connection(-1)

    def toAdmin(self, message: Any, sessionID: Any) -> None:
        pass

    def fromAdmin(self, message: Any, sessionID: Any) -> None:
        msg_type = self._header_field(message, fix.MsgType())
        if self.on_fix_message is not None and msg_type:
            self.on_fix_message(msg_type, "received")

    def toApp(self, message: Any, sessionID: Any) -> None:
        msg_type = self._header_field(message, fix.MsgType())
        if self.on_fix_message is not None and msg_type:
            self.on_fix_message(msg_type, "sent")

    def fromApp(self, message: Any, sessionID: Any) -> None:
        session_key = sessionID.toString()
        if session_key not in self.sessions:
            self.sessions[session_key] = _clone_session_id(sessionID)
        session_alias = sessionID.getTargetCompID().getValue()
        participant_id = self.resolve_participant(session_key, session_alias)
        msg_type = self._header_field(message, fix.MsgType())

        if self.on_fix_message is not None and msg_type:
            self.on_fix_message(msg_type, "received")

        if msg_type == fix.MsgType_NewOrderSingle:
            self._parse_new_order(message, session_key, session_alias, participant_id)
        elif msg_type == fix.MsgType_OrderCancelRequest:
            self._parse_cancel(message, session_key, session_alias, participant_id)
        elif msg_type == fix.MsgType_OrderCancelReplaceRequest:
            self._parse_replace(message, session_key, session_alias, participant_id)
        elif msg_type == fix.MsgType_MarketDataRequest:
            req_id = self._opt_field(message, 262) or "UNKNOWN"
            self.send_market_data_reject(session_key, req_id, "Market data served via ITCH/GLIMPSE and REST/WS")
        else:
            self.send_business_reject(session_key, msg_type)

    def _dispatch(self, command: Dict[str, Any]) -> None:
        if self.inbound_dispatcher is not None:
            self.inbound_dispatcher(command)
        elif self.loop is not None:
            self.loop.call_soon_threadsafe(self.execute_inbound_command, command)
        else:
            self.execute_inbound_command(command)

    def _parse_new_order(self, message: Any, session_key: str, session_alias: str, participant_id: str) -> None:
        cl_ord_id = self._opt_field(message, 11)
        symbol = self._opt_field(message, 55)
        side_raw = self._opt_field(message, 54) or "1"
        qty_raw = self._opt_field(message, 38) or "0"
        ord_type_raw = self._opt_field(message, 40) or "2"
        price_raw = self._opt_field(message, 44)
        tif_raw = self._opt_field(message, 59) or "1"
        try:
            if not _has_order_id(cl_ord_id):
                raise ValueError("Missing ClOrdID (11)")
            if not symbol:
                raise ValueError("UNKNOWN_SYMBOL: Missing Symbol (55)")
            inst = self.engine.instruments.get(symbol)
            if inst is None:
                raise ValueError(f"UNKNOWN_SYMBOL: Unknown symbol {symbol}")
            side, order_type, tif = FIX_TO_SIDE.get(side_raw), FIX_TO_ORD_TYPE.get(ord_type_raw), FIX_TO_TIF.get(tif_raw)
            if side is None or order_type is None or tif is None:
                raise ValueError("Invalid Side, OrdType, or TimeInForce")
            qty_lots = inst.qty_to_lots(qty_raw)
            price_ticks: Optional[int] = None
            if order_type == OrderType.LIMIT:
                if price_raw is None:
                    raise ValueError("Limit order requires Price (44)")
                price_ticks = inst.price_to_ticks(price_raw)
            self._dispatch({
                "action": "new", "session_id": session_key, "session_alias": session_alias,
                "participant_id": participant_id, "cl_ord_id": cl_ord_id, "symbol": symbol,
                "side": side, "order_type": order_type, "qty_lots": qty_lots,
                "price_ticks": price_ticks, "tif": tif,
            })
        except Exception as exc:
            self._dispatch({
                "action": "reject_new", "session_id": session_key, "session_alias": session_alias,
                "cl_ord_id": cl_ord_id, "text": str(exc),
                # Echo the submitted FIX values even when the engine has no matching enum.
                "fields": {
                    55: symbol, 48: self._opt_field(message, 48), 22: self._opt_field(message, 22),
                    54: side_raw, 40: ord_type_raw, 59: tif_raw, 38: qty_raw,
                },
            })

    def _parse_cancel(self, message: Any, session_key: str, session_alias: str, participant_id: str) -> None:
        cl_ord_id, orig_cl_ord_id = self._opt_field(message, 11), self._opt_field(message, 41)
        symbol, side_raw = self._opt_field(message, 55), self._opt_field(message, 54)
        try:
            if not _has_order_id(cl_ord_id) or not _has_order_id(orig_cl_ord_id):
                raise ValueError("Cancel requires ClOrdID (11) and OrigClOrdID (41)")
            side = FIX_TO_SIDE[side_raw] if side_raw is not None else None
            self._dispatch({
                "action": "cancel", "session_id": session_key, "session_alias": session_alias,
                "participant_id": participant_id, "cl_ord_id": cl_ord_id,
                "orig_cl_ord_id": orig_cl_ord_id, "symbol": symbol, "side": side,
            })
        except Exception as exc:
            self._dispatch({
                "action": "reject_cancel", "session_id": session_key, "session_alias": session_alias,
                "cl_ord_id": cl_ord_id, "orig_cl_ord_id": orig_cl_ord_id,
                "response_to": "1", "text": str(exc),
            })

    def _parse_replace(self, message: Any, session_key: str, session_alias: str, participant_id: str) -> None:
        cl_ord_id, orig_cl_ord_id = self._opt_field(message, 11), self._opt_field(message, 41)
        symbol = self._opt_field(message, 55) or ""
        side_raw, ord_type_raw = self._opt_field(message, 54) or "", self._opt_field(message, 40) or "2"
        qty_raw, price_raw = self._opt_field(message, 38), self._opt_field(message, 44)
        tif_raw = self._opt_field(message, 59) or "1"
        try:
            if not _has_order_id(cl_ord_id) or not _has_order_id(orig_cl_ord_id):
                raise ValueError("Replace requires ClOrdID (11) and OrigClOrdID (41)")
            inst = self.engine.instruments.get(symbol)
            if inst is None:
                raise ValueError(f"Unknown symbol {symbol!r}")
            side, order_type, tif = FIX_TO_SIDE.get(side_raw), FIX_TO_ORD_TYPE.get(ord_type_raw), FIX_TO_TIF.get(tif_raw)
            if side is None or order_type != OrderType.LIMIT or tif != TimeInForce.GTC:
                raise ValueError("Replace requires valid side, LIMIT OrdType, and GTC TimeInForce")
            if qty_raw is None or price_raw is None:
                raise ValueError("Replace requires OrderQty (38) and Price (44)")
            self._dispatch({
                "action": "replace", "session_id": session_key, "session_alias": session_alias,
                "participant_id": participant_id, "cl_ord_id": cl_ord_id, "orig_cl_ord_id": orig_cl_ord_id,
                "symbol": symbol, "side": side, "order_type": order_type,
                "qty_lots": inst.qty_to_lots(qty_raw), "price_ticks": inst.price_to_ticks(price_raw), "tif": tif,
            })
        except Exception as exc:
            self._dispatch({
                "action": "reject_cancel", "session_id": session_key, "session_alias": session_alias,
                "cl_ord_id": cl_ord_id, "orig_cl_ord_id": orig_cl_ord_id,
                "response_to": "2", "text": str(exc),
            })

    def execute_inbound_command(self, cmd: Dict[str, Any]) -> None:
        action = cmd["action"]
        if action == "new":
            order = Order(
                id=0, cl_ord_id=cmd["cl_ord_id"], symbol=cmd["symbol"], side=cmd["side"],
                order_type=cmd["order_type"], qty_lots=cmd["qty_lots"], price_ticks=cmd["price_ticks"],
                tif=cmd["tif"], ts_submitted=self.engine.scheduler.current_time,
                session_id=cmd["session_id"], session_alias=cmd["session_alias"],
                participant_id=cmd["participant_id"],
            )
            order_id = self.engine.submit_order(order)
            if self.on_order_submitted is not None:
                self.on_order_submitted(order_id)
        elif action == "cancel":
            self.engine.submit_cancel(
                session_id=cmd["session_id"], session_alias=cmd["session_alias"],
                participant_id=cmd["participant_id"], cl_ord_id=cmd["cl_ord_id"],
                orig_cl_ord_id=cmd["orig_cl_ord_id"], symbol=cmd["symbol"], side=cmd["side"],
            )
        elif action == "replace":
            self.engine.submit_replace(
                session_id=cmd["session_id"], session_alias=cmd["session_alias"],
                participant_id=cmd["participant_id"], cl_ord_id=cmd["cl_ord_id"],
                orig_cl_ord_id=cmd["orig_cl_ord_id"], symbol=cmd["symbol"], side=cmd["side"],
                order_type=cmd["order_type"], qty_lots=cmd["qty_lots"],
                price_ticks=cmd["price_ticks"], tif=cmd["tif"],
            )
        elif action in ("reject_new", "reject_cancel"):
            params = self.engine.exec_params
            self.engine.scheduler.schedule_command(
                "parse_reject", cmd, params.network_latency_ms, params.engine_latency_ms,
                session_alias=cmd["session_alias"],
            )

    def process_parse_reject(self, cmd: Dict[str, Any]) -> None:
        """Snapshot order state and assign execution IDs in command processing order."""
        now = self.engine.scheduler.current_time
        cl_ord_id = cmd["cl_ord_id"]
        duplicate = _has_order_id(cl_ord_id) and not self.engine.claim_cl_ord_id(
            cmd["session_id"], cl_ord_id
        )
        text = f"Duplicate ClOrdID: {cl_ord_id}" if duplicate else cmd["text"]
        if cmd["action"] == "reject_new":
            payload = {
                **cmd, "kind": "reject_new", "timestamp": now,
                "text": text, "reason": 6 if duplicate else (1 if text.startswith("UNKNOWN_SYMBOL") else 99),
                "exec_id": f"EX{self.engine.next_exec_seq:08d}",
            }
            self.engine.next_exec_seq += 1
        else:
            order_id = self.engine.cl_ord_index.get((cmd["session_id"], cmd["orig_cl_ord_id"]))
            order = self.engine.orders.get(order_id) if order_id is not None else None
            reject = OrderCancelReject(
                session_id=cmd["session_id"], session_alias=cmd["session_alias"],
                cl_ord_id=cl_ord_id or "UNKNOWN", orig_cl_ord_id=cmd["orig_cl_ord_id"] or "UNKNOWN",
                order_id=order_id, ord_status=order.status if order else OrderStatus.REJECTED,
                response_to="2" if cmd["response_to"] == "2" else "1",
                cxl_rej_reason=6 if duplicate else 99, text=text, timestamp=now,
            )
            payload = {"kind": "cancel_reject", "reject": reject}
        self.engine.scheduler.schedule_outbound(payload, self.engine.exec_params.network_latency_ms)

    def send_execution_report(self, report: ExecutionReport) -> None:
        session_obj = self.sessions.get(report.session_id)
        if session_obj is None:
            return
        inst: Optional[Instrument] = self.engine.instruments.get(report.symbol)
        msg = fix.Message()
        msg.getHeader().setField(fix.MsgType(fix.MsgType_ExecutionReport))

        for tag, val in (
            (37, f"ORD{report.order_id:08d}"), (11, report.cl_ord_id), (17, report.exec_id),
            (150, report.exec_type.value), (39, ORD_STATUS_MAP.get(report.ord_status, "8")),
            (55, report.symbol), (54, SIDE_TO_FIX[report.side]),
            (40, ORD_TYPE_TO_FIX[report.order_type]), (59, TIF_TO_FIX[report.tif]),
            (60, _format_fix_utc(report.timestamp)),
        ):
            msg.setField(fix.StringField(tag, val))
        if report.orig_cl_ord_id:
            msg.setField(fix.StringField(41, report.orig_cl_ord_id))

        if inst is not None:
            msg.setField(fix.StringField(38, inst.format_qty(report.order_qty_lots)))
            msg.setField(fix.StringField(151, inst.format_qty(report.leaves_qty_lots)))
            msg.setField(fix.StringField(14, inst.format_qty(report.cum_qty_lots)))
            msg.setField(fix.StringField(6, inst.format_avg_price(report.filled_notional_tick_lots, report.cum_qty_lots)))
            if report.order_price_ticks is not None:
                msg.setField(fix.StringField(44, inst.format_price(report.order_price_ticks)))
            if report.last_px_ticks is not None:
                msg.setField(fix.StringField(31, inst.format_price(report.last_px_ticks)))
            if report.last_qty_lots is not None:
                msg.setField(fix.StringField(32, inst.format_qty(report.last_qty_lots)))
        else:
            for tag in (38, 151, 14, 6):
                msg.setField(fix.StringField(tag, "0"))

        if report.trade_id is not None:
            msg.setField(fix.StringField(1003, f"TRD{report.trade_id:08d}"))
        if report.exec_type == ExecType.REJECTED:
            txt = report.text or ""
            code = 1 if txt.startswith("UNKNOWN_SYMBOL") else (6 if txt.startswith("DUPLICATE_CL_ORD_ID") else 99)
            msg.setField(fix.IntField(103, code))
        if report.text:
            msg.setField(fix.StringField(58, report.text))

        fix.Session.sendToTarget(msg, session_obj)
        if self.on_report_sent is not None and report.order_id > 0:
            self.on_report_sent(report.order_id)

    def send_parse_order_reject(self, cmd: Dict[str, Any]) -> None:
        session_obj = self.sessions.get(cmd["session_id"])
        if session_obj is None:
            return
        msg = fix.Message()
        msg.getHeader().setField(fix.MsgType(fix.MsgType_ExecutionReport))
        for tag, val in (
            (37, "NONE"), (11, cmd["cl_ord_id"] or "UNKNOWN"), (17, cmd["exec_id"]), (150, "8"), (39, "8"),
            (151, "0"), (14, "0"), (6, "0"),
            (58, cmd["text"]), (60, _format_fix_utc(cmd["timestamp"])),
        ):
            msg.setField(fix.StringField(tag, val))
        for tag, val in cmd["fields"].items():
            if val:
                msg.setField(fix.StringField(tag, val))
        msg.setField(fix.IntField(103, cmd["reason"]))
        fix.Session.sendToTarget(msg, session_obj)

    def send_cancel_reject(self, reject: OrderCancelReject) -> None:
        session_obj = self.sessions.get(reject.session_id)
        if session_obj is None:
            return
        msg = fix.Message()
        msg.getHeader().setField(fix.MsgType(fix.MsgType_OrderCancelReject))
        oid = f"ORD{reject.order_id:08d}" if reject.order_id is not None else "NONE"
        for tag, val in (
            (37, oid), (11, reject.cl_ord_id), (41, reject.orig_cl_ord_id),
            (39, ORD_STATUS_MAP.get(reject.ord_status, "8")), (434, reject.response_to),
            (58, reject.text), (60, _format_fix_utc(reject.timestamp)),
        ):
            msg.setField(fix.StringField(tag, val))
        msg.setField(fix.IntField(102, reject.cxl_rej_reason))
        fix.Session.sendToTarget(msg, session_obj)

    def send_market_data_reject(self, session_key: str, md_req_id: str, text: str) -> None:
        session_obj = self.sessions.get(session_key)
        if session_obj is None:
            return
        msg = fix.Message()
        msg.getHeader().setField(fix.MsgType(fix.MsgType_MarketDataRequestReject))
        for tag, val in ((262, md_req_id), (281, "0"), (58, text)):
            msg.setField(fix.StringField(tag, val))
        fix.Session.sendToTarget(msg, session_obj)

    def send_business_reject(self, session_key: str, ref_msg_type: str) -> None:
        session_obj = self.sessions.get(session_key)
        if session_obj is None:
            return
        msg = fix.Message()
        msg.getHeader().setField(fix.MsgType(fix.MsgType_BusinessMessageReject))
        msg.setField(fix.StringField(372, ref_msg_type))
        msg.setField(fix.IntField(380, 3))
        msg.setField(fix.StringField(58, f"Unsupported MsgType: {ref_msg_type}"))
        fix.Session.sendToTarget(msg, session_obj)

    @staticmethod
    def _header_field(message: Any, field_obj: Any) -> str:
        if message.getHeader().isSetField(field_obj):
            message.getHeader().getField(field_obj)
            return field_obj.getValue()
        return ""

    @staticmethod
    def _opt_field(message: Any, tag: int) -> Optional[str]:
        return message.getField(tag) if message.isSetField(tag) else None


class FIXGateway:
    """Manages QuickFIX 4.4 SocketAcceptor lifecycle."""

    def __init__(
        self, fix_cfg: str, engine: MatchingEngine, session_participants: Optional[Dict[str, str]] = None
    ) -> None:
        self.fix_cfg = fix_cfg
        self.application = FIXApplication(engine, session_participants=session_participants)
        self.fix_settings: Optional[Any] = None
        self.fix_store_factory: Optional[Any] = None
        self.fix_log_factory: Optional[Any] = None
        self.fix_acceptor: Optional[Any] = None

    def start(self) -> None:
        self.fix_settings = fix.SessionSettings(self.fix_cfg)
        self.fix_store_factory = fix.FileStoreFactory(self.fix_settings)
        self.fix_log_factory = fix.FileLogFactory(self.fix_settings)
        self.fix_acceptor = fix.SocketAcceptor(
            self.application, self.fix_store_factory, self.fix_settings, self.fix_log_factory
        )
        self.fix_acceptor.start()
        logger.info("FIX 4.4 SocketAcceptor started using %s", self.fix_cfg)

    def stop(self) -> None:
        if self.fix_acceptor is not None:
            self.fix_acceptor.stop()
            self.fix_acceptor = None
            logger.info("FIX 4.4 SocketAcceptor stopped")

    def process_outbound(self, data: Dict[str, Any]) -> None:
        kind = data.get("kind")
        if kind == "execution_report":
            self.application.send_execution_report(data["report"])
        elif kind == "reject_new":
            self.application.send_parse_order_reject(data)
        elif kind == "cancel_reject":
            self.application.send_cancel_reject(data["reject"])
