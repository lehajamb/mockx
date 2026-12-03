# Four fills across two ask prices

A FIX client buys **4.000 BTC-USDT** with a limit of **100.02**. Four sell orders from other participants are already resting. At each price, the queue below runs from oldest to newest. With the local configuration, one tick is 0.01 USDT, one lot is 0.001 BTC, network delay is zero, and engine processing takes one simulated millisecond. [Pinned configuration](https://github.com/lehajamb/mockx/blob/c05b733957a50da8f0bb71d05382e208abf802d0/configs/mockx-local.yml)

```mermaid
flowchart TD
    Book["Asks before B arrives<br/>100.01 · A1 1.000, A2 0.500<br/>100.02 · A3 2.000, A4 1.500"]
    Book --> B["B buys 4.000 with limit 100.02"]
    B --> F1["Trade 1 · A1 sells 1.000 at 100.01<br/>A1 filled · B has 3.000 left"]
    F1 --> F2["Trade 2 · A2 sells 0.500 at 100.01<br/>A2 filled · B has 2.500 left"]
    F2 --> F3["Trade 3 · A3 sells 2.000 at 100.02<br/>A3 filled · B has 0.500 left"]
    F3 --> F4["Trade 4 · A4 sells 0.500 at 100.02<br/>A4 has 1.000 left · B filled"]
    F4 --> BookAfter["Publish four displayed executions, then one snapshot<br/>No bids · best ask 100.02 · A4 at the head with 1.000"]
```

The incoming buy first receives a report on trade 1. At each fill the engine commits both orders and the book, publishes the trade, then emits two immutable reports in the order shown. Each pair shares a `TradeID` and each report has its own `ExecID`. The table gives the FIX fields for the buy command. The four earlier acknowledgements for the resting sells belong to setup. [Pinned matching loop](https://github.com/lehajamb/mockx/blob/c05b733957a50da8f0bb71d05382e208abf802d0/src/mockx/engine.py#L482-L615) · [FIX report fields](https://github.com/lehajamb/mockx/blob/c05b733957a50da8f0bb71d05382e208abf802d0/src/mockx/fix_fields.py)

| Trade | Report recipient | LastQty | LastPx | CumQty | LeavesQty | AvgPx | OrdStatus |
|---|---|---:|---:|---:|---:|---:|---|
| 1 | A1 | 1.000 | 100.01 | 1.000 | 0.000 | 100.01 | 2 (filled) |
| 1 | B  | 1.000 | 100.01 | 1.000 | 3.000 | 100.01 | 1 (partial) |
| 2 | A2 | 0.500 | 100.01 | 0.500 | 0.000 | 100.01 | 2 (filled) |
| 2 | B  | 0.500 | 100.01 | 1.500 | 2.500 | 100.01 | 1 (partial) |
| 3 | A3 | 2.000 | 100.02 | 2.000 | 0.000 | 100.02 | 2 (filled) |
| 3 | B  | 2.000 | 100.02 | 3.500 | 0.500 | 100.02 | 1 (partial) |
| 4 | A4 | 0.500 | 100.02 | 0.500 | 1.000 | 100.02 | 1 (partial) |
| 4 | B  | 0.500 | 100.02 | 4.000 | 0.000 | 100.02 | 2 (filled) |

B spends `1.500 × 100.01 + 2.500 × 100.02 = 400.065` USDT. Dividing by 4.000 BTC gives the exact volume-weighted average of **100.01625** USDT/BTC. It rounds to **100.016** at three decimal places and **100.02** for FIX tag 6 with local price precision. [Pinned average-price formatter](https://github.com/lehajamb/mockx/blob/c05b733957a50da8f0bb71d05382e208abf802d0/src/mockx/instruments.py#L177-L188)

Matching stops when B reaches zero leaves. A4 keeps its displayed reference and queue position at the still-crossing price. After the invariant check, feed observers receive four displayed executions in fill order. The market-data observer receives one final snapshot for the command, containing all four trades and the remaining ask. These are engine publication boundaries. The gateway schedules FIX delivery separately for each session. [End-of-command publication](https://github.com/lehajamb/mockx/blob/c05b733957a50da8f0bb71d05382e208abf802d0/src/mockx/engine.py#L319-L330) · [FIX delivery](https://github.com/lehajamb/mockx/blob/c05b733957a50da8f0bb71d05382e208abf802d0/src/mockx/gateway.py#L2086-L2160)

## Reproduce the trace

From the checkout root in the MockX Python environment, run the synthetic fixture. It submits the resting orders and the buy through the engine and checks the observer output and FIX field mapping. [Executable fixture](../../tests/test_migration_four_fill.py)

```console
python -m pytest -q tests/test_migration_four_fill.py
```

To run the same assertions against the frozen Python implementation, use a second checkout. These PowerShell commands copy the fixture introduced with T1 into that checkout and run it there.

```powershell
git worktree add --detach ../mockx-python-reference c05b733957a50da8f0bb71d05382e208abf802d0
Copy-Item tests/test_migration_four_fill.py ../mockx-python-reference/tests/
Push-Location ../mockx-python-reference
try {
    python -m pytest -q tests/test_migration_four_fill.py
} finally {
    Pop-Location
}
```
