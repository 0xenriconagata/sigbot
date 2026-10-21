# sigbot Plan 2e: Settlement Value, a Gate for Today's Strategies, a Faster Ladder Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Act on the strategy critique of 2026-10-21 02:30 UTC (8.2 days of practice).
- `/status` shows what the account should be worth at settlement, not only at sell prices.
- The live10 gate measures the strategies that trade today.
- Baskets get more capital in live, and the stages climb fast enough to use it before the tournament ends.

**Architecture:**
- `report.py` gains `settlement_value()`, which the engine's status text uses.
- `practice_results()` computes the gate's P&L over the strategies in `STRATEGIES` only, counting their open positions at the bid.
- `Settings` gains `fav_base`, `fav_cap` and `arb_cap`: favourites stay sized as in practice, and baskets get the rest of the deploy cap.
- `gate.py` drops the gap study and the live80 date, and shortens the days each live stage needs.

**Tech Stack:** Python 3.12 (server) / 3.14 (PC), pytest, SQLite. No new dependencies.

**Spec:** `docs/superpowers/specs/2026-10-09-sigbot-design.md` (§3.1, §3.4 and §4 are amended by this plan). Read it with this plan and the Plan 2d decision record, `docs/superpowers/plans/2026-10-14-sigbot-plan-2d-baskets-and-favourites-ledger.md`.

## Why (the critique, 2026-10-21, practice since 2026-10-12, start cash 100,000)

- `/status` said 98,910. It marks every holding at its sell price, but baskets and favourites are held to settlement. Valued at settlement, the account is about 100,800 (+0.8%):

  | Item | Amount |
  |---|---|
  | conv realized (switched off 2026-10-15) | −1,044 |
  | arb realized | +306 |
  | arb locked in held baskets | +722 |
  | favourites (40 races, cost 12,163) at their fair values | +718 |
  | the 5 conv positions still open | ≈ +100 |

- The live10 gate's "uncontested simulated P&L" (−147) still holds conv's −1,072 of closed round trips, and leaves favourites out entirely. It cannot open on the strategy mix that trades now.
- The basket cap is full: 23,990 of 24,000 (60% of the 40,000 practice cap) since about Oct 16. Since then baskets only churn tiny amounts.
- 14 days are left (the tournament ends 2026-11-04 17:00 UTC). Under the current ladder, live80 cannot start before Nov 1:
  - live10 (10,000) needs 3 days;
  - live40 (40,000) needs 3 more days and a gap study of the switched-off conv;
  - live80 (80,000) needs 3 more days, and not before Nov 1.

## Rulings

1. **Settlement value** = cash, plus each holding valued at settlement, plus (live) the owner's positions at the bid. A holding at settlement is valued as follows:
   - **basket legs:** their cost plus `locked_profit`. Legs beyond the complete sets count for nothing, as the report already counts them.
   - **favourites:** at the latest saved fair value, or at `fair_entry` when none is saved, or at the bid when neither exists.
   - **anything else:** at the bid.
2. **"Since start":**
   - in paper, the change since `PAPER_START_CASH`;
   - in live, the change since the equity of the first live heartbeat;
   - left out while unknown.
   The dashboard is not changed (deferred).
3. **The gate counts the strategies in `STRATEGIES`, not a date.**
   - This meets the owner's aim, "since the Oct 15 deploy, without conv": conv is out entirely, including its exits after Oct 15.
   - The baskets bought before Oct 15 are the same strategy, so they still count.
   - No date is hard-coded.
4. **In the gate, open positions of counted strategies count at their last recorded bid**, at cost when there is none, and only when uncontested. This is the rule `live_pnl` already uses, so the gate stays conservative: a favourite's fair value is unproven until settlement.
   - `sigbot report`'s last line now names what it counts.
   - The breakdown lines above it still show every strategy.
