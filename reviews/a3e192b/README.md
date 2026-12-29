# MockX correctness review · a3e192b6 to 7313bb07

**10 original scenarios fixed · 3 regressions introduced and corrected during the branch · 84 of 84 matrix cases passed at the tested head**

> **Hold the merge.** Round 06 found that a cancel can remove a quote on another instrument (06-C01) and that an accepted participant configuration can produce a self-trade (06-C02). Both also failed on the base. The full Windows suite aborted during QuickFIX teardown.

The four commits repair order identity, seed loading, FIX reports and book displays. The original cases comprise two high, five medium and three lower impact failures. Only initial-C01 first failed with [PR #3](https://github.com/lehajamb/mockx/pull/3) relative to its first parent. Initial-C02 through initial-C10 already failed on that parent. PR #3 had addressed parts of the ID and midpoint paths.

**Target** — `origin/main` at `a3e192b6bcb0694142ba12137ccc00ccd65dc7de`.  
**Tested head** — `fix/mockx-review-regressions-followup` at `7313bb07b4094d2a9dba9c889b92258acaad1999`.

[Download the sanitised reproduction evidence and all GIFs](mockx-review-a3e192b.zip) · [Open findings and release checks](open-findings.md)

The ZIP includes the case records, runnable probes, comparison results, test and teardown records, all GIFs and checksums. Extract it before running a probe. Start with `README.md` and `early/REPLAY.md`. The supplied scripts use disposable revision copies. The archive contains no project checkout.

## Reproduction environment

Start with a disposable copy of the tested revision and install its requirements. Use the external clock, seed 42, zero random rejections and zero forced partial fills. Start from a fresh book and drain scheduled responses. Times below are simulated. The engine examples use 2 ms network and 1 ms engine delay. FIX uses 20 ms and 5 ms, with 3 ms extra for CLIENT1. The book examples use 0 ms and 1 ms.

Run each selector from the tested head with its `src` first on `PYTHONPATH`. For the failing comparison, keep the same tests and point imports at the isolated base. The archive’s `early/REPLAY.md` gives the commands. Each JSON file in `early/` pairs failure and correction records. Head filenames below are relative to `final/results/7313bb07/` unless a directory is given. The GIFs illustrate the recorded failures. Their labels refer to the round indicated by the filename.

# Confirmed bugs

## High impact

### initial-C01 — Merged YAML seed ownership disappears and a self-cross trades

![initial-C01 — Merged YAML seed ownership disappears and a self-cross trades](gifs/initial-C01.gif)

**Source at `a3e192b6`** — [engine.py:87–91](https://github.com/lehajamb/mockx/blob/a3e192b6bcb0694142ba12137ccc00ccd65dc7de/src/mockx/engine.py#L87-L91) · [engine.py:107–110](https://github.com/lehajamb/mockx/blob/a3e192b6bcb0694142ba12137ccc00ccd65dc7de/src/mockx/engine.py#L107-L110) · [engine.py:139–143](https://github.com/lehajamb/mockx/blob/a3e192b6bcb0694142ba12137ccc00ccd65dc7de/src/mockx/engine.py#L139-L143) · [engine.py:453–474](https://github.com/lehajamb/mockx/blob/a3e192b6bcb0694142ba12137ccc00ccd65dc7de/src/mockx/engine.py#L453-L474)

**Trigger** — Seed a four-lot S1 ask at 100 on a unit grid. Set alias `bot1` and inherit participant P through `<<: *owner`. Buy four at 100 as P on S2.

**Expected** — Both remainders cancel. The trade count stays zero.

**Observed on the base** — The seed belonged to `bot1`. By 3 ms both orders had filled in one four-lot trade at sequence 2. An explicit P avoided the trade.

**Client impact** — A participant can fill its own quote and trigger a hedge on artificial volume.

**Fix `fc23dbc4` and result at `7313bb07`** — Resolve merge keys while preserving literal IDs. Both runs kept P and `001`, cancelled both sides and recorded zero trades.

**Related cases** — 02-R07 concerns a literal merge marker. 06-C02 still permits a numeric owner mismatch.

**Reproduce** — `python -B -m pytest -q -p no:cacheprovider "tests/test_config_and_seeds.py::test_yaml_seed_merge_preserves_participant_for_cross_session_self_trade"`

**Evidence** — `early/initial-C01.json` · `final/results/7313bb07/config.txt` (merged-P)

### initial-C02 — A new FIX order with no Symbol fills against literal UNKNOWN

![initial-C02 — A new FIX order with no Symbol fills against literal UNKNOWN](gifs/initial-C02.gif)

**Source at `a3e192b6`** — [gateway.py:135–148](https://github.com/lehajamb/mockx/blob/a3e192b6bcb0694142ba12137ccc00ccd65dc7de/src/mockx/gateway.py#L135-L148) · [gateway.py:157–162](https://github.com/lehajamb/mockx/blob/a3e192b6bcb0694142ba12137ccc00ccd65dc7de/src/mockx/gateway.py#L157-L162) · [configs/FIX44.xml:2387–2391](https://github.com/lehajamb/mockx/blob/a3e192b6bcb0694142ba12137ccc00ccd65dc7de/configs/FIX44.xml#L2387-L2391) · [configs/FIX44.xml:3824](https://github.com/lehajamb/mockx/blob/a3e192b6bcb0694142ba12137ccc00ccd65dc7de/configs/FIX44.xml#L3824)

**Trigger** — List REAL and UNKNOWN. Have CLIENT2 offer one UNKNOWN at 100.00. At 28 ms send a CLIENT1 buy with `35=D 48=REAL 22=8` and no `55`.

**Expected** — Reject the unresolved buy and leave the UNKNOWN ask live. An explicit `55=UNKNOWN` must still trade.

**Observed on the base** — The parser substituted UNKNOWN. Both clients received a fill on that instrument stamped at 46 ms and delivered by 56 ms. No ask remained.

**Client impact** — A router can report a position in the wrong instrument.

**Fix `fc23dbc4` and result at `7313bb07`** — Reject a missing Symbol and echo the alternate identifiers. The head returned `39=8 103=1` without 55 and kept one UNKNOWN lot. In the timed TCP replay the report retained `48=REAL 22=8` at 56 ms. Explicit UNKNOWN traded.

**Related cases** — 06-C01 uses a cancel (`35=F`). Its distinct instrument check remains open.

**Reproduce** — `python -B -m pytest -q -p no:cacheprovider "tests/test_fix_rejections.py::test_missing_symbol_cannot_trade_on_the_literal_unknown_instrument"`

**Evidence** — `early/initial-C02.json` · `final/results/7313bb07/gateway.txt` (new Y without 55, using Y as the alternate symbol) · `rechecks/ordered-out.txt`

## Medium impact

### initial-C03 — A rejected replacement leaves its request ID available

![initial-C03 — A rejected replacement leaves its request ID available](gifs/initial-C03.gif)

**Source at `a3e192b6`** — [gateway.py:208–220](https://github.com/lehajamb/mockx/blob/a3e192b6bcb0694142ba12137ccc00ccd65dc7de/src/mockx/gateway.py#L208-L220) · [gateway.py:249–276](https://github.com/lehajamb/mockx/blob/a3e192b6bcb0694142ba12137ccc00ccd65dc7de/src/mockx/gateway.py#L249-L276) · [main.py:149–152](https://github.com/lehajamb/mockx/blob/a3e192b6bcb0694142ba12137ccc00ccd65dc7de/src/mockx/main.py#L149-L152) · [engine.py:265–273](https://github.com/lehajamb/mockx/blob/a3e192b6bcb0694142ba12137ccc00ccd65dc7de/src/mockx/engine.py#L265-L273)

**Trigger** — At time zero submit buy A for one at 100.00, a sell-side replacement B of A at 100.005 on a cent grid, then buy B at 100.00 in the same session.

**Expected** — The off-grid request claims B when processed. The new B rejects as a duplicate. Only A rests.

**Observed on the base** — At 18 ms the replacement failed with `102=99` but the new B succeeded. By 28 ms two lots rested at sequence 2. An on-grid wrong-side replacement already protected B.

**Client impact** — A retry can double the outstanding quantity depending on which validation step fails first.

**Fix `fc23dbc4` and result at `7313bb07`** — Reserve supplied IDs when scheduled parse rejects execute. The G variant in the head matrix requires duplicate `103=6` and sequence 1. The TCP replay confirmed `102=99` then `103=6` by 28 ms, with one lot on A.

**Related cases** — 02-R01 covers blank retries. The new claim exposed 02-R03 for generated cancellation IDs.

**Reproduce** — `python -B -m pytest -q -p no:cacheprovider "tests/test_fix_rejections.py::test_parse_reject_claims_id_before_next_new_in_same_session[G]"`

**Evidence** — `early/initial-C03.json` · `final/matrix/7313bb07.txt` (G variant and the D/F controls) · `rechecks/ordered-out.txt`

### initial-C04 — Cancelling a rejected duplicate removes its live owner

![initial-C04 — Cancelling a rejected duplicate removes its live owner](gifs/initial-C04.gif)

**Source at `a3e192b6`** — [engine.py:617–628](https://github.com/lehajamb/mockx/blob/a3e192b6bcb0694142ba12137ccc00ccd65dc7de/src/mockx/engine.py#L617-L628) · [engine.py:274–275](https://github.com/lehajamb/mockx/blob/a3e192b6bcb0694142ba12137ccc00ccd65dc7de/src/mockx/engine.py#L274-L275) · [engine.py:316–338](https://github.com/lehajamb/mockx/blob/a3e192b6bcb0694142ba12137ccc00ccd65dc7de/src/mockx/engine.py#L316-L338)

**Trigger** — Submit A for four at 100, then another A for one at 99 in S2. At 3 ms call `cancel_order(2)` on the rejected duplicate. Drain to 6 ms.

**Expected** — Order 2 stays rejected. Order 1 keeps four lots at 100 and its place in the queue.

**Observed on the base** — The helper looked up A again and cancelled order 1. REST showed an empty bid side at sequence 2. A distinct second ID preserved the owner.

**Client impact** — A Python client can withdraw the wrong quote and change who receives the next fill.

**Fix `fc23dbc4` and result at `7313bb07`** — Check the internal target against the owner of the ID. The head retained four lots on order 1 and left order 2 rejected.

**Related cases** — 02-R03 concerns generation of a fresh ID. 05-F04 concerns an unvalidated pending target. Neither requires a rejected duplicate.

**Reproduce** — `python -B -m pytest -q -p no:cacheprovider "tests/test_engine_invariants.py::test_cancel_by_internal_id_cannot_cancel_the_owner_of_a_rejected_duplicate"`

**Evidence** — `early/initial-C04.json` · `final/results/7313bb07/cancel.txt` (rejected-duplicate)

### initial-C05 — Replacing a rejected order on a missing symbol stops the queue

![initial-C05 — Replacing a rejected order on a missing symbol stops the queue](gifs/initial-C05.gif)

**Source at `a3e192b6`** — [engine.py:242–247](https://github.com/lehajamb/mockx/blob/a3e192b6bcb0694142ba12137ccc00ccd65dc7de/src/mockx/engine.py#L242-L247) · [engine.py:340–358](https://github.com/lehajamb/mockx/blob/a3e192b6bcb0694142ba12137ccc00ccd65dc7de/src/mockx/engine.py#L340-L358) · [latency.py:109–122](https://github.com/lehajamb/mockx/blob/a3e192b6bcb0694142ba12137ccc00ccd65dc7de/src/mockx/latency.py#L109-L122)

**Trigger** — Through the engine, submit market buy A on absent Y. After its rejection at 3 ms, queue replacement R on configured X, then valid buy B on X. Advance to 6 ms.

**Expected** — Deliver the replace rejection before B’s acknowledgement in the same advance and empty the queue.

**Observed on the base** — At 5 ms `KeyError('Y')` interrupted processing. B remained pending. A second drain posted B but never returned R’s rejection.

**Client impact** — Replay time stops early and an order manager can wait indefinitely for the missing response.

**Fix `fc23dbc4` and result at `7313bb07`** — Handle a missing book in replace validation. B rested with no pending events. The head test also checks the reject and acknowledgement order.

**Related cases** — 02-R04 and 05-F04 affect an immediate cancel while A is pending. Here A has already rejected.

**Reproduce** — `python -B -m pytest -q -p no:cacheprovider "tests/test_engine_invariants.py::test_replace_after_unknown_symbol_rejection_does_not_interrupt_next_order"`

**Evidence** — `early/initial-C05.json` · `final/results/7313bb07/cancel.txt` (replace-missing)

### initial-C06 — Numeric configuration changes which orders are on the grid

![initial-C06 — Numeric configuration changes which orders are on the grid](gifs/initial-C06.gif)

**Source at `a3e192b6`** — [cli.py:34–35](https://github.com/lehajamb/mockx/blob/a3e192b6bcb0694142ba12137ccc00ccd65dc7de/src/mockx/cli.py#L34-L35) · [main.py:65–70](https://github.com/lehajamb/mockx/blob/a3e192b6bcb0694142ba12137ccc00ccd65dc7de/src/mockx/main.py#L65-L70) · [models.py:75–85](https://github.com/lehajamb/mockx/blob/a3e192b6bcb0694142ba12137ccc00ccd65dc7de/src/mockx/models.py#L75-L85) · [engine.py:105–106](https://github.com/lehajamb/mockx/blob/a3e192b6bcb0694142ba12137ccc00ccd65dc7de/src/mockx/engine.py#L105-L106)

**Trigger** — Set numeric `tick_size` to `0.10000000000000001` in YAML and JSON. Start separate books with a one-lot bid at `0.3` and `0.30000000000000003`. Repeat with a quoted step.

**Expected** — Reject `0.3` and accept the exact three-tick multiple `0.30000000000000003`.

**Observed on the base** — The loader rounded the step to `0.1` before validation and reversed both decisions. Quoting the step worked.

**Client impact** — Changing only the representation of a grid value changes starting liquidity and admission.

**Fix `fc23dbc4` and result at `7313bb07`** — Read ordinary decimal steps exactly. Tick and lot conversions agreed in both formats. The isolated seed replay also rejected `0.3` and rested the exact three-tick bid in each file format.

**Related cases** — 02-R06 is an older base-60 grid issue. 03-F02 and 04-F02 identify the introduced tagged seed-count case. Both paths reject base-60 floats from `77b5509f`.

**Reproduce** — `python -B -m pytest -q -p no:cacheprovider "tests/test_config_and_seeds.py::test_numeric_config_preserves_exact_grid"`

**Evidence** — `early/initial-C06.json` · `final/results/7313bb07/config.txt` (tick_size and lot_size rows) · `rechecks/inputs.txt`

### initial-C07 — A sell-short rejection reports a buy

![initial-C07 — A sell-short rejection reports a buy](gifs/initial-C07.gif)

**Source at `a3e192b6`** — [gateway.py:148–150](https://github.com/lehajamb/mockx/blob/a3e192b6bcb0694142ba12137ccc00ccd65dc7de/src/mockx/gateway.py#L148-L150) · [gateway.py:163–170](https://github.com/lehajamb/mockx/blob/a3e192b6bcb0694142ba12137ccc00ccd65dc7de/src/mockx/gateway.py#L163-L170) · [gateway.py:331–339](https://github.com/lehajamb/mockx/blob/a3e192b6bcb0694142ba12137ccc00ccd65dc7de/src/mockx/gateway.py#L331-L339) · [configs/FIX44.xml:4011–4016](https://github.com/lehajamb/mockx/blob/a3e192b6bcb0694142ba12137ccc00ccd65dc7de/configs/FIX44.xml#L4011-L4016)

**Trigger** — Send `35=D` for one REAL at 100.00 with dictionary-valid sell-short side `54=5`. Inspect the execution report by 28 ms.

**Expected** — Reject the unsupported instruction and echo `54=5`.

**Observed on the base** — The reject carried `35=8 39=8 54=1 103=99` at sequence 0. An ordinary off-grid sell retained side 2.

**Client impact** — The rejection identifies the wrong side, which can break order reconciliation.

**Fix `fc23dbc4` and result at `7313bb07`** — Retain the submitted fields when a request has no supported enum. The head returned `54=5` on the wire and kept `40=4` and `59=4` in separate application controls.

**Related cases** — The type and time-in-force substitutions are variants of this failure. No separate introduced regression was identified.

**Reproduce** — `python -B -m pytest -q -p no:cacheprovider "tests/test_fix_rejections.py::test_rejected_new_echoes_unsupported_fix_attributes[fields0]"`

**Evidence** — `early/initial-C07.json` · `final/results/7313bb07/gateway.txt` (short sale, stop limit, fill or kill) · `final/tcp/peer-source.txt` (wire request 11=S)

## Lower impact

### initial-C08 — A one-tick book loses its half-tick midpoint

![initial-C08 — A one-tick book loses its half-tick midpoint](gifs/initial-C08.gif)

**Source at `a3e192b6`** — [api.py:47–60](https://github.com/lehajamb/mockx/blob/a3e192b6bcb0694142ba12137ccc00ccd65dc7de/src/mockx/api.py#L47-L60) · [api.py:321–326](https://github.com/lehajamb/mockx/blob/a3e192b6bcb0694142ba12137ccc00ccd65dc7de/src/mockx/api.py#L321-L326) · [models.py:149–163](https://github.com/lehajamb/mockx/blob/a3e192b6bcb0694142ba12137ccc00ccd65dc7de/src/mockx/models.py#L149-L163)

**Trigger** — Quote `1.00000000` and `1.00000001` at an eight-place tick. Advance 1 ms. Compare REST, fresh and live WebSockets, rendered HTML and the recorded book at sequence 2.

**Expected** — Each view gives `1.000000005`.

**Observed on the base** — The eight-place cap made the midpoint equal to the bid in REST, both sockets and Chrome. The recorder held `1.000000005`. Seven places worked.

**Client impact** — A live midpoint signal can disagree with the recorded session.

**Fix `fc23dbc4` and result at `7313bb07`** — Allow the extra half-tick digit for book midpoints. REST, WebSocket, HTML and Node agreed at sequence 2. The isolated RAM comparison and Chrome snapshot both returned `1.000000005`.

**Related cases** — 06-C03 concerns weighted execution prices. 06-C04 concerns derived telemetry. Neither is the original live midpoint calculation.

**Reproduce** — `python -B -m pytest -q -p no:cacheprovider "tests/test_session_boundaries.py::test_half_tick_midpoint_matches_rest_on_websocket_snapshot_and_update[0.00000001-100000000-1.000000005]"`

**Evidence** — `early/initial-C08.json` · `final/results/7313bb07/prices.txt` (eight-place depth) · `rechecks/inputs.txt` · `rechecks/live.txt`

### initial-C09 — Optional feed aliases prevent REST-only startup

![initial-C09 — Optional feed aliases prevent REST-only startup](gifs/initial-C09.gif)

**Source at `a3e192b6`** — [main.py:82–88](https://github.com/lehajamb/mockx/blob/a3e192b6bcb0694142ba12137ccc00ccd65dc7de/src/mockx/main.py#L82-L88) · [feeds.py:60–71](https://github.com/lehajamb/mockx/blob/a3e192b6bcb0694142ba12137ccc00ccd65dc7de/src/mockx/feeds.py#L60-L71) · [feeds.py:115–117](https://github.com/lehajamb/mockx/blob/a3e192b6bcb0694142ba12137ccc00ccd65dc7de/src/mockx/feeds.py#L115-L117) · [cli.py:90–97](https://github.com/lehajamb/mockx/blob/a3e192b6bcb0694142ba12137ccc00ccd65dc7de/src/mockx/cli.py#L90-L97)

**Trigger** — Disable FIX, QuestDB, ITCH and GLIMPSE. Start the CLI with `MÜNICH-01`, then with `Δ` and `Σ` together. Request `/symbols`.

**Expected** — The venue starts with the original names and distinct eight-byte ASCII aliases.

**Observed on the base** — Strict ASCII hashing failed before REST started and the CLI exited 1. The ASCII control and each Greek symbol alone worked.

**Client impact** — An integration using only REST cannot start a supported symbol set.

**Fix `fc23dbc4` and result at `7313bb07`** — Hash the original name as UTF-8. Both isolated CLI launches returned HTTP 200. The six-symbol recovery fixture consumed sequences 20–25 and expected 26 next.

**Related cases** — 05-F06 concerns an advertised slash symbol after startup. It is separate from alias generation.

**Reproduce** — `python -B -m pytest -q -p no:cacheprovider "tests/test_api_and_gateway.py::test_rest_only_venue_accepts_unicode_symbols_requiring_itch_aliases"`

**Evidence** — `early/initial-C09.json` · `final/results/7313bb07/aliases.txt` (Unicode and six-symbol fixtures) · `rechecks/cli.txt`

### initial-C10 — Chrome displays zero spread for distinct quotes

![initial-C10 — Chrome displays zero spread for distinct quotes](gifs/initial-C10.gif)

**Source at `a3e192b6`** — [templates/book.html:144–157](https://github.com/lehajamb/mockx/blob/a3e192b6bcb0694142ba12137ccc00ccd65dc7de/templates/book.html#L144-L157)

**Trigger** — Bid `100000.000000000000` and offer `100000.000000000001`. At sequence 2 apply the initial WebSocket frame to the rendered page.

**Expected** — Display the one-tick spread `0.000000000001`.

**Observed on the base** — The quote strings differed, but converting them to JavaScript numbers before subtraction displayed `0.000000000000`. The 11-place control worked.

**Client impact** — A user monitoring depth sees a locked market despite a positive gap.

**Fix `fc23dbc4` and result at `7313bb07`** — Compute the difference in ticks and send the formatted spread to the UI. The head DOM showed `0.000000000001`. A separate Chrome run showed one tick initially and three ticks after the best bid changed.

**Related cases** — 06-C04 loses the same gap in the recorder and ILP output. Its failure persists independently of the corrected display.

**Reproduce** — `python -B -m pytest -q -p no:cacheprovider "tests/test_session_boundaries.py::test_book_ui_preserves_half_tick_midpoint_on_first_websocket_message[0.000000000001-100000000000000000-100000.0000000000005]"`

**Evidence** — `early/initial-C10.json` · `final/results/7313bb07/prices.txt` (12-place depth at 100000) · `rechecks/live.txt`

# Three regressions introduced at `fc23dbc4`

These three triggers worked on the parent and failed after the initial fixes. Each was corrected before the final head. They are separate from the ten original examples. A failure count in pytest cannot establish when a defect began.

### 02-R03 — A rejected request blocks an internal cancel

![02-R03 generated cancel collides with an earlier rejected request](gifs/02-R03.gif)

**Medium · Source at `fc23dbc4`** — `src/mockx/gateway.py:259–265` and `src/mockx/engine.py:265–278, 615–629`.

Reject an off-grid order with ID `cxl-A-1`, then immediately cancel pending A by internal ID in that session. The base cancelled A because it had never claimed the rejected request’s ID. The first fix claimed the ID but generated it again. The cancel returned reason 6 and four lots remained live. A different session cancelled successfully.

**Fixed in `43bec1a6`** — Select an unused suffix within the session. At `7313bb07`, two prior rejected IDs lead to `cxl-A-3` for both pending and resting targets on X. A claim in another session still permits `cxl-A-1`. See `early/02-R03.json`, `middle/cancel.jsonl` and `cancel.txt` under `prior-reject-pending` and `prior-reject-resting`.

### 02-R07 — A literal seed ID prevents startup

![02-R07 bare literal merge marker fails to load](gifs/02-R07.gif)

**Lower · Source at `fc23dbc4`** — `src/mockx/config_io.py:26–35` and `src/mockx/engine.py:85, 104`.

Use bare `cl_ord_id: <<` as a seed value. The base served the bid. The first fix treated the value as a YAML merge tag and failed before serving REST. Quoting the value worked. Using a standalone ID isolates this regression from lost inherited ownership on the base.

**Fixed in `43bec1a6`** — Resolve merge keys and retain a literal value as text. Bare, quoted and explicit string variants preserved the ID alongside owner P through reset at `7313bb07`. See `early/02-R07.json`, `config.txt` and the matrix test `test_yaml_seed_merge_key_and_literal_client_id`.

### 03-F02 and 04-F02 — A fractional seed count becomes two lots

![03-F02 tagged seed count rounds into tradable depth](gifs/03-F02.gif)

**Medium · Source at `fc23dbc4`** — `src/mockx/config_io.py:15–23, 31–35` and `src/mockx/engine.py:85, 99–100`. [04-F02](gifs/04-F02.gif) reuses the same recording.

Set `qty_lots` or `price_ticks` to `!!float 0:02.00000000000000001`. The base rejected the fractional count. At `fc23dbc4` and `43bec1a6`, the fallback through a binary float admitted 2. A seed could create executable depth that should have failed validation.

**Fixed in `77b5509f`** — Reject YAML base-60 floats before conversion and report the input location. At `7313bb07` both count fields rejected. Ordinary `!!float 2.0` and the literal ID `0:02.0` remained valid. See `early/03-F02.json`, `middle/yaml.txt` and `config.txt`. The older untagged configuration problem below has a different baseline outcome.

## Other fixes and historical aliases

| Historical case | What changed and what the head proves |
| --- | --- |
| [02-R01](gifs/02-R01.gif) · blank FIX IDs | A blank replacement retry could trade or cancel on the base and first fix. `43bec1a6` rejects blank IDs while preserving significant padding. The matrix covers G and F retries and padded controls. |
| [02-R06](gifs/02-R06.gif) · grid variant grouped with 03-F02 and 04-F02 | A plain YAML grid value such as `1:00.00000000000000001` rounded to 60 on the base. `77b5509f` rejects this notation. Head tick and lot probes reject base-60 floats. Ordinary decimals stay exact. |
| [02-R04](gifs/02-R04.gif) · [03-F03](gifs/03-F03.gif) · [04-F03](gifs/04-F03.gif) · [05-F04](gifs/05-F04.gif) | **The pending-cancel defect predates the branch.** Cancelling an unvalidated order for MISSING raised `KeyError` on the base without any collision. With a prior `cxl-A-1`, the old duplicate rejection masked it. From `43bec1a6`, the suffix search reached the same lookup after claiming `cxl-A-2`. `7313bb07` skips book removal for pending orders. One cancellation accounts for all four lots, no stale new command revives A, and B rests. See `middle/cancel.jsonl` and the five pending-order matrix cases. |

# Open findings and merge decision

**Round 06 still recommends holding the merge for 06-C01 and 06-C02.** It confirmed four issues on both base and head. None of the four original-trigger comparisons got worse. These are separate from initial-C01 through initial-C10.

| Final ID | Impact and relationship to the original acceptance criteria | Worse on this branch? |
| --- | --- | --- |
| [06-C01](gifs/06-C01.gif) · High | A cancel naming Y removes X. The original missing-Symbol **new order** in initial-C02 passes. The cancel violates instrument safety on another message path. | No. X disappears on both. |
| [06-C02](gifs/06-C02.gif) · High | The original merged text owner in initial-C01 passes. Accepted numeric owners still break the broader self-cross rule because the seed and FIX mapping use different types. | No. Direct numeric owners self-fill on both. |
| [06-C03](gifs/06-C03.gif) · Medium | FIX AvgPx loses precision. The live quote midpoint in initial-C08 passes. Execution averages use a separate calculation. | No. Both lose the same fractional ticks. |
| [06-C04](gifs/06-C04.gif) · Medium | The session batch records zero spread. The browser spread in initial-C10 and the initial-C08 midpoint pass. The recorder still disagrees with live depth. | No. The batch was already wrong and the live display improved. |

Two older cases outside the final four also reproduced in isolated head checks. [05-F01](gifs/05-F01.gif) delivered WebSocket sequences `1, 2, 0` on a forced join. [05-F06](gifs/05-F06.gif) returned 404 for both HTTP routes and 403 for the socket on a listed slash symbol. See the [open-finding evidence and aliases](open-findings.md).

# Build and test results

The same five head test modules ran against each unchanged implementation. The matrix excluded one native QuickFIX socket test on every row. The count includes parameter variants. It measures test results, not distinct defects.

| Revision | Passed | Failed | Change tested |
| --- | ---: | ---: | --- |
| `a3e192b6bcb0694142ba12137ccc00ccd65dc7de` | 36 | 48 | Base and sole merge base |
| `fc23dbc4f799be77c6c9751d835e8bf5a0139860` | 67 | 17 | Original ten fixes on `fix/mockx-review-regressions` |
| `43bec1a65cc0d52f330a2df53b926da9f3d73f10` | 75 | 9 | Blank IDs, generated IDs and literal seed IDs |
| `77b5509fb6dce24b85b87ff128a4e80c06c4b033` | 81 | 3 | Base-60 floats rejected |
| `7313bb07b4094d2a9dba9c889b92258acaad1999` | 84 | 0 | Pending cancellation before book lookup |

**Full suite incomplete.** Round 06 used Windows, Python 3.13.14, QuickFIX 1.15.1, pytest 8.2.2 and Node 24.19.0. The full run and the isolated socket test aborted in QuickFIX `stop` with `0xC0000008` (exit −1073741816). A separate trace reached the last assertion before shutdown. The base also showed the shutdown exception. Received messages establish wire behaviour only.

The focused run passed 81 tests. The remaining suite passed 101 with one deselected. These runs overlap the matrix and each other. **Do not add them.** A reported precommit 102-test pass lacks a standalone transcript and cannot replace the final run. See `final/matrix/` and `final/suite/`.

The offline wheel included `mockx/config_io.py`. The Docker Linux engine was unavailable. The head has no verified Linux suite, live QuestDB readback, client Compose run or routed multicast result. Recovery matched the engine through ITCH sequence 25 with 26 next.

**Additional evidence** — Targeted replays in a disposable head export covered the two-session FIX timing, seed bid admission, the recorded midpoint, REST-only CLI startup, Chrome initial and changed prices, the WebSocket race and slash routes. These outputs live under `rechecks/`. They do not replace the historical matrix or full suite.

## Round and GIF index

Round 01 uses the prefix `initial-`. Rounds 02, 03–04, 05 and 06 reviewed `fc23dbc4`, `43bec1a6`, `77b5509f` and `7313bb07` respectively. The 03 and 04 core bundles are identical. Round 04 adds separate follow-up records. Repeated triggers, controls and parameter variants do not add findings.

The ten original illustrations appear above. Each remaining filename identifies the historical round and its own ID. A round 03 or 04 GIF is the same capture under two names. All 38 files decode to 13 distinct frames each, 6.46 seconds per infinite loop. The 18 ms label for initial-C03 is processing time. All three messages entered at time zero.

| Trigger and invariant | Historical illustrations | Disposition |
| --- | --- | --- |
| Space-only replacement and cancel retries | [02-R01](gifs/02-R01.gif) | Fixed in 43bec1a6 |
| Numeric owner mismatch | [02-R02](gifs/02-R02.gif) · [03-F01](gifs/03-F01.gif) · [04-F01](gifs/04-F01.gif) · [05-F02](gifs/05-F02.gif) · [06-C02](gifs/06-C02.gif) | Open · hold |
| Generated ID collides with rejected FIX request | [02-R03](gifs/02-R03.gif) | Fixed in 43bec1a6 |
| Pending cancel on unvalidated symbol, including collision variant | [02-R04](gifs/02-R04.gif) · [03-F03](gifs/03-F03.gif) · [04-F03](gifs/04-F03.gif) · [05-F04](gifs/05-F04.gif) | Fixed in 7313bb07 |
| Positive gap becomes zero in recording | [02-R05](gifs/02-R05.gif) · [03-F05](gifs/03-F05.gif) · [04-F05](gifs/04-F05.gif) · [05-F07](gifs/05-F07.gif) · [06-C04](gifs/06-C04.gif) | Open |
| Untagged base-60 grid step | [02-R06](gifs/02-R06.gif) | Fixed in 77b5509f · grouped with 03-F02 and 04-F02 in those reports |
| Literal merge marker stored as an ID | [02-R07](gifs/02-R07.gif) | Fixed in 43bec1a6 |
| Tagged base-60 fractional seed count | [03-F02](gifs/03-F02.gif) · [04-F02](gifs/04-F02.gif) | Fixed in 77b5509f |
| Advertised symbol with a slash | [03-F04](gifs/03-F04.gif) · [04-F04](gifs/04-F04.gif) · [05-F06](gifs/05-F06.gif) | Open · separately rechecked |
| Joining WebSocket receives a stale initial frame | [05-F01](gifs/05-F01.gif) | Open · separately rechecked |
| Alternate-only cancel removes a different instrument | [05-F03](gifs/05-F03.gif) · [06-C01](gifs/06-C01.gif) | Open · hold |
| Fractional execution average | [05-F05](gifs/05-F05.gif) · [06-C03](gifs/06-C03.gif) | Open |
