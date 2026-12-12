"""Deterministic latency scheduler with (timestamp, sequence) FIFO ordering."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import heapq
import logging
import math
import time
from typing import Any, Callable, Dict, List, Optional

from .models import ScheduledEvent

logger = logging.getLogger(__name__)

EPOCH_UTC = datetime(1970, 1, 1, tzinfo=timezone.utc)


def ensure_utc(ts: datetime) -> datetime:
    """Normalize a datetime to timezone-aware UTC."""
    if ts.tzinfo is None:
        return ts.replace(tzinfo=timezone.utc)
    return ts.astimezone(timezone.utc)


class LatencyScheduler:
    """Deterministic event scheduler supporting external and realtime clock modes."""

    def __init__(
        self,
        *,
        mode: str = "external",
        rate: float = 1.0,
        interval_ms: int = 10,
        session_delays: Optional[Dict[str, int]] = None,
        initial_time: Optional[datetime] = None,
    ) -> None:
        if mode not in {"external", "realtime"}:
            raise ValueError(f"Unsupported scheduler mode: {mode!r}")
        if isinstance(rate, bool) or not math.isfinite(rate) or not (0.0 < rate <= 1.0):
            raise ValueError(f"Scheduler rate must be in (0, 1], got {rate!r}")
        if interval_ms <= 0:
            raise ValueError("Scheduler interval_ms must be positive")

        self.mode = mode
        self.rate = float(rate)
        self.interval_ms = int(interval_ms)
        self.session_delays: Dict[str, int] = dict(session_delays or {})
        self._configured_initial_time = ensure_utc(initial_time) if initial_time else None

        self.event_queue: List[ScheduledEvent] = []
        self.event_handlers: Dict[str, Callable[[Dict[str, Any]], Any]] = {}
        self._next_sequence: int = 1

        start = self._default_start_time()
        self.current_time: datetime = start
        self._sim_anchor: datetime = start
        self._wall_anchor_ns: int = time.monotonic_ns()

    def _default_start_time(self) -> datetime:
        if self._configured_initial_time is not None:
            return self._configured_initial_time
        if self.mode == "realtime":
            return datetime.now(timezone.utc)
        return EPOCH_UTC

    def current_time_ns(self) -> int:
        delta = self.current_time - EPOCH_UTC
        return (delta.days * 86400 + delta.seconds) * 1_000_000_000 + delta.microseconds * 1000

    def register_handler(self, event_type: str, handler: Callable[[Dict[str, Any]], Any]) -> None:
        self.event_handlers[event_type] = handler

    def schedule_event(self, event_type: str, data: Dict[str, Any], delay_ms: int = 0) -> ScheduledEvent:
        if delay_ms < 0:
            raise ValueError(f"delay_ms cannot be negative: {delay_ms}")
        event_time = self.current_time + timedelta(milliseconds=delay_ms)
        seq = self._next_sequence
        self._next_sequence += 1
        event = ScheduledEvent(
            timestamp=event_time,
            sequence=seq,
            event_type=event_type,
            data=data,
        )
        heapq.heappush(self.event_queue, event)
        return event

    def schedule_command(
        self,
        command_kind: str,
        payload: Dict[str, Any],
        network_ms: int,
        engine_ms: int,
        session_alias: str = "",
    ) -> None:
        """Schedule inbound arrival and engine processing uniformly across 35=D/F/G."""
        session_delay_ms = self.session_delays.get(session_alias, 0)
        arrival_delay = (network_ms // 2) + session_delay_ms
        body = {"kind": command_kind, **payload}
        self.schedule_event("command_arrived", body, arrival_delay)
        self.schedule_event("command_process", body, arrival_delay + engine_ms)

    def schedule_outbound(self, payload: Dict[str, Any], network_ms: int) -> None:
        """Schedule outbound execution report or cancel reject delivery."""
        self.schedule_event("outbound_report", payload, network_ms // 2)

    async def process_events(self) -> int:
        """Process all queued events with timestamp <= current_time in (timestamp, seq) order."""
        processed = 0
        while self.event_queue and self.event_queue[0].timestamp <= self.current_time:
            event = heapq.heappop(self.event_queue)
            handler = self.event_handlers.get(event.event_type)
            if handler is not None:
                result = handler(event.data)
                if asyncio.iscoroutine(result):
                    await result
                processed += 1
            else:
                logger.debug("No handler registered for event_type=%s", event.event_type)
        return processed

    def advance_time(self, delta_ms: int) -> None:
        if delta_ms < 0:
            raise ValueError("Cannot move time backwards")
        self.current_time += timedelta(milliseconds=delta_ms)

    async def run_until(self, target_time: datetime) -> int:
        """Advance clock inclusively to target_time and process all events <= target_time."""
        target = ensure_utc(target_time)
        if target < self.current_time:
            raise ValueError(
                f"Cannot move time backwards: {target.isoformat()} < {self.current_time.isoformat()}"
            )

        processed = 0
        while True:
            processed += await self.process_events()
            if self.event_queue and self.event_queue[0].timestamp <= target:
                next_ts = self.event_queue[0].timestamp
                if next_ts > self.current_time:
                    self.current_time = next_ts
                continue
            break

        if self.current_time < target:
            self.current_time = target
            processed += await self.process_events()
        return processed

    async def run_until_idle(self) -> int:
        """Drain all pending scheduled events in chronological FIFO order."""
        processed = 0
        while self.event_queue:
            next_ts = self.event_queue[0].timestamp
            if next_ts > self.current_time:
                self.current_time = next_ts
            processed += await self.process_events()
        return processed

    def projected_realtime_target(self, now_ns: Optional[int] = None) -> datetime:
        wall_ns = time.monotonic_ns() if now_ns is None else now_ns
        elapsed_ns = max(0, wall_ns - self._wall_anchor_ns)
        scaled_us = int((elapsed_ns * self.rate) / 1_000)
        candidate = self._sim_anchor + timedelta(microseconds=scaled_us)
        return candidate if candidate >= self.current_time else self.current_time

    def realtime_lag_ms(self, now_ns: Optional[int] = None) -> float:
        if self.mode != "realtime":
            return 0.0
        target = self.projected_realtime_target(now_ns)
        return max(0.0, (target - self.current_time).total_seconds() * 1000.0)

    async def tick_realtime(self, now_ns: Optional[int] = None) -> int:
        """Advance simulated clock according to wall-clock elapsed * rate."""
        target = self.projected_realtime_target(now_ns)
        return await self.run_until(target)

    def clear(self) -> None:
        self.event_queue.clear()

    def get_pending_count(self) -> int:
        return len(self.event_queue)

    def get_next_event_time(self) -> Optional[datetime]:
        return self.event_queue[0].timestamp if self.event_queue else None

    def set_time(self, new_time: datetime) -> None:
        target = ensure_utc(new_time)
        if target < self.current_time:
            raise ValueError("Cannot move time backwards")
        self.current_time = target

    def reset(self, start_time: Optional[datetime] = None) -> None:
        self.event_queue.clear()
        self._next_sequence = 1
        start = ensure_utc(start_time) if start_time is not None else self._default_start_time()
        self.current_time = start
        self._sim_anchor = start
        self._wall_anchor_ns = time.monotonic_ns()
        logger.info("LatencyScheduler reset (mode=%s, time=%s)", self.mode, self.current_time.isoformat())