5. **Favourites are sized from `fav_base = min(deploy cap, FAV_SIZING_CAP)`**, with `FAV_SIZING_CAP` 40,000. Their cap (`fav_base × FAV_CAP_FRAC`) and stakes (`fav_base × FAV_STAKE_FRAC`) never grow past what practice tested: 16,000 in all and 800 a race. More favourites would mean more correlated election-night risk.
6. **Baskets get the deploy cap minus the favourites' cap** (0 when `fav` is not in `STRATEGIES`, so switching favourites off frees their room for baskets): `arb_cap = min(deploy cap × ARB_CAP_FRAC, deploy cap − fav_cap)`, with the `ARB_CAP_FRAC` default raised to 1.0 so it only acts as a ceiling.

   | Stage | Basket cap | Favourite cap | Note |
   |---|---|---|---|
   | paper, live40 | 24,000 | 16,000 | as now |
   | live10 | 6,000 | 4,000 | as now |
   | live80 | 64,000 | 16,000 | baskets were 48,000 |
7. **Ladder:** live40 opens after 1 day of live10, and live80 after 2 days of live40.
   - Errors count over that many days: "in the last day" or "in the last 2 days".
   - Live P&L ≥ 0 is still required.
   - live10 still needs 2 days of practice.
   - Example timeline: deployed and live10 on Oct 22, live40 on Oct 23, live80 on Oct 25, leaving about 10 days at 80,000.
8. **The live40 gap study and `LIVE80_FROM` are removed.**
   - The gap study measured what pays the fair-value short holds, which are off.
   - The live80 date was for election-week conv risk.
   - `sigbot gate` and the dashboard then need no API call for any gate.
9. **Unchanged:**
   - stage deploy caps (10k / 40k / 80k);
   - cash floor 20,000;
   - race cap 8%;
   - net-direction cap 10%;
   - daily loss stop 3%;
   - every strategy rule.
   With an account of about 99,500, the cash floor keeps live80 from using its last ~500.

**What to expect (honest):**
- The bigger basket cap matters only in live80. The Oct 15 review saw about 50,000 of capital in races that carry a basket edge most of the time, worth about +1,000 at roughly 2%.
- So the extra 16,000 of basket room is worth a few hundred more, if live fills match practice.
- Practice fills never take liquidity; live fills do.

## Global Constraints

- Start from main at 3d63124 or later (546 tests: the audit fixes are in).
- Never read, print or create `.env`. Owner steps say what to change in it by name only.
- Line length ≤ 120. Comments say why, not what.
- Commits: author `Enrico <272101949+0xenriconagata@users.noreply.github.com>`.
- Never push or merge without the owner's say-so.
- Run tests with `.venv/Scripts/python -m pytest -q` from `sigbot/`. Every task ends green.
- Paper behaviour must not change: practice keeps running on the server while this is built.

## Review Focus

1. **A favourite whose market has no recorded quote:** the gate counts it at cost (gain 0), not as worthless. The test goes in Task 2.
2. **A favourite bought with a contested fill:** the gate leaves its open gain out, as it does for contested baskets. The test goes in Task 2.
3. **`/status` in live before the first live heartbeat:** no "since start" part, and no crash. The test goes in Task 1.
4. **live80:** favourite stakes stay at 800 and the favourite cap at 16,000 while baskets reach 64,000. Tests go in Task 3.
5. **An error event 1.5 days old in live10 does not close the live40 gate,** but one 0.5 days old does. The test goes in Task 4.

---

### Task 1: Settlement value in `/status`

**Files:**
- Modify: `src/sigbot/report.py` (new function beside `expected_at_settlement`)
- Modify: `src/sigbot/engine.py` (`status_text`, about line 609)
- Test: `tests/test_report.py`, `tests/test_engine.py`

**Interfaces:**
- Consumes: `locked_profit(legs)`, `fav_key(h)` (report.py); `value_of(holdings, quotes, mark)` (ledger.py); `Engine._fav_fair_saved: Optional[Dict[str, float]]`; `Store.first_equity(mode) -> Optional[(ts, cash, equity)]`.
- Produces: `report.settlement_value(holdings: List[Holding], quotes: Mapping[str, Quote], fair_now: Mapping[str, float]) -> float`, the value of `holdings` at settlement (Ruling 1, without cash).

- [ ] **Step 1: Write the failing tests**

In `tests/test_report.py`:

