"""Passive ITCH 5.0 (MoldUDP64) and GLIMPSE 5.0 (SoupBinTCP 4.1) market data feeds."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
import hashlib
import hmac
import logging
import socket
import struct
from typing import Any, Awaitable, Callable, Dict, Iterable, List, Optional, Tuple

from .models import BookAction, BookEvent, Instrument, OrderBook, Side

logger = logging.getLogger(__name__)

MSG_SYSTEM_EVENT, MSG_STOCK_DIRECTORY, MSG_STOCK_TRADING_ACTION = b"S", b"R", b"H"
MSG_ADD_ORDER, MSG_ORDER_EXECUTED, MSG_ORDER_EXECUTED_PRICE = b"A", b"E", b"C"
MSG_ORDER_CANCEL, MSG_ORDER_DELETE, MSG_END_OF_SNAPSHOT = b"X", b"D", b"G"

SOUP_DEBUG, SOUP_LOGIN_ACCEPTED, SOUP_LOGIN_REJECTED = b"+", b"A", b"J"
SOUP_SEQUENCED_DATA, SOUP_SERVER_HEARTBEAT, SOUP_END_SESSION = b"S", b"H", b"Z"
SOUP_LOGIN_REQUEST, SOUP_CLIENT_HEARTBEAT, SOUP_LOGOUT_REQUEST = b"L", b"R", b"O"

MOLD_HEADER_SIZE = 20
MOLD_EOS_COUNT = 0xFFFF


def nanos_since_midnight(ts: datetime) -> int:
    utc = ts.astimezone(timezone.utc) if ts.tzinfo else ts.replace(tzinfo=timezone.utc)
    midnight = utc.replace(hour=0, minute=0, second=0, microsecond=0)
    delta = utc - midnight
    return (delta.days * 86400 + delta.seconds) * 1_000_000_000 + delta.microseconds * 1000


def pack_itch_ts(ts: datetime) -> bytes:
    return (nanos_since_midnight(ts) & 0xFFFFFFFFFFFF).to_bytes(6, "big")


def price_to_itch4(price_ticks: int, tick_size: Decimal) -> int:
    numerator, denominator = tick_size.as_integer_ratio()
    value, remainder = divmod(price_ticks * numerator * 10_000, denominator)
    if remainder or not (0 <= value <= 0xFFFFFFFF):
        raise ValueError(f"{price_ticks} ticks of size {tick_size} cannot be encoded as ITCH Price(4)")
    return value


def allocate_itch_stock_map(symbols: Iterable[str]) -> Tuple[Dict[str, int], Dict[str, bytes]]:
    """Assign 1-based stock_locate codes and unique 8-byte ASCII Stock identifiers."""
    locates: Dict[str, int] = {}
    stocks: Dict[str, bytes] = {}
    used: set[bytes] = set()
    saturated: set[str] = set()
    overflow = (f"#{i:07X}".encode("ascii") for i in range(1, 16**7))
    for idx, symbol in enumerate(symbols, start=1):
        locates[symbol] = idx
        raw = symbol.encode("ascii", errors="replace")
        if len(raw) <= 8:
            candidate = raw.ljust(8, b" ")
            if candidate not in used:
                used.add(candidate)
                stocks[symbol] = candidate
                continue
        prefix = raw[:4].decode("ascii", errors="ignore").ljust(4, "_")
        # Preserve ordinary aliases. A prefix has only 4096 possible hex suffixes.
        attempts = 0 if prefix in saturated else 16 * 4096
        for salt in range(attempts):
            digest = hashlib.sha1(f"{symbol}:{salt}".encode("ascii")).hexdigest().upper()
            alias = f"{prefix}#{digest[:3]}".encode("ascii")
            if alias not in used:
                break
        else:
            saturated.add(prefix)
            alias = next(code for code in overflow if code not in used)
        used.add(alias)
        stocks[symbol] = alias
    return locates, stocks


def soup_packet(packet_type: bytes, payload: bytes = b"") -> bytes:
    return struct.pack(">H", 1 + len(payload)) + packet_type + payload


async def read_soup_packet(reader: asyncio.StreamReader) -> Tuple[bytes, bytes]:
    (length,) = struct.unpack(">H", await reader.readexactly(2))
    if length < 1:
        raise ValueError("Invalid SoupBinTCP packet length 0")
    body = await reader.readexactly(length)
    return body[:1], body[1:]


@dataclass(frozen=True, slots=True)
class GlimpseOrderView:
    symbol: str
    order_ref_num: int
    side: Side
    qty_lots: int
    price_ticks: int


@dataclass(frozen=True, slots=True)
class GlimpseCut:
    session_name: str
    timestamp: datetime
    next_itch_sequence: int
    orders: Tuple[GlimpseOrderView, ...]


class ITCHCodec:
    """Stateless Nasdaq TotalView-ITCH 5.0 / GLIMPSE 5.0 binary encoder."""

    def __init__(self, instruments: Dict[str, Instrument]) -> None:
        self.instruments = dict(instruments)
        self.locates, self.stocks = allocate_itch_stock_map(self.instruments.keys())

    @property
    def ordered_symbols(self) -> Tuple[str, ...]:
        return tuple(sym for sym, _ in sorted(self.locates.items(), key=lambda kv: kv[1]))

    def system_event(self, code: bytes, ts: datetime, tracking: int = 0) -> bytes:
        return MSG_SYSTEM_EVENT + struct.pack(">HH", 0, tracking & 0xFFFF) + pack_itch_ts(ts) + code[:1]

    def stock_directory(self, symbol: str, ts: datetime, tracking: int = 0) -> bytes:
        return (
            MSG_STOCK_DIRECTORY
            + struct.pack(">HH", self.locates[symbol], tracking & 0xFFFF)
            + pack_itch_ts(ts)
            + self.stocks[symbol]
            + b"  "
            + struct.pack(">I", 1)
            + b"NC  P N N"
            + struct.pack(">I", 0)
            + b"N"
        )

    def stock_trading_action(self, symbol: str, state: bytes, ts: datetime, tracking: int = 0) -> bytes:
        return (
            MSG_STOCK_TRADING_ACTION
            + struct.pack(">HH", self.locates[symbol], tracking & 0xFFFF)
            + pack_itch_ts(ts)
            + self.stocks[symbol]
            + state[:1]
            + b"     "
        )

    def add_order(
        self, symbol: str, ref: int, side: Side, qty_lots: int, price_ticks: int, ts: datetime, tracking: int = 0
    ) -> bytes:
        price4 = price_to_itch4(price_ticks, self.instruments[symbol].tick_size)
        return (
            MSG_ADD_ORDER
            + struct.pack(">HH", self.locates[symbol], tracking & 0xFFFF)
            + pack_itch_ts(ts)
            + struct.pack(">Q", ref)
            + (b"B" if side == Side.BUY else b"S")
            + struct.pack(">I", qty_lots)
            + self.stocks[symbol]
            + struct.pack(">I", price4)
        )

    def order_executed(
        self, symbol: str, ref: int, exec_lots: int, match_num: int, ts: datetime, tracking: int = 0
    ) -> bytes:
        return (
            MSG_ORDER_EXECUTED
            + struct.pack(">HH", self.locates[symbol], tracking & 0xFFFF)
            + pack_itch_ts(ts)
            + struct.pack(">QIQ", ref, exec_lots, match_num)
        )

    def order_executed_with_price(
        self, symbol: str, ref: int, exec_lots: int, match_num: int, exec_px_ticks: int, ts: datetime, tracking: int = 0
    ) -> bytes:
        price4 = price_to_itch4(exec_px_ticks, self.instruments[symbol].tick_size)
        return (
            MSG_ORDER_EXECUTED_PRICE
            + struct.pack(">HH", self.locates[symbol], tracking & 0xFFFF)
            + pack_itch_ts(ts)
            + struct.pack(">QIQ", ref, exec_lots, match_num)
            + b"Y"
            + struct.pack(">I", price4)
        )

    def order_cancel(self, symbol: str, ref: int, canceled_lots: int, ts: datetime, tracking: int = 0) -> bytes:
        return (
            MSG_ORDER_CANCEL
            + struct.pack(">HH", self.locates[symbol], tracking & 0xFFFF)
            + pack_itch_ts(ts)
            + struct.pack(">QI", ref, canceled_lots)
        )

    def order_delete(self, symbol: str, ref: int, ts: datetime, tracking: int = 0) -> bytes:
        return (
            MSG_ORDER_DELETE
            + struct.pack(">HH", self.locates[symbol], tracking & 0xFFFF)
            + pack_itch_ts(ts)
            + struct.pack(">Q", ref)
        )

    @staticmethod
    def end_of_snapshot(next_itch_seq: int) -> bytes:
        return MSG_END_OF_SNAPSHOT + str(next_itch_seq).encode("ascii").rjust(20, b" ")


class FeedService:
    """Passive book observer owning MoldUDP64 ITCH 5.0 and SoupBinTCP GLIMPSE 5.0."""

    def __init__(
        self,
        instruments: Dict[str, Instrument],
        *,
        itch_config: Optional[Dict[str, Any]] = None,
        glimpse_config: Optional[Dict[str, Any]] = None,
        snapshot_provider: Optional[Callable[[], Awaitable[GlimpseCut]]] = None,
    ) -> None:
        self.codec = ITCHCodec(instruments)
        itch_cfg, glimpse_cfg = dict(itch_config or {}), dict(glimpse_config or {})

        self.itch_enabled = bool(itch_cfg.get("enabled", True))
        self.multicast_group: Optional[str] = itch_cfg.get("multicast_group", "239.192.0.1")
        self.multicast_port = int(itch_cfg.get("multicast_port", 18000))
        self.heartbeat_interval_ms = int(itch_cfg.get("heartbeat_interval_ms", 1000))
        self.max_payload_bytes = int(itch_cfg.get("max_payload_bytes", 1400))
        self.unicast_targets = self._parse_targets(itch_cfg.get("unicast_targets", []))

        self.glimpse_enabled = bool(glimpse_cfg.get("enabled", True))
        self.glimpse_host = str(glimpse_cfg.get("host", "0.0.0.0"))
        self.glimpse_port = int(glimpse_cfg.get("port", 18001))
        raw_creds = glimpse_cfg.get("credentials") or {"glimps": "glimpsepw"}
        self.credentials = {str(u).strip().upper(): str(p).strip().upper() for u, p in raw_creds.items()}
        self._snapshot_provider = snapshot_provider

        self.generation, self.session_name, self.next_sequence = 0, "MX00000000", 1
        self.session_active = False
        self._order_refs: Dict[int, int] = {}
        self._order_lots: Dict[int, int] = {}
        self._next_order_ref = 1

        self._udp_sock: Optional[socket.socket] = None
        self._tcp_server: Optional[asyncio.AbstractServer] = None
        self._client_tasks: set[asyncio.Task[Any]] = set()

    @staticmethod
    def _parse_targets(targets: Iterable[Any]) -> List[Tuple[str, int]]:
        parsed: List[Tuple[str, int]] = []
        for item in targets:
            if isinstance(item, (list, tuple)) and len(item) == 2:
                parsed.append((str(item[0]), int(item[1])))
            elif isinstance(item, str) and ":" in item:
                host, port_str = item.rsplit(":", 1)
                parsed.append((host.strip(), int(port_str)))
        return parsed

    def instrument_directory(self) -> Dict[str, Dict[str, Any]]:
        return {
            sym: {"locate_code": self.codec.locates[sym], "itch_symbol": self.codec.stocks[sym].decode("ascii")}
            for sym in self.codec.ordered_symbols
        }

    async def start_listeners(self) -> None:
        if self.itch_enabled and self._udp_sock is None:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
            sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 1)
            sock.setblocking(False)
            self._udp_sock = sock
        if self.glimpse_enabled and self._tcp_server is None:
            self._tcp_server = await asyncio.start_server(
                self._handle_glimpse_client, host=self.glimpse_host, port=self.glimpse_port
            )
            if self._tcp_server.sockets:
                self.glimpse_port = int(self._tcp_server.sockets[0].getsockname()[1])
            logger.info("GLIMPSE 5.0 SoupBinTCP listening on %s:%d", self.glimpse_host, self.glimpse_port)

    async def stop_listeners(self) -> None:
        self.end_session()
        if self._tcp_server is not None:
            self._tcp_server.close()
            await self._tcp_server.wait_closed()
            self._tcp_server = None
        for task in list(self._client_tasks):
            task.cancel()
        if self._client_tasks:
            await asyncio.gather(*self._client_tasks, return_exceptions=True)
            self._client_tasks.clear()
        if self._udp_sock is not None:
            self._udp_sock.close()
            self._udp_sock = None

    def begin_session(self, generation: int, timestamp: datetime) -> None:
        if self.session_active:
            self.end_session(timestamp)
        self.generation, self.session_name = generation, f"MX{generation:08d}"
        self.next_sequence, self._next_order_ref = 1, 1
        self.session_active = self.itch_enabled or self.glimpse_enabled
        self._order_refs.clear()
        self._order_lots.clear()
        if not self.session_active:
            return

        syms = self.codec.ordered_symbols
        preamble = (
            [self.codec.system_event(b"O", timestamp)]
            + [self.codec.stock_directory(s, timestamp) for s in syms]
            + [self.codec.stock_trading_action(s, b"T", timestamp) for s in syms]
        )
        self.publish_messages(preamble)

    def end_session(self, timestamp: Optional[datetime] = None) -> None:
        if not self.session_active:
            return
        ts = timestamp or datetime.now(timezone.utc)
        self.publish_messages([self.codec.system_event(b"C", ts)])
        self._send_packet(self.pack_mold_packet([], end_of_session=True))
        self.session_active = False

    def on_book_event(self, event: BookEvent) -> None:
        if not self.session_active:
            return
        try:
            self._publish_book_event(event)
        except (ValueError, ArithmeticError, struct.error) as exc:
            # An omitted event would leave a gap invisible to recovering clients.
            logger.error("Closing feed %s at order %s: %s", self.session_name, event.order_id, exc)
            self.end_session(event.timestamp)

    def _publish_book_event(self, event: BookEvent) -> None:
        msg: Optional[bytes] = None
        if event.action == BookAction.ADDED:
            ref = self._next_order_ref
            self._next_order_ref += 1
            self._order_refs[event.order_id] = ref
            self._order_lots[event.order_id] = event.qty_lots
            msg = self.codec.add_order(
                event.symbol, ref, event.side, event.qty_lots, event.price_ticks, event.timestamp
            )
        elif event.action == BookAction.EXECUTED:
            ref = self._order_refs.get(event.order_id)
            if ref is None:
                return
            self._decrement_ref_lots(event.order_id, event.qty_lots)
            mnum = event.match_number or 0
            if event.execution_price_ticks is not None and event.execution_price_ticks != event.price_ticks:
                msg = self.codec.order_executed_with_price(
                    event.symbol, ref, event.qty_lots, mnum, event.execution_price_ticks, event.timestamp
                )
            else:
                msg = self.codec.order_executed(event.symbol, ref, event.qty_lots, mnum, event.timestamp)
        elif event.action == BookAction.REDUCED:
            ref = self._order_refs.get(event.order_id)
            if ref is None:
                return
            self._decrement_ref_lots(event.order_id, event.qty_lots)
            msg = self.codec.order_cancel(event.symbol, ref, event.qty_lots, event.timestamp)
        elif event.action == BookAction.DELETED:
            ref = self._order_refs.pop(event.order_id, None)
            self._order_lots.pop(event.order_id, None)
            if ref is not None:
                msg = self.codec.order_delete(event.symbol, ref, event.timestamp)
        if msg is not None:
            self.publish_messages([msg])

    def _decrement_ref_lots(self, order_id: int, delta: int) -> None:
        rem = self._order_lots.get(order_id, 0) - delta
        if rem <= 0:
            self._order_refs.pop(order_id, None)
            self._order_lots.pop(order_id, None)
        else:
            self._order_lots[order_id] = rem

    def pack_mold_packet(
        self, messages: List[bytes], *, sequence: Optional[int] = None, end_of_session: bool = False
    ) -> bytes:
        seq = self.next_sequence if sequence is None else sequence
        hdr = self.session_name.encode("ascii")[:10].ljust(10, b" ")
        if end_of_session:
            return hdr + struct.pack(">QH", seq, MOLD_EOS_COUNT)
        if not messages:
            return hdr + struct.pack(">QH", seq, 0)
        return hdr + struct.pack(">QH", seq, len(messages)) + b"".join(
            struct.pack(">H", len(m)) + m for m in messages
        )

    def publish_messages(self, messages: List[bytes]) -> int:
        if not messages or not self.session_active:
            return 0
        batch: List[bytes] = []
        size, packets = MOLD_HEADER_SIZE, 0
        for msg in messages:
            if batch and size + 2 + len(msg) > self.max_payload_bytes:
                self._send_packet(self.pack_mold_packet(batch, sequence=self.next_sequence))
                self.next_sequence += len(batch)
                packets += 1
                batch, size = [], MOLD_HEADER_SIZE
            batch.append(msg)
            size += 2 + len(msg)
        if batch:
            self._send_packet(self.pack_mold_packet(batch, sequence=self.next_sequence))
            self.next_sequence += len(batch)
            packets += 1
        return packets

    def send_heartbeat(self) -> None:
        if self.session_active:
            self._send_packet(self.pack_mold_packet([]))

    def _send_packet(self, packet: bytes) -> None:
        if not self.itch_enabled or self._udp_sock is None:
            return
        if self.multicast_group:
            try:
                self._udp_sock.sendto(packet, (self.multicast_group, self.multicast_port))
            except OSError:
                pass
        for host, port in self.unicast_targets:
            try:
                self._udp_sock.sendto(packet, (host, port))
            except OSError as exc:
                logger.warning("Unicast MoldUDP64 sendto %s:%d failed: %s", host, port, exc)

    def build_glimpse_cut(self, books: Dict[str, OrderBook], timestamp: datetime) -> GlimpseCut:
        orders: List[GlimpseOrderView] = []
        for sym in self.codec.ordered_symbols:
            book = books.get(sym)
            if book is None:
                continue
            for order in book.resting_orders():
                ref = self._order_refs.get(order.id)
                if ref is None:
                    ref = self._next_order_ref
                    self._next_order_ref += 1
                    self._order_refs[order.id] = ref
                    self._order_lots[order.id] = order.leaves_qty_lots
                orders.append(GlimpseOrderView(sym, ref, order.side, order.leaves_qty_lots, order.price_ticks or 0))
        return GlimpseCut(self.session_name, timestamp, self.next_sequence, tuple(orders))

    def _authenticate(self, username: str, password: str) -> bool:
        expected = self.credentials.get(username.upper(), "")
        return bool(expected) and hmac.compare_digest(expected, password.upper())

    async def _handle_glimpse_client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        task = asyncio.current_task()
        if task is not None:
            self._client_tasks.add(task)
        try:
            pkt_type, payload = SOUP_DEBUG, b""
            while pkt_type == SOUP_DEBUG:
                pkt_type, payload = await asyncio.wait_for(read_soup_packet(reader), timeout=10.0)
            if pkt_type != SOUP_LOGIN_REQUEST or len(payload) != 51:
                return

            username = payload[0:6].decode("ascii").rstrip(" ")
            password = payload[6:16].decode("ascii").rstrip(" ")
            req_session = payload[16:26].decode("ascii").strip(" ")
            req_seq = int(payload[26:46].decode("ascii").strip(" ") or "1")

            if not self._authenticate(username, password):
                writer.write(soup_packet(SOUP_LOGIN_REJECTED, b"A"))
                await writer.drain()
                return
            if (
                not self.session_active
                or self._snapshot_provider is None
                or req_seq not in (0, 1)
                or (req_session and req_session != self.session_name)
            ):
                writer.write(soup_packet(SOUP_LOGIN_REJECTED, b"S"))
                await writer.drain()
                return

            cut = await self._snapshot_provider()
            # A session can end or rotate while the provider waits for the exchange lock.
            if (
                not self.session_active
                or cut.session_name != self.session_name
                or (req_session and req_session != cut.session_name)
            ):
                writer.write(soup_packet(SOUP_LOGIN_REJECTED, b"S"))
                await writer.drain()
                return
            writer.write(
                soup_packet(SOUP_LOGIN_ACCEPTED, cut.session_name.encode("ascii").rjust(10, b" ") + b"1".rjust(20, b" "))
            )
            tracking = 0
            for sym in self.codec.ordered_symbols:
                tracking = (tracking + 1) & 0xFFFF
                writer.write(soup_packet(SOUP_SEQUENCED_DATA, self.codec.stock_directory(sym, cut.timestamp, tracking)))
            for sym in self.codec.ordered_symbols:
                tracking = (tracking + 1) & 0xFFFF
                writer.write(
                    soup_packet(SOUP_SEQUENCED_DATA, self.codec.stock_trading_action(sym, b"T", cut.timestamp, tracking))
                )
            for o in cut.orders:
                tracking = (tracking + 1) & 0xFFFF
                writer.write(
                    soup_packet(
                        SOUP_SEQUENCED_DATA,
                        self.codec.add_order(o.symbol, o.order_ref_num, o.side, o.qty_lots, o.price_ticks, cut.timestamp, tracking),
                    )
                )
            writer.write(soup_packet(SOUP_SEQUENCED_DATA, self.codec.end_of_snapshot(cut.next_itch_sequence)))
            writer.write(soup_packet(SOUP_END_SESSION))
            await writer.drain()
        except (asyncio.IncompleteReadError, asyncio.TimeoutError, ConnectionError, ValueError, UnicodeDecodeError):
            pass
        finally:
            writer.close()
            try:
                await writer.wait_closed()
            except Exception:
                pass
            if task is not None:
                self._client_tasks.discard(task)
