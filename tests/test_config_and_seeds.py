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
@pytest.mark.parametrize("step", ["0.10000000000000001", '"0.10000000000000001"', "1.0000000000000001e-1"])
def test_numeric_config_preserves_exact_grid(tmp_path: Path, suffix: str, field: str, step: str):
    path = tmp_path / ("mockx" + suffix)
    # JSON object syntax is valid YAML too. Avoid a Python float round-trip.
    path.write_text(
        '{"exchange_name":"test","instruments":{"X":{"' + field + '":' + step + '}}}',
        encoding="utf-8",
    )
    ex = MockExchange(load_config(str(path)))
    inst = ex.engine.instruments["X"]
    convert = inst.price_to_ticks if field == "tick_size" else inst.qty_to_lots
    with pytest.raises(ValueError, match=field):
        convert("0.3")
    assert convert("0.30000000000000003") == 3


@pytest.mark.parametrize("field", ["tick_size", "lot_size"])
def test_yaml_config_rejects_base60_grid_step(tmp_path: Path, field: str):
    path = tmp_path / "mockx.yml"
    step = "1:00.10000000000000001"
    path.write_text(
        f"exchange_name: test\ninstruments:\n  X:\n    {field}: {step}\n", encoding="utf-8"
    )
    with pytest.raises(ValueError, match="base-60") as error:
        load_config(str(path))
    assert step in str(error.value) and "line 4" in str(error.value)


@pytest.mark.parametrize("field", ["price_ticks", "qty_lots"])
@pytest.mark.parametrize("value", ["0:02.00000000000000001", "0:02.0"])
def test_yaml_seed_rejects_tagged_base60_counts(tmp_path: Path, field: str, value: str):
    seed = tmp_path / "seed.yml"
    counts = {"price_ticks": "2", "qty_lots": "2"}
    counts[field] = f"!!float {value}"
    seed.write_text(
        "- symbol: X\n  side: SELL\n  price_ticks: {price_ticks}\n  qty_lots: {qty_lots}\n".format(**counts),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="base-60") as error:
        MockExchange({"initial_orders_file": str(seed), "symbols": ["X"]})
    assert value in str(error.value)


def test_yaml_seed_keeps_decimal_counts_and_literal_id(tmp_path: Path):
    seed = tmp_path / "seed.yml"
    seed.write_text(
        "- symbol: X\n  side: SELL\n  price_ticks: !!float 2.0\n  qty_lots: 2.0\n  cl_ord_id: 0:02.0\n",
        encoding="utf-8",
    )
    ex = MockExchange({"initial_orders_file": str(seed), "symbols": ["X"]})
    order, = ex.engine.books["X"].resting_orders()
    assert (order.price_ticks, order.qty_lots, order.cl_ord_id) == (2, 2, "0:02.0")
