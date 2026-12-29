# Open findings at `7313bb07`

**Hold the merge for 06-C01 and 06-C02.** A cancel removed another instrument’s quote, and a participant traded against its own seed order. The final review also found two reporting errors. All four failures reproduced on `a3e192b6` and survived the branch. None showed a worse outcome on the branch for the matched trigger.

[Review and revision key](README.md) · [Download the reproduction evidence](mockx-review-a3e192b.zip)

The `06-` numbers belong to the final review. The `initial-` numbers belong to round 01. The comparison below separates each original example from its broader rule. Source coordinates in this file refer to `7313bb07b4094d2a9dba9c889b92258acaad1999`. Python modules are under `src/mockx/`. Compare the indicated file under `final/results/a3e192b6/` and `final/results/7313bb07/` in the archive.

| Final ID | Does it break the original acceptance case? | Did the branch worsen it? |
| --- | --- | --- |
| 06-C01 · High | No for initial-C02, which submits a new order. The cancel breaks the same instrument-safety rule through another message type. | No. Both revisions remove X on a cancel naming Y. |
| 06-C02 · High | The initial-C01 text-owner fixture passes. **Yes for the broader same-participant rule** when both files accept numeric 7. | No. The direct seed traded on both. Merged ownership changed internally, but the four-lot self-fill persisted. |
| 06-C03 · Medium | No. Initial-C08 checks the midpoint of two quotes. This is the weighted average of executions. | No. The same correct fills yield the same incorrect average. |
| 06-C04 · Medium | No for initial-C10’s rendered spread or initial-C08’s eight-place midpoint. The session data still violates the broader same-sequence consistency rule. | No deterioration in the recorder. The live spread improved, making the existing discrepancy visible. |

## 06-C01 — A cancel naming Y removes a bid on X

![06-C01 expected rejection and observed removal](gifs/06-C01.gif)

**High · Merge blocker · Also reported as 05-F03.** The instrument names differ across the two probes. Both send an exchange-symbol identifier without tag 55 and cancel the wrong instrument.

**Source** — `gateway.py:181–191`, `engine.py:293–306` and `configs/FIX44.xml:426–438, 2387–2391, 3816–3824`.

**Reproduce** — On a cent grid, submit a one-lot bid A on X at 100.00. At the same timestamp queue `35=F 11=C 41=A 54=1 38=1 22=8 48=Y` without `55`. Use 20 ms network, 5 ms engine and 3 ms session delays. Inspect the book at 18 ms, the reply at 28 ms and the next eligible sell on X.

**Expected** — Reject with `35=9 102=99 434=1 39=0`. Keep one lot at sequence 1 so the sell fills.

**Observed** — The parser dropped the alternate instrument. X had zero lots at sequence 2. The reply was `35=8 39=4 55=X` and the sell did not trade. Adding `55=Y` alone restored the rejection. A matching alternate X cancelled successfully. A router can withdraw eligible liquidity without detecting a routing error.

**Evidence** — `gateway.txt` under `cross-instrument cancel` and `control later fill`, `final/matrix/gateway-controls.txt` and `final/tcp/peer-source.txt`. The separate sequential wire fixture stamps the cancellation at 74 ms after a control, then delivers it at 84 ms.

**Release check** — Reject the mismatched alternate symbol, preserve matching, ID-only, stale and cross-session behaviour, and verify duplicate retries and the following sell. No fix verified.

## 06-C02 — Equivalent numeric owners trade with each other

![06-C02 expected cancellations and observed self-fill](gifs/06-C02.gif)

**High · Merge blocker · Also reported as 02-R02, 03-F01, 04-F01 and 05-F02.** Earlier runs used 42. The final run used 7. Both fixtures compared a seed string with a numeric FIX mapping.

**Source** — `config_io.py:27–43`, `main.py:107–117`, `gateway.py:53–76, 108–120` and `engine.py:101–104, 124–143, 451–464`.

**Reproduce** — Seed a four-lot sell at 100 on a unit grid with unquoted `participant_id: 7`. Set `fix.session_participants.CLIENT1` to unquoted `7`. Cross with a four-lot CLIENT1 buy, using 2 ms network and 1 ms engine delay. Compare direct and inherited ownership, then repeat after reset.

**Expected** — Equal accepted participants cancel both remainders with no trade and buyer `39=4 14=0`. Ambiguous identities should fail validation before trading.

**Observed** — The seed resolved to string `'7'` and the FIX owner to integer `7`. Both filled at 2 ms. The buyer received `39=2 14=4` at 3 ms. This adds 400 of artificial notional and can trigger a false hedge. Quoting only the FIX mapping restored both cancellations. Two live numeric owners also cancelled. Different owners traded.

