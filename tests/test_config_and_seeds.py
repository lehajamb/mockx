from pathlib import Path

import pytest

from mockx.cli import load_config
from mockx.main import MockExchange
from mockx.models import Order, OrderStatus, OrderType, Side, TimeInForce


@pytest.mark.asyncio
async def test_yaml_seed_merge_preserves_participant_for_cross_session_self_trade(tmp_path: Path):
    seed = tmp_path / "seed.yml"
    seed.write_text(
        """\
owner: &owner
  participant_id: P
  session_alias: default
orders:
  - <<: *owner
    symbol: X
    side: SELL
    price_ticks: 100
    qty_lots: 4
    session_id: S1
    session_alias: bot1
    cl_ord_id: 001
""",
        encoding="utf-8",
    )
    ex = MockExchange({
        "initial_orders_file": str(seed),
        "instruments": {"X": {"tick_size": "1", "lot_size": "1"}},
        "latency": {"network_ms": 2, "engine_ms": 1},
        "feeds": {"itch": {"enabled": False}, "glimpse": {"enabled": False}},
    })
    await ex.start_session("seed-cross")
    resting, = ex.engine.books["X"].resting_orders()
    buy = Order(
        id=0, cl_ord_id="bid", symbol="X", side=Side.BUY, order_type=OrderType.LIMIT,
        qty_lots=4, price_ticks=100, tif=TimeInForce.GTC, ts_submitted=ex.scheduler.current_time,
        session_id="S2", session_alias="bot2", participant_id="P",
    )
    ex.engine.submit_order(buy)
    await ex.scheduler.run_until_idle()

    assert ex.recorder.get_trades_total() == 0
    assert resting.status == buy.status == OrderStatus.CANCELLED
    assert (resting.participant_id, resting.session_alias, resting.cl_ord_id) == ("P", "bot1", "001")


@pytest.mark.asyncio
@pytest.mark.parametrize("client_id", ["<<", '"<<"', "!!str <<"])
async def test_yaml_seed_merge_key_and_literal_client_id(tmp_path: Path, client_id: str):
    seed = tmp_path / "seed.yml"
    seed.write_text(
        f"""\
owner: &owner
  participant_id: P
  cl_ord_id: default
orders:
  - <<: *owner
    symbol: X
    side: SELL
    price_ticks: 100
    qty_lots: 4
    cl_ord_id: {client_id}
""",
        encoding="utf-8",
    )
    ex = MockExchange({"initial_orders_file": str(seed), "symbols": ["X"]})

    def check_identity():
        resting, = ex.engine.books["X"].resting_orders()
        assert (resting.participant_id, resting.cl_ord_id) == ("P", "<<")
        assert ex.engine.cl_ord_index[("SEED", "<<")] == resting.id

    check_identity()
    await ex.start_session("seed-reset")
    check_identity()


@pytest.mark.parametrize("suffix", [".yml", ".json"])
@pytest.mark.parametrize("field", ["tick_size", "lot_size"])
def test_numeric_config_preserves_exact_grid(tmp_path: Path, suffix: str, field: str):
    path = tmp_path / ("mockx" + suffix)
    # JSON object syntax is valid YAML too. Write the number without a Python float round-trip.
    path.write_text(
        '{"exchange_name":"test","instruments":{"X":{"' + field + '":0.10000000000000001}}}',
        encoding="utf-8",
    )
    ex = MockExchange(load_config(str(path)))
    inst = ex.engine.instruments["X"]
    convert = inst.price_to_ticks if field == "tick_size" else inst.qty_to_lots
    with pytest.raises(ValueError, match=field):
        convert("0.3")
    assert convert("0.30000000000000003") == 3