```python
def test_settlement_value_counts_baskets_locked_favourites_at_fair_and_the_rest_at_the_bid():
    basket = [Holding("arb", "S-OH", "a", "no", 100, 40.0), Holding("arb", "S-OH", "b", "no", 100, 55.0)]
    fav = Holding("fav", "S-TX", "d", "yes", 100, 90.0, fair_entry=0.93)
    unknown = Holding("fav", "S-WY", "w", "yes", 100, 90.0)  # no fair value saved, none at entry: at the bid
    conv = Holding("conv", "S-NC", "n", "yes", 100, 50.0)
    quotes = {ex: Quote(ex, "m", bid, bid + 0.02, None) for ex, bid in (("a", 0.3), ("b", 0.6), ("d", 0.88),
                                                                        ("w", 0.85), ("n", 0.40))}
    v = settlement_value(basket + [fav, unknown, conv], quotes, {"d:yes": 0.95})
    assert v == pytest.approx(100 * 1 + 100 * 0.95 + 100 * 0.85 + 100 * 0.40)
    assert settlement_value([fav], quotes, {}) == pytest.approx(93.0)  # nothing saved: the fair value at entry
```

In `tests/test_engine.py` (uses the existing `fav_world` fixture):

```python
def test_status_shows_equity_at_sell_prices_and_at_settlement(fav_world):
    engine, api, ledger, now, _ = fav_world
    engine.tick()  # buys 432 D YES at 0.91, fair 0.955, bid 0.90
    text = engine.status_text()
    assert "equity 99,996 at sell prices" in text
    assert "at settlement 100,019 (+19 since start)" in text
```

Add a live case beside the tests in `tests/test_engine_live.py`: with a live engine and no `equity` row for `"live"` yet, `status_text()` contains `"at settlement "` and not `"since start"`.

- [ ] **Step 2: Run them to see them fail**

Run: `.venv/Scripts/python -m pytest -q tests/test_report.py tests/test_engine.py -k settlement`
Expected: FAIL (ImportError on `settlement_value`; the status text lacks "at sell prices").

- [ ] **Step 3: Implement**

- `settlement_value` in `report.py`: group the arb holdings by race, as `practice_results` does.
- In `Engine.status_text`, the second line becomes:

  ```
  equity {equity:,.0f} at sell prices | cash … | at work …
  ```

  Insert this new line after it:

  ```
  at settlement {s:,.0f} ({s - start:+,.0f} since start): baskets at their locked profit, favourites at their fair value
  ```

  - `s = cash + settlement_value(ledger.snapshot(), quotes, _fav_fair_saved or {}) + value_of(owner holdings, quotes, "exit")`.
  - `start` is `cfg.paper_start_cash` in paper, or `store.first_equity("live")[2]` in live.
  - The parenthesis is dropped when `start` is unknown.
- Update the module docstring line of `report.py` that lists what it computes.

- [ ] **Step 4: Run the whole suite**

Run: `.venv/Scripts/python -m pytest -q`
Expected: all pass (549).

- [ ] **Step 5: Commit**

```bash
git add src/sigbot/report.py src/sigbot/engine.py tests/test_report.py tests/test_engine.py tests/test_engine_live.py
git commit -m "feat: /status shows equity at settlement beside equity at sell prices"
```

### Task 2: The live10 gate counts today's strategies, with open positions at the bid

**Files:**
- Modify: `src/sigbot/report.py` (`PracticeResults`, `practice_results`, `live_pnl`)
- Modify: `src/sigbot/cli.py` (`cmd_report`, last practice line)
- Test: `tests/test_gate.py`, `tests/test_cli.py`

**Interfaces:**
- Consumes: `cfg.enabled` (frozenset of strategy names); `Store.latest_sig_quote(exchange_id)`.
- Produces:
  - `PracticeResults.uncontested_pnl` becomes a dataclass field (`float`), no longer a property. It holds what Ruling 3 and Ruling 4 count:
    - uncontested realized sells of enabled strategies;
    - uncontested locked baskets, when `arb` is enabled;
    - uncontested open non-basket holdings of enabled strategies, at the last recorded bid minus cost.
  - Callers (`gate.check`, `cli.cmd_report`, `dash/views.py`) keep reading `r.uncontested_pnl`.
  - A private helper `_open_gain(store: Store, h: Holding) -> float` (`h.qty × last exit price − h.cost`, 0 when no quote) is shared by `practice_results` and `live_pnl`.