**Evidence** — `config.txt` under `direct-7`, `merged-7`, `merged-P`, `quoted-7` and `both-live-7`, plus `final/tcp/fill-source-numeric.txt` and `final/tcp/fill-source-quoted.txt`. On the base the merged seed fell back to `bot1`. The direct case isolates the type mismatch independently of the merge fix.

**Release check** — Exercise direct and merged YAML, JSON, aliases and full session keys through reset. Preserve literal text including leading zeroes. Equal admitted owners must never trade. The supported treatment of explicitly typed non-text IDs still needs a decision. No fix verified.

## 06-C03 — FIX AvgPx loses terminating fractional ticks

![06-C03 half-tick average rounds down to the first fill](gifs/06-C03.gif)

**Medium · Also reported as 05-F05.** The earlier near-zero sweep rounded up. The same precision cap rounds down around 1.00.

**Source** — `engine.py:505–508, 568–570`, `models.py:149–165`, `gateway.py:315` and `metrics.py:194–201`. Compare the midpoint-only allowance at `api.py:58`.

**Reproduce** — With tick `0.00000001`, lot 1 and default display precision, sweep one lot at `1.00000000` and one at `1.00000001`. Repeat with three lots at the first price. Process at 1 ms with zero network delay.

**Expected** — Tag 6 and the recorder represent `1.000000005` for equal fills and `1.0000000025` for 3 to 1.

**Observed** — Both tag 6 values were `1.00000000`. Both recorded averages were `1.0`. The equal-lot numerator was exactly 200000001 tick-lots and the individual fills were correct. A two-tick gap restored the equal-lot result. Execution-cost comparisons lose real differences.

**Evidence** — `prices.txt` under `sweep x2` and `final/tcp/fill-source-numeric.txt`. The TCP fixture used its own 5 ms processing and 6 ms delivery times.

**Release check** — Compare the reported average against the actual fills for equal and unequal lots, whole ticks, repeating fractions and zero fills. An extra decimal place alone misses the 3-to-1 example. No fix verified.

## 06-C04 — The outgoing session batch records a locked book

![06-C04 one-tick spread becomes zero in the batch](gifs/06-C04.gif)

**Medium · Also reported as 02-R05, 03-F05, 04-F05 and 05-F07.** Earlier reports varied in severity. These are observations of the same derived spread.

**Source** — `metrics.py:28–35, 136–158`, `api.py:47–67` and `questdb_writer.py:95–119`.

**Reproduce** — At a `1e-12` tick, bid 100000 and offer one tick higher. Compare REST, WebSocket and RAM at sequence 2. End the session and decode the ILP v2 buffer. Repeat with a 16-tick gap and a small bid.

**Expected** — The serialized spreads are `1e-12` and `1.6e-11`.

**Observed** — Converting the two quotes separately to DOUBLE before subtraction produced `0.0` and `1.4551915228366852e-11`. With a one-tick bid the same one-tick gap survived serialization. At the head the live one-tick spread was correct while analytics saw a locked book. For 100.07 and 100.08, the derived midpoint was `100.07499999999999` instead of `100.075`.

**Evidence** — `batch.txt` and `prices.txt`. The batch ran twice on each of two venues, with 0 and 6 ms network latency. Verification ends at the encoded bytes. There was no live database readback.

**Release check** — Compare derived fields against exact tick arithmetic before a single conversion to DOUBLE. Check ordinary and extreme prices, one-sided depth and reset. No fix verified.

## Two earlier findings outside the round 06 list

The last historical evidence for these two triggers was at `77b5509f`. Both already failed at `a3e192b6`. Separate isolated checks at `7313bb07` confirmed both failures. These checks do not change the four IDs or the merge recommendation of round 06.

| Earlier finding | Trigger, result and control | Evidence inside the archive |
| --- | --- | --- |
| [05-F01 · High](gifs/05-F01.gif) | Join `/ws/X` just before a 1 ms advance releases a bid and ask. Two runs delivered `1, 2, 0` to the joining socket, leaving an empty snapshot while REST and a fresh client had both quotes at 2. Waiting for the first frame yielded `0, 1, 2`. The barrier shows reachability, not frequency. | `middle/views.txt` and `rechecks/join.txt`. See `api.py:219–233, 322–324, 346–351`. The head recheck measured frames. The original Chrome observation is historical. |
| [05-F06 · Medium](gifs/05-F06.gif) · 03-F04 and 04-F04 | At sequence 4 the venue lists `A/B` and holds a bid at 1.00. Request `A%2FB`. Book and UI returned 404, WebSocket 403 on both resets. `A-B` and literal `A%2FB` via `A%252FB` worked. A client cannot reach the listed pair. | `middle/views.txt` and `rechecks/live.txt`. See `api.py:127–144, 183, 212`. The earlier `BTC/USD` fixture exercises the same route split. |

The pending-cancel case is **05-F04**. The identical suffix in **03-F04** and **04-F04** identifies the slash-route finding.
