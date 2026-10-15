# sigbot Plan 2d: Baskets First, Favourites Held to Settlement Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Act on the practice review of 2026-10-15 01:40 UTC.
- The riskless baskets, the only strategy that made money, get the capital and the order-book reads they were denied.
- The short-hold fair-value entries are switched off.
- A new strategy buys the favourites the tournament steadily underprices against Kalshi/Polymarket and holds them until the races resolve.

**Architecture:**
- `risk.py` gains `room()`: the same caps `approve()` applies, asked for one candidate. The engine asks it before reading a candidate's books, so a race already at its caps no longer spends the cycle's six book reads.
- A new setting, `STRATEGIES` (default `arb,fav`), says which strategies may open positions. Whatever any strategy holds is always managed.
- A new pure module, `strategies/favourites.py` (strategy name `fav`), picks, sizes and exits favourites. The engine runs it between the basket and the fair-value entries.
- The report and the dashboard show the favourites.
- The executors, the ledger, reconciliation and the gates do not change.

**Tech Stack:** Python ≥ 3.11, the existing dependencies only (httpx, python-dotenv, websockets); pytest, respx.

**Spec:** `docs/superpowers/specs/2026-10-09-sigbot-design.md` §3.1, §3.2, §3.4 and §4, amended by Task 6. The evidence comes from the server's `data/sigbot.db` and `data/feed.db` (summarized under "Why" below). The analysis scripts lived in the session scratchpad and are not part of the repo; their results are quoted here.

## Why: what the practice review found

Server practice ran from Oct 12 20:38 to Oct 15 01:35 UTC (2.2 days): 62 simulated fills, 0 contested.

- **The live10 gate is closed:** uncontested simulated P&L is −92.
- **Baskets:** 4 baskets, +395 locked in on 11,996 of cost (3.3%). This is the only edge found.
- **Fair-value short holds lost.** Of 33 entries, 16 hit a price stop, every one a loss (−486); the other 17 are open at −209 at the bid.
  - The gap at entry averaged +3.9 points and grew to +4.8; it narrowed in only 4 of 32 positions.
  - A resting sell at fair value would have filled 0 of 33 times (checked against 85,848 recorded trades).
- **The whole tournament against the reference:** favourites (over 85%) sat −3.1 to −3.6 points under Kalshi/Polymarket and long shots (under 15%) +4.2 to +4.7 over, for all three days. That is a steady favourite–longshot bias, not a mispricing that reverts.
- **Starvation bug:** G-RI and S-MT were already at their race cap but stayed candidates every cycle.
  - Their books (3 legs each) took all 6 of the cycle's reads in 10,449 of about 12,700 cycles, and the risk limits refused them every time.
  - S-NH (a 2-point edge with 6,000 sets at the top of the book) was never read while there was room. The first fair-value entry waited 17.5 hours.
- **Basket cap:** `ARB_CAP_FRAC` 0.30 of 40,000 = 12,000, full from Oct 13 14:07. Eight more baskets (about +700) were refused.
  - 26 races offer a basket edge at least 80% of the time: about 50,000 of capital for about +1,000 (2%).
- **Fixes backtested** on the same data (take-only: buy at the ask, sell at the bid):
  - the current rule: −0.8 points a trade, 14% winners;
  - reverting to each market's own 12-hour gap: −0.5% to −0.9% a trade;
  - following Kalshi moves: the tournament followed only 0–6% of them within 12 hours;
  - buying after student-driven drops: inconclusive (49 trades);
  - holding favourites to settlement (fair ≥ 0.90, gap ≥ 2.5 points), 40,000 balanced D/R: expected +2.9k (+7%) if the reference is right, an 8–12% chance of a loss, worst 1 in 100 between −4k and −9.4k (national-swing correlation 0.3–0.6).
- **Leaderboard** (1,595 ranked): top 1% +184k, top 5% +16.7k, top 10% +5.5k, top 25% +513, median −48.

The owner chose this on 2026-10-14: baskets first, plus favourites held to settlement.

## Rulings made while writing this plan

Each says what was decided, why, and what it costs if wrong.

