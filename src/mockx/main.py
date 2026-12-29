"""Composition root wiring core matching engine, protocols, and passive observers."""

from __future__ import annotations

import asyncio
import logging
import os
import signal
from typing import Any, Dict, Optional

import uvicorn

from .api import ExchangeAPI
from .engine import MatchingEngine
from .feeds import FeedService, GlimpseCut
from .gateway import FIXGateway
from .latency import LatencyScheduler
from .metrics import SessionRecorder
from .models import ExecutionParams, ExecutionReport, Instrument, MarketDataSnapshot, Trade
from .questdb_writer import QuestDBWriter

logger = logging.getLogger(__name__)


class MockExchange:
    """Main mock exchange application serialized by a single asyncio.Lock."""

    def __init__(self, config: Dict[str, Any], fix_cfg: Optional[str] = None) -> None:
        self.config = config
        self.fix_cfg = fix_cfg
        self.exchange_name: str = str(config.get("exchange_name", "MockX"))
        self.lock = asyncio.Lock()
        self.run_generation: int = 0
        self.running: bool = False

        self._inbound_fix_queue: Optional[asyncio.Queue[tuple[int, Dict[str, Any]]]] = None
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._bg_tasks: list[asyncio.Task[Any]] = []
        self._uvicorn_server: Optional[uvicorn.Server] = None

        self._init_components()

    def _init_components(self) -> None:
        lat_cfg = self.config.get("latency", {})
        exec_cfg = self.config.get("execution", {})
        sched_cfg = self.config.get("scheduler", {})

        self.exec_params = ExecutionParams(
            network_latency_ms=int(lat_cfg.get("network_ms", 0)),
            engine_latency_ms=int(lat_cfg.get("engine_ms", 1)),
            partial_fill_prob=float(exec_cfg.get("partial_fill_prob", 0.0)),
            reject_prob=float(exec_cfg.get("reject_prob", 0.0)),
            rand_seed=int(exec_cfg.get("random_seed", 42)),
        )

        self.scheduler = LatencyScheduler(
            mode=str(sched_cfg.get("mode", "external")),
            rate=float(sched_cfg.get("rate", 1.0)),
            interval_ms=int(sched_cfg.get("interval_ms", 10)),
            session_delays={
                str(k): int(v) for k, v in (lat_cfg.get("session_delays") or {}).items()
            },
        )

        instruments: Dict[str, Instrument] = {}
        raw_instruments = self.config.get("instruments")
        if isinstance(raw_instruments, dict) and raw_instruments:
            for sym, spec in raw_instruments.items():
                spec_dict = spec if isinstance(spec, dict) else {}
                instruments[str(sym)] = Instrument.from_config(str(sym), **spec_dict)
        else:
            for sym in self.config.get("symbols", []):
                instruments[str(sym)] = Instrument.from_config(str(sym))

        self.engine = MatchingEngine(
            self.exec_params,
            self.scheduler,
            instruments=instruments,
            initial_orders_file=self.config.get("initial_orders_file"),
        )

        feeds_cfg = self.config.get("feeds", {})
        self.feeds = FeedService(
            self.engine.instruments,
            itch_config=feeds_cfg.get("itch", self.config.get("itch")),
            glimpse_config=feeds_cfg.get("glimpse", self.config.get("glimpse")),
            snapshot_provider=self._capture_glimpse_cut,
        )

        qdb_cfg = dict(self.config.get("questdb") or {})
        self.questdb_writer: Optional[QuestDBWriter] = None
        if bool(qdb_cfg.get("enabled", False)):
            self.questdb_writer = QuestDBWriter(
                url=str(qdb_cfg.get("url", "http://localhost:9000")),
                username=qdb_cfg.get("username"),
                password=qdb_cfg.get("password"),
            )

        self.recorder = SessionRecorder(
            exchange_name=self.exchange_name,
            instruments=self.engine.instruments,
            scheduler=self.scheduler,
            writer=self.questdb_writer,
            book_depth=int(qdb_cfg.get("book_depth", 20)),
        )

        fix_section = dict(self.config.get("fix") or {})
        fix_enabled = bool(fix_section.get("enabled", bool(self.fix_cfg)))
        self.fix_gateway: Optional[FIXGateway] = None
        if fix_enabled and self.fix_cfg:
            if not os.path.isfile(self.fix_cfg):
                raise FileNotFoundError(f"FIX configuration file not found: {self.fix_cfg}")
            self.fix_gateway = FIXGateway(
                self.fix_cfg,
                self.engine,
                session_participants=fix_section.get("session_participants"),
            )

        self.api = ExchangeAPI(self)
        self.app = self.api.app
        self._wire_observers()

    def _wire_observers(self) -> None:
        self.scheduler.register_handler("command_arrived", self._on_command_arrived)
        self.scheduler.register_handler("command_process", self._on_command_process)
        self.scheduler.register_handler("outbound_report", self._on_outbound_report)

        self.engine.on_book_event = self.feeds.on_book_event
        self.engine.on_execution_report = self._on_execution_report
        self.engine.on_trade = self._on_trade
        self.engine.on_market_data_update = self._on_market_data_update

        if self.fix_gateway is not None:
            app = self.fix_gateway.application
            app.inbound_dispatcher = self.enqueue_fix_command
            app.on_fix_connection = self.recorder.record_fix_connection
            app.on_fix_message = self.recorder.record_fix_message
            app.on_order_submitted = self.recorder.on_order_submitted
            app.on_report_sent = self.recorder.on_report_sent

    # ------------------------------------------------------------------
    # Scheduler & Engine Observer Callbacks
    # ------------------------------------------------------------------

    def _on_command_arrived(self, data: Dict[str, Any]) -> None:
        if data.get("kind") == "new" and "order_id" in data:
            self.recorder.on_order_arrived(int(data["order_id"]))

    def _on_command_process(self, data: Dict[str, Any]) -> None:
        if data.get("kind") == "parse_reject" and self.fix_gateway is not None:
            self.fix_gateway.application.process_parse_reject(data)
            return
        oid = int(data["order_id"]) if data.get("kind") == "new" and "order_id" in data else None
        if oid is not None:
            self.recorder.on_order_processing_start(oid)
        self.engine.handle_scheduled_command(data)
        if oid is not None:
            self.recorder.on_order_processing_end(oid)

    def _on_outbound_report(self, data: Dict[str, Any]) -> None:
        if self.fix_gateway is not None:
            self.fix_gateway.process_outbound(data)
        elif data.get("kind") == "execution_report":
            report: ExecutionReport = data["report"]
            self.recorder.on_report_sent(report.order_id)

    def _on_execution_report(self, report: ExecutionReport) -> None:
        self.recorder.record_execution_report(report)

    def _on_trade(self, trade: Trade) -> None:
        self.recorder.record_trade(trade)

    def _on_market_data_update(self, snapshot: MarketDataSnapshot) -> None:
        self.recorder.record_orderbook(snapshot)
        try:
            loop = asyncio.get_running_loop()
            loop.create_task(self.api.broadcast_market_data(snapshot, self.run_generation))
        except RuntimeError:
            pass

    async def _capture_glimpse_cut(self) -> GlimpseCut:
        async with self.lock:
            return self.feeds.build_glimpse_cut(self.engine.books, self.scheduler.current_time)

    # ------------------------------------------------------------------
    # Session Lifecycle & Background Tasks
    # ------------------------------------------------------------------

    def enqueue_fix_command(self, command: Dict[str, Any]) -> None:
        if self._loop is not None and self._inbound_fix_queue is not None:
            # Capture the generation on the FIX thread, before the event loop can reset.
            self._loop.call_soon_threadsafe(self._inbound_fix_queue.put_nowait, (self.run_generation, command))
        elif self.fix_gateway is not None:
            self.fix_gateway.application.execute_inbound_command(command)

    async def start_session(self, run_id: str) -> Dict[str, Any]:
        async with self.lock:
            if self.recorder.run_id is not None:
                await asyncio.to_thread(self.recorder.flush)
            self.feeds.end_session(self.scheduler.current_time)
            self.run_generation += 1
            self.engine.reset(apply_seed=False)
            if self.fix_gateway is not None:
                self.fix_gateway.application.reset()
            self.feeds.begin_session(self.run_generation, self.scheduler.current_time)
            self.recorder.start_session(run_id)
            if self.engine._seed_specs:
                self.engine.apply_initial_orders(emit_events=True)
            self.api.notify_empty_books()
            logger.info(
                "Session started: run_id=%s generation=%d", run_id, self.run_generation
            )
            return {
                "status": "session_started_and_reset",
                "run_id": run_id,
                "run_generation": self.run_generation,
                "itch_session": self.feeds.session_name,
                "current_time": self.scheduler.current_time.isoformat(),
            }

    async def end_session(
        self, *, expected_run_generation: Optional[int] = None
    ) -> Dict[str, Any]:
        async with self.lock:
            if (
                expected_run_generation is not None
                and expected_run_generation != self.run_generation
            ):
                logger.warning(
                    "end_session expected generation %s but current is %s",
                    expected_run_generation,
                    self.run_generation,
                )
            self.feeds.end_session(self.scheduler.current_time)
            flushed = await asyncio.to_thread(self.recorder.end_session)
            logger.info("Session ended and flushed: %s", flushed)
            return {
                "status": "session_ended_and_flushed",
                "run_generation": self.run_generation,
                "flushed_rows": flushed,
            }

    async def _fix_queue_worker(self) -> None:
        assert self._inbound_fix_queue is not None
        while self.running:
            generation, cmd = await self._inbound_fix_queue.get()
            try:
                async with self.lock:
                    if generation == self.run_generation and self.fix_gateway is not None:
                        self.fix_gateway.application.execute_inbound_command(cmd)
            except Exception:
                logger.exception("Error executing inbound FIX command")
            finally:
                self._inbound_fix_queue.task_done()

    async def _realtime_scheduler_worker(self) -> None:
        sleep_s = max(0.001, self.scheduler.interval_ms / 1000.0)
        while self.running:
            async with self.lock:
                await self.scheduler.tick_realtime()
            await asyncio.sleep(sleep_s)

    async def _mold_heartbeat_worker(self) -> None:
        sleep_s = max(0.05, self.feeds.heartbeat_interval_ms / 1000.0)
        while self.running:
            async with self.lock:
                self.feeds.send_heartbeat()
            await asyncio.sleep(sleep_s)

    async def start_services(self) -> None:
        self._loop = asyncio.get_running_loop()
        self._inbound_fix_queue = asyncio.Queue()
        self.running = True

        if self.questdb_writer is not None:
            try:
                await asyncio.to_thread(self.questdb_writer.ensure_tables)
            except Exception as exc:
                logger.warning("QuestDB schema setup deferred until session flush: %s", exc)

        await self.feeds.start_listeners()
        self.run_generation = 1
        self.feeds.begin_session(self.run_generation, self.scheduler.current_time)
        if self.engine._seed_specs:
            # Re-emit seeded book onto the freshly opened initial MoldUDP64 session
            self.engine.reset(apply_seed=False)
            self.engine.apply_initial_orders(emit_events=True)

        if self.fix_gateway is not None:
            self.fix_gateway.application.loop = self._loop
            self.fix_gateway.start()

        self._bg_tasks.append(asyncio.create_task(self._fix_queue_worker(), name="fix-queue"))
        if self.feeds.itch_enabled:
            self._bg_tasks.append(
                asyncio.create_task(self._mold_heartbeat_worker(), name="mold-hb")
            )
        if self.scheduler.mode == "realtime":
            self._bg_tasks.append(
                asyncio.create_task(self._realtime_scheduler_worker(), name="realtime-clock")
            )

    async def stop_services(self) -> None:
        if not self.running:
            return
        self.running = False

        for task in self._bg_tasks:
            task.cancel()
        if self._bg_tasks:
            await asyncio.gather(*self._bg_tasks, return_exceptions=True)
            self._bg_tasks.clear()

        if self.fix_gateway is not None:
            self.fix_gateway.stop()

        await self.feeds.stop_listeners()

        if self.recorder.run_id is not None:
            try:
                await asyncio.to_thread(self.recorder.end_session)
            except Exception:
                logger.exception("Failed to flush active session during shutdown")
        if self.questdb_writer is not None:
            self.questdb_writer.close()

    async def _serve(self) -> None:
        await self.start_services()
        api_cfg = self.config.get("admin_api", {})
        uv_cfg = uvicorn.Config(
            self.app,
            host=str(api_cfg.get("host", "0.0.0.0")),
            port=int(api_cfg.get("port", 8000)),
            log_level="warning",
        )
        self._uvicorn_server = uvicorn.Server(uv_cfg)
        try:
            await self._uvicorn_server.serve()
        finally:
            await self.stop_services()

    def request_shutdown(self) -> None:
        if self._uvicorn_server is not None:
            self._uvicorn_server.should_exit = True

    def run(self) -> None:
        logger.info("Starting %s (mode=%s)...", self.exchange_name, self.scheduler.mode)

        def _handle_sig(sig: int, frame: Any) -> None:
            logger.info("Received shutdown signal %s", sig)
            self.request_shutdown()

        for sig_name in ("SIGINT", "SIGTERM"):
            sig_val = getattr(signal, sig_name, None)
            if sig_val is not None:
                try:
                    signal.signal(sig_val, _handle_sig)
                except ValueError:
                    pass

        asyncio.run(self._serve())