- [ ] **Step 1: Write the failing tests**

In `tests/test_gate.py`, the helper `practise()` switches its round trip from conv to fav. It becomes `"fav"`, with reasons `"fav-entry"` / `"fav-exit"`, and keeps the same prices, so the existing `+40` assertions still hold. Then add:

```python
def test_the_live10_gate_leaves_out_strategies_that_are_switched_off(tmp_path):
    c, store = cfg(tmp_path), Store(tmp_path / "db.sqlite")  # STRATEGIES defaults to arb,fav
    practise(store, 3)  # fav +40
    led = Ledger(store, "paper", 100_000.0)
    led.apply(Fill(T0 + 200, "paper", "conv", "S-OH", "od", "yes", "buy", 1000, 0.50, "conv-entry"))
    led.apply(Fill(T0 + 300, "paper", "conv", "S-OH", "od", "yes", "sell", 1000, 0.45, "conv-stop"))  # -50
    assert "uncontested simulated P&L +40" in gate.check("live10", store, c, T0 + 3 * DAY).text()
    on = replace(c, strategies="arb,fav,conv")
    assert "uncontested simulated P&L -10" in gate.check("live10", store, on, T0 + 3 * DAY).text()


def test_an_open_favourite_counts_at_its_last_bid_and_at_cost_without_one(tmp_path):
    c, store = cfg(tmp_path), Store(tmp_path / "db.sqlite")
    practise(store, 3)
    Ledger(store, "paper", 100_000.0).apply(
        Fill(T0 + 200, "paper", "fav", "S-WY", "w", "yes", "buy", 1000, 0.90, "fav-entry", fair=0.95))
    assert "P&L +40" in gate.check("live10", store, c, T0 + 3 * DAY).text()  # no quote yet: at cost
    store.record_sig_quotes(T0 + 400, [Quote("w", "m", 0.88, 0.90, None)])
    assert "P&L +20" in gate.check("live10", store, c, T0 + 3 * DAY).text()  # 1000 x (0.88 - 0.90)


def test_a_contested_favourite_buy_is_left_out_of_the_gate(tmp_path):
    c, store = cfg(tmp_path), Store(tmp_path / "db.sqlite")
    practise(store, 3)
    Ledger(store, "paper", 100_000.0).apply(
        Fill(T0 + 200, "paper", "fav", "S-WY", "w", "yes", "buy", 1000, 0.90, "fav-entry", fair=0.95))
    store.record_sig_quotes(T0 + 400, [Quote("w", "m", 0.80, 0.82, None)])
    store.record_paper_check(T0 + 215, "w", "yes", "buy", 0.90, True, T0 + 200)
    assert "P&L +40" in gate.check("live10", store, c, T0 + 3 * DAY).text()
```