1. **`STRATEGIES` (default `arb,fav`) says which strategies may open positions.** `conv` stays in the code, because Plan 3's election night uses the fair-value machinery, but it opens nothing unless listed. Exits and repairs run for every strategy that holds something. *Cost: none; `STRATEGIES=arb,fav,conv` brings it back.*
2. **The practice ledger's 17 open fair-value positions are left to their own exits** (price stop, take-profit, time stop): no migration to `fav`, no flattening. *Cost: they hold about 20,000 of the 40,000 practice cap until they exit, so practice favourites start small; live trading starts with an empty book.*
3. **Baskets get `ARB_CAP_FRAC` 0.60 (was 0.30); favourites get `FAV_CAP_FRAC` 0.40.** Together they can fill the deploy cap, and baskets come first in every cycle. `RACE_CAP_FRAC` stays 0.08. *Cost: more capital tied up in baskets until settlement (they are held to settlement anyway).*
4. **The net-direction cap tightens: `NET_CAP_FRAC` 0.10 (was 0.25).** That is 4,000 in practice, 1,000 in live10, 4,000 in live40 and 8,000 in live80. It is the "balanced D/R" of the backtest, applied to the whole book; baskets stay neutral. *Cost: the D-heavy opportunity set (about 2:1) is cut to balance. In practice, the old fair-value positions' +3,545 net D blocks D favourites until those positions exit.*
5. **Room before books.** Before reading a candidate's books, the engine asks the risk manager whether a minimum order could still fit. The minimum order is costed at its lower bound: `MIN_ORDER_QTY` at the top-of-book price (per set for a basket). For a directional entry the check includes the net-direction cap. `approve()` still decides. *Cost: one pass over the holdings per candidate (a few dozen holdings); negligible.*
6. **Favourites entry:** fair ≥ `FAV_MIN_FAIR` (0.90), and the ask ≤ fair − (`FAV_MIN_EDGE` 0.015 + the fair value's uncertainty).
   - With two sources the uncertainty is about 1 point, so the bar is about 2.5 points. With one source it carries an extra point, so the bar is about 3.5–4.5.
   - One source is allowed, at half the stake. On the recorded data, 5–11 races qualify at any moment with both sources, and 20–29 with one allowed.
   - *Cost: a single-source fair value is likelier to be a mapping slip; the stricter bar and the half stake limit that.*
7. **Stake:** `FAV_STAKE_FRAC` 0.02 of the deploy cap per race (800 in practice, 200 in live10, 800 in live40, 1,600 in live80), half with one source.
   - At most `FAV_DEPTH_FRAC` (0.5) of each book level within the bar.
   - One entry per race: no adding, no averaging down.
   - *Cost: a thin book makes a smaller position that is never topped up.*
8. **Favourites exits:**
   - Sell everything once the tournament bids at least the fair value and above cost (`fav-exit`: the gap is paid now).
   - Sell everything once the fair value falls under `FAV_EXIT_FAIR` (0.85), at most 1 point under the bid (`fav-stop`: the reference changed its mind).
   - No price stop, no time stop, and nothing at all without a fresh fair value.
   - *Cost: a mapping mistake that keeps the fair value high is not caught by the tournament's price; `sigbot verify-map` checks the mapping.*
9. **Never a chamber race and never a state on `FAV_SKIP_STATES`.** Chamber control (`CH-HOUSE`, `CH-SENATE`) is one national bet and may stay uncalled for days. The skipped states default to `AK,AZ,CA,GA,LA,ME,NV,OR,WA`: slow counts (AK, AZ, CA, NV, OR, WA), ranked-choice tabulation (AK, ME) and runoffs (GA, LA). How the tournament closes out a market still unresolved at Nov 4 12:00 ET is not confirmed (spec §3.3). *Cost: those races' favourites are left alone. An empty `FAV_SKIP_STATES` keeps the default, because `load_settings` ignores empty values.*
10. **The gates do not change.**
    - live10's "uncontested simulated P&L" counts realized round trips and locked baskets, so favourites count only once sold or settled.
    - live40/live80's live P&L marks favourites at their bid, like any open position.
    - *Cost: a favourite bought at the ask counts the spread as a loss until it settles, which could hold live40 closed; `FORCE_STAGE` is the owner's override.*
11. **The report and the dashboard show favourites** with their cost, their value at the bid, and the profit expected at settlement at the fair values they were bought at. *Cost: "expected" goes stale if the reference moves; the stop at 0.85 bounds how far.*
12. **Not done, because nothing needs it yet:**
    - A cooldown after a favourite stop. Re-entry needs the fair value back at 0.90, which is a built-in hysteresis.
    - Flattening favourites on election night. Plan 3 flattens fair-value positions under 0.90 by 16:00 ET Nov 3, and Plan 3 decides what that means for favourites.
    - A quoting (market-making) module: spec §3.4, decided by Task 6. In the review's round-trip test, taking both sides of the book lost 0.6 points per round trip on average.

## Global Constraints

- Python ≥ 3.11; no new dependency.
- The account budget (100 reads + 30 writes a minute) is unchanged. `MAX_BOOKS_PER_TICK` stays 6, and nothing adds a read to the cycle.
- Secrets live only in `.env`, never printed, logged or committed.
- Tests never contact the network.
- `print` output stays ASCII-safe for Windows consoles.
- Commands are written for Windows (`.venv/Scripts/python`; on Linux `.venv/bin/python`). Run tests with `.venv/Scripts/python -m pytest -q`.
- LF line endings (the repo has `.gitattributes`); new lines ≤ 120 characters; short docstrings that say why.
- Commits are authored by Enrico (the repo's git identity).
- Existing tests keep their meaning. Where a default changes, the tests that rely on the old value pin it.
- Work on a branch `plan-2d-baskets-favourites` cut from `main`.

## Review Focus

Five inputs that no task's main path exercises and that are most likely to bite first. Each is pinned by a test in the task that owns the code:

1. **A YES/NO mix-up in favourites.** A NO favourite (the long shot's NO) must be bought at 1 − YES bid, sold at 1 − YES ask, and valued against 1 − p. Pinned by Task 3 `test_a_no_favourite_reads_the_no_prices` and Task 4 `test_a_no_favourite_is_bought_and_sold_on_the_no_side`.
2. **The room check skipping a candidate `approve()` would have accepted** (too strict). Expected: a candidate with just enough room for a minimum order is still read and bought. Pinned by Task 2 `test_a_candidate_with_just_enough_room_is_still_read`.
3. **Favourites piling into one party.** Expected: the net-direction cap shrinks the entry, with the sign right for NO sides. Pinned by Task 2 `test_the_net_cap_shrinks_a_favourite`.
4. **Settings typed differently from the docs:** `STRATEGIES` with spaces or capitals, skip states in lower case, `FAV_EXIT_FAIR` ≥ `FAV_MIN_FAIR`, a state code that does not exist. Expected: tolerated where harmless, refused with the setting's name otherwise. Pinned by Task 1 `test_strategies_and_new_defaults` and `test_bad_strategy_settings_are_refused`.
5. **Positions of a strategy no longer listed.** Expected: they still exit by their own rules. Pinned by Task 1 `test_a_strategy_left_out_opens_nothing_but_still_exits_what_it_holds`.

## File Structure

| File | Change |
|---|---|
| `src/sigbot/config.py` | `STRATEGIES`, the new cap defaults, the `FAV_*` settings and their validation (Task 1) |
| `src/sigbot/risk.py` | `room()`, sharing its arithmetic with `approve()`; the favourites' own cap (Task 2) |
| `src/sigbot/strategies/favourites.py` | New: `eligible`, `pick`, `entry_intent`, `exit_intent` (Task 3) |
| `src/sigbot/engine.py` | The switch (Task 1), room before books (Task 2), favourites' entries and exits (Task 4) |
| `src/sigbot/ledger_types.py` | Comments: the `fav` strategy and its reasons (Task 4) |
| `src/sigbot/report.py`, `src/sigbot/cli.py` | The favourites line (Task 5) |
| `src/sigbot/dash/views.py`, `src/sigbot/dash/static/app.js`, `src/sigbot/dash/static/app.css` | Favourites on the dashboard (Task 5) |
| `tests/dash_demo.py` | Favourites in the demo database (Task 5) |
| `README.md`, `docs/superpowers/specs/2026-10-09-sigbot-design.md` | The strategies, settings and spec amendments (Task 6) |
| `tests/test_config.py`, `tests/test_engine.py`, `tests/test_engine_live.py`, `tests/test_risk_paper.py`, `tests/test_favourites.py` (new), `tests/test_cli.py`, `tests/test_dash_views.py` | Tests |

---

### Task 1: Settings and the strategy switch

**Files:**
- Modify: `src/sigbot/config.py` (the `Settings` fields, two properties, `_validate`)
- Modify: `src/sigbot/engine.py` (`_arb_entries`, `_conv_entries`, the module docstring)
- Modify: `tests/test_engine.py:19`, `tests/test_engine_live.py:21`, `tests/test_risk_paper.py:13` (pin the old defaults)
- Test: `tests/test_config.py`, `tests/test_engine.py`

**Interfaces:**
- Produces:
  - `config.STRATEGY_NAMES: frozenset` = `{"arb", "fav", "conv"}`;
  - `Settings.strategies: str` (default `"arb,fav"`) and `Settings.enabled -> frozenset` (lower-cased names);
  - `Settings.fav_cap_frac=0.40`, `fav_min_fair=0.90`, `fav_min_edge=0.015`, `fav_exit_fair=0.85`, `fav_stake_frac=0.02`, `fav_depth_frac=0.5` (all `float`);
  - `Settings.fav_skip_states: str` (default `"AK,AZ,CA,GA,LA,ME,NV,OR,WA"`) and `Settings.fav_skipped -> frozenset` (upper-cased state codes);
  - new defaults `arb_cap_frac=0.60`, `net_cap_frac=0.10`.

- [ ] **Step 1: Write the failing config tests**

Append to `tests/test_config.py`:

```python
def test_strategies_and_new_defaults():
    s = load_settings(BASE)
    assert s.enabled == {"arb", "fav"} and s.arb_cap_frac == 0.60 and s.net_cap_frac == 0.10
    assert (s.fav_cap_frac, s.fav_min_fair, s.fav_min_edge, s.fav_exit_fair, s.fav_stake_frac, s.fav_depth_frac) \
        == (0.40, 0.90, 0.015, 0.85, 0.02, 0.5)
    assert s.fav_skipped == {"AK", "AZ", "CA", "GA", "LA", "ME", "NV", "OR", "WA"}
    assert load_settings({**BASE, "STRATEGIES": " ARB, conv ,"}).enabled == {"arb", "conv"}
    assert load_settings({**BASE, "FAV_SKIP_STATES": "ca, nv"}).fav_skipped == {"CA", "NV"}


@pytest.mark.parametrize("name,value", [("STRATEGIES", "arb,yolo"), ("FAV_SKIP_STATES", "CA,XX"),
                                        ("FAV_EXIT_FAIR", "0.95"), ("FAV_MIN_FAIR", "1.5"),
                                        ("FAV_STAKE_FRAC", "-0.1")])
def test_bad_strategy_settings_are_refused(name, value):
    with pytest.raises(ConfigError, match=name):
        load_settings({**BASE, name: value})
```

- [ ] **Step 2: Run them to verify they fail**

Run: `.venv/Scripts/python -m pytest tests/test_config.py -q`
Expected: FAIL. `test_strategies_and_new_defaults` raises `AttributeError: 'Settings' object has no attribute 'enabled'`. The parametrized cases fail with "DID NOT RAISE" (unknown settings are ignored).

- [ ] **Step 3: Implement the settings**

In `src/sigbot/config.py`, under `from dotenv import dotenv_values`, add the import:

```python
from .catalog import STATES
```

Below `STAGE_CAPS = {...}` add:

```python
# Strategies that can open positions: baskets, favourites held to settlement, fair-value short holds.
STRATEGY_NAMES = frozenset({"arb", "fav", "conv"})
```

In `Settings`, replace the two risk lines

```python
    arb_cap_frac: float = 0.30
    net_cap_frac: float = 0.25
```

with

```python
    arb_cap_frac: float = 0.60  # baskets are riskless: most of the deploy cap (practice review 2026-10-15)
    net_cap_frac: float = 0.10
```

After the line `paper_start_cash: float = 100_000.0` add:

```python
    # which strategies may open new positions (arb, fav, conv); whatever any strategy holds is always managed
    strategies: str = "arb,fav"
```

After the line `conv_depth_frac: float = 0.5` add:

```python
    # favourites held to settlement (strategies/favourites.py): a side whose fair value is >= FAV_MIN_FAIR, bought at
    # least FAV_MIN_EDGE + its uncertainty under it; FAV_STAKE_FRAC of the deploy cap per race (half with one source),
    # FAV_CAP_FRAC of it in all; sold when the tournament bids the fair value or the fair value falls under
    # FAV_EXIT_FAIR. Never a chamber race or a state on FAV_SKIP_STATES (slow counts, runoffs: maybe unresolved
    # when the tournament ends)
    fav_cap_frac: float = 0.40
    fav_min_fair: float = 0.90
    fav_min_edge: float = 0.015
    fav_exit_fair: float = 0.85
    fav_stake_frac: float = 0.02
    fav_depth_frac: float = 0.5
    fav_skip_states: str = "AK,AZ,CA,GA,LA,ME,NV,OR,WA"
```

After the `live` property add:

```python
    @property
    def enabled(self) -> frozenset:
        """The strategies STRATEGIES lets open new positions."""
        return frozenset(x.strip().lower() for x in self.strategies.split(",") if x.strip())

    @property
    def fav_skipped(self) -> frozenset:
        """State codes where no favourite is bought (FAV_SKIP_STATES)."""
        return frozenset(x.strip().upper() for x in self.fav_skip_states.split(",") if x.strip())
```

In `_validate`, replace the `fractions = (...)` tuple with:

```python
    fractions = ("race_cap_frac", "arb_cap_frac", "net_cap_frac", "daily_loss_frac", "arb_depth_frac",
                 "arb_capital_bound_frac", "arb_early_share", "conv_kelly", "conv_take_half_at", "conv_depth_frac",
                 "conv_price_stop", "ref_max_spread", "ref_max_other", "ref_max_disagree", "arb_repair_slack",
                 "fav_cap_frac", "fav_min_fair", "fav_min_edge", "fav_exit_fair", "fav_stake_frac", "fav_depth_frac")
```

At the end of `_validate`, after the `READ_BUDGET`/`WRITE_BUDGET` check, add:

```python
    unknown = s.enabled - STRATEGY_NAMES
    if unknown:
        raise ConfigError(f"STRATEGIES lists {', '.join(sorted(unknown))}: the strategies are arb, fav and conv")
    states = s.fav_skipped - set(STATES.values())
    if states:
        raise ConfigError(f"FAV_SKIP_STATES lists {', '.join(sorted(states))}: use two-letter state codes like CA")
    if not s.fav_exit_fair < s.fav_min_fair:
        raise ConfigError(f"FAV_EXIT_FAIR ({s.fav_exit_fair}) must be below FAV_MIN_FAIR ({s.fav_min_fair}): a "
                          "favourite would be sold the moment it is bought")
```

(`catalog.py` imports only `sig.models`, so importing it from `config.py` makes no cycle.)

- [ ] **Step 4: Run the config tests to verify they pass**

Run: `.venv/Scripts/python -m pytest tests/test_config.py -q`
Expected: PASS.

- [ ] **Step 5: Pin the old defaults where existing tests rely on them**

These tests exercise fair-value entries and the old caps. They keep testing those mechanisms, so their settings say so.

In `tests/test_engine.py`, replace line 19

```python
CFG = load_settings({"SIG_API_KEY": "k", "TOURNAMENT_SLUG": "t", "KILL_FILE": "no.KILL"})
```

with

```python
# This file tests fair-value short holds and the pre-Plan-2d caps: it switches them back on.
CFG = load_settings({"SIG_API_KEY": "k", "TOURNAMENT_SLUG": "t", "KILL_FILE": "no.KILL", "STRATEGIES": "arb,conv",
                     "ARB_CAP_FRAC": "0.30", "NET_CAP_FRAC": "0.25"})
```

In `tests/test_engine_live.py`, replace line 21

```python
CFG = load_settings({"SIG_API_KEY": "k", "TOURNAMENT_SLUG": "t", "STAGE": "live10", "KILL_FILE": "no.KILL"})
```

with

```python
CFG = load_settings({"SIG_API_KEY": "k", "TOURNAMENT_SLUG": "t", "STAGE": "live10", "KILL_FILE": "no.KILL",
                     "STRATEGIES": "arb,conv", "ARB_CAP_FRAC": "0.30", "NET_CAP_FRAC": "0.25"})
```

In `tests/test_risk_paper.py`, replace line 13

```python
CFG = load_settings({"SIG_API_KEY": "k", "TOURNAMENT_SLUG": "t", "KILL_FILE": "does-not-exist.KILL"})
```

with

```python
CFG = load_settings({"SIG_API_KEY": "k", "TOURNAMENT_SLUG": "t", "KILL_FILE": "does-not-exist.KILL",
                     "ARB_CAP_FRAC": "0.30", "NET_CAP_FRAC": "0.25"})  # the caps these tests were written for
```

- [ ] **Step 6: Write the failing engine tests**

Append to `tests/test_engine.py`:

```python
def test_a_strategy_left_out_opens_nothing_but_still_exits_what_it_holds(world):
    engine, api, ledger, now, _ = world
    engine.tick()  # this file's CFG lists conv: the cheap Texas side is bought
    assert ledger.of("conv")
    engine.cfg = replace(engine.cfg, strategies="arb,fav")  # the new default: no fair-value short holds
    now[0] += 10
    set_market(api, "od", 0.53, 0.55)
    set_market(api, "or", 0.50, 0.52)  # an Ohio basket is still bought
    set_market(api, "d", 0.62, 0.63)  # and the Texas position still takes its profit
    assert sorted(f.reason for f in engine.tick()) == ["arb-entry", "arb-entry", "conv-exit"]


def test_fair_value_entries_are_off_by_default(world):
    engine, api, ledger, *_ = world
    engine.cfg = replace(engine.cfg, strategies=load_settings({"SIG_API_KEY": "k", "TOURNAMENT_SLUG": "t"}).strategies)
    assert engine.tick() == [] and ledger.holdings == {}
```

- [ ] **Step 7: Run them to verify they fail**

Run: `.venv/Scripts/python -m pytest tests/test_engine.py -q -k "left_out or off_by_default"`
Expected:
- `test_fair_value_entries_are_off_by_default` FAILS: it gets a `conv-entry` fill.
- `test_a_strategy_left_out...` passes already: the race it trades is held, so nothing new could open there. It guards the other half of the rule, that exits keep running for a strategy left out.

- [ ] **Step 8: Implement the switch in the engine**

In `src/sigbot/engine.py`, replace step 3 of the module docstring

```
  3. intents: exits first (they may always read a book), then basket entries, then fair-value entries
     (best first); entries read books only for candidates that pass a top-of-book screen, at most
     MAX_BOOKS_PER_TICK a cycle
```

with

```
  3. intents: exits first (they may always read a book), then basket entries, then favourites, then fair-value
     entries (best first). Only the strategies STRATEGIES lists open positions; exits and repairs run for every
     strategy that holds something. Entries read books only for candidates that pass a top-of-book screen and
     still have room under the risk limits, at most MAX_BOOKS_PER_TICK a cycle
```

At the top of `_arb_entries`, before `out: List[Intent] = []`, add:

```python
        if "arb" not in self.cfg.enabled:
            return []
```

At the top of `_conv_entries`, before `cooldown = ...`, add:

```python
        if "conv" not in self.cfg.enabled:
            return []
```

- [ ] **Step 9: Run the whole suite**

Run: `.venv/Scripts/python -m pytest -q`
Expected: PASS, 517 tests (509 before this plan).

- [ ] **Step 10: Commit**

```bash
git add src/sigbot/config.py src/sigbot/engine.py tests/test_config.py tests/test_engine.py tests/test_engine_live.py tests/test_risk_paper.py
git commit -m "feat: STRATEGIES says which strategies may open positions; short holds off by default; baskets get 60% of the cap"
```

---

### Task 2: Room before books (the starvation fix)

**Files:**
- Modify: `src/sigbot/risk.py` (the whole file, below)
- Modify: `src/sigbot/engine.py` (`_room_for`, and the screens in `_arb_entries` and `_conv_entries`)
- Test: `tests/test_risk_paper.py`, `tests/test_engine.py`

**Interfaces:**
- Consumes: `Settings.fav_cap_frac` (Task 1).
- Produces:
  - `RiskManager.room(strategy: str, race: str, cash: float, exchange_id: Optional[str] = None, side: Optional[str] = None) -> float`: the most a new entry may cost now (≤ 0: nothing). The net-direction cap counts only when `exchange_id` and `side` are given.
  - `Engine._room_for(strategy: str, race: str, min_cost: float, exchange_id: Optional[str] = None, side: Optional[str] = None) -> bool`.
  - `approve()` applies `FAV_CAP_FRAC` to strategy `"fav"`.

- [ ] **Step 1: Write the failing risk tests**

Append to `tests/test_risk_paper.py`:

```python
def test_room_is_what_approve_would_allow():
    led = ledger()
    led.apply(Fill(0, "paper", "arb", "S-OH", "od", "no", "buy", 3300, 0.47, "arb-entry"))
    led.apply(Fill(0, "paper", "arb", "S-OH", "or", "no", "buy", 3300, 0.50, "arb-entry"))  # 3,201: the race cap
    rm = RiskManager(CFG, led, PARTY)
    assert rm.room("arb", "S-OH", 100_000.0) < 0  # a basket race already at its cap: nothing more
    assert rm.room("arb", "S-TX", 100_000.0) == pytest.approx(3200)  # 8% of the 40,000 deploy cap
    assert rm.room("conv", "S-TX", 20_500.0) == pytest.approx(500)  # the cash floor (20,000) binds


def test_room_counts_the_net_direction_only_for_a_named_side():
    led = ledger()
    for race in ["S-A", "S-B", "S-C", "S-D"]:
        led.apply(Fill(0, "paper", "conv", race, "d2", "yes", "buy", 5000, 0.48, "x"))  # 9,600 on D
    rm = RiskManager(CFG, led, PARTY)  # net cap 10,000 (pinned in CFG)
    assert rm.room("conv", "S-TX", 100_000.0, "d", "yes") == pytest.approx(400)
    assert rm.room("conv", "S-TX", 100_000.0, "r", "yes") == pytest.approx(3200)  # an R bet: the race cap binds
    assert rm.room("conv", "S-TX", 100_000.0) == pytest.approx(3200)  # no side named: the net cap is left out


def test_favourites_have_their_own_cap():
    led = ledger()
    for n in range(8):
        led.apply(Fill(0, "paper", "fav", f"S-{n}", f"f{n}", "yes", "buy", 2104, 0.95, "fav-entry"))  # 15,990.4
    rm = RiskManager(CFG, led, PARTY)  # favourites: 40% of 40,000 = 16,000
    assert rm.room("fav", "S-TX", 100_000.0) == pytest.approx(9.6)
    assert rm.room("arb", "S-TX", 100_000.0) == pytest.approx(3200)  # baskets have their own cap
    out, notes = rm.approve([Intent("fav", "S-TX", "d", "yes", "buy", 1000, 0.95, "fav-entry")], state())
    assert out == [] and "no room" in notes[0]  # 9.6 buys 10 shares: under the 25-share minimum


def test_the_net_cap_shrinks_a_favourite():
    led = ledger()
    for race in ["S-A", "S-B", "S-C", "S-D"]:
        led.apply(Fill(0, "paper", "fav", race, "d2", "yes", "buy", 2500, 0.96, "fav-entry"))  # 9,600 on D
    rm = RiskManager(CFG, led, PARTY)  # net cap 10,000 (pinned in CFG)
    out, _ = rm.approve([Intent("fav", "S-TX", "d", "yes", "buy", 1000, 0.95, "fav-entry")], state())
    assert out[0].qty == 421  # 400 more on D at 0.95
    out, _ = rm.approve([Intent("fav", "S-TX", "d", "no", "buy", 1000, 0.95, "fav-entry")], state())
    assert out[0].qty == 1000  # NO on the Democrat is an R bet: it reduces the net
```

- [ ] **Step 2: Run them to verify they fail**

Run: `.venv/Scripts/python -m pytest tests/test_risk_paper.py -q`
Expected:
- Three new tests FAIL with `AttributeError: 'RiskManager' object has no attribute 'room'`.
- `test_the_net_cap_shrinks_a_favourite` passes already: the net cap covers every directional strategy. It pins the sign for NO sides (Review Focus 3).

- [ ] **Step 3: Implement `room()` with the arithmetic shared with `approve()`**

Replace the whole of `src/sigbot/risk.py` with:

```python
"""Hard limits that override whatever the strategies want.

Exits always pass: they only reduce risk. Entries are taken in the order given and shrunk to fit:
  - nothing new while paused / stopped / the KILL file exists, or after the daily loss stop;
  - cash never drops below CASH_FLOOR;
  - total open cost ≤ the stage's deploy cap; per race ≤ RACE_CAP_FRAC of it; baskets ≤ ARB_CAP_FRAC of it;
    favourites ≤ FAV_CAP_FRAC of it;
  - |Democrat-direction minus Republican-direction cost| ≤ NET_CAP_FRAC of it (one national bet);
  - a basket's legs are scaled together, and anything under MIN_ORDER_QTY is dropped.
`room` gives the same answer for one candidate, so the engine can skip a race already at its caps before it spends
a book read on it (practice review 2026-10-15: two capped baskets took every read for days).
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field, replace
from typing import Dict, List, Mapping, Optional, Tuple

from .config import Settings
from .ledger import Ledger
from .ledger_types import Intent, direction


@dataclass(frozen=True)
class RiskState:
    cash: float
    equity: float
    day_start_equity: float
    paused: bool


@dataclass
class _AtWork:
    """What is at work, kept up to date while one call approves entries one after another."""
    spendable: float
    total: float
    net: float
    by_race: Dict[str, float] = field(default_factory=lambda: defaultdict(float))
    by_strategy: Dict[str, float] = field(default_factory=lambda: defaultdict(float))

    def add(self, strategy: str, race: str, d: int, cost: float) -> None:
        self.spendable -= cost
        self.total += cost
        self.net += d * cost
        self.by_race[race] += cost
        self.by_strategy[strategy] += cost


class RiskManager:
    def __init__(self, cfg: Settings, ledger: Ledger, party_of_exchange: Mapping[str, str]):
        self.cfg = cfg
        self.ledger = ledger
        self.party_of = party_of_exchange

    def loss_stopped(self, s: RiskState) -> bool:
        return s.equity <= s.day_start_equity * (1 - self.cfg.daily_loss_frac) + 1e-6  # trips at exactly 3%

    def _at_work(self, cash: float) -> _AtWork:
        w = _AtWork(cash - self.cfg.cash_floor, self.ledger.cost(), self.ledger.net_direction(self.party_of))
        for h in self.ledger.snapshot():
            w.by_race[h.race] += h.cost
            w.by_strategy[h.strategy] += h.cost
        return w

    def _direction(self, strategy: str, exchange_id: Optional[str], side: Optional[str]) -> int:
        if strategy == "arb" or exchange_id is None or side is None:
            return 0  # a basket is hedged; an unnamed side is left out (room() can then only be too generous)
        return direction(self.party_of.get(exchange_id), side)

    def _room(self, w: _AtWork, strategy: str, race: str, d: int) -> float:
        cfg, cap = self.cfg, self.cfg.deploy_cap
        room = min(w.spendable, cap - w.total, cap * cfg.race_cap_frac - w.by_race[race])
        share = {"arb": cfg.arb_cap_frac, "fav": cfg.fav_cap_frac}.get(strategy)
        if share is not None:
            room = min(room, cap * share - w.by_strategy[strategy])
        if d:
            room = min(room, cap * cfg.net_cap_frac - d * w.net)
        return room

    def room(self, strategy: str, race: str, cash: float, exchange_id: Optional[str] = None,
             side: Optional[str] = None) -> float:
        """The most a new entry in `race` may cost now (0 or less: nothing). Pause, KILL and the daily loss stop are
        approve()'s business: they block every entry alike."""
        return self._room(self._at_work(cash), strategy, race, self._direction(strategy, exchange_id, side))

    def approve(self, intents: List[Intent], s: RiskState) -> Tuple[List[Intent], List[str]]:
        exits = [i for i in intents if not i.is_entry]
        entries = [i for i in intents if i.is_entry]
        if not entries:
            return exits, []
        if s.paused or self.cfg.kill_file.exists():
            return exits, ["paused: no new entries"]
        if self.loss_stopped(s):
            return exits, ["daily loss stop: no new entries until 00:00 UTC"]
        w = self._at_work(s.cash)
        approved: List[Intent] = []
        notes: List[str] = []
        for group in _groups(entries):
            first = group[0]
            cost = sum(i.max_cost for i in group)
            d = self._direction(first.strategy, first.exchange_id, first.side)
            room = self._room(w, first.strategy, first.race, d)
            scale = min(1.0, max(0.0, room) / cost) if cost > 0 else 0.0
            qty = int(min(i.qty for i in group) * scale)
            if qty < self.cfg.min_order_qty:
                notes.append(f"{first.race} {first.reason}: no room ({room:.0f} for {cost:.0f})")
                continue
            scaled = [replace(i, qty=qty) for i in group]
            w.add(first.strategy, first.race, d, sum(i.max_cost for i in scaled))
            approved += scaled
        return exits + approved, notes


def _groups(entries: List[Intent]) -> List[List[Intent]]:
    out: Dict[str, List[Intent]] = {}
    for n, i in enumerate(entries):
        out.setdefault(i.group or f"single:{n}", []).append(i)
    return list(out.values())
```

- [ ] **Step 4: Run the risk tests to verify they pass**

Run: `.venv/Scripts/python -m pytest tests/test_risk_paper.py -q`
Expected: PASS: the new tests and every older one (the older ones pin the old caps in `CFG`).

- [ ] **Step 5: Write the failing engine tests**

In `tests/test_engine.py`, add to the imports:

```python
from sigbot.ledger_types import Fill
```

and append:

```python
def test_a_race_at_its_cap_does_not_spend_the_book_reads(world):
    engine, api, ledger, now, _ = world
    engine.cfg = replace(engine.cfg, max_books_per_tick=2, strategies="arb")
    ledger.apply(Fill(0, "paper", "arb", "S-OH", "od", "no", "buy", 3300, 0.47, "arb-entry"))
    ledger.apply(Fill(0, "paper", "arb", "S-OH", "or", "no", "buy", 3300, 0.50, "arb-entry"))  # at the race cap
    set_market(api, "od", 0.53, 0.55)
    set_market(api, "or", 0.50, 0.52)  # Ohio: the best edge (bids sum 1.03), but no room
    set_market(api, "d", 0.60, 0.605)
    set_market(api, "r", 0.42, 0.425)  # Texas: bids sum 1.02
    fills = engine.tick()
    assert sorted((f.race, f.reason) for f in fills) == [("S-TX", "arb-entry")] * 2
    assert api.book_reads == 2  # Texas's two books; Ohio's were never read


def test_a_candidate_with_just_enough_room_is_still_read(world):
    engine, api, ledger, now, _ = world
    engine.cfg = replace(engine.cfg, strategies="arb")
    ledger.apply(Fill(0, "paper", "arb", "S-OH", "od", "no", "buy", 3200, 0.4925, "arb-entry"))
    ledger.apply(Fill(0, "paper", "arb", "S-OH", "or", "no", "buy", 3200, 0.50, "arb-entry"))  # 3,176: 24 left
    set_market(api, "od", 0.55, 0.56)
    set_market(api, "or", 0.50, 0.51)  # 25 sets cost 23.75 at the top of the books: they still fit
    fills = engine.tick()
    assert [(f.reason, f.qty) for f in fills] == [("arb-entry", 25)] * 2 and api.book_reads == 2


def test_no_book_is_read_for_a_fair_value_entry_with_no_room(world):
    engine, api, ledger, *_ = world
    ledger.apply(Fill(0, "paper", "conv", "S-ZZ", "zz", "yes", "buy", 80_000, 0.5, "conv-entry"))  # the whole cap
    assert engine.tick() == [] and api.book_reads == 0
```

- [ ] **Step 6: Run them to verify they fail**

Run: `.venv/Scripts/python -m pytest tests/test_engine.py -q -k "its_cap or just_enough or no_room"`
Expected:
- `test_a_race_at_its_cap...` FAILS: Ohio's books take the 2 reads, the risk limits refuse Ohio, and Texas is never read (no fills).
- `test_no_book_is_read...` FAILS: `book_reads == 1`.
- `test_a_candidate_with_just_enough_room...` passes already: it guards the fix against being too strict.

- [ ] **Step 7: Ask the risk limits before reading books**

In `src/sigbot/engine.py`, after `_books_for`, add:

```python
    def _room_for(self, strategy: str, race: str, min_cost: float, exchange_id: Optional[str] = None,
                  side: Optional[str] = None) -> bool:
        """The risk limits could still approve an entry costing `min_cost` there. Asked before a candidate's books are
        read: a race already at its caps must not spend the cycle's reads (practice review 2026-10-15: G-RI and S-MT,
        both at their race cap, took all 6 reads in 10,449 of ~12,700 cycles)."""
        return self.risk.room(strategy, race, self.ledger.cash, exchange_id, side) >= min_cost - 1e-9
```

In `_arb_entries`, replace

```python
                edge = arb.screen_entry(race, self.quotes, self.cfg)
                if edge is not None:
                    candidates.append((edge, race))
```

with

```python
                edge = arb.screen_entry(race, self.quotes, self.cfg)
                # the cheapest possible basket: MIN_ORDER_QTY sets at the top of the books (deeper sets cost more)
                if edge is not None and self._room_for("arb", race.key,
                                                       self.cfg.min_order_qty * (len(race.legs) - 1 - edge)):
                    candidates.append((edge, race))
```

In `_conv_entries`, replace

```python
            opps = conv.opportunities(self.catalog.races[race_key], fv, self.quotes, self.cfg)
            if opps:
                best.append(opps[0])
```

with

```python
            opps = conv.opportunities(self.catalog.races[race_key], fv, self.quotes, self.cfg)
            if opps and self._room_for("conv", race_key, self.cfg.min_order_qty * opps[0].price,
                                       opps[0].exchange_id, opps[0].side):
                best.append(opps[0])
```

- [ ] **Step 8: Run the whole suite**

Run: `.venv/Scripts/python -m pytest -q`
Expected: PASS, 524 tests.

- [ ] **Step 9: Commit**

```bash
git add src/sigbot/risk.py src/sigbot/engine.py tests/test_risk_paper.py tests/test_engine.py
git commit -m "fix: a race already at its caps no longer spends the cycle's book reads; favourites get their own cap"
```

---

### Task 3: The favourites strategy

**Files:**
- Create: `src/sigbot/strategies/favourites.py`
- Test: `tests/test_favourites.py` (new)

**Interfaces:**
- Consumes: the `Settings.fav_*` fields and `Settings.fav_skipped` (Task 1); `FairValue` (`fair.py`), `Race`/`Leg` (`catalog.py`), `Quote`/`Book` (`sig/models.py`), `Holding`/`Intent` (`ledger_types.py`), `walk`/`tick_down`/`TICK` (`strategies/book.py`).
- Produces:
  - `Pick(race, exchange_id, side, price, fair, required, single_source)` with property `ret -> float`;
  - `eligible(race_key: str, cfg: Settings) -> bool`;
  - `pick(race: Race, fv: FairValue, quotes: Mapping[str, Quote], cfg: Settings) -> Optional[Pick]`;
  - `entry_intent(p: Pick, book: Book, cfg: Settings) -> Optional[Intent]`, strategy `"fav"`, reason `"fav-entry"`, `fair` set;
  - `exit_intent(h: Holding, fair: Optional[float], quote: Optional[Quote], cfg: Settings) -> Optional[Intent]`, reason `"fav-exit"` or `"fav-stop"`.

- [ ] **Step 1: Write the failing tests**

Create `tests/test_favourites.py`:

```python
from dataclasses import replace

import pytest

from sigbot.catalog import Leg, Race
from sigbot.config import load_settings
from sigbot.fair import FairValue
from sigbot.ledger_types import Holding
from sigbot.sig.models import Book, Level, Quote
from sigbot.strategies import favourites as fav

CFG = load_settings({"SIG_API_KEY": "k", "TOURNAMENT_SLUG": "t"})  # practice: deploy cap 40,000
QUOTES = {"d": Quote("d", "m1", 0.90, 0.91, None), "r": Quote("r", "m2", 0.06, 0.07, None)}


def race(key="S-TX"):
    return Race(key, (Leg(key, "D", "m1", "d", "D title"), Leg(key, "R", "m2", "r", "R title")))


def fv(key="S-TX", d=0.95, r=0.04, unc=0.005, sources=("kalshi", "poly")):
    return FairValue(key, {"D": d, "R": r}, unc, sources, 0.0, 0.0)


def book(ex, bids=(), asks=()):
    return Book(ex, tuple(Level(p, q) for p, q in bids), tuple(Level(p, q) for p, q in asks))


def holding(side="yes", qty=860, avg=0.91, fair=0.95):
    return Holding("fav", "S-TX", "d", side, qty, qty * avg, opened_at=1.0, fair_entry=fair)


def test_the_cheapest_favourite_is_picked():
    p = fav.pick(race(), fv(), QUOTES, CFG)
    # D YES at 0.91 against 0.95 (4.4% at settlement) beats R NO at 0.94 against 0.96 (2.1%); the bar is 0.015 + 0.005
    assert (p.exchange_id, p.side, p.price, p.fair) == ("d", "yes", 0.91, 0.95)
    assert p.required == pytest.approx(0.02) and not p.single_source and p.ret == pytest.approx(0.04 / 0.91)


def test_no_pick_without_a_favourite_or_beyond_the_uncertainty():
    assert fav.pick(race(), fv(d=0.88, r=0.11), QUOTES, CFG) is None  # nothing at 0.90 or more
    assert fav.pick(race(), fv(unc=0.03), QUOTES, CFG) is None  # the bar becomes 0.045: D's 0.04 is not enough


def test_a_no_favourite_reads_the_no_prices():
    quotes = {"d": Quote("d", "m1", 0.07, 0.08, None), "r": Quote("r", "m2", 0.94, 0.955, None)}
    p = fav.pick(race(), fv(d=0.04, r=0.95), quotes, CFG)
    assert (p.exchange_id, p.side, p.price, p.fair) == ("d", "no", pytest.approx(0.93), pytest.approx(0.96))
    h = holding(side="no", avg=0.93, fair=0.96)
    i = fav.exit_intent(h, 0.96, Quote("d", "m1", 0.03, 0.04, None), CFG)  # NO sells at 1 - 0.04 = 0.96
    assert (i.reason, i.side, i.qty, i.limit) == ("fav-exit", "no", 860, pytest.approx(0.96))
    assert fav.exit_intent(h, 0.96, Quote("d", "m1", 0.03, 0.05, None), CFG) is None  # 0.95: not the fair value yet


def test_never_a_chamber_or_a_skipped_state():
    assert fav.eligible("H-PA-07", CFG) and fav.eligible("S-TX", CFG) and fav.eligible("G-NY", CFG)
    assert not fav.eligible("H-CA-22", CFG) and not fav.eligible("S-GA", CFG) and not fav.eligible("CH-HOUSE", CFG)
    assert fav.pick(race("S-AK"), fv("S-AK"), QUOTES, CFG) is None
    assert fav.eligible("S-GA", replace(CFG, fav_skip_states="CA"))


def test_the_entry_buys_the_stake_up_to_the_bar_and_half_with_one_source():
    p = fav.pick(race(), fv(), QUOTES, CFG)
    b = book("d", asks=[(0.91, 600), (0.93, 4000), (0.935, 4000)])
    i = fav.entry_intent(p, b, CFG)
    # the bar: tick_down(0.95 - 0.02) = 0.93; the stake: 2% of 40,000 = 800, so 860 shares at most
    assert (i.strategy, i.reason, i.side, i.limit, i.fair) == ("fav", "fav-entry", "yes", 0.93, 0.95)
    assert i.qty == 860  # 300 at 0.91 (half the level), 560 at 0.93, nothing at 0.935
    one = fav.pick(race(), fv(sources=("kalshi",)), QUOTES, CFG)
    assert one.single_source and fav.entry_intent(one, b, CFG).qty == 430  # one source: half the stake


def test_a_thin_book_buys_nothing():
    p = fav.pick(race(), fv(), QUOTES, CFG)
    assert fav.entry_intent(p, book("d", asks=[(0.91, 40)]), CFG) is None  # half of 40 is under the 25 minimum


def test_exits_take_the_fair_value_or_follow_the_reference_down():
    h = holding()
    paid = fav.exit_intent(h, 0.95, Quote("d", "m1", 0.95, 0.955, None), CFG)
    assert (paid.strategy, paid.reason, paid.action, paid.qty, paid.limit) == ("fav", "fav-exit", "sell", 860, 0.95)
    stop = fav.exit_intent(h, 0.84, Quote("d", "m1", 0.88, 0.89, None), CFG)
    assert (stop.reason, stop.qty, stop.limit) == ("fav-stop", 860, pytest.approx(0.87))


def test_no_price_stop_and_nothing_without_a_fair_value():
    h = holding()
    assert fav.exit_intent(h, 0.95, Quote("d", "m1", 0.80, 0.81, None), CFG) is None  # the tournament fell: hold
    assert fav.exit_intent(h, None, Quote("d", "m1", 0.97, 0.98, None), CFG) is None  # no fair value: hold
    assert fav.exit_intent(h, 0.95, None, CFG) is None
```

- [ ] **Step 2: Run them to verify they fail**

Run: `.venv/Scripts/python -m pytest tests/test_favourites.py -q`
Expected: FAIL with `ImportError: cannot import name 'favourites' from 'sigbot.strategies'`.

- [ ] **Step 3: Write the module**

Create `src/sigbot/strategies/favourites.py`:

```python
"""Favourites held to settlement.

The practice review (2026-10-15) found that the tournament prices favourites below the real-money markets and long
shots above them, steadily: favourites ~3.5 points under Kalshi/Polymarket and long shots ~4.5 over, for days. So a
fair-value trade waiting for the price to come back lost on every stop. The final rank is the balance after every
market settles: when the reference is right, a favourite bought under its fair value is paid the gap at settlement.

Entry: a side whose fair value is at least FAV_MIN_FAIR and whose ask sits at least FAV_MIN_EDGE + the fair value's
uncertainty under it; the best expected return per race; FAV_STAKE_FRAC of the deploy cap (half when only one
source backs the fair value), taking at most FAV_DEPTH_FRAC of each book level up to the bar. Never a chamber race,
never a state on FAV_SKIP_STATES (slow counts and runoffs: the race may be unresolved when the tournament ends).
Exits, checked every cycle:
  - the gap paid now: sell everything once the tournament bids at least the fair value (and above the cost);
  - the reference changed its mind: sell everything once the fair value falls under FAV_EXIT_FAIR.
No price stop and no time stop: the tournament's own price wandering is what this strategy is paid to sit through.
With no fresh fair value nothing is done.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping, Optional

from ..catalog import Race
from ..config import Settings
from ..fair import FairValue
from ..ledger_types import Holding, Intent
from ..sig.models import Book, Quote
from .book import TICK, tick_down, walk

STOP_SLIP = 0.01  # a stop sells at most this far under the best bid now


@dataclass(frozen=True)
class Pick:
    race: str
    exchange_id: str
    side: str
    price: float  # the ask of that side now
    fair: float  # the fair value of that side
    required: float  # how far under the fair value the price must be
    single_source: bool

    @property
    def ret(self) -> float:
        """Expected return at settlement per unit of capital, if the fair value is right."""
        return (self.fair - self.price) / self.price


def eligible(race_key: str, cfg: Settings) -> bool:
    """A Senate, governor or House race in a state not on FAV_SKIP_STATES."""
    parts = race_key.split("-")
    return parts[0] in ("S", "G", "H") and len(parts) >= 2 and parts[1] not in cfg.fav_skipped


def pick(race: Race, fv: FairValue, quotes: Mapping[str, Quote], cfg: Settings) -> Optional[Pick]:
    """The favourite in `race` worth buying now with the best expected return, or None."""
    if not eligible(race.key, cfg):
        return None
    required = cfg.fav_min_edge + fv.uncertainty
    best: Optional[Pick] = None
    for leg in race.legs:
        p, q = fv.probs.get(leg.party), quotes.get(leg.exchange_id)
        if p is None or q is None:
            continue
        for side, fair in (("yes", p), ("no", 1 - p)):
            price = q.entry_price(side)
            if price is None or price <= 0 or fair < cfg.fav_min_fair - 1e-9 or fair - price < required - 1e-9:
                continue
            c = Pick(race.key, leg.exchange_id, side, price, fair, required, len(fv.sources) == 1)
            if best is None or c.ret > best.ret:
                best = c
    return best


def entry_intent(p: Pick, book: Book, cfg: Settings) -> Optional[Intent]:
    """Buy up to the stake, never above fair − required."""
    limit = tick_down(p.fair - p.required)
    if limit < TICK:
        return None
    stake = cfg.deploy_cap * cfg.fav_stake_frac / (2 if p.single_source else 1)
    qty, _ = walk(book.ladder(p.side, "buy"), limit, int(stake / limit), buy=True, depth_frac=cfg.fav_depth_frac)
    if qty < cfg.min_order_qty:
        return None
    return Intent("fav", p.race, p.exchange_id, p.side, "buy", qty, limit, "fav-entry", fair=p.fair)


def exit_intent(h: Holding, fair: Optional[float], quote: Optional[Quote], cfg: Settings) -> Optional[Intent]:
    """`fair`: the fair value of the held side now (None without a fresh one: hold)."""
    if fair is None or quote is None:
        return None
    x = quote.exit_price(h.side)
    qty = int(h.qty)
    if x is None or qty < 1:
        return None
    if fair < cfg.fav_exit_fair - 1e-9:
        return Intent("fav", h.race, h.exchange_id, h.side, "sell", qty, max(TICK, tick_down(x - STOP_SLIP)),
                      "fav-stop")
    if x >= fair - 1e-9 and x > h.avg + 1e-9:
        return Intent("fav", h.race, h.exchange_id, h.side, "sell", qty, x, "fav-exit")
    return None
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `.venv/Scripts/python -m pytest tests/test_favourites.py -q`
Expected: PASS (8 tests).

- [ ] **Step 5: Commit**

```bash
git add src/sigbot/strategies/favourites.py tests/test_favourites.py
git commit -m "feat: favourites held to settlement (pick, size and exit)"
```

---

### Task 4: The engine trades favourites

**Files:**
- Modify: `src/sigbot/engine.py` (import, `_side_fair`, `_exits`, `_fav_entries`, `tick`)
- Modify: `src/sigbot/ledger_types.py` (comments only)
- Test: `tests/test_engine.py`

**Interfaces:**
- Consumes:
  - `favourites.pick`, `entry_intent`, `exit_intent`, `Pick.ret` (Task 3);
  - `Engine._room_for` (Task 2);
  - `Settings.enabled` (Task 1).
- Produces:
  - `Engine._fav_entries(claimed: set) -> List[Intent]`;
  - `Engine._side_fair(h: Holding) -> Optional[float]`;
  - fills with strategy `"fav"` and reasons `fav-entry`, `fav-exit`, `fav-stop`.

- [ ] **Step 1: Write the failing tests**

Append to `tests/test_engine.py`:

```python
FAV_CFG = replace(CFG, strategies="arb,fav")


@pytest.fixture
def fav_world():
    """Texas with a favourite: Kalshi prices the Democrat at 0.955 (one source: Polymarket is silent, so the bar is
    0.015 + an uncertainty of 0.015), and the tournament sells D YES at 0.91."""
    now = [1_000_000.0]
    clock = lambda: now[0]
    refs_k = FakeRefs({"KD": RefQuote("kalshi", "KD", 0.95, 0.96, 1e6, now[0]),
                       "KR": RefQuote("kalshi", "KR", 0.04, 0.05, 1e6, now[0])})
    api = FakeApi()
    set_market(api, "d", 0.90, 0.91)
    set_market(api, "r", 0.05, 0.06)
    set_market(api, "od", 0.50, 0.52)
    set_market(api, "or", 0.47, 0.49)
    ledger = Ledger(Store(":memory:"), "paper", 100_000.0)
    engine = Engine(FAV_CFG, api, CATALOG, MAPPING, refs_k, FakeRefs({}), ledger.store, ledger,
                    PaperExecutor(ledger, clock), Telegram("", ""), Control(), clock=clock)
    return engine, api, ledger, now, refs_k


def test_a_favourite_is_bought_and_held_while_the_tournament_falls(fav_world):
    engine, api, ledger, now, _ = fav_world
    fills = engine.tick()
    # one source: half of the 800 stake at a limit of 0.925 is 432 shares
    assert [(f.race, f.reason, f.side, f.qty, f.price) for f in fills] == [("S-TX", "fav-entry", "yes", 432, 0.91)]
    assert ledger.of("fav")[0].fair_entry == pytest.approx(0.955)
    now[0] += 10
    set_market(api, "d", 0.84, 0.85)  # 11 points under fair: a fair-value short hold would have stopped out
    assert engine.tick() == [] and ledger.of("fav")[0].qty == 432


def test_a_favourite_is_sold_once_the_tournament_pays_its_fair_value(fav_world):
    engine, api, ledger, now, _ = fav_world
    engine.tick()
    now[0] += 10
    set_market(api, "d", 0.955, 0.96)
    assert [(f.reason, f.qty, f.price) for f in engine.tick()] == [("fav-exit", 432, 0.955)]
    assert ledger.holdings == {} and ledger.cash == pytest.approx(100_000 + 432 * (0.955 - 0.91))


def test_a_favourite_is_sold_when_the_reference_drops_under_0_85(fav_world):
    engine, api, ledger, now, refs = fav_world
    engine.tick()
    now[0] += 20  # the next Kalshi read is due (every 15 s)
    refs.q = {"KD": RefQuote("kalshi", "KD", 0.83, 0.84, 1e6, now[0]),
              "KR": RefQuote("kalshi", "KR", 0.16, 0.17, 1e6, now[0])}
    assert [(f.reason, f.qty) for f in engine.tick()] == [("fav-stop", 432)]


def test_a_no_favourite_is_bought_and_sold_on_the_no_side(fav_world):
    engine, api, ledger, now, refs = fav_world
    refs.q = {"KD": RefQuote("kalshi", "KD", 0.04, 0.05, 1e6, now[0]),
              "KR": RefQuote("kalshi", "KR", 0.95, 0.96, 1e6, now[0])}
    set_market(api, "d", 0.09, 0.10)  # NO on the Democrat costs 1 - 0.09 = 0.91 against a fair 0.955
    set_market(api, "r", 0.88, 0.96)  # (bids sum 0.97: no basket)
    fills = engine.tick()
    assert [(f.reason, f.exchange_id, f.side, f.price) for f in fills] == [("fav-entry", "d", "no",
                                                                            pytest.approx(0.91))]
    now[0] += 10
    set_market(api, "d", 0.04, 0.045)  # NO now sells at 1 - 0.045 = 0.955: the fair value
    assert [(f.reason, f.side) for f in engine.tick()] == [("fav-exit", "no")]


def test_favourites_left_out_buy_nothing(fav_world):
    engine, *_ = fav_world
    engine.cfg = replace(engine.cfg, strategies="arb")
    assert engine.tick() == []
```

- [ ] **Step 2: Run them to verify they fail**

Run: `.venv/Scripts/python -m pytest tests/test_engine.py -q -k "favourite"`
Expected: FAIL: no `fav-entry` fill (`[] != [...]`). `test_favourites_left_out_buy_nothing` passes already.

- [ ] **Step 3: Wire favourites into the engine**

In `src/sigbot/engine.py`, replace the strategies import

```python
from .strategies import arb, convergence as conv
```

with

```python
from .strategies import arb, convergence as conv, favourites as fav
```

After `_below_stop_since`, add:

```python
    def _side_fair(self, h: Holding) -> Optional[float]:
        """The fair value now of the side `h` holds (None without a fresh one)."""
        fv = self.fair.get(h.race)
        leg = self.catalog.by_exchange.get(h.exchange_id)
        p = fv.probs.get(leg.party) if fv and leg else None
        return None if p is None else (p if h.side == "yes" else 1 - p)
```

In `_exits`, replace the fair-value loop

```python
        for h in convs:
            if h.race in claimed:
                continue
            fv = self.fair.get(h.race)
            leg = self.catalog.by_exchange.get(h.exchange_id)
            p = fv.probs.get(leg.party) if fv and leg else None
            fair_side = None if p is None else (p if h.side == "yes" else 1 - p)
            unc = fv.uncertainty if fv else 0.0
            q = self.quotes.get(h.exchange_id)
            i = conv.exit_intent(h, fair_side, unc, q, self.cfg, now, self._below_stop_since(h, q, now))
            if i and self._book(h.exchange_id, force=True):
                out.append(i)
```

with

```python
        for h in convs:
            if h.race in claimed:
                continue
            fv = self.fair.get(h.race)
            unc = fv.uncertainty if fv else 0.0
            q = self.quotes.get(h.exchange_id)
            i = conv.exit_intent(h, self._side_fair(h), unc, q, self.cfg, now, self._below_stop_since(h, q, now))
            if i and self._book(h.exchange_id, force=True):
                out.append(i)
        for h in self.ledger.of("fav"):  # held to settlement unless the gap is paid now or the reference drops
            if h.race in claimed:
                continue
            i = fav.exit_intent(h, self._side_fair(h), self.quotes.get(h.exchange_id), self.cfg)
            if i and self._book(h.exchange_id, force=True):
                out.append(i)
```

After `_arb_entries`, add:

```python
    def _fav_entries(self, claimed: set) -> List[Intent]:
        """Favourites to hold to settlement, best expected return first (strategies/favourites.py). One entry per
        race: a race any strategy holds is left alone."""
        if "fav" not in self.cfg.enabled:
            return []
        picks = []
        for race_key, fv in self.fair.items():
            race = self.catalog.races.get(race_key)
            if (race is None or race_key in claimed or race_key in self._blocked
                    or self.ledger.owner(race_key) is not None):
                continue
            p = fav.pick(race, fv, self.quotes, self.cfg)
            if p and self._room_for("fav", race_key, self.cfg.min_order_qty * p.price, p.exchange_id, p.side):
                picks.append(p)
        out: List[Intent] = []
        for p in sorted(picks, key=lambda p: -p.ret):
            book = self._book(p.exchange_id)
            if book is None:  # over the budget or a failed read: try the next one
                continue
            i = fav.entry_intent(p, book, self.cfg)
            if i:
                claimed.add(p.race)
                out.append(i)
        return out
```

In `tick`, replace

```python
        intents = (self._exits(now, claimed) + self._repairs(now, claimed) + self._arb_entries(claimed)
                   + self._conv_entries(claimed, now))
```

with

```python
        intents = (self._exits(now, claimed) + self._repairs(now, claimed) + self._arb_entries(claimed)
                   + self._fav_entries(claimed) + self._conv_entries(claimed, now))
```

In `src/sigbot/ledger_types.py`, replace the `Holding.strategy` comment `# "arb" | "conv"` with `# "arb" | "fav" | "conv"`. Replace the `Intent.reason` comment line

```python
    # arb-entry | arb-exit | arb-repair | arb-unwind | conv-entry | conv-half | conv-exit | conv-stop | conv-time
```

with

```python
    # arb-entry | arb-exit | arb-repair | arb-unwind | fav-entry | fav-exit | fav-stop |
    # conv-entry | conv-half | conv-exit | conv-stop | conv-time
```

- [ ] **Step 4: Run the whole suite**

Run: `.venv/Scripts/python -m pytest -q`
Expected: PASS, 537 tests.

- [ ] **Step 5: Commit**

```bash
git add src/sigbot/engine.py src/sigbot/ledger_types.py tests/test_engine.py
git commit -m "feat: the engine buys favourites and holds them to settlement"
```

---

### Task 5: Report and dashboard show the favourites

**Files:**
- Modify: `src/sigbot/report.py` (`expected_at_settlement`, `favourites_line`)
- Modify: `src/sigbot/cli.py` (`cmd_report`, the import from `.report`)
- Modify: `src/sigbot/dash/views.py` (`realized`, `results_view`, `strategies`)
- Modify: `src/sigbot/dash/static/app.js`, `src/sigbot/dash/static/app.css`
- Modify: `tests/dash_demo.py` (favourites in the demo)
- Test: `tests/test_cli.py`, `tests/test_dash_views.py`

**Interfaces:**
- Consumes: holdings with strategy `"fav"` and `fair_entry` (Task 4).
- Produces:
  - `report.expected_at_settlement(holdings: List[Holding]) -> float`;
  - `report.favourites_line(holdings: List[Holding]) -> Optional[str]`;
  - the dashboard's `strategies` section gains `"fav": {"realized", "open", "expected"}`, and `days`/`realized` gain a `"fav"` key.

- [ ] **Step 1: Write the failing tests**

Append to `tests/test_cli.py`:

```python
def test_report_shows_the_favourites_and_what_they_should_pay(tmp_path, capsys):
    c = cfg(tmp_path)
    led = Ledger(Store(c.db_path), "paper", c.paper_start_cash)
    led.apply(Fill(1, "paper", "fav", "S-TX", "d", "yes", "buy", 1000, 0.91, "fav-entry", None, 0.955))
    led.apply(Fill(2, "paper", "fav", "G-NY", "n", "no", "buy", 500, 0.90, "fav-entry", None, 0.94))
    assert cli.cmd_report(c) == 0
    out = capsys.readouterr().out
    assert "Favourites held to settlement: 2 races, cost 1,360, expected at settlement +65" in out
```

In `tests/test_dash_views.py`, in `test_profit_per_utc_day_and_strategy`, replace the two assertions

```python
    assert r["days"] == [{"day": "2026-10-11", "arb": 0.0, "conv": pytest.approx(5.0)},
                         {"day": "2026-10-12", "arb": 0.0, "conv": pytest.approx(-5.0)}]
    assert r["realized"] == {"arb": 0.0, "conv": pytest.approx(0.0)} and r["live"] is None
```

with

```python
    assert r["days"] == [{"day": "2026-10-11", "arb": 0.0, "fav": 0.0, "conv": pytest.approx(5.0)},
                         {"day": "2026-10-12", "arb": 0.0, "fav": 0.0, "conv": pytest.approx(-5.0)}]
    assert r["realized"] == {"arb": 0.0, "fav": 0.0, "conv": pytest.approx(0.0)} and r["live"] is None
```

and append:

```python
def test_favourites_show_at_the_bid_and_at_what_they_should_pay():
    store, led = book("live", 0.0)
    led.apply(fill(DAY1, "fav", "S-TX", "d", "yes", "buy", 1000, 0.91, "fav-entry", mode="live", fair=0.955))
    store.record_sig_quotes(DAY1, [Quote("d", "m", 0.90, 0.91, None)])
    s = views.overview(store, replace(CFG, stage="live10"), "live", DAY1 + 10)["strategies"]
    assert s["fav"] == {"realized": 0.0, "open": pytest.approx(-10.0), "expected": pytest.approx(45.0)}
    assert sum(v["realized"] + v["open"] for v in s.values()) == pytest.approx(live_pnl(store))
```

- [ ] **Step 2: Run them to verify they fail**

Run: `.venv/Scripts/python -m pytest tests/test_cli.py tests/test_dash_views.py -q`
Expected: FAIL. No favourites line is printed, `days` and `realized` have no `"fav"` key, and `KeyError: 'fav'` in `strategies`.

- [ ] **Step 3: Implement the report line**

In `src/sigbot/report.py`, after `locked_profit`, add:

```python
def expected_at_settlement(holdings: List[Holding]) -> float:
    """What the favourites held should pay at settlement beyond their cost, if the fair values they were bought at
    are right (marked at the bid they look worse: the spread and the bias they are held through)."""
    return sum(h.qty * h.fair_entry - h.cost for h in holdings if h.strategy == "fav" and h.fair_entry is not None)


def favourites_line(holdings: List[Holding]) -> Optional[str]:
    favs = [h for h in holdings if h.strategy == "fav"]
    if not favs:
        return None
    return (f"Favourites held to settlement: {len(favs)} races, cost {sum(h.cost for h in favs):,.0f}, expected at "
            f"settlement {expected_at_settlement(favs):+,.0f} (at the fair values they were bought at)")
```

In `src/sigbot/cli.py`, replace

```python
from .report import live_results, practice_results
```

with

```python
from .report import favourites_line, live_results, practice_results
```

In `cmd_report`, replace

```python
    for line in _holding_lines(r.holdings):
        print(line)
    print(f"Uncontested simulated P&L: {r.uncontested_pnl:+,.0f}")
```

with

```python
    for line in _holding_lines(r.holdings) + [favourites_line(r.holdings) or ""]:
        if line:
            print(line)
    print(f"Uncontested simulated P&L: {r.uncontested_pnl:+,.0f}")
```

and, in the live part, replace

```python
        for line in _holding_lines(lv.holdings):
            print(line)
```

with

```python
        for line in _holding_lines(lv.holdings) + [favourites_line(lv.holdings) or ""]:
            if line:
                print(line)
```

- [ ] **Step 4: Implement the dashboard data**

In `src/sigbot/dash/views.py`, replace

```python
from ..report import live_pnl, locked_profit, practice_results
```

with

```python
from ..report import expected_at_settlement, live_pnl, locked_profit, practice_results
```

In `realized`, replace `out = {"arb": 0.0, "conv": 0.0}` with `out = {"arb": 0.0, "fav": 0.0, "conv": 0.0}`.

In `results_view`, replace `defaultdict(lambda: {"arb": 0.0, "conv": 0.0})` with `defaultdict(lambda: {"arb": 0.0, "fav": 0.0, "conv": 0.0})`.

Replace the whole `strategies` function with:

```python
def strategies(store: Store, r: Replay) -> Dict[str, Dict[str, float]]:
    """Per strategy: realized profit, and what is open (baskets: locked profit; favourites and fair value: open
    positions at their last exit price, 0 without one). Together: report.live_pnl. Favourites also carry the profit
    expected at settlement at the fair values they were bought at."""
    done = realized(r.trades)
    held = [h for h in r.holdings if h.strategy in ("fav", "conv")]
    quotes = _quotes(store, {h.exchange_id for h in held})

    def at_exit(strategy: str) -> float:
        total = 0.0
        for h in held:
            q = quotes.get(h.exchange_id) if h.strategy == strategy else None
            px = q.exit_price(h.side) if q else None
            total += h.qty * px - h.cost if px is not None else 0.0
        return total

    return {"arb": {"realized": done["arb"], "open": sum(b["locked"] for b in baskets(r.holdings))},
            "fav": {"realized": done["fav"], "open": at_exit("fav"), "expected": expected_at_settlement(held)},
            "conv": {"realized": done["conv"], "open": at_exit("conv")}}
```

- [ ] **Step 5: Run the tests to verify they pass**

Run: `.venv/Scripts/python -m pytest tests/test_cli.py tests/test_dash_views.py -q`
Expected: PASS.

- [ ] **Step 6: Show the favourites on the page**

In `src/sigbot/dash/static/app.css`, in the light `:root` block, replace `--series-1: #2a78d6; --series-2: #eb6834;` with `--series-1: #2a78d6; --series-2: #eb6834; --series-3: #7b55c7;`. In the dark block, replace `--series-1: #3987e5; --series-2: #d95926;` with `--series-1: #3987e5; --series-2: #d95926; --series-3: #9d7ce6;`. After `.s-conv { fill: var(--series-2); }` add `.s-fav { fill: var(--series-3); }`. After `.swatch.s-conv { background: var(--series-2); }` add `.swatch.s-fav { background: var(--series-3); }`.

In `src/sigbot/dash/static/app.js`:

1. Replace `const LABELS = {arb: "Baskets", conv: "Fair value"};` with:

```js
const LABELS = {arb: "Baskets", fav: "Favourites", conv: "Fair value"};
const KEYS = ["arb", "fav", "conv"];
const OPEN_NOTE = {arb: "locked in held baskets", fav: "held to settlement, at the bid", conv: "open positions"};
```

2. In `REASONS`, replace the line

```js
  "arb-unwind": "basket unwind", "conv-entry": "fair-value entry", "conv-half": "fair-value half exit",
```

with

```js
  "arb-unwind": "basket unwind", "fav-entry": "favourite entry", "fav-exit": "favourite exit",
  "fav-stop": "favourite stop", "conv-entry": "fair-value entry", "conv-half": "fair-value half exit",
```

3. Replace the `DAY_COLS` rows for "Fair value" and "Total"

```js
  {label: "Fair value", num: true, cls: (r) => tone(r.conv), get: (r) => signed(r.conv)},
  {label: "Total", num: true, cls: (r) => tone(r.arb + r.conv), get: (r) => signed(r.arb + r.conv)},
```

with

```js
  {label: "Favourites", num: true, cls: (r) => tone(r.fav), get: (r) => signed(r.fav)},
  {label: "Fair value", num: true, cls: (r) => tone(r.conv), get: (r) => signed(r.conv)},
  {label: "Total", num: true, cls: (r) => tone(r.arb + r.fav + r.conv), get: (r) => signed(r.arb + r.fav + r.conv)},
```

4. In `dayChart`, replace `keys = ["arb", "conv"];` with `keys = KEYS;`. Replace `bw = Math.max(2, Math.min(24, band * 0.4));` with `bw = Math.max(2, Math.min(24, band * 0.8 / keys.length));`. Replace

```js
      const x = j === 0 ? cx - bw - 1 : cx + 1;  // a 2 px gap between the pair
```

with

```js
      const x = cx - (keys.length * bw + (keys.length - 1) * 2) / 2 + j * (bw + 2);  // 2 px gaps between the bars
```

(With two keys this is exactly the old layout.)

5. In `strategies`, replace

```js
  const rows = ["arb", "conv"].map((k) => ({k, ...s[k], total: s[k].realized + s[k].open}));
```

with

```js
  const rows = KEYS.map((k) => ({k, ...s[k], total: s[k].realized + s[k].open}));
```

and replace

```js
    + `${signed(r.realized)} · ${r.k === "arb" ? "locked in held baskets" : "open positions"} ${signed(r.open)}</div>`
```

with

```js
    + `${signed(r.realized)} · ${OPEN_NOTE[r.k]} ${signed(r.open)}`
    + (r.k === "fav" ? ` · expected at settlement ${signed(r.expected)}` : "") + `</div>`
```

6. In `totals`, replace

```js
  const lines = [`Realized: baskets ${signed(r.arb)} · fair value ${signed(r.conv)}`];
```

with

```js
  const lines = [`Realized: baskets ${signed(r.arb)} · favourites ${signed(r.fav)} · fair value ${signed(r.conv)}`];
```

7. In `renderResults`, replace `$("#days-legend").innerHTML = ["arb", "conv"].map((k) =>` with `$("#days-legend").innerHTML = KEYS.map((k) =>`.

- [ ] **Step 7: Put favourites in the demo database**

In `tests/dash_demo.py`, in `_trades`, after the basket loop (`for ex, px in ((f"{mode}-oh-d", 0.31), ...): led.apply(...)`), add:

```python
    for race, ex, px, fair in (("G-NY", f"{mode}-ny", 0.91, 0.955), ("S-SC", f"{mode}-sc", 0.88, 0.92)):
        led.apply(Fill(now - 3 * 3600, mode, "fav", race, ex, "yes", "buy", 600, px, "fav-entry", None, fair))
        store.record_sig_quotes(now - 30, [Quote(ex, "m", round(px - 0.01, 3), px, None)])
    led.apply(Fill(now - 3600, mode, "fav", "S-TN", f"{mode}-tn", "no", "buy", 300, 0.93, "fav-entry", None, 0.96))
    led.apply(Fill(now - 600, mode, "fav", "S-TN", f"{mode}-tn", "no", "sell", 300, 0.96, "fav-exit"))
```

- [ ] **Step 8: Run the whole suite, then look at the page**

Run: `.venv/Scripts/python -m pytest -q`
Expected: PASS, 539 tests (`test_the_demo_database_builds_and_every_view_answers` now builds favourites too).

Run the demo: `.venv/Scripts/python tests/dash_demo.py` and open http://localhost:8765 (the launch.json entry `dash-demo` in `C:\ABC\Competition\Susquehanna\.claude` does the same).
- On **Overview**, "Profit by strategy" must show three rows: Baskets, Favourites ("held to settlement, at the bid … · expected at settlement …") and Fair value.
- On **Results**, the day chart must show three bars per day with a three-entry legend, and the table must have a Favourites column.
- The **Trades** tab must name the reasons "favourite entry" and "favourite exit".
- Check light and dark, and a 375 px wide window.

- [ ] **Step 9: Commit**

```bash
git add src/sigbot/report.py src/sigbot/cli.py src/sigbot/dash/views.py src/sigbot/dash/static/app.js src/sigbot/dash/static/app.css tests/dash_demo.py tests/test_cli.py tests/test_dash_views.py
git commit -m "feat: the report and the dashboard show the favourites and what they should pay at settlement"
```

---

### Task 6: README and spec amendments

**Files:**
- Modify: `README.md` (the strategy list at the top)
- Modify: `docs/superpowers/specs/2026-10-09-sigbot-design.md` (§3 intro, §3.1, §3.2, a new §3.5, §3.4, §4)

**Interfaces:** none (documentation).

- [ ] **Step 1: README**

Replace the paragraph from `It runs two strategies, both of which only take orders already on the book:` through the end of the **Fair value (short holds)** bullet (`if the fair value moves against the position.`) with:

```markdown
It runs these strategies, all of which only take orders already on the book. `STRATEGIES` says which may open new
positions (default `arb,fav`); whatever any of them holds is always managed.

- **Baskets (risk-free):** when a race's party markets have YES bids adding up to more than 1, buy NO on every
  party. One of them must lose, so the basket pays at least `k − 1` per set. Baskets are held to settlement; they
  are sold early only for more than they will pay at settlement or, when most of the basket budget is tied up, for
  at least half of the profit they locked in. Baskets may use 60% of the stage's cap (`ARB_CAP_FRAC`), and a race
  already at its limits never uses up the cycle's order-book reads.
- **Favourites (held to settlement):** fair value = Kalshi + Polymarket prices (real money), blended. The tournament
  prices favourites a few points under real money and long shots over it, and that gap does not close for days.
  So the bot buys a side that real money prices at 0.90 or more when the tournament sells it about 2.5 points
  cheaper (more with only one source), 2% of the cap per race (half with one source, 40% of the cap in all,
  `FAV_*` settings), and holds it until the race resolves. It sells early only when the tournament pays the fair
  value, or when real money drops the side under 0.85. Never on chamber control, and never in AK, AZ, CA, GA, LA,
  ME, NV, OR or WA (`FAV_SKIP_STATES`: slow counts and runoffs could leave a race unresolved when the tournament
  ends). Expect favourites to look slightly negative at the bid until they settle: `sigbot report` also shows what
  they should pay.
- **Fair value (short holds), off by default:** buy when the tournament's price is more than ~2–4 points cheaper than
  fair; take half at half-way, the rest near fair; stop out if the price or the fair value moves against the
  position. In practice (Oct 12–15) its gaps did not close and all 16 stops lost; `STRATEGIES=arb,fav,conv` turns it
  back on.

The net-direction limit (`NET_CAP_FRAC`, Democrat-direction minus Republican-direction cost) is 10% of the cap, so
the favourites stay roughly balanced between the parties.
```

- [ ] **Step 2: Spec**

In `docs/superpowers/specs/2026-10-09-sigbot-design.md`:

1. In §3's intro, replace `Both strategies only take liquidity already on the book:` with `Every strategy only takes liquidity already on the book:`.

2. At the end of §3.1, add:

```markdown
- **Amended 2026-10-15 (Plan 2d):** baskets may use `ARB_CAP_FRAC` 0.60 of the deploy cap (was 0.30, full after one
  day of practice). Before reading a candidate's books the engine asks the risk limits for room
  (`RiskManager.room`): two baskets at their race cap had taken every book read for days.
```

3. Directly under the `### 3.2 Fair value (short holds)` heading, add:

```markdown
> **Amended 2026-10-15 (Plan 2d): off by default** (`STRATEGIES=arb,fav`). The practice review found that the gaps
> this strategy trades are a steady favourite–longshot bias (favourites ~3.5 points under the reference, long shots
> ~4.5 over) that does not close in days: all 16 stops lost, and the 33 entries' gaps widened from 3.9 to 4.8 points.
> §3.5 replaces it. The code stays for election night (§3.3), when real news reaches the tournament too.
```

4. After §3.3 (before `### 3.4`), add:

```markdown
### 3.5 Favourites held to settlement (Plan 2d)
The final rank is the balance after every market settles, so the favourite–longshot gap is paid at settlement when
the reference is right. Expected on the review's data: about +7% on the capital used, with an 8–12% chance of a
loss across a balanced book (worst 1 in 100: −4k to −9k on 40k, depending on how much one national swing moves every
race).
- **Entry:** fair value ≥ `FAV_MIN_FAIR` (0.90); the ask ≤ fair − (`FAV_MIN_EDGE` 0.015 + uncertainty); one or two
  sources (one: half the stake). `FAV_STAKE_FRAC` (2%) of the deploy cap per race, at most half of each book level
  within the bar; one entry per race; best expected return first; after the baskets in every cycle.
- **Limits:** favourites ≤ `FAV_CAP_FRAC` (40%) of the cap; the net-direction cap applies (`NET_CAP_FRAC` 0.10).
- **Exits:** sell everything when the tournament bids at least the fair value (above cost), or when the fair value
  falls under `FAV_EXIT_FAIR` (0.85). No price stop, no time stop; nothing without a fresh fair value.
- **Never:** chamber races, or states on `FAV_SKIP_STATES` (AK, AZ, CA, GA, LA, ME, NV, OR, WA: slow counts,
  ranked-choice tabulation and runoffs), until the organisers confirm how unresolved markets close out (§3.3).
- **Gates:** live10 counts favourites only once sold or settled; live P&L marks them at their bid.
```

5. In §3.4, replace the sentence that begins `Decision: take-only for Plans 1–2;` and ends `whether a quoting module is worth building.` (it spans three lines) with:

```markdown
Decided 2026-10-15: not built. In 85,848 recorded trades, taking the book and turning around lost 0.6 points per
round trip on average (the maker's spread is mostly one tick), and gaps closed within 24 h only 12% of the time.
```

6. In §4's limits list, replace `- Per race ≤ 8% of the cap; baskets ≤ 30% of it.` with `- Per race ≤ 8% of the cap; baskets ≤ 60% of it; favourites ≤ 40% of it (Plan 2d).`, and replace `- |Democrat-direction − Republican-direction cost| ≤ 25% of the cap (0 from 16:00 ET Nov 3).` with `- |Democrat-direction − Republican-direction cost| ≤ 10% of the cap (was 25%; 0 from 16:00 ET Nov 3).`

- [ ] **Step 3: Check, then commit**

Run: `.venv/Scripts/python -m pytest -q`
Expected: PASS, 539 tests (docs only).

```bash
git add README.md docs/superpowers/specs/2026-10-09-sigbot-design.md
git commit -m "docs: Plan 2d in the README and the spec (favourites, basket cap, short holds off, no quoting module)"
```

---

## Owner steps (after this plan is implemented, reviewed and merged)

Practice mode only: nothing here trades real money.

1. **PC** (Git Bash, in the project folder): pack the code.
   ```bash
   tar czf ../sigbot.tgz --exclude=.venv --exclude=data --exclude=.env --exclude=.git --exclude=.superpowers .
   ```
2. **PC:** copy it to the server.
   ```bash
   scp ../sigbot.tgz root@<server IP>:/root/
   ```
3. **Server** (`ssh root@<server IP>`): install. This restarts all three services.
   ```text
   rm -rf /root/sigbot-src && mkdir -p /root/sigbot-src && tar xzf /root/sigbot.tgz -C /root/sigbot-src
   cd /root/sigbot-src && bash deploy/install.sh
   ```
4. **Server:** check that `.env` does not override the new defaults. This prints only the setting names, never their values.
   ```text
   cut -d= -f1 /opt/sigbot/.env | grep -E '^(STRATEGIES|ARB_CAP_FRAC|NET_CAP_FRAC|FAV_|CONV_KELLY)'
   ```
   It should print nothing. If it lists a name, remove that line from `/opt/sigbot/.env` with `nano` (unless you set it on purpose), then `systemctl restart sigbot`.
5. **Server, the next day:** read the evidence.
   ```text
   cd /opt/sigbot && sudo -u sigbot .venv/bin/sigbot report
   cd /opt/sigbot && sudo -u sigbot .venv/bin/sigbot gate
   ```
   Expect new baskets (S-NH, G-CA, S-NC and others), a "Favourites held to settlement" line, and fewer "no room" lines in `data/sigbot.log`. When `gate` says `Gate for live10: OPEN`, follow the README's "Go live".

## What comes next

- **Plan 3 (election night):**
  - flatten fair-value positions under 0.90 from 16:00 ET Nov 3, and decide what that means for favourites between 0.85 and 0.90;
  - the net cap at 0 from then on;
  - sniping with the feed inside the bot;
  - confirm with the organisers how unresolved markets close out, then revisit `FAV_SKIP_STATES`.
- **After a few days of favourites in practice:** compare their "expected at settlement" with their value at the bid, and how often the 0.85 stop fires.
