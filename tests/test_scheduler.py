"""Tests for LatencyScheduler FIFO ordering, inclusive run_until, and realtime pacing."""

from __future__ import annotations

from datetime import timedelta

import pytest

from mockx.latency import EPOCH_UTC, LatencyScheduler


@pytest.mark.asyncio
async def test_equal_timestamp_fifo_tie_breaking_with_dict_payloads():
    scheduler = LatencyScheduler(mode="external")
    observed: list[int] = []
    scheduler.register_handler("item", lambda data: observed.append(data["idx"]))

    # Non-comparable nested dicts at identical timestamp would crash without sequence tie-breaker
    for idx in range(50):
        scheduler.schedule_event("item", {"idx": idx, "meta": {"k": idx}}, delay_ms=10)

    await scheduler.run_until(EPOCH_UTC + timedelta(milliseconds=10))
    assert observed == list(range(50))


@pytest.mark.asyncio
async def test_inclusive_run_until_and_zero_delay_cascade():
    scheduler = LatencyScheduler(mode="external")
    trace: list[tuple[str, int]] = []

    def on_first(data):
        trace.append(("first", int((scheduler.current_time - EPOCH_UTC).total_seconds() * 1000)))
        # Schedule a 0ms follow-up right at target_time and a +5ms future event
        scheduler.schedule_event("cascade_now", {}, delay_ms=0)
        scheduler.schedule_event("cascade_later", {}, delay_ms=5)

    scheduler.register_handler("first", on_first)
    scheduler.register_handler(
        "cascade_now",
        lambda _: trace.append(("cascade_now", int((scheduler.current_time - EPOCH_UTC).total_seconds() * 1000))),
    )
    scheduler.register_handler(
        "cascade_later",
        lambda _: trace.append(("cascade_later", int((scheduler.current_time - EPOCH_UTC).total_seconds() * 1000))),
    )

    scheduler.schedule_event("first", {}, delay_ms=25)
    await scheduler.run_until(EPOCH_UTC + timedelta(milliseconds=25))

    assert trace == [("first", 25), ("cascade_now", 25)]
    assert scheduler.get_pending_count() == 1

    await scheduler.run_until(EPOCH_UTC + timedelta(milliseconds=30))
    assert trace == [("first", 25), ("cascade_now", 25), ("cascade_later", 30)]

    with pytest.raises(ValueError, match="Cannot move time backwards"):
        await scheduler.run_until(EPOCH_UTC + timedelta(milliseconds=29))


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["new", "cancel", "replace"])
async def test_odd_network_latency_preserves_both_half_millisecond_legs(kind):
    scheduler = LatencyScheduler(mode="external", session_delays={"desk": 2})
    stages = []

    def process(command):
        stages.append((command["kind"], scheduler.current_time - EPOCH_UTC))
        scheduler.schedule_outbound(command, network_ms=1)

    scheduler.register_handler("command_arrived", lambda _: stages.append(("arrive", scheduler.current_time - EPOCH_UTC)))
    scheduler.register_handler("command_process", process)
    scheduler.register_handler("outbound_report", lambda _: stages.append(("report", scheduler.current_time - EPOCH_UTC)))
    scheduler.schedule_command(kind, {}, network_ms=1, engine_ms=1, session_alias="desk")
    await scheduler.run_until(EPOCH_UTC + timedelta(microseconds=3999))
    assert stages == [("arrive", timedelta(microseconds=2500)), (kind, timedelta(microseconds=3500))]
    await scheduler.run_until(EPOCH_UTC + timedelta(milliseconds=4))
    assert stages[-1] == ("report", timedelta(milliseconds=4))


@pytest.mark.asyncio
async def test_realtime_rate_scaling():
    scheduler = LatencyScheduler(mode="realtime", rate=0.5, initial_time=EPOCH_UTC)
    anchor_ns = scheduler._wall_anchor_ns
    fired: list[str] = []
    scheduler.register_handler("ping", lambda d: fired.append(d["id"]))
    scheduler.schedule_event("ping", {"id": "at_40ms"}, delay_ms=40)
    scheduler.schedule_event("ping", {"id": "at_60ms"}, delay_ms=60)

    # 100ms wall-clock at rate=0.5 -> 50ms simulated time
    await scheduler.tick_realtime(now_ns=anchor_ns + 100_000_000)
    assert scheduler.current_time == EPOCH_UTC + timedelta(milliseconds=50)
    assert fired == ["at_40ms"]
    assert scheduler.realtime_lag_ms(now_ns=anchor_ns + 100_000_000) == 0.0