(Check the `Fill` constructor's keyword for the fair value against `ledger_types.py`. Adjust the keyword, not the assertions.)

In `tests/test_cli.py`, the report test that checks the last line now expects:

```
Uncontested simulated P&L of arb, fav (open positions at the bid; what the live10 gate counts): …
```

- [ ] **Step 2: Run them to see them fail**

Run: `.venv/Scripts/python -m pytest -q tests/test_gate.py tests/test_cli.py`
Expected:
- FAIL: the switched-off-strategy test (the old formula still counts conv's −50), the "+20" check of the open-favourite test, and the report line.
- PASS already: the contested-favourite test and the first check of the open-favourite test (the old formula ignores open positions, so they read +40). They guard the new code.
- The old gate tests still pass: the helper's fav round trip still nets +40.

- [ ] **Step 3: Implement**

- In `practice_results`, keep its `realized`, `trips`, `locked`, `counts` and basket lines for every strategy, exactly as now.
- Accumulate `uncontested_pnl` alongside, per the Interfaces block. Use the same `tainted` and `hit` flags: a non-basket holding is contested when `tainted[h.key]` is set.
- Move `live_pnl`'s inline bid valuation into `_open_gain`.
- `cmd_report` prints:

  ```
  Uncontested simulated P&L of {', '.join(sorted(cfg.enabled))} (open positions at the bid; what the live10 gate counts): {pnl:+,.0f}
  ```

- Update `report.py`'s module docstring and `gate.py`'s docstring line for live10.

- [ ] **Step 4: Run the whole suite**

Run: `.venv/Scripts/python -m pytest -q`
Expected: all pass.

- [ ] **Step 5: Commit**

```bash
git add src/sigbot/report.py src/sigbot/cli.py src/sigbot/gate.py tests/test_gate.py tests/test_cli.py
git commit -m "fix: the live10 gate counts the strategies that trade, with open positions at the bid"
```

### Task 3: Baskets get the deploy cap minus the favourites' cap; favourites stay at practice size

**Files:**
- Modify: `src/sigbot/config.py` (field `fav_sizing_cap`, default of `arb_cap_frac`, properties, validation)
- Modify: `src/sigbot/risk.py` (`_room`, module docstring)
- Modify: `src/sigbot/strategies/favourites.py:82` (stake)
- Modify: `src/sigbot/engine.py:262` (the basket capital bound for early exits)
- Modify: `README.md` (line 12 and the favourites paragraph), `.env.example`, spec §3.1 and §3.4 (an "Amended 2026-10-20 (Plan 2e)" bullet each)
- Test: `tests/test_config.py`, `tests/test_risk_paper.py`, `tests/test_favourites.py`

**Interfaces:**
- Produces, on `Settings`:
  - `fav_sizing_cap: float = 40_000.0`
  - `arb_cap_frac: float = 1.0`
  - properties:
    - `fav_base -> float`: `min(deploy_cap, fav_sizing_cap)`
    - `fav_cap -> float`: `fav_base * fav_cap_frac`, or 0 when `"fav"` is not in `enabled`
    - `arb_cap -> float`: `min(deploy_cap * arb_cap_frac, deploy_cap - fav_cap)`
- `risk._room` uses `cfg.arb_cap` / `cfg.fav_cap` in place of `cap * share`.
- `favourites.entry_intent`'s stake uses `cfg.fav_base * cfg.fav_stake_frac`.
- `engine.py:262` uses `cfg.arb_cap`.

- [ ] **Step 1: Write the failing tests**

In `tests/test_config.py`, the default-values assertion changes `s.arb_cap_frac == 0.60` to `== 1.0`. Then add:

```python
@pytest.mark.parametrize("stage, arb, fav, base", [("paper", 24_000, 16_000, 40_000), ("live10", 6_000, 4_000, 10_000),
                                                   ("live40", 24_000, 16_000, 40_000), ("live80", 64_000, 16_000, 40_000)])
def test_baskets_get_what_the_favourites_cap_leaves(stage, arb, fav, base):
    s = load_settings({"SIG_API_KEY": "k", "TOURNAMENT_SLUG": "t", "STAGE": stage})
    assert (s.arb_cap, s.fav_cap, s.fav_base) == (arb, fav, base)


def test_switched_off_favourites_leave_their_room_to_baskets():
    s = load_settings({"SIG_API_KEY": "k", "TOURNAMENT_SLUG": "t", "STAGE": "live80", "STRATEGIES": "arb"})
    assert (s.fav_cap, s.arb_cap) == (0, 80_000)


def test_fav_sizing_cap_must_be_positive():
    with pytest.raises(ConfigError, match="FAV_SIZING_CAP"):
        load_settings({"SIG_API_KEY": "k", "TOURNAMENT_SLUG": "t", "FAV_SIZING_CAP": "0"})
```

In `tests/test_risk_paper.py`, build a live80 `Settings` with this file's other overrides removed (defaults, `STAGE=live80`). With arb holdings costing 60,000 spread over races under their race caps, and 100,000 cash:
- `room("arb", <new race>, cash)` equals 4,000;
- with fav holdings costing 16,000, `room("fav", <new race>, cash, ex, side)` is ≤ 0.

In `tests/test_favourites.py`, copy the file's existing stake test with `STAGE=live80` and keep its expected quantity. The stake is 800 (2% of 40,000), not 1,600.

- [ ] **Step 2: Run them to see them fail**

Run: `.venv/Scripts/python -m pytest -q tests/test_config.py tests/test_risk_paper.py tests/test_favourites.py`
Expected: FAIL (`arb_cap` and `fav_base` don't exist yet; the live80 stake is 1,600).

- [ ] **Step 3: Implement** per the Interfaces block:
  - `fav_sizing_cap` joins the `positive` validation tuple.
  - The `arb_cap_frac` comment says it is now a ceiling, and baskets get what the favourites' cap leaves (Plan 2e).
  - The tests in `tests/test_engine.py`, `test_engine_live.py` and `test_risk_paper.py` that set `ARB_CAP_FRAC=0.30` keep working: `min()` picks 0.30.

- [ ] **Step 4: Run the whole suite**

Run: `.venv/Scripts/python -m pytest -q`
Expected: all pass. Paper caps are unchanged: 24,000 / 16,000 at 40,000.

- [ ] **Step 5: Commit**

```bash
git add src/sigbot/config.py src/sigbot/risk.py src/sigbot/strategies/favourites.py src/sigbot/engine.py README.md .env.example docs/superpowers/specs/2026-10-09-sigbot-design.md tests/test_config.py tests/test_risk_paper.py tests/test_favourites.py
git commit -m "feat: baskets get the deploy cap the favourites leave; favourites stay sized at 40k"
```

### Task 4: A faster ladder without the gap study or the live80 date

**Files:**
- Modify: `src/sigbot/gate.py` (`check`, the module docstring; a `DAYS_IN_PREVIOUS = {"live40": 1.0, "live80": 2.0}` constant)
- Modify: `src/sigbot/cli.py` (delete `_gate`; `open_stage(cfg, store)`; `cmd_run`, `cmd_gate`)
- Modify: `src/sigbot/dash/views.py` (`next_gate`, delete `GAP_STUDY`)
- Modify: `src/sigbot/config.py` (delete `live80_from` and its validation)
- Modify: `README.md` (Go live step 3), `.env.example` (delete the `LIVE80_FROM` line), spec §4 (the stage table and the paragraph under it)
- Test: `tests/test_gate.py`, `tests/test_dash_views.py`

**Interfaces:**
- Produces:
  - `gate.check(stage: str, store: Store, cfg: Settings, now: float) -> Gate` (the `tournament_share` parameter is gone);
  - `cli.open_stage(cfg: Settings, store: Store) -> bool`.
- `analyze.share_by_tournament` stays: `sigbot analyze` still uses the gap study.

- [ ] **Step 1: Rewrite the stage tests**

In `tests/test_gate.py`:
- Delete `test_live80_from_must_be_a_date`.
- Replace `test_live40_needs_three_clean_profitable_live10_days_and_the_gap_study`, `test_live40_stays_closed_while_live_pnl_is_negative` and `test_live80_waits_for_election_week` with:

```python
def test_live40_opens_after_one_clean_profitable_day_of_live10(tmp_path):
    c, store = cfg(tmp_path), Store(tmp_path / "db.sqlite")
    assert "live10 has never run" in gate.check("live40", store, c, T0).text()
    live(store, "live10", T0, pnl=300.0)
    g = gate.check("live40", store, c, T0 + 0.9 * DAY)
    assert not g.ok and "0.9 days in live10 (need 1)" in g.text()
    g = gate.check("live40", store, c, T0 + 1.1 * DAY)
    assert g.ok and "+300" in g.text() and "no error events in the last day" in g.text()
    assert "gap study" not in g.text()


def test_live40_stays_closed_while_live_pnl_is_negative(tmp_path):
    c, store = cfg(tmp_path), Store(tmp_path / "db.sqlite")
    live(store, "live10", T0, pnl=-100.0)
    assert not gate.check("live40", store, c, T0 + 2 * DAY).ok


def test_only_a_recent_error_closes_the_live40_gate(tmp_path):
    c, store = cfg(tmp_path), Store(tmp_path / "db.sqlite")
    live(store, "live10", T0, pnl=300.0)
    store.record_event(T0 + 0.1 * DAY, "error", "unhedged-basket", "S-OH")
    assert gate.check("live40", store, c, T0 + 1.6 * DAY).ok  # 1.5 days old: outside the last day
    store.record_event(T0 + 1.1 * DAY, "error", "crash", "RuntimeError")
    assert not gate.check("live40", store, c, T0 + 1.6 * DAY).ok


def test_live80_opens_after_two_clean_days_of_live40_with_no_date_limit(tmp_path):
    c, store = cfg(tmp_path), Store(tmp_path / "db.sqlite")
    live(store, "live40", T0 + 6 * DAY, pnl=1_100.0)
    assert not gate.check("live80", store, c, T0 + 7.9 * DAY).ok
    g = gate.check("live80", store, c, T0 + 8.1 * DAY)  # Oct 20: long before election week
    assert g.ok and "no error events in the last 2 days" in g.text()
```

- Delete `test_an_error_older_than_the_last_three_days_no_longer_closes_the_gate`: `test_only_a_recent_error_closes_the_live40_gate` covers it.
- Change every `cli.open_stage(..., store, {}, None)` call to `cli.open_stage(..., store)`.

In `tests/test_dash_views.py`, replace `test_the_live40_gate_leaves_the_gap_study_to_sigbot_gate` with a test that the dashboard's live40 checks equal `gate.check`'s, item for item, and that `open` is a bool.

- [ ] **Step 2: Run them to see them fail**

Run: `.venv/Scripts/python -m pytest -q tests/test_gate.py tests/test_dash_views.py`
Expected: FAIL (3 days still needed; the gap study line is still there; `open_stage` takes 4 arguments).

- [ ] **Step 3: Implement**

- `check` uses `days_needed = DAYS_IN_PREVIOUS[stage]`:
  - for days in the previous stage: `f"{days:.1f} days in {prev} (need {days_needed:g})"`;
  - for errors: `_clean(store, max(since, now - days_needed * DAY), "in the last day" if days_needed == 1 else f"in the last {days_needed:g} days")`;
  - then the live P&L check as now.
- Delete the live40 gap-study branch, the live80 date branch and their imports.
- `next_gate` returns `{"stage", "open": g.ok, "checks"}`, with no special case.

- [ ] **Step 4: Run the whole suite**

Run: `.venv/Scripts/python -m pytest -q`
Expected: all pass.

- [ ] **Step 5: Commit**

```bash
git add src/sigbot/gate.py src/sigbot/cli.py src/sigbot/dash/views.py src/sigbot/config.py README.md .env.example docs/superpowers/specs/2026-10-09-sigbot-design.md tests/test_gate.py tests/test_dash_views.py
git commit -m "feat: live40 after 1 clean day of live10, live80 after 2 of live40; no gap study, no live80 date"
```

---

## Owner steps (after review and merge; the owner deploys)

1. **PC:** deploy as for Plan 2d (tar, scp, `bash deploy/install.sh` on the server). Then check that `.env` names none of `ARB_CAP_FRAC`, `FAV_SIZING_CAP` or `LIVE80_FROM`.
2. **Server:** `sudo -u sigbot .venv/bin/sigbot gate`. Expected: `Gate for live10: OPEN`, with an uncontested simulated P&L of roughly +750 (arb +925, favourites at the bid −164).
3. **Telegram:** `/status` now shows `at settlement …`. It should read about 100,800 (+800 since start).
4. **Going live:**
   1. On the tournament site, create a key with the read and trade scopes.
   2. In `.env`, replace `SIG_API_KEY` and set `STAGE=live10`.
   3. Run `systemctl restart sigbot sigbot-feed`.
   4. Revoke the old key.
5. **The next stages:**
   1. After 1 clean day, `sigbot gate` shows live40 OPEN: set `STAGE=live40` and restart.
   2. After 2 more clean days, do the same with `live80`.
