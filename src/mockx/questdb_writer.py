"""QuestDB 9.4.3 schema manager and end-of-session ILP v2 batch writer."""

from __future__ import annotations

import logging
import threading
from typing import Any, Dict, Iterable, List, Optional, Tuple
from urllib.parse import urlparse

import httpx
from questdb.ingress import Buffer, Protocol, Sender, TimestampNanos

logger = logging.getLogger(__name__)

TABLE_DDLS: Tuple[Tuple[str, str], ...] = (
    (
        "orderbook",
        """
        CREATE TABLE IF NOT EXISTS orderbook (
            timestamp TIMESTAMP_NS,
            run_id SYMBOL,
            exchange SYMBOL,
            symbol SYMBOL,
            sequence LONG,
            best_bid DOUBLE,
            best_ask DOUBLE,
            mid_price DOUBLE,
            spread DOUBLE,
            bids DOUBLE[][],
            asks DOUBLE[][]
        ) TIMESTAMP(timestamp) PARTITION BY DAY WAL
        """.strip(),
    ),
    (
        "trades",
        """
        CREATE TABLE IF NOT EXISTS trades (
            timestamp TIMESTAMP_NS,
            run_id SYMBOL,
            exchange SYMBOL,
            symbol SYMBOL,
            aggressor_side SYMBOL,
            buyer_session_alias SYMBOL,
            seller_session_alias SYMBOL,
            trade_id LONG,
            price DOUBLE,
            qty DOUBLE,
            volume DOUBLE,
            buyer_order_id LONG,
            seller_order_id LONG,
            level LONG
        ) TIMESTAMP(timestamp) PARTITION BY DAY WAL
        """.strip(),
    ),
    (
        "orders",
        """
        CREATE TABLE IF NOT EXISTS orders (
            timestamp TIMESTAMP_NS,
            run_id SYMBOL,
            exchange SYMBOL,
            symbol SYMBOL,
            side SYMBOL,
            status SYMBOL,
            exec_type SYMBOL,
            tif SYMBOL,
            session_alias SYMBOL,
            order_id LONG,
            cl_ord_id VARCHAR,
            orig_cl_ord_id VARCHAR,
            price DOUBLE,
            qty DOUBLE,
            filled_qty DOUBLE,
            leaves_qty DOUBLE,
            avg_px DOUBLE
        ) TIMESTAMP(timestamp) PARTITION BY DAY WAL
        """.strip(),
    ),
    (
        "latency",
        """
        CREATE TABLE IF NOT EXISTS latency (
            timestamp TIMESTAMP_NS,
            run_id SYMBOL,
            exchange SYMBOL,
            stage SYMBOL,
            order_id LONG,
            duration_ms DOUBLE
        ) TIMESTAMP(timestamp) PARTITION BY DAY WAL
        """.strip(),
    ),
)


def populate_ilp_buffer(
    buf: Buffer,
    *,
    orderbook: Iterable[Dict[str, Any]] = (),
    trades: Iterable[Dict[str, Any]] = (),
    orders: Iterable[Dict[str, Any]] = (),
    latency: Iterable[Dict[str, Any]] = (),
) -> int:
    """Serialize all buffered session rows (including DOUBLE[][] arrays) into an ILP v2 Buffer."""
    total_rows = 0
    for table_name, rows in (
        ("orderbook", orderbook),
        ("trades", trades),
        ("orders", orders),
        ("latency", latency),
    ):
        for row in rows:
            buf.row(
                table_name,
                symbols=row["symbols"],
                columns=row["columns"],
                at=TimestampNanos(int(row["timestamp_ns"])),
            )
            total_rows += 1
    return total_rows


class QuestDBWriter:
    """Batch-flushes session telemetry to QuestDB 9.4.3 over ILP/HTTP v2."""

    def __init__(
        self,
        url: str = "http://localhost:9000",
        username: Optional[str] = None,
        password: Optional[str] = None,
        timeout_seconds: float = 10.0,
    ) -> None:
        parsed = urlparse(url)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            raise ValueError(f"QuestDB url must be HTTP(S), got {url!r}")

        self.url = url.rstrip("/")
        self._protocol = Protocol.Https if parsed.scheme == "https" else Protocol.Http
        self._host = parsed.hostname
        self._port = parsed.port or (443 if parsed.scheme == "https" else 80)
        self._username = username or None
        self._password = password or None
        self._timeout_ms = max(1000, int(timeout_seconds * 1000))
        self._lock = threading.RLock()
        self._tables_ready = False

        auth = (self._username, self._password) if (self._username and self._password) else None
        self._http = httpx.Client(timeout=timeout_seconds, auth=auth)

    def execute_sql(self, sql: str) -> Dict[str, Any]:
        resp = self._http.get(f"{self.url}/exec", params={"query": sql})
        resp.raise_for_status()
        payload = resp.json()
        if isinstance(payload, dict) and "error" in payload:
            raise RuntimeError(f"QuestDB SQL error: {payload['error']}")
        return payload

    def ensure_tables(self) -> None:
        with self._lock:
            if self._tables_ready:
                return
            for table_name, ddl in TABLE_DDLS:
                self.execute_sql(ddl)
                logger.debug("Verified QuestDB table schema: %s", table_name)
            self._tables_ready = True

    def _open_sender(self) -> Sender:
        kwargs: Dict[str, Any] = {
            "auto_flush": False,
            "request_timeout": self._timeout_ms,
            "protocol_version": 2,
        }
        if self._username and self._password:
            kwargs["username"] = self._username
            kwargs["password"] = self._password
        sender = Sender(self._protocol, self._host, self._port, **kwargs)
        sender.establish()
        return sender

    def flush_session(
        self,
        *,
        orderbook: List[Dict[str, Any]],
        trades: List[Dict[str, Any]],
        orders: List[Dict[str, Any]],
        latency: List[Dict[str, Any]],
    ) -> int:
        with self._lock:
            self.ensure_tables()
            sender = self._open_sender()
            try:
                buf = sender.new_buffer()
                total = populate_ilp_buffer(
                    buf,
                    orderbook=orderbook,
                    trades=trades,
                    orders=orders,
                    latency=latency,
                )
                if total > 0:
                    sender.flush(buf)
                logger.info("Flushed %d rows to QuestDB at %s", total, self.url)
                return total
            finally:
                sender.close(flush=False)

    def close(self) -> None:
        with self._lock:
            self._http.close()
