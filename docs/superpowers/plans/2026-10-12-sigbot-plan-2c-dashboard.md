# sigbot Plan 2c: Dashboard Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `sigbot dash`, its own service on the server: a private page on 127.0.0.1 that shows the bot's state,
account value, positions, trades and results for practice and live, updating itself while open, without ever
touching the trader or the API budget.

**Architecture:** The bot saves one small status record per cycle (the only change to the trader). A new package
`src/sigbot/dash/` reads the bot's and the feed's SQLite databases with SQLite's read-only mode: `views.py` turns
them into plain dicts using the same code as `sigbot report` and `sigbot gate`, `server.py` serves them as JSON plus
a static page (`static/`) from Python's `ThreadingHTTPServer` on 127.0.0.1, and the page polls `/api/version` every
2 seconds and re-reads its tab when the bot's database changed. A systemd unit runs it sandboxed and cut off from
the internet; the owner reaches it through an SSH tunnel.

**Tech Stack:** Python 3.11+ standard library only (sqlite3, http.server, json, threading); plain JavaScript, CSS
and SVG in the page; pytest.

**Spec:** `docs/superpowers/specs/2026-10-12-sigbot-dashboard-design.md` (parent:
`docs/superpowers/specs/2026-10-09-sigbot-design.md`).

**Repo:** `C:\ABC\Competition\Susquehanna\sigbot`, base `main` at e554b0a. Work on a branch `plan-2c-dashboard`.
Tests: `.venv/Scripts/python -m pytest -q` (437 pass at the base).

## Global Constraints

- No new dependency: standard library only. It runs on the server's Python 3.12 and the PC's 3.14
  (`requires-python = ">=3.11"`).
- The dashboard never writes to the bot's or the feed's database (SQLite read-only mode, `file:…?mode=ro`), never
  creates them, and never builds an API client (no `SigClient`, no `make_api`).
- It listens on `127.0.0.1` only; answers only a Host of `localhost`, `127.0.0.1` or `[::1]` (any port); GET only;
  every response carries exactly `Content-Security-Policy: default-src 'self'; frame-ancestors 'none'`,
  `X-Content-Type-Options: nosniff`, `Cache-Control: no-store`, `Referrer-Policy: no-referrer`.
- No secret in any response: settings are never sent whole; event messages have the API key and the Telegram token
  blanked; errors are sent as their kind (`type(e).__name__`), never their text.
- Status rules: the bot is **running** when its last cycle was at most 60 s ago, **late** up to 300 s, **stopped**
  beyond or with none recorded. The feed is **recording** while its last recorded minute ended at most 600 s ago
  (`feed.report.READY_FRESH_S`), **silent** beyond, **not installed** without `data/feed.db`.
- The page polls every 2 s (`POLL_MS = 2000`) and loads nothing from other sites: no inline `<script>`, no
  `<style>` element, no `style="…"` attribute, no inline event handler (the CSP forbids them all).
- `DASH_PORT` default 8080, allowed 1024–65535, checked only by `sigbot dash` (`config.check_dash`), never by the
  trader. The unit: `MemoryMax=150M`, `CPUQuota=25%`, `IPAddressDeny=any`, `IPAddressAllow=localhost`.
- Tests never touch the network, never read or create `.env` (settings come from `load_settings({...})`).
- Commits are authored `Enrico <272101949+0xenriconagata@users.noreply.github.com>` (the repo's git config). Lines stay
  within 120 characters, like the codebase.

## Review Focus

1. **Fills the replay cannot match.** Live reconciliation can correct the bot's books without a fill, so replaying
   the fills can meet a sale larger than the replayed holding. The trades list must still show it (without a
   profit) and the rest of the page must keep working. Pinned by `test_a_sale_the_replay_cannot_match_is_listed_without_profit` (Task 2).
2. **A secret inside an event message.** Crash events carry exception text. The page must never show the API key or
   the Telegram token. Pinned by `test_health_counts_the_last_day_and_hides_secrets` (Task 3).
3. **A web page in the owner's browser reaching the tunnel (DNS rebinding).** Any Host other than a local name must
   get 403. Pinned by `test_a_foreign_host_is_refused` (Task 4).
4. **The bot stopped cleanly, or never ran.** With no `-wal` file, or no database at all, the dashboard must still
   read (or say there is nothing yet) without creating or changing the bot's file. Pinned by
   `test_a_database_whose_writer_has_closed_is_still_readable` (Task 1) and `test_before_the_bot_has_a_database` (Task 4).
5. **A JavaScript error blanks the page,** and no unit test runs the JavaScript. Mitigated by `node --check`, the
   demo database test `test_the_demo_database_builds_and_every_view_answers` and the visual check (Task 5).

## Decisions this plan makes (within the spec)

- The page re-reads its tab when the **bot's** change counter moves (or every 30 s). The feed's database changes
  every second; its line in the header is an age that counts up in the page, so re-sending the tab every second
  would show nothing new. `/api/version` still returns both counters, plus `live_begun` (for the Live/Practice
  default) — computed once per change of the bot's counter.
- Your own live positions (saved by reconciliation as exchange → shares) have no saved cost: one without a recorded
  price counts at 0 in the account value (the bot counts it at its average cost, which it keeps only in memory).
- Results (per-day profit, strategy totals, baskets) come from replaying the fills, as `report.py` does; the open
  positions table comes from the bot's saved holdings (what it holds now).
- The Trades tab sends the newest 5,000 trades (`TRADES_SHOWN`) and says how many there are in all.
- Ages at exactly a threshold count as the better state (60 s is still running; 600 s is still recording).

## File Structure

| File | Responsibility |
|---|---|
| `src/sigbot/store.py` (modify) | `connect_read_only`, `Store.read_only`, `Store.data_version`, `Store.equity_series` |
| `src/sigbot/engine.py` (modify) | `_save_status`: the kv `status:<mode>` each cycle; never raises |
| `src/sigbot/report.py` (modify) | `locked_profit(legs)`, shared by report, gate and dashboard |
| `src/sigbot/dash/__init__.py` | package marker |
| `src/sigbot/dash/views.py` | everything the page shows, as dicts (pure; read only) |
| `src/sigbot/dash/server.py` | the HTTP server: routes, Host check, headers, cache per change counter |
| `src/sigbot/dash/static/index.html`, `app.css`, `app.js` | the page |
| `src/sigbot/config.py` (modify) | `dash_port`, `check_dash` |
| `src/sigbot/cli.py` (modify) | `sigbot dash` |
| `pyproject.toml` (modify) | ship `dash/static/*` as package data |
| `deploy/sigbot-dash.service`, `deploy/install.sh` (modify) | the third unit |
| `README.md`, `.env.example` (modify) | how to open it and run it |
| `tests/test_store_read_only.py`, `tests/test_report.py`, `tests/test_dash_views.py`, `tests/test_dash_server.py`, `tests/test_dash_page.py` | new tests |
| `tests/dash_demo.py` | a made-up database and a demo server for looking at the page |
| `tests/test_engine.py`, `tests/test_config.py`, `tests/test_cli.py`, `tests/test_deploy.py` (modify) | added tests |

---

### Task 1: Read-only store and the bot's status record

**Files:**
- Modify: `src/sigbot/store.py` (the `Store.__init__` at lines 38-50; new methods after `latest_equity`)
- Modify: `src/sigbot/engine.py` (end of `tick`, around line 455; new method before `status_text`)
- Create: `tests/test_store_read_only.py`
- Modify: `tests/test_engine.py` (imports; two tests at the end)

**Interfaces:**
- Consumes: nothing new.
- Produces:
  - `store.connect_read_only(path: Path, timeout: float = 1.0) -> sqlite3.Connection` — raises `FileNotFoundError`
    when the file does not exist (never creates it).
  - `Store.read_only(path: Path) -> Store` (classmethod) and `Store(path, read_only=True)`: no schema, no writes.
  - `Store.data_version() -> int`; `Store.equity_series(mode: str, since: float = -inf) -> List[Tuple[float, float]]`
    (ts, equity) oldest first.
  - kv `status:<mode>` (mode `paper` or `live`) = JSON `{"ts": float, "stage": str, "loss_stopped": bool}`, written
    by `Engine._save_status(now)` at the end of every cycle.

- [ ] **Step 1: Write the failing store tests**

Create `tests/test_store_read_only.py`:

```python
import sqlite3

import pytest

from sigbot.store import Store, connect_read_only


def bot_db(tmp_path):
    w = Store(tmp_path / "sigbot.db")
    w.set_kv("a", "1")
    return w


def test_a_read_only_store_refuses_writes(tmp_path):
    w = bot_db(tmp_path)
    ro = Store.read_only(tmp_path / "sigbot.db")
    assert ro.get_kv("a") == "1"
    with pytest.raises(sqlite3.OperationalError, match="readonly"):
        ro.set_kv("a", "2")
    assert w.get_kv("a") == "1"


def test_a_missing_database_is_not_created(tmp_path):
    with pytest.raises(FileNotFoundError):
        Store.read_only(tmp_path / "none.db")
    with pytest.raises(FileNotFoundError):
        connect_read_only(tmp_path / "none.db")
    assert list(tmp_path.iterdir()) == []


def test_the_change_counter_moves_when_the_bot_commits(tmp_path):
    w = bot_db(tmp_path)
    ro = Store.read_only(tmp_path / "sigbot.db")
    v = ro.data_version()
    assert ro.data_version() == v
    w.set_kv("a", "2")
    assert ro.data_version() != v and ro.get_kv("a") == "2"


def test_a_database_whose_writer_has_closed_is_still_readable(tmp_path):
    w = bot_db(tmp_path)
    w.db.close()  # the bot stopped cleanly: SQLite folded the WAL into the file and removed it
    before = (tmp_path / "sigbot.db").read_bytes()
    ro = Store.read_only(tmp_path / "sigbot.db")
    assert ro.get_kv("a") == "1"
    ro.db.close()
    assert (tmp_path / "sigbot.db").read_bytes() == before


def test_equity_series_in_time_order(tmp_path):
    w = bot_db(tmp_path)
    w.record_equity(20.0, "paper", 90.0, 15.0)
    w.record_equity(10.0, "paper", 100.0, 0.0)
    w.record_equity(15.0, "live", 5.0, 0.0)
    assert w.equity_series("paper") == [(10.0, 100.0), (20.0, 105.0)]
    assert w.equity_series("paper", since=15.0) == [(20.0, 105.0)]
```

- [ ] **Step 2: Run them to see them fail**

Run: `.venv/Scripts/python -m pytest tests/test_store_read_only.py -q`
Expected: FAIL — `ImportError: cannot import name 'connect_read_only' from 'sigbot.store'`.

- [ ] **Step 3: Implement the read-only store**

In `src/sigbot/store.py`, add after `SCHEMA = """…"""` (before `class Store`):

```python
def connect_read_only(path: Path, timeout: float = 1.0) -> sqlite3.Connection:
    """An existing database opened with SQLite's read-only mode: every write is refused and the file is never
    created. (To read a WAL database SQLite may create its -wal and -shm files beside it; the file itself stays
    untouched.) `timeout`: how long a read waits for a busy database."""
    path = Path(path)
    if not path.is_file():
        raise FileNotFoundError(f"no database at {path}")
    return sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True, timeout=timeout, check_same_thread=False)
```

Replace `Store.__init__` (lines 39-50) with:

```python
    def __init__(self, path: Path, read_only: bool = False):
        self._lock = threading.Lock()
        self._last_sig: Dict[str, Tuple] = {}
        self._last_ref: Dict[str, Tuple] = {}
        if read_only:  # a reader that must never change the bot's records (the dashboard): no schema, no writes
            self.db = connect_read_only(Path(path))
            return
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(path), check_same_thread=False)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript(SCHEMA)
        if "fill_ts" not in [r[1] for r in self.db.execute("PRAGMA table_info(paper_checks)")]:
            with self.db:  # a database made before checks named their fill
                self.db.execute("ALTER TABLE paper_checks ADD COLUMN fill_ts REAL")

    @classmethod
    def read_only(cls, path: Path) -> "Store":
        """The bot's database for a reader that must never change it: see connect_read_only."""
        return cls(path, read_only=True)

    def data_version(self) -> int:
        """SQLite's change counter for this connection: it moves when another connection (the bot) commits."""
        with self._lock:
            return int(self.db.execute("PRAGMA data_version").fetchone()[0])
```

Add after `latest_equity` (end of the class):

```python
    def equity_series(self, mode: str, since: float = float("-inf")) -> List[Tuple[float, float]]:
        """(ts, equity) of every heartbeat in `mode` at or after `since`, oldest first."""
        with self._lock:
            rows = self.db.execute("SELECT ts, equity FROM equity WHERE mode=? AND ts>=? ORDER BY ts, rowid",
                                   (mode, since)).fetchall()
        return [(float(t), float(e)) for t, e in rows]
```

- [ ] **Step 4: Run the store tests**

Run: `.venv/Scripts/python -m pytest tests/test_store_read_only.py -q`
Expected: 5 passed.

- [ ] **Step 5: Write the failing engine tests**

In `tests/test_engine.py`, add `import json` and `import sqlite3` to the imports at the top (after
`import threading`), and append:

```python
def test_each_cycle_saves_the_status_the_dashboard_reads(world):
    engine, api, ledger, now, refs = world
    engine.tick()
    assert json.loads(ledger.store.get_kv("status:paper")) == {"ts": now[0], "stage": "paper", "loss_stopped": False}


def test_a_status_that_cannot_be_saved_does_not_stop_the_cycle(world, monkeypatch):
    engine, api, ledger, now, refs = world
    real = ledger.store.set_kv

    def failing(key, value):
        if key.startswith("status:"):
            raise sqlite3.OperationalError("disk I/O error")
        real(key, value)

    monkeypatch.setattr(ledger.store, "set_kv", failing)
    fills = engine.tick()
    assert [f.reason for f in fills] == ["conv-entry"] and engine.last_tick == now[0]
    assert ledger.store.get_kv("status:paper") is None
```

- [ ] **Step 6: Run them to see them fail**

Run: `.venv/Scripts/python -m pytest tests/test_engine.py -q -k status`
Expected: FAIL — `test_each_cycle_saves_the_status_the_dashboard_reads`: `TypeError: the JSON object must be str…, not NoneType`
(the second test passes already: nothing writes the key yet).

- [ ] **Step 7: Save the status each cycle**

In `src/sigbot/engine.py`, at the end of `tick`, change

```python
        self._report(now, late + fills, notes, risk_equity)
        self.last_tick = now
        return late + fills
```

to

```python
        self._report(now, late + fills, notes, risk_equity)
        self.last_tick = now
        self._save_status(now)
        return late + fills
```

and add this method just before `def status_text`:

```python
    def _save_status(self, now: float) -> None:
        """What the dashboard shows as the bot's state (Plan 2c): this cycle's time, the stage and the loss stop.
        Never raises: the dashboard must not be able to stop or fail a cycle."""
        try:
            self.store.set_kv(f"status:{self.executor.mode}",
                              json.dumps({"ts": now, "stage": self.cfg.stage, "loss_stopped": self.loss_stopped}))
        except Exception as e:  # noqa: BLE001 - logged; the next cycle tries again
            log.warning("status for the dashboard not saved: %s: %s", type(e).__name__, e)
```

- [ ] **Step 8: Run the engine tests and the whole suite**

Run: `.venv/Scripts/python -m pytest tests/test_engine.py -q -k status` → 2 passed (plus any existing `status` tests).
Run: `.venv/Scripts/python -m pytest -q`
Expected: all pass (437 + 7).

- [ ] **Step 9: Commit**

```bash
git add src/sigbot/store.py src/sigbot/engine.py tests/test_store_read_only.py tests/test_engine.py
git commit -m "feat: read-only store for the dashboard; the bot saves its status each cycle"
```

---

### Task 2: Views: the trades replay, round trips and results

**Files:**
- Modify: `src/sigbot/report.py` (new `locked_profit`; used in `practice_results` and `live_pnl`)
- Create: `src/sigbot/dash/__init__.py` (empty), `src/sigbot/dash/views.py`
- Create: `tests/test_report.py`, `tests/test_dash_views.py`

**Interfaces:**
- Consumes: `Store` (Task 1), `Ledger`, `report.practice_results`, `report.live_pnl`.
- Produces (in `sigbot.dash.views`):
  - `section(fn, *args) -> Any`: `fn(*args)`, or `{"error": "<kind>"}` when it raises.
  - `replay(store, mode) -> Replay` with `trades: List[dict]` (oldest first; keys `ts, strategy, race, exchange,
    side, action, qty, price, reason, fair, profit, contested`), `trips: List[dict]` (closed fair-value round trips,
    oldest first; keys `race, side, exchange, opened, closed, qty, profit, ending`) and `holdings: List[Holding]`.
  - `realized(trades) -> Dict[str, float]` (per strategy); `trip_stats(trips) -> dict` (keys `count, wins, losses,
    win_rate, avg_win, avg_loss, endings`); `baskets(holdings) -> List[dict]` (keys `race, legs, sets, cost, locked,
    opened_at`); `utc_day(ts) -> "YYYY-MM-DD"`; `ending(reason) -> str`.
  - `trades_view(store, cfg, mode, now) -> {"total", "trades"}` (newest first, at most `TRADES_SHOWN`).
  - `results_view(store, cfg, mode, now) -> {"days", "realized", "round_trips", "baskets", "practice", "live"}`.
  - `report.locked_profit(legs: List[Holding]) -> Tuple[float, float]` (sets, profit).

- [ ] **Step 1: Write the failing report test**

Create `tests/test_report.py`:

```python
from sigbot.ledger_types import Holding
from sigbot.report import locked_profit


def test_a_basket_locks_legs_minus_one_per_complete_set():
    legs = [Holding("arb", "S-OH", ex, "no", qty, cost) for ex, qty, cost in
            (("a", 100, 30.0), ("b", 120, 38.4), ("c", 100, 33.0))]
    sets, profit = locked_profit(legs)
    assert sets == 100 and profit == 100 * 2 - (30.0 + 38.4 + 33.0)
```

- [ ] **Step 2: Run it to see it fail**

Run: `.venv/Scripts/python -m pytest tests/test_report.py -q`
Expected: FAIL — `ImportError: cannot import name 'locked_profit'`.

- [ ] **Step 3: Add `locked_profit` and use it in report.py**

In `src/sigbot/report.py`, change `from typing import Dict, List, Optional` to
`from typing import Dict, List, Optional, Tuple`, and add above `@dataclass class PracticeResults`:

```python
def locked_profit(legs: List[Holding]) -> Tuple[float, float]:
    """(sets, profit) of a held basket: NO on every leg pays legs − 1 per complete set, against what all legs cost."""
    sets = min(h.qty for h in legs)
    return sets, sets * (len(legs) - 1) - sum(h.cost for h in legs)
```

In `practice_results`, replace

```python
        sets = min(h.qty for h in legs)
        profit = sets * (len(legs) - 1) - sum(h.cost for h in legs)  # NO on every leg pays legs − 1 per set
```

with

```python
        sets, profit = locked_profit(legs)
```

In `live_pnl`, replace

```python
    for legs in baskets.values():
        total += min(h.qty for h in legs) * (len(legs) - 1) - sum(h.cost for h in legs)  # NO on every leg: k-1
```

with

```python
    for legs in baskets.values():
        total += locked_profit(legs)[1]
```

Run: `.venv/Scripts/python -m pytest tests/test_report.py tests/test_cli.py tests/test_gate.py -q`
Expected: all pass.

- [ ] **Step 4: Write the failing views tests**

Create `tests/test_dash_views.py`:

```python
from datetime import datetime, timezone

import pytest

from sigbot.config import load_settings
from sigbot.dash import views
from sigbot.ledger import Ledger
from sigbot.ledger_types import Fill
from sigbot.report import live_pnl, practice_results
from sigbot.store import Store

CFG = load_settings({"SIG_API_KEY": "k", "TOURNAMENT_SLUG": "t"})
DAY1 = datetime(2026, 10, 12, tzinfo=timezone.utc).timestamp()


def book(mode="paper", start=100_000.0):
    store = Store(":memory:")
    return store, Ledger(store, mode, start)


def fill(ts, strategy, race, ex, side, action, qty, price, reason, mode="paper", fair=None):
    return Fill(ts, mode, strategy, race, ex, side, action, qty, price, reason, None, fair)


def basket(led, ts, mode="paper"):
    for ex, px in (("a", 0.30), ("b", 0.32), ("c", 0.33)):
        led.apply(fill(ts, "arb", "S-OH", ex, "no", "buy", 100, px, "arb-entry", mode=mode))


def test_trade_profits_add_up_to_what_the_report_realized():
    store, led = book()
    led.apply(fill(DAY1 + 60, "conv", "S-TX", "d", "yes", "buy", 1000, 0.58, "conv-entry", fair=0.62))
    led.apply(fill(DAY1 + 120, "conv", "S-TX", "d", "yes", "sell", 500, 0.61, "conv-half"))
    led.apply(fill(DAY1 + 180, "conv", "S-TX", "d", "yes", "sell", 500, 0.62, "conv-exit"))
    basket(led, DAY1 + 200)
    t = views.trades_view(store, CFG, "paper", DAY1 + 300)
    assert t["total"] == 6 and [x["reason"] for x in t["trades"][:3]] == ["arb-entry"] * 3  # newest first
    sold = [x["profit"] for x in t["trades"] if x["action"] == "sell"]
    assert sum(sold) == pytest.approx(500 * 0.03 + 500 * 0.04)
    assert sum(sold) == pytest.approx(sum(practice_results(store, CFG).realized.values()))
    assert all(x["profit"] is None for x in t["trades"] if x["action"] == "buy")
    assert t["trades"][-1]["fair"] == 0.62 and t["trades"][-1]["contested"] is False
    rt = views.results_view(store, CFG, "paper", DAY1 + 300)["round_trips"]
    assert rt["count"] == 1 and rt["list"][0]["qty"] == 1000 and rt["list"][0]["profit"] == pytest.approx(35.0)
    assert rt["list"][0]["opened"] == DAY1 + 60 and rt["list"][0]["closed"] == DAY1 + 180


def test_round_trips_end_by_target_stop_time_or_settlement():
    store, led = book()
    plan = [("d", 0.60, "conv-exit"), ("e", 0.50, "conv-stop"), ("f", 0.55, "conv-time"), ("g", 1.0, "settled-yes")]
    for i, (ex, out, why) in enumerate(plan):
        led.apply(fill(DAY1 + i * 100, "conv", f"R{i}", ex, "yes", "buy", 100, 0.55, "conv-entry"))
        led.apply(fill(DAY1 + i * 100 + 50, "conv", f"R{i}", ex, "yes", "sell", 100, out, why))
    led.apply(fill(DAY1 + 900, "conv", "R9", "h", "yes", "buy", 100, 0.40, "conv-entry"))  # still open
    rt = views.results_view(store, CFG, "paper", DAY1 + 1000)["round_trips"]
    assert rt["endings"] == {"target": 1, "stop": 1, "time limit": 1, "settled": 1}
    assert (rt["count"], rt["wins"], rt["losses"], rt["win_rate"]) == (4, 2, 1, 0.5)
    assert rt["avg_win"] == pytest.approx((5 + 45) / 2) and rt["avg_loss"] == pytest.approx(-5)
    assert [t["ending"] for t in rt["list"]] == ["settled", "time limit", "stop", "target"]  # newest first


def test_profit_per_utc_day_and_strategy():
    store, led = book()
    led.apply(fill(DAY1 - 60, "conv", "S-TX", "d", "yes", "buy", 100, 0.50, "conv-entry"))
    led.apply(fill(DAY1 - 1, "conv", "S-TX", "d", "yes", "sell", 50, 0.60, "conv-half"))  # 23:59:59 the day before
    led.apply(fill(DAY1, "conv", "S-TX", "d", "yes", "sell", 50, 0.40, "conv-stop"))  # 00:00:00
    r = views.results_view(store, CFG, "paper", DAY1 + 10)
    assert r["days"] == [{"day": "2026-10-11", "arb": 0.0, "conv": pytest.approx(5.0)},
                         {"day": "2026-10-12", "arb": 0.0, "conv": pytest.approx(-5.0)}]
    assert r["realized"] == {"arb": 0.0, "conv": pytest.approx(0.0)} and r["live"] is None
    assert r["practice"]["checked"] == 0 and r["practice"]["uncontested_pnl"] == pytest.approx(0.0)


def test_held_baskets_and_live_profit_match_the_report():
    store, led = book("live", 0.0)
    basket(led, DAY1, mode="live")
    r = views.results_view(store, CFG, "live", DAY1 + 10)
    assert r["baskets"] == [{"race": "S-OH", "legs": 3, "sets": 100, "cost": pytest.approx(95.0),
                             "locked": pytest.approx(105.0), "opened_at": DAY1}]
    assert r["live"] == {"pnl": pytest.approx(live_pnl(store))} and r["practice"] is None


def test_contested_practice_trades_are_marked():
    store, led = book()
    led.apply(fill(DAY1, "conv", "S-TX", "d", "yes", "buy", 100, 0.5, "conv-entry"))
    store.record_paper_check(DAY1 + 15, "d", "yes", "buy", 0.5, True, DAY1)
    assert views.trades_view(store, CFG, "paper", DAY1 + 20)["trades"][0]["contested"] is True


def test_a_sale_the_replay_cannot_match_is_listed_without_profit():
    store, _ = book("live", 0.0)
    # books corrected by reconciliation: the sale has no recorded buy before it
    store.record_fill(fill(DAY1, "conv", "S-TX", "d", "yes", "sell", 100, 0.6, "conv-exit", mode="live"))
    t = views.trades_view(store, CFG, "live", DAY1 + 10)
    assert t["total"] == 1 and t["trades"][0]["profit"] is None
    r = views.results_view(store, CFG, "live", DAY1 + 10)
    assert r["round_trips"]["count"] == 0 and r["days"] == []
    assert r["live"] == {"error": "ValueError"}  # live_pnl replays strictly; the rest of the answer stands


def test_a_failing_section_gives_its_kind_only():
    def boom():
        raise RuntimeError("text that could quote a secret")

    assert views.section(boom) == {"error": "RuntimeError"}
    assert views.section(lambda x: x + 1, 1) == 2
```

- [ ] **Step 5: Run them to see them fail**

Run: `.venv/Scripts/python -m pytest tests/test_dash_views.py -q`
Expected: FAIL — `ModuleNotFoundError: No module named 'sigbot.dash'`.

- [ ] **Step 6: Implement the first half of the views**

Create `src/sigbot/dash/__init__.py` as an empty file, and `src/sigbot/dash/views.py`:

```python
"""What the dashboard shows (spec 2c §2), computed from the bot's database opened read only, and the feed's.

Profit comes from the code `sigbot report` and `sigbot gate` use: report.py's functions, and a Ledger replay of the
fills on an in-memory store, as report.py does. Nothing here writes to the bot's database or calls the API. Each
view takes (store, cfg, mode, now) and returns plain dicts and lists, ready for JSON.
"""
from __future__ import annotations

import logging
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional

from ..config import Settings
from ..ledger import Ledger
from ..ledger_types import Holding
from ..report import live_pnl, locked_profit, practice_results
from ..store import Store

log = logging.getLogger(__name__)

TRADES_SHOWN = 5000  # newest first; the page says how many there are in all
ENDINGS = {"conv-exit": "target", "conv-stop": "stop", "conv-time": "time limit"}
EPS = 1e-9


def utc_day(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%d")


def ending(reason: str) -> str:
    """How a fair-value round trip ended, from the reason of the trade that closed it."""
    return ENDINGS.get(reason) or ("settled" if reason.startswith("settled") else reason)


def section(fn: Callable[..., Any], *args: Any) -> Any:
    """One part of an answer: its value, or {"error": kind} when it fails, so the rest of the page still works."""
    try:
        return fn(*args)
    except Exception as e:  # noqa: BLE001 - only the kind leaves the server: the text could quote a secret
        log.warning("dashboard: %s failed: %s", getattr(fn, "__name__", "a section"), type(e).__name__)
        return {"error": type(e).__name__}


@dataclass
class Replay:
    trades: List[Dict[str, Any]]  # every fill, oldest first, with the profit a sale realized
    trips: List[Dict[str, Any]]  # closed fair-value round trips, oldest first
    holdings: List[Holding]  # what the fills add up to (report.py values these)


def replay(store: Store, mode: str) -> Replay:
    """The fills of `mode` booked again on an in-memory ledger, as report.py does. A sale the replay cannot match
    (the books were corrected by reconciliation) is listed without a profit and does not end a round trip."""
    ledger = Ledger(Store(":memory:"), mode, 0.0)
    contested = store.contested_fills() if mode == "paper" else set()
    trades: List[Dict[str, Any]] = []
    trips: List[Dict[str, Any]] = []
    open_trips: Dict[tuple, Dict[str, Any]] = {}
    for f in store.fills(mode):
        try:
            profit: Optional[float] = ledger.apply(f)
        except ValueError:
            profit = None
        trades.append({"ts": f.ts, "strategy": f.strategy, "race": f.race, "exchange": f.exchange_id,
                       "side": f.side, "action": f.action, "qty": f.qty, "price": f.price, "reason": f.reason,
                       "fair": f.fair, "profit": profit if f.action == "sell" else None,
                       "contested": (f.ts, f.exchange_id, f.side, f.action) in contested})
        if f.strategy != "conv" or profit is None:
            continue
        key = (f.strategy, f.race, f.exchange_id, f.side)
        trip = open_trips.setdefault(key, {"race": f.race, "side": f.side, "exchange": f.exchange_id,
                                           "opened": f.ts, "qty": 0.0, "profit": 0.0})
        if f.action == "buy":
            trip["qty"] += f.qty
        trip["profit"] += profit
        if key not in ledger.holdings:  # sold out: the round trip is over
            trip.update(closed=f.ts, ending=ending(f.reason))
            trips.append(open_trips.pop(key))
    return Replay(trades, trips, ledger.snapshot())


def realized(trades: List[Dict[str, Any]]) -> Dict[str, float]:
    out = {"arb": 0.0, "conv": 0.0}
    for t in trades:
        if t["profit"] is not None:
            out[t["strategy"]] = out.get(t["strategy"], 0.0) + t["profit"]
    return out


def trip_stats(trips: List[Dict[str, Any]]) -> Dict[str, Any]:
    wins = [t["profit"] for t in trips if t["profit"] > EPS]
    losses = [t["profit"] for t in trips if t["profit"] < -EPS]
    endings: Dict[str, int] = defaultdict(int)
    for t in trips:
        endings[t["ending"]] += 1
    return {"count": len(trips), "wins": len(wins), "losses": len(losses),
            "win_rate": len(wins) / len(trips) if trips else None,
            "avg_win": sum(wins) / len(wins) if wins else None,
            "avg_loss": sum(losses) / len(losses) if losses else None, "endings": dict(endings)}


def baskets(holdings: List[Holding]) -> List[Dict[str, Any]]:
    """One row per race with a basket held, with the profit it locks (report.locked_profit)."""
    by_race: Dict[str, List[Holding]] = defaultdict(list)
    for h in holdings:
        if h.strategy == "arb":
            by_race[h.race].append(h)
    out = []
    for race, legs in sorted(by_race.items()):
        sets, profit = locked_profit(legs)
        out.append({"race": race, "legs": len(legs), "sets": sets, "cost": sum(h.cost for h in legs),
                    "locked": profit, "opened_at": min(h.opened_at for h in legs) or None})
    return out


def trades_view(store: Store, cfg: Settings, mode: str, now: float) -> Dict[str, Any]:
    """Every trade of `mode`, newest first (at most TRADES_SHOWN), with the profit each sale realized."""
    rows = replay(store, mode).trades
    return {"total": len(rows), "trades": rows[::-1][:TRADES_SHOWN]}


def _practice(store: Store, cfg: Settings) -> Dict[str, Any]:
    p = practice_results(store, cfg)
    return {"trips": {"uncontested": p.trips[False], "contested": p.trips[True]},
            "locked": {"uncontested": p.locked[False], "contested": p.locked[True]},
            "uncontested_pnl": p.uncontested_pnl, "contested": p.contested, "checked": p.checked}


def _live(store: Store) -> Dict[str, Any]:
    return {"pnl": live_pnl(store)}


def results_view(store: Store, cfg: Settings, mode: str, now: float) -> Dict[str, Any]:
    r = replay(store, mode)
    days: Dict[str, Dict[str, float]] = defaultdict(lambda: {"arb": 0.0, "conv": 0.0})
    for t in r.trades:
        if t["profit"] is not None:
            day = days[utc_day(t["ts"])]
            day[t["strategy"]] = day.get(t["strategy"], 0.0) + t["profit"]
    return {"days": [{"day": d, **v} for d, v in sorted(days.items())], "realized": realized(r.trades),
            "round_trips": {**trip_stats(r.trips), "list": r.trips[::-1]}, "baskets": baskets(r.holdings),
            "practice": section(_practice, store, cfg) if mode == "paper" else None,
            "live": section(_live, store) if mode == "live" else None}
```

- [ ] **Step 7: Run the views tests and the suite**

Run: `.venv/Scripts/python -m pytest tests/test_dash_views.py tests/test_report.py -q` → 8 passed.
Run: `.venv/Scripts/python -m pytest -q` → all pass.

- [ ] **Step 8: Commit**

```bash
git add src/sigbot/report.py src/sigbot/dash tests/test_report.py tests/test_dash_views.py
git commit -m "feat: dashboard views - trades with their profit, round trips, results per day and strategy"
```

---

### Task 3: Views: overview, status, feed, account, positions and health

**Files:**
- Modify: `src/sigbot/dash/views.py` (imports; functions appended)
- Modify: `tests/test_dash_views.py` (imports; tests appended)

**Interfaces:**
- Consumes: Task 1 (`status:<mode>` kv, `equity_series`, `connect_read_only`), Task 2 (`replay`, `realized`,
  `trip_stats`, `baskets`, `section`), `gate.check`, `gate.entered`, `gate.NEXT`, `ledger.value_of`,
  `reconcile.EXTERNAL_KEY` (`"live:external"`: JSON exchange → signed shares), `feed.report.READY_FRESH_S`.
- Produces (in `sigbot.dash.views`):
  - `status(store, cfg, now) -> dict` keys `state` (`running|late|stopped`), `last_cycle`, `stage`, `loss_stopped`,
    `paused`, `stop_on`, `kill`, `running_s` (60.0), `stopped_s` (300.0).
  - `feed_status(conn: Optional[sqlite3.Connection], now) -> dict` keys `state` (`recording|silent|not installed`),
    `last` (end of the last recorded minute, or None), `silent_s` (600.0).
  - `account(store, cfg, mode, now) -> dict` keys `value, start, change, today, loss_stop, at_work, cap, cash, floor,
    owner_positions`.
  - `positions(store, mode) -> List[dict]` keys `race, strategy, exchange, side, qty, avg, now, pnl, opened_at,
    fair_entry`; basket rows have `strategy "arb"`, `legs`, `side "no"`, `qty` = sets.
  - `strategies(store, r: Replay) -> {"arb": {"realized", "open"}, "conv": {"realized", "open"}}`.
  - `health(store, cfg, mode, now) -> dict` keys `errors, warnings, events (ts, level, kind, message), orders, gate`.
  - `next_gate(store, cfg, now) -> Optional[dict]` keys `stage, open (True|False|None), checks [{ok, text}]`.
  - `smart_score(store) -> Optional[dict]` keys `score, rank, total, elite`.
  - `redact(text, cfg) -> str`.
  - `overview(store, cfg, mode, now) -> dict` keys `account, smart_score, equity, positions, recent, strategies,
    round_trips, health`; each may instead be `{"error": kind}`.

- [ ] **Step 1: Write the failing tests**

In `tests/test_dash_views.py`, replace the import block with:

```python
import json
from dataclasses import replace
from datetime import datetime, timezone

import pytest

from sigbot.config import load_settings
from sigbot.dash import views
from sigbot.feed.store import FeedStore
from sigbot.ledger import Ledger
from sigbot.ledger_types import Fill
from sigbot.report import live_pnl, practice_results
from sigbot.sig.models import Quote
from sigbot.store import Store, connect_read_only
```

and append:

```python
@pytest.mark.parametrize("age, state", [(59, "running"), (60, "running"), (61, "late"), (300, "late"),
                                        (301, "stopped")])
def test_the_bots_state_follows_its_last_cycle(age, state):
    store, _ = book()
    store.set_kv("status:paper", json.dumps({"ts": DAY1 - age, "stage": "paper", "loss_stopped": False}))
    s = views.status(store, CFG, DAY1)
    assert s["state"] == state and s["last_cycle"] == DAY1 - age and (s["running_s"], s["stopped_s"]) == (60, 300)


def test_no_cycle_recorded_is_stopped_and_flags_come_from_the_controls(tmp_path):
    store, _ = book()
    store.set_kv("status:paper", "{not json")
    store.set_kv("control:paused", "1")
    (tmp_path / "KILL").write_text("")
    s = views.status(store, replace(CFG, kill_file=tmp_path / "KILL"), DAY1)
    assert (s["state"], s["last_cycle"], s["paused"], s["stop_on"], s["kill"]) == ("stopped", None, True, False, True)
    assert s["stage"] == "paper" and s["loss_stopped"] is False


def test_the_latest_of_practice_and_live_status_wins():
    store, _ = book()
    store.set_kv("status:paper", json.dumps({"ts": DAY1 - 900, "stage": "paper", "loss_stopped": False}))
    store.set_kv("status:live", json.dumps({"ts": DAY1 - 5, "stage": "live10", "loss_stopped": True}))
    s = views.status(store, CFG, DAY1)
    assert (s["state"], s["stage"], s["loss_stopped"]) == ("running", "live10", True)


def feed_db(tmp_path, minutes=()):
    fs = FeedStore(tmp_path / "feed.db")
    with fs.db:
        fs.db.executemany("INSERT INTO feed_minutes (minute) VALUES (?)", [(m,) for m in minutes])
    return connect_read_only(tmp_path / "feed.db")


def test_a_feed_not_installed_or_never_recorded(tmp_path):
    assert views.feed_status(None, DAY1) == {"state": "not installed", "last": None, "silent_s": 600.0}
    assert views.feed_status(feed_db(tmp_path), DAY1) == {"state": "silent", "last": None, "silent_s": 600.0}


@pytest.mark.parametrize("ended_ago, state", [(600, "recording"), (601, "silent")])
def test_the_feed_is_silent_after_ten_minutes_without_a_record(tmp_path, ended_ago, state):
    conn = feed_db(tmp_path, [DAY1 - ended_ago - 60])
    assert views.feed_status(conn, DAY1) == {"state": state, "last": DAY1 - ended_ago, "silent_s": 600.0}


def test_account_value_is_the_bots_equity_formula():
    store, led = book()
    led.apply(fill(DAY1, "conv", "S-TX", "d", "yes", "buy", 1000, 0.50, "conv-entry"))
    store.record_sig_quotes(DAY1, [Quote("d", "m", 0.55, 0.57, None)])
    store.set_kv("paper:day_start_equity", repr(100_000.0))
    a = views.account(store, CFG, "paper", DAY1 + 10)
    assert a["cash"] == pytest.approx(99_500) and a["value"] == pytest.approx(99_500 + 550)  # at the bid
    assert a["start"] == 100_000 and a["change"] == pytest.approx(50)
    assert a["today"] == pytest.approx(99_500 + 560 - 100_000)  # at the mid, as the loss stop marks it
    assert a["loss_stop"] == pytest.approx(-3_000) and a["at_work"] == pytest.approx(500)
    assert (a["cap"], a["floor"], a["owner_positions"]) == (40_000, 20_000, 0)


def test_live_account_counts_your_own_positions_and_starts_at_the_first_snapshot():
    store, _ = book("live", 50_000.0)
    store.set_kv("live:external", json.dumps({"x": -200.0, "y": 0.2}))  # 200 NO on x; y is below half a share
    store.record_sig_quotes(DAY1, [Quote("x", "m", 0.30, 0.40, None)])
    store.record_equity(DAY1 - 100, "live", 50_000.0, 0.0)
    a = views.account(store, replace(CFG, stage="live10"), "live", DAY1)
    assert a["owner_positions"] == 1 and a["value"] == pytest.approx(50_000 + 200 * 0.60)  # NO sells at 1 - ask
    assert a["start"] == 50_000 and a["cap"] == 10_000 and a["today"] is None and a["loss_stop"] is None


def test_positions_list_fair_value_holdings_and_one_row_per_basket():
    store, led = book()
    led.apply(fill(DAY1, "conv", "S-TX", "d", "yes", "buy", 1000, 0.50, "conv-entry", fair=0.56))
    basket(led, DAY1 + 5)
    store.record_sig_quotes(DAY1, [Quote("d", "m", 0.55, 0.57, None)])
    rows = views.positions(store, "paper")
    assert [(r["race"], r["strategy"]) for r in rows] == [("S-OH", "arb"), ("S-TX", "conv")]
    b, c = rows
    assert (b["legs"], b["qty"], b["side"]) == (3, 100, "no") and b["pnl"] == pytest.approx(105.0)
    assert b["avg"] == pytest.approx(0.95) and b["opened_at"] == DAY1 + 5
    assert c["now"] == 0.55 and c["pnl"] == pytest.approx(50.0) and c["fair_entry"] == 0.56 and c["opened_at"] == DAY1


def test_a_position_without_a_price_shows_no_profit():
    store, led = book()
    led.apply(fill(DAY1, "conv", "S-TX", "d", "yes", "buy", 1000, 0.50, "conv-entry"))
    (row,) = views.positions(store, "paper")
    assert row["now"] is None and row["pnl"] is None


def test_strategy_totals_add_up_to_the_gates_live_profit():
    store, led = book("live", 0.0)
    led.apply(fill(DAY1, "conv", "S-TX", "d", "yes", "buy", 1000, 0.50, "conv-entry", mode="live"))
    led.apply(fill(DAY1 + 1, "conv", "S-TX", "d", "yes", "sell", 400, 0.55, "conv-half", mode="live"))
    basket(led, DAY1 + 2, mode="live")
    store.record_sig_quotes(DAY1, [Quote("d", "m", 0.52, 0.54, None)])
    s = views.overview(store, replace(CFG, stage="live10"), "live", DAY1 + 10)["strategies"]
    assert sum(v["realized"] + v["open"] for v in s.values()) == pytest.approx(live_pnl(store))
    assert s["conv"] == {"realized": pytest.approx(20.0), "open": pytest.approx(600 * 0.52 - 300)}
    assert s["arb"] == {"realized": 0.0, "open": pytest.approx(105.0)}


def test_health_counts_the_last_day_and_hides_secrets():
    store, _ = book()
    key, token = "sk-live-0123456789abcdef", "123456:telegram-token-abcdef"
    store.record_event(DAY1 - 2 * 86400, "error", "crash", "old")
    store.record_event(DAY1 - 60, "error", "crash", f"HTTPError: bad key {key} via {token}")
    store.record_event(DAY1 - 30, "warning", "cycle-error", "slow")
    store.record_event(DAY1 - 10, "info", "start", "hello")
    h = views.health(store, replace(CFG, sig_api_key=key, telegram_token=token), "paper", DAY1)
    assert (h["errors"], h["warnings"]) == (1, 1)
    assert [e["kind"] for e in h["events"]] == ["cycle-error", "crash"]  # newest first
    assert key not in json.dumps(h) and token not in json.dumps(h)
    assert h["events"][1]["message"] == "HTTPError: bad key <secret> via <secret>"
    assert h["orders"] == [] and h["gate"]["stage"] == "live10" and h["gate"]["open"] is False


def test_the_live40_gate_leaves_the_gap_study_to_sigbot_gate():
    store, _ = book("live", 0.0)
    store.set_kv("stage:entered:live10", repr(DAY1 - 4 * 86400))
    g = views.next_gate(store, replace(CFG, stage="live10"), DAY1)
    assert g["stage"] == "live40" and g["open"] is None and all(c["ok"] for c in g["checks"][:-1])
    assert g["checks"][-1] == {"ok": None, "text": "gap study: run `sigbot gate` on the server (it needs the "
                                                   "market list from the API)"}


def test_a_live40_gate_whose_stage_never_ran_keeps_its_only_check():
    store, _ = book("live", 0.0)
    g = views.next_gate(store, replace(CFG, stage="live40"), DAY1)
    assert g == {"stage": "live40", "open": False, "checks": [{"ok": False, "text": "live10 has never run"}]}


def test_the_last_stage_has_no_next_gate():
    store, _ = book("live", 0.0)
    store.set_kv("stage:entered:live80", repr(DAY1))
    assert views.next_gate(store, replace(CFG, stage="live80"), DAY1) is None


def test_the_overview_has_every_part_and_the_smart_score():
    store, led = book()
    for i in range(12):
        led.apply(fill(DAY1 + i, "conv", "S-TX", "d", "yes", "buy", 10, 0.50, "conv-entry"))
    store.set_kv("smart_score", json.dumps([{"smartScoreDecayed": 0.71, "rank": 312, "totalTraders": 4120,
                                             "isElite": False}]))
    store.record_equity(DAY1, "paper", 100_000.0, 0.0)
    o = views.overview(store, CFG, "paper", DAY1 + 60)
    assert set(o) == {"account", "smart_score", "equity", "positions", "recent", "strategies", "round_trips",
                      "health"}
    assert o["smart_score"] == {"score": 0.71, "rank": 312, "total": 4120, "elite": False}
    assert o["equity"] == [(DAY1, 100_000.0)]
    assert len(o["recent"]) == 10 and o["recent"][0]["ts"] == DAY1 + 11  # the 10 newest, newest first
    assert o["round_trips"]["count"] == 0


def test_one_failing_section_leaves_the_rest_of_the_overview(monkeypatch):
    store, led = book()
    led.apply(fill(DAY1, "conv", "S-TX", "d", "yes", "buy", 1000, 0.50, "conv-entry"))

    def boom(*args):
        raise RuntimeError("boom")

    monkeypatch.setattr(views, "positions", boom)
    o = views.overview(store, CFG, "paper", DAY1 + 10)
    assert o["positions"] == {"error": "RuntimeError"}
    assert o["account"]["at_work"] == pytest.approx(500) and len(o["recent"]) == 1 and o["smart_score"] is None
```

- [ ] **Step 2: Run them to see them fail**

Run: `.venv/Scripts/python -m pytest tests/test_dash_views.py -q`
Expected: FAIL — `AttributeError: module 'sigbot.dash.views' has no attribute 'status'` (and the like); the Task 2
tests still pass.

- [ ] **Step 3: Implement the overview**

In `src/sigbot/dash/views.py`, replace the import block with:

```python
import json
import logging
import sqlite3
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from .. import gate
from ..config import STAGE_CAPS, Settings
from ..feed.report import READY_FRESH_S
from ..ledger import Ledger, value_of
from ..ledger_types import Holding
from ..reconcile import EXTERNAL_KEY
from ..report import live_pnl, locked_profit, practice_results
from ..sig.models import Quote
from ..store import Store
```

add these constants under `EPS = 1e-9`:

```python
RUNNING_S = 60.0  # the bot's last cycle at most this long ago: running (4 cycles)
STOPPED_S = 300.0  # late up to this; stopped beyond
DAY = 86_400.0
RECENT = 10  # trades on the overview
EVENTS = 5  # warnings and errors on the overview
GAP_STUDY = "gap study: run `sigbot gate` on the server (it needs the market list from the API)"
```

and append to the end of the module:

```python
def _kv_json(store: Store, key: str) -> Any:
    raw = store.get_kv(key)
    try:
        return json.loads(raw) if raw else None
    except ValueError:
        return None


def status(store: Store, cfg: Settings, now: float) -> Dict[str, Any]:
    """The bot's state from the status its last cycle saved (engine._save_status), and its controls. The page ages
    `last_cycle` itself between updates, with the same thresholds."""
    beats = [b for b in (_kv_json(store, f"status:{m}") for m in ("live", "paper"))
             if isinstance(b, dict) and isinstance(b.get("ts"), (int, float))]
    beat = max(beats, key=lambda b: b["ts"], default=None)
    last = float(beat["ts"]) if beat else None
    age = None if last is None else now - last
    state = "stopped" if age is None or age > STOPPED_S else "late" if age > RUNNING_S else "running"
    return {"state": state, "last_cycle": last, "stage": str(beat.get("stage")) if beat else cfg.stage,
            "loss_stopped": bool(beat and beat.get("loss_stopped")),
            "paused": store.get_kv("control:paused") == "1", "stop_on": store.get_kv("control:stopped") == "1",
            "kill": Path(cfg.kill_file).exists(), "running_s": RUNNING_S, "stopped_s": STOPPED_S}


def feed_status(feed: Optional[sqlite3.Connection], now: float) -> Dict[str, Any]:
    """The feed recorder: recording while its last recorded minute ended at most READY_FRESH_S ago (feed-report's
    cut). `feed` is its database opened read only, or None when there is none."""
    if feed is None:
        return {"state": "not installed", "last": None, "silent_s": READY_FRESH_S}
    last = feed.execute("SELECT MAX(minute) FROM feed_minutes").fetchone()[0]
    end = None if last is None else float(last) + 60
    state = "recording" if end is not None and now - end <= READY_FRESH_S else "silent"
    return {"state": state, "last": end, "silent_s": READY_FRESH_S}


def _quotes(store: Store, exchanges) -> Dict[str, Quote]:
    """The last prices the bot recorded for these exchanges."""
    out = {}
    for ex in sorted(exchanges):
        row = store.latest_sig_quote(ex)
        if row:
            out[ex] = Quote(ex, "", *row)
    return out


def _owner(store: Store) -> List[Holding]:
    """Your own live positions as reconciliation saved them (exchange → shares, YES positive). Their cost is not
    saved: one without a recorded price counts at 0."""
    saved = _kv_json(store, EXTERNAL_KEY)
    if not isinstance(saved, dict):
        return []
    return [Holding("owner", "", ex, "yes" if q > 0 else "no", abs(q), 0.0) for ex, q in sorted(saved.items())
            if isinstance(q, (int, float)) and abs(q) >= 0.5]


def account(store: Store, cfg: Settings, mode: str, now: float) -> Dict[str, Any]:
    """The tiles: the bot's equity formula (cash, its holdings and, live, your positions, at the last recorded exit
    prices), today's change at the mid against the 00:00 UTC baseline (as the loss stop marks it), the caps."""
    holdings = store.load_holdings(mode)
    owner = _owner(store) if mode == "live" else []
    quotes = _quotes(store, {h.exchange_id for h in holdings + owner})
    saved = store.get_cash(mode)
    cash = saved if saved is not None else (cfg.paper_start_cash if mode == "paper" else 0.0)
    value = cash + value_of(holdings, quotes) + value_of(owner, quotes)
    mid = cash + value_of(holdings, quotes, "mid") + value_of(owner, quotes, "mid")
    if mode == "paper":
        start: Optional[float] = cfg.paper_start_cash
    else:
        first = store.first_equity("live")
        start = first[2] if first else None
    raw = store.get_kv(f"{mode}:day_start_equity")
    day_start = float(raw) if raw else None
    return {"value": value, "start": start, "change": None if start is None else value - start,
            "today": None if day_start is None else mid - day_start,
            "loss_stop": None if day_start is None else -cfg.daily_loss_frac * day_start,
            "at_work": sum(h.cost for h in holdings),
            "cap": STAGE_CAPS["paper"] if mode == "paper" else (cfg.deploy_cap if cfg.live else None),
            "cash": cash, "floor": cfg.cash_floor, "owner_positions": len(owner)}


def positions(store: Store, mode: str) -> List[Dict[str, Any]]:
    """What the bot holds now: fair-value holdings at their last recorded exit price; one row per basket."""
    holdings = store.load_holdings(mode)
    quotes = _quotes(store, {h.exchange_id for h in holdings if h.strategy != "arb"})
    rows = []
    for h in holdings:
        if h.strategy == "arb":
            continue
        q = quotes.get(h.exchange_id)
        px = q.exit_price(h.side) if q else None
        rows.append({"race": h.race, "strategy": h.strategy, "exchange": h.exchange_id, "side": h.side,
                     "qty": h.qty, "avg": h.avg, "now": px, "pnl": None if px is None else h.qty * px - h.cost,
                     "opened_at": h.opened_at or None, "fair_entry": h.fair_entry})
    for b in baskets(holdings):
        rows.append({"race": b["race"], "strategy": "arb", "exchange": None, "side": "no", "legs": b["legs"],
                     "qty": b["sets"], "avg": b["cost"] / b["sets"] if b["sets"] else None, "now": None,
                     "pnl": b["locked"], "opened_at": b["opened_at"], "fair_entry": None})
    return sorted(rows, key=lambda r: (r["race"], r["strategy"]))


def strategies(store: Store, r: Replay) -> Dict[str, Dict[str, float]]:
    """Per strategy: realized profit, and what is open (baskets: locked profit; fair value: open positions at their
    last exit price, 0 without one). Together: report.live_pnl."""
    done = realized(r.trades)
    conv = [h for h in r.holdings if h.strategy == "conv"]
    quotes = _quotes(store, {h.exchange_id for h in conv})
    open_conv = 0.0
    for h in conv:
        q = quotes.get(h.exchange_id)
        px = q.exit_price(h.side) if q else None
        open_conv += h.qty * px - h.cost if px is not None else 0.0
    return {"arb": {"realized": done["arb"], "open": sum(b["locked"] for b in baskets(r.holdings))},
            "conv": {"realized": done["conv"], "open": open_conv}}


def redact(text: str, cfg: Settings) -> str:
    """An event's message as the page may show it: the API key and the Telegram token blanked, 300 characters."""
    for secret in (cfg.sig_api_key, cfg.telegram_token):
        if secret and len(secret) >= 8:  # a real secret; a short test value would blank ordinary words
            text = text.replace(secret, "<secret>")
    return text[:300]


def next_gate(store: Store, cfg: Settings, now: float) -> Optional[Dict[str, Any]]:
    """The gate `sigbot gate` shows (the next stage's), except the live40 gap study: it needs the market list from
    the API, which the dashboard never calls, so its check is left to `sigbot gate`."""
    stage = cfg.stage if cfg.live and gate.entered(store, cfg.stage) is None else gate.NEXT.get(cfg.stage)
    if stage is None:
        return None
    found = gate.check(stage, store, cfg, now).checks
    checks: List[Dict[str, Any]] = [{"ok": ok, "text": text} for ok, text in found]
    if stage == "live40" and checks and checks[-1]["text"].startswith("gap study"):
        checks[-1] = {"ok": None, "text": GAP_STUDY}
    known = [c["ok"] for c in checks if c["ok"] is not None]
    is_open = False if not all(known) else (None if len(known) < len(checks) else True)
    return {"stage": stage, "open": is_open, "checks": checks}


def health(store: Store, cfg: Settings, mode: str, now: float) -> Dict[str, Any]:
    events = store.events_since(now - DAY)
    shown = [e for e in events if e[1] in ("error", "warning")][-EVENTS:][::-1]
    orders = store.pending_orders() if mode == "live" else []
    return {"errors": sum(1 for e in events if e[1] == "error"),
            "warnings": sum(1 for e in events if e[1] == "warning"),
            "events": [{"ts": ts, "level": lv, "kind": kind, "message": redact(msg, cfg)}
                       for ts, lv, kind, msg in shown],
            "orders": [{"race": o.race, "side": o.side, "action": o.action, "qty": o.qty, "limit": o.limit,
                        "reason": o.reason, "placed_at": o.placed_at, "state": o.state} for o in orders],
            "gate": section(next_gate, store, cfg, now)}


def smart_score(store: Store) -> Optional[Dict[str, Any]]:
    """The latest Smart Score the bot saved (once a day, at 00:00 UTC)."""
    rows = _kv_json(store, "smart_score")
    if not isinstance(rows, list) or not rows or not isinstance(rows[0], dict):
        return None
    r = rows[0]
    return {"score": r.get("smartScoreDecayed"), "rank": r.get("rank"), "total": r.get("totalTraders"),
            "elite": r.get("isElite")}


def overview(store: Store, cfg: Settings, mode: str, now: float) -> Dict[str, Any]:
    r = section(replay, store, mode)
    failed = isinstance(r, dict)
    return {"account": section(account, store, cfg, mode, now),
            "smart_score": section(smart_score, store),
            "equity": section(store.equity_series, mode),
            "positions": section(positions, store, mode),
            "recent": r if failed else r.trades[::-1][:RECENT],
            "strategies": r if failed else section(strategies, store, r),
            "round_trips": r if failed else trip_stats(r.trips),
            "health": section(health, store, cfg, mode, now)}
```

- [ ] **Step 4: Run the views tests and the suite**

Run: `.venv/Scripts/python -m pytest tests/test_dash_views.py -q` → all pass (7 from Task 2, 21 new).
Run: `.venv/Scripts/python -m pytest -q` → all pass.

- [ ] **Step 5: Commit**

```bash
git add src/sigbot/dash/views.py tests/test_dash_views.py
git commit -m "feat: dashboard overview - status, feed, account, positions, strategies, health and the next gate"
```

---

### Task 4: The server, `DASH_PORT` and `sigbot dash`

**Files:**
- Create: `src/sigbot/dash/server.py`, `tests/test_dash_server.py`
- Modify: `src/sigbot/config.py` (field after `feed_keep_days`; `check_dash` after `check_feed`)
- Modify: `src/sigbot/cli.py` (docstring, imports, `cmd_dash`, `COMMANDS`)
- Modify: `tests/test_config.py`, `tests/test_cli.py`

**Interfaces:**
- Consumes: `views.overview`, `views.trades_view`, `views.results_view`, `views.status`, `views.feed_status`,
  `views.section` (Tasks 2-3); `Store.read_only`, `Store.data_version`, `connect_read_only` (Task 1).
- Produces:
  - `Settings.dash_port: int = 8080`; `config.check_dash(s)` raises `ConfigError` naming `DASH_PORT`.
  - `sigbot.dash.server`: `STATIC: Path` (the package's `static` folder), `FILES` (`"/"`, `"/static/app.js"`,
    `"/static/app.css"` → (file name, content type)), `VIEWS` (`overview`, `trades`, `results` → view function),
    `host_is_local(host) -> bool`, `finite(value)`, `Dash`, `make_server(cfg, static=STATIC, clock=time.time) ->
    ThreadingHTTPServer`, `serve(server, stop: threading.Event)`.
  - Routes: `GET /` and `/static/app.js|app.css` (from `static`); `GET /api/version` → `{"bot": int|None,
    "feed": int|None, "live_begun": bool, "now": float}`; `GET /api/<view>?mode=live|paper` → the view's dict plus
    `now`, `status`, `feed`. Errors: 403 foreign Host, 404 unknown path or view, 400 bad mode, 405 any other
    method, 503 `{"error": "no-database"}` / `{"error": "busy"}`, 500 `{"error": kind}`.
  - `cli.cmd_dash(cfg) -> int` (0; 1 when the port cannot be opened; `ConfigError` → exit 2 via `main`).

- [ ] **Step 1: Write the failing config and CLI tests**

In `tests/test_config.py`, change the import to `from sigbot.config import ConfigError, check_dash, check_feed,
load_settings`, add `from dataclasses import replace` at the top, and append:

```python
def test_dash_port_is_checked_only_by_the_dashboard():
    s = load_settings({**BASE, "DASH_PORT": "80"})  # the trader still starts with it
    assert s.dash_port == 80 and load_settings(BASE).dash_port == 8080
    with pytest.raises(ConfigError, match="DASH_PORT"):
        check_dash(s)
    with pytest.raises(ConfigError, match="DASH_PORT"):
        check_dash(replace(s, dash_port=65536))
    check_dash(replace(s, dash_port=8080))
```

In `tests/test_cli.py`, append:

```python
def test_dash_does_not_start_with_a_bad_port(tmp_path, monkeypatch):
    def listened(*args, **kw):
        raise AssertionError("the dashboard listened")

    monkeypatch.setattr(cli.dash_server, "make_server", listened)
    with pytest.raises(ConfigError, match="DASH_PORT"):  # main() turns it into exit 2
        cli.cmd_dash(cfg(tmp_path, dash_port=80))


def test_dash_says_when_its_port_is_taken(tmp_path, monkeypatch, capsys):
    def taken(*args, **kw):
        raise OSError(98, "Address already in use")

    monkeypatch.setattr(cli.dash_server, "make_server", taken)
    assert cli.cmd_dash(cfg(tmp_path)) == 1
    assert "could not listen on 127.0.0.1:8080" in capsys.readouterr().out
```

- [ ] **Step 2: Run them to see them fail**

Run: `.venv/Scripts/python -m pytest tests/test_config.py tests/test_cli.py -q -k dash`
Expected: FAIL — `ImportError: cannot import name 'check_dash'` (test_config) and
`AttributeError: module 'sigbot.cli' has no attribute 'dash_server'` (test_cli).

- [ ] **Step 3: Write the failing server tests**

Create `tests/test_dash_server.py`:

```python
import hashlib
import http.client
import json
import sqlite3
import threading
import time
from dataclasses import replace

import httpx
import pytest

from sigbot.config import load_settings
from sigbot.dash import server as dash_server
from sigbot.feed.store import FeedStore
from sigbot.ledger import Ledger
from sigbot.ledger_types import Fill
from sigbot.store import Store

CFG = load_settings({"SIG_API_KEY": "k", "TOURNAMENT_SLUG": "t"})
ROUTES = ("/", "/static/app.js", "/static/app.css", "/api/version", "/api/overview?mode=paper",
          "/api/overview?mode=live", "/api/trades?mode=paper", "/api/trades?mode=live", "/api/results?mode=paper",
          "/api/results?mode=live")


@pytest.fixture
def site(tmp_path):
    static = tmp_path / "static"
    static.mkdir()
    for name, text in (("index.html", "<!doctype html><title>t</title>"), ("app.js", "1;"), ("app.css", "a{}")):
        (static / name).write_text(text)
    cfg = replace(CFG, db_path=tmp_path / "sigbot.db", feed_db_path=tmp_path / "feed.db", dash_port=0,
                  kill_file=tmp_path / "KILL")
    server = dash_server.make_server(cfg, static)
    stop = threading.Event()
    t = threading.Thread(target=dash_server.serve, args=(server, stop), daemon=True)
    t.start()
    yield cfg, server.server_address[1]
    stop.set()
    t.join(5)


def get(port, path, host="localhost", method="GET"):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    c.request(method, path, headers={"Host": f"{host}:{port}"})
    r = c.getresponse()
    body = r.read()
    c.close()
    return r.status, dict(r.getheaders()), body


def answer(port, path):
    status, _, body = get(port, path)
    assert status == 200, (path, status, body)
    return json.loads(body)


def test_the_page_and_its_headers(site):
    port = site[1]
    status, headers, body = get(port, "/")
    assert status == 200 and body == b"<!doctype html><title>t</title>"
    assert headers["Content-Security-Policy"] == "default-src 'self'; frame-ancestors 'none'"
    assert headers["X-Content-Type-Options"] == "nosniff" and headers["Cache-Control"] == "no-store"
    assert headers["Referrer-Policy"] == "no-referrer" and headers["Content-Type"] == "text/html; charset=utf-8"
    assert get(port, "/static/app.js")[1]["Content-Type"] == "text/javascript; charset=utf-8"
    assert get(port, "/static/app.css")[1]["Content-Type"] == "text/css; charset=utf-8"


@pytest.mark.parametrize("host", ["evil.example", "localhost.evil.example", "", "127.0.0.2", "[::2]"])
def test_a_foreign_host_is_refused(site, host):
    port = site[1]
    assert get(port, "/", host=host)[0] == 403 and get(port, "/api/version", host=host)[0] == 403


@pytest.mark.parametrize("host", ["localhost", "127.0.0.1", "[::1]", "LOCALHOST"])
def test_local_names_are_served(site, host):
    assert get(site[1], "/api/version", host=host)[0] == 200


def test_only_get_and_known_paths(site):
    port = site[1]
    for method in ("POST", "PUT", "DELETE", "PATCH", "HEAD", "OPTIONS"):
        assert get(port, "/", method=method)[0] == 405, method
    assert get(port, "/nothing")[0] == 404 and get(port, "/static/other.js")[0] == 404
    assert get(port, "/api/nothing?mode=paper")[0] == 404
    assert get(port, "/api/overview?mode=both")[0] == 400


def test_before_the_bot_has_a_database(site):
    cfg, port = site
    assert answer(port, "/api/version") == {"bot": None, "feed": None, "live_begun": False,
                                             "now": pytest.approx(time.time(), abs=5)}
    status, _, body = get(port, "/api/overview?mode=paper")
    assert status == 503 and json.loads(body) == {"error": "no-database"}
    assert not cfg.db_path.exists()


def test_views_follow_the_bots_writes_and_never_change_its_file(site):
    cfg, port = site
    store = Store(cfg.db_path)
    led = Ledger(store, "paper", cfg.paper_start_cash)
    led.apply(Fill(1_000.0, "paper", "conv", "S-TX", "d", "yes", "buy", 100, 0.5, "conv-entry"))
    v1 = answer(port, "/api/version")
    o = answer(port, "/api/overview?mode=paper")
    assert len(o["recent"]) == 1 and o["status"]["state"] == "stopped" and o["feed"]["state"] == "not installed"
    led.apply(Fill(1_010.0, "paper", "conv", "S-TX", "d", "yes", "sell", 100, 0.6, "conv-exit"))
    assert answer(port, "/api/version")["bot"] != v1["bot"]
    assert len(answer(port, "/api/overview?mode=paper")["recent"]) == 2  # the cache followed the change
    t = answer(port, "/api/trades?mode=paper")
    assert t["total"] == 2 and t["trades"][0]["profit"] == pytest.approx(10.0)
    store.db.close()  # the bot stops: its file is final
    before = hashlib.sha256(cfg.db_path.read_bytes()).hexdigest()
    for path in ROUTES:
        assert get(port, path)[0] == 200, path
    assert hashlib.sha256(cfg.db_path.read_bytes()).hexdigest() == before


def test_live_begun_follows_the_first_live_snapshot(site):
    cfg, port = site
    store = Store(cfg.db_path)
    assert answer(port, "/api/version")["live_begun"] is False
    store.record_equity(1_000.0, "live", 99_500.0, 0.0)
    assert answer(port, "/api/version")["live_begun"] is True


def test_the_feeds_counter_and_line(site):
    cfg, port = site
    Store(cfg.db_path).set_kv("a", "1")
    fs = FeedStore(cfg.feed_db_path)
    with fs.db:
        fs.db.execute("INSERT INTO feed_minutes (minute) VALUES (?)", (time.time() - 120,))
    assert isinstance(answer(port, "/api/version")["feed"], int)
    assert answer(port, "/api/overview?mode=paper")["feed"]["state"] == "recording"


def test_no_route_goes_to_the_network(site, monkeypatch):
    cfg, port = site
    Ledger(Store(cfg.db_path), "paper", cfg.paper_start_cash)

    def offline(*args, **kw):
        raise AssertionError("the dashboard went to the network")

    monkeypatch.setattr(httpx.Client, "send", offline)
    monkeypatch.setattr(httpx.AsyncClient, "send", offline)
    for path in ROUTES:
        assert get(port, path)[0] == 200, path


@pytest.mark.parametrize("error, status, kind", [(RuntimeError("secret text"), 500, "RuntimeError"),
                                                 (sqlite3.OperationalError("database is locked"), 503, "busy")])
def test_a_failing_view_answers_with_its_kind_only(site, monkeypatch, error, status, kind):
    cfg, port = site
    Store(cfg.db_path).set_kv("a", "1")

    def boom(*args):
        raise error

    monkeypatch.setitem(dash_server.VIEWS, "results", boom)
    got, _, body = get(port, "/api/results?mode=paper")
    assert got == status and json.loads(body) == {"error": kind}


def test_numbers_json_cannot_carry_become_null():
    assert dash_server.finite({"a": [float("nan"), 1.0, (float("inf"), 2)], "b": "x"}) == \
        {"a": [None, 1.0, [None, 2]], "b": "x"}


@pytest.mark.parametrize("host, ok", [("localhost:8080", True), ("127.0.0.1", True), ("[::1]:8080", True),
                                      ("LocalHost:1", True), (None, False), ("localhost@evil.example", False),
                                      ("evil.example:8080", False)])
def test_host_names(host, ok):
    assert dash_server.host_is_local(host) is ok
```

- [ ] **Step 4: Run them to see them fail**

Run: `.venv/Scripts/python -m pytest tests/test_dash_server.py -q`
Expected: FAIL — `ImportError: cannot import name 'server' from 'sigbot.dash'`.

- [ ] **Step 5: Add the setting**

In `src/sigbot/config.py`, after the line `feed_keep_days: float = 14.0  # recordings older than this are deleted`,
add:

```python
    # the dashboard (`sigbot dash`, its own service): its port, on 127.0.0.1 only
    dash_port: int = 8080
```

and after `check_feed`, add:

```python
def check_dash(s: Settings) -> None:
    """The dashboard's own setting, checked when `sigbot dash` starts and never for the trader."""
    if not 1024 <= s.dash_port <= 65535:
        raise ConfigError(f"DASH_PORT must be between 1024 and 65535, not {s.dash_port!r}")
```

- [ ] **Step 6: Write the server**

Create `src/sigbot/dash/server.py`:

```python
"""`sigbot dash`: the dashboard's web server (spec 2c §3-6).

It listens on 127.0.0.1 only and answers GET requests addressed to this machine by name (localhost, 127.0.0.1,
[::1]): a web page in the owner's browser cannot read it through DNS rebinding. It reads the bot's and the feed's
databases with SQLite's read-only mode, recomputes a view only when the bot's database changed (one computation at
a time, shared by every request), and never builds an API client.
"""
from __future__ import annotations

import json
import logging
import math
import sqlite3
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Tuple
from urllib.parse import parse_qs, urlsplit

from ..config import Settings
from ..store import Store, connect_read_only
from . import views

log = logging.getLogger(__name__)

STATIC = Path(__file__).with_name("static")
FILES = {"/": ("index.html", "text/html; charset=utf-8"),
         "/static/app.js": ("app.js", "text/javascript; charset=utf-8"),
         "/static/app.css": ("app.css", "text/css; charset=utf-8")}
VIEWS: Dict[str, Callable[..., Dict[str, Any]]] = {"overview": views.overview, "trades": views.trades_view,
                                                    "results": views.results_view}
MODES = ("live", "paper")
LOCAL_NAMES = {"localhost", "127.0.0.1", "[::1]"}
HEADERS = {"Content-Security-Policy": "default-src 'self'; frame-ancestors 'none'",
           "X-Content-Type-Options": "nosniff", "Cache-Control": "no-store", "Referrer-Policy": "no-referrer"}


def host_is_local(host: Optional[str]) -> bool:
    """A Host header that names this machine (any port): what the owner's SSH tunnel sends."""
    if not host:
        return False
    host = host.strip().lower()
    name = host[: host.find("]") + 1] if host.startswith("[") else host.split(":", 1)[0]
    return name in LOCAL_NAMES


def finite(value: Any) -> Any:
    """JSON the page can parse: NaN and infinities become null."""
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, dict):
        return {k: finite(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [finite(v) for v in value]
    return value


class NoDatabase(Exception):
    """The bot has not created its database yet."""


class Dash:
    """The databases, opened read only on first use, and the views cached per change of the bot's database."""

    def __init__(self, cfg: Settings, clock: Callable[[], float] = time.time):
        self.cfg, self.clock = cfg, clock
        self.lock = threading.Lock()
        self.store: Optional[Store] = None
        self.feed: Optional[sqlite3.Connection] = None
        self.cache: Dict[Tuple[str, str], Dict[str, Any]] = {}
        self.cached_at: Optional[int] = None
        self.live_begun, self.begun_at = False, None

    def _bot(self) -> Optional[Store]:
        if self.store is None and Path(self.cfg.db_path).is_file():
            self.store = Store.read_only(self.cfg.db_path)
        return self.store

    def _feed(self) -> Optional[sqlite3.Connection]:
        if self.feed is None and Path(self.cfg.feed_db_path).is_file():
            self.feed = connect_read_only(self.cfg.feed_db_path)
        return self.feed

    def version(self) -> Dict[str, Any]:
        with self.lock:
            store, feed = self._bot(), self._feed()
            bot = store.data_version() if store else None
            if store is not None and bot != self.begun_at:
                self.live_begun, self.begun_at = store.first_equity("live") is not None, bot
            return {"bot": bot, "feed": int(feed.execute("PRAGMA data_version").fetchone()[0]) if feed else None,
                    "live_begun": bool(store is not None and self.live_begun), "now": self.clock()}

    def view(self, name: str, mode: str) -> Dict[str, Any]:
        with self.lock:
            store = self._bot()
            if store is None:
                raise NoDatabase()
            v = store.data_version()
            if v != self.cached_at:
                self.cache, self.cached_at = {}, v
            if (name, mode) not in self.cache:
                self.cache[(name, mode)] = VIEWS[name](store, self.cfg, mode, self.clock())
            now = self.clock()
            return {**self.cache[(name, mode)], "now": now,
                    "status": views.section(views.status, store, self.cfg, now),
                    "feed": views.section(views.feed_status, self._feed(), now)}


def make_handler(dash: Dash, static: Path):
    class Handler(BaseHTTPRequestHandler):
        server_version = "sigbot-dash"
        sys_version = ""

        def log_message(self, fmt: str, *args: Any) -> None:  # a line per request would bury the useful ones
            pass

        def _send(self, code: int, body: bytes, ctype: str) -> None:
            self.send_response(code)
            for k, v in HEADERS.items():
                self.send_header(k, v)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _json(self, code: int, value: Any) -> None:
            self._send(code, json.dumps(finite(value), allow_nan=False).encode(), "application/json")

        def _api(self, fn: Callable[[], Dict[str, Any]]) -> None:
            try:
                self._json(200, fn())
            except NoDatabase:
                self._json(503, {"error": "no-database"})
            except sqlite3.OperationalError as e:  # busy or locked: the page keeps its numbers and asks again
                log.warning("database busy: %s", type(e).__name__)
                self._json(503, {"error": "busy"})
            except Exception as e:  # noqa: BLE001 - the kind reaches the page; the server's log has the rest
                log.exception("dashboard view failed")
                self._json(500, {"error": type(e).__name__})

        def do_GET(self) -> None:  # noqa: N802 - the name http.server calls
            if not host_is_local(self.headers.get("Host")):
                self._send(403, b"Forbidden", "text/plain; charset=utf-8")
                return
            url = urlsplit(self.path)
            if url.path in FILES:
                name, ctype = FILES[url.path]
                try:
                    body = (static / name).read_bytes()
                except OSError:
                    self._send(500, b"The page's files are missing: reinstall sigbot.", "text/plain; charset=utf-8")
                    return
                self._send(200, body, ctype)
            elif url.path == "/api/version":
                self._api(dash.version)
            elif url.path.startswith("/api/") and url.path[len("/api/"):] in VIEWS:
                mode = (parse_qs(url.query).get("mode") or ["paper"])[0]
                if mode not in MODES:
                    self._json(400, {"error": "mode must be live or paper"})
                    return
                self._api(lambda: dash.view(url.path[len("/api/"):], mode))
            else:
                self._send(404, b"Not found", "text/plain; charset=utf-8")

        def _refuse(self) -> None:
            self._send(405, b"Method not allowed", "text/plain; charset=utf-8")

        do_POST = do_PUT = do_DELETE = do_PATCH = do_HEAD = do_OPTIONS = _refuse  # noqa: N815

    return Handler


def make_server(cfg: Settings, static: Path = STATIC, clock: Callable[[], float] = time.time) -> ThreadingHTTPServer:
    """Listening on 127.0.0.1:DASH_PORT (raises OSError when the port is taken). Port 0 picks a free one (tests)."""
    server = ThreadingHTTPServer(("127.0.0.1", cfg.dash_port), make_handler(Dash(cfg, clock), static))
    server.daemon_threads = True
    return server


def serve(server: ThreadingHTTPServer, stop: threading.Event) -> None:
    """Answer requests until `stop` is set."""
    threading.Thread(target=lambda: (stop.wait(), server.shutdown()), daemon=True, name="dash-stop").start()
    try:
        server.serve_forever(poll_interval=0.5)
    finally:
        server.server_close()
```

- [ ] **Step 7: Add `sigbot dash` to the CLI**

In `src/sigbot/cli.py`:

1. In the module docstring, after the `feed-report` line, add:

```
  sigbot dash         the dashboard (Plan 2c; its own service on the server): a private page on 127.0.0.1:8080
                      with the bot's state, positions, trades and results, updated while open. View only
```

2. Change `from .config import ConfigError, Settings, check_feed, load_settings` to
   `from .config import ConfigError, Settings, check_dash, check_feed, load_settings`, and add
   `from .dash import server as dash_server` after it.

3. Add after `cmd_feed_report`:

```python
def cmd_dash(cfg: Settings) -> int:
    """The dashboard: its own process, reading the bot's and the feed's databases read only; no API call."""
    check_dash(cfg)  # a ConfigError is exit 2: systemd leaves the dashboard stopped, the bot runs on
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    try:
        server = dash_server.make_server(cfg)
    except OSError as e:
        print(f"sigbot dash could not listen on 127.0.0.1:{cfg.dash_port}: {type(e).__name__} (another dashboard "
              "running? DASH_PORT picks another port)")
        return 1
    print(f"Dashboard on http://127.0.0.1:{cfg.dash_port}. From your PC: ssh -N -L {cfg.dash_port}:127.0.0.1:"
          f"{cfg.dash_port} root@SERVER, then open http://localhost:{cfg.dash_port}", flush=True)
    stop = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    try:
        dash_server.serve(server, stop)
    except KeyboardInterrupt:
        pass
    return 0
```

4. Add `"dash": cmd_dash` to `COMMANDS`:

```python
COMMANDS = {"check": cmd_check, "map": cmd_map, "verify-map": cmd_verify, "run": cmd_run, "gate": cmd_gate,
            "report": cmd_report, "analyze": cmd_analyze, "history": cmd_history, "feed": cmd_feed,
            "feed-report": cmd_feed_report, "dash": cmd_dash}
```

- [ ] **Step 8: Run the new tests and the suite**

Run: `.venv/Scripts/python -m pytest tests/test_dash_server.py tests/test_config.py tests/test_cli.py -q` → all pass.
Run: `.venv/Scripts/python -m pytest -q` → all pass.

- [ ] **Step 9: Commit**

```bash
git add src/sigbot/dash/server.py src/sigbot/config.py src/sigbot/cli.py tests/test_dash_server.py tests/test_config.py tests/test_cli.py
git commit -m "feat: sigbot dash - a local-only, read-only web server for the dashboard"
```

---

### Task 5: The page, its packaging and a demo

**Files:**
- Create: `src/sigbot/dash/static/index.html`, `src/sigbot/dash/static/app.css`, `src/sigbot/dash/static/app.js`
- Modify: `pyproject.toml` (package data)
- Create: `tests/dash_demo.py`, `tests/test_dash_page.py`

**Interfaces:**
- Consumes: the routes and JSON of Task 4 (`/api/version`; `/api/overview|trades|results?mode=`, each with `now`,
  `status`, `feed`), the view keys listed in Tasks 2-3, `server.STATIC`, `server.FILES`, `server.make_server`,
  `server.serve`.
- Produces: the page; `tests/dash_demo.py` with `build(folder: Path, now: float) -> None` and a `main()` that serves
  a made-up database on `127.0.0.1:<port>` (default 8765) without reading `.env`.

- [ ] **Step 1: Write the failing tests**

Create `tests/test_dash_page.py`:

```python
import importlib.util
import re
import time
from pathlib import Path

from sigbot.config import load_settings
from sigbot.dash import server, views
from sigbot.store import Store, connect_read_only

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "src" / "sigbot" / "dash" / "static"
NAMES = ("index.html", "app.js", "app.css")


def text(name):
    return (STATIC / name).read_text(encoding="utf-8")


def test_the_server_serves_the_packaged_page():
    assert server.STATIC == STATIC and {n for n, _ in server.FILES.values()} == set(NAMES)
    for name in NAMES:
        assert (STATIC / name).is_file(), name
    html = text("index.html")
    assert '<script src="/static/app.js" defer></script>' in html and 'href="/static/app.css"' in html
    pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert '[tool.setuptools.package-data]\nsigbot = ["dash/static/*"]' in pyproject


def test_the_page_loads_nothing_from_other_sites():
    for name in NAMES:
        assert not re.search(r"(https?:)?//[a-z0-9-]+(\.[a-z0-9-]+)+", text(name), re.I), name
        assert "@import" not in text(name), name


def test_the_page_has_nothing_its_content_security_policy_would_block():
    html, js = text("index.html"), text("app.js")
    assert "<script>" not in html and "<style" not in html and "style=" not in html
    assert not re.search(r"\son[a-z]+\s*=", html)  # no inline event handlers
    assert 'style="' not in js and "style='" not in js and not re.search(r"\son[a-z]+=", js)
    assert "eval(" not in js and "new Function" not in js


def load_demo():
    spec = importlib.util.spec_from_file_location("dash_demo", ROOT / "tests" / "dash_demo.py")
    demo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(demo)
    return demo


def test_the_demo_database_builds_and_every_view_answers(tmp_path):
    now = time.time()
    load_demo().build(tmp_path, now)
    cfg = load_settings({"SIG_API_KEY": "demo", "TOURNAMENT_SLUG": "demo", "STAGE": "live10"})
    store = Store.read_only(tmp_path / "sigbot.db")
    for mode in ("paper", "live"):
        o = views.overview(store, cfg, mode, now)
        assert not [k for k, v in o.items() if isinstance(v, dict) and "error" in v], (mode, o)
        assert o["positions"] and o["recent"] and len(o["equity"]) > 100
        r = views.results_view(store, cfg, mode, now)
        assert r["days"] and r["round_trips"]["count"] and r["baskets"]
        assert views.trades_view(store, cfg, mode, now)["total"] > 5
    assert views.status(store, cfg, now)["state"] == "running"
    assert views.feed_status(connect_read_only(tmp_path / "feed.db"), now)["state"] == "recording"
```

- [ ] **Step 2: Run them to see them fail**

Run: `.venv/Scripts/python -m pytest tests/test_dash_page.py -q`
Expected: 4 FAIL — the static files and `tests/dash_demo.py` do not exist yet (`AssertionError` on `is_file`,
`FileNotFoundError` on the reads and the demo).

- [ ] **Step 3: Ship the page as package data**

In `pyproject.toml`, after the `[tool.setuptools.packages.find]` block (`where = ["src"]`), add:

```toml

[tool.setuptools.package-data]
sigbot = ["dash/static/*"]
```

- [ ] **Step 4: Write `index.html`**

Create `src/sigbot/dash/static/index.html`:

```html
<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>sigbot dashboard</title>
<link rel="stylesheet" href="/static/app.css">
<script src="/static/app.js" defer></script>
</head>
<body>
<header class="top">
  <div class="bar">
    <strong class="name">sigbot</strong>
    <span id="bot" class="pill">connecting…</span>
    <span id="stage" class="pill"></span>
    <span id="feed" class="pill"></span>
    <span id="flags"></span>
    <span class="grow"></span>
    <div class="switch" role="group" aria-label="Which records">
      <button type="button" data-mode="live" aria-pressed="false">Live</button>
      <button type="button" data-mode="paper" aria-pressed="false">Practice</button>
    </div>
    <span id="updated" class="muted"></span>
  </div>
  <nav class="tabs" role="tablist">
    <button type="button" role="tab" data-tab="overview" aria-selected="true">Overview</button>
    <button type="button" role="tab" data-tab="trades" aria-selected="false">Trades</button>
    <button type="button" role="tab" data-tab="results" aria-selected="false">Results</button>
  </nav>
  <div id="banner" class="banner" role="status" hidden></div>
</header>
<main>
  <section id="tab-overview">
    <div id="tiles" class="tiles"></div>
    <div class="card">
      <div class="card-head">
        <h2>Account value</h2>
        <div class="ranges" role="group" aria-label="Time range">
          <button type="button" data-range="1d" aria-pressed="false">1 day</button>
          <button type="button" data-range="7d" aria-pressed="true">7 days</button>
          <button type="button" data-range="all" aria-pressed="false">All</button>
        </div>
      </div>
      <div id="equity-chart" class="chart"></div>
      <details><summary>Numbers</summary><div id="equity-table"></div></details>
    </div>
    <div class="card"><h2>Open positions</h2><div id="positions"></div></div>
    <div class="card"><h2>Latest trades</h2><div id="recent"></div></div>
    <div class="pair">
      <div class="card"><h2>Profit by strategy</h2><div id="strategies"></div></div>
      <div class="card"><h2>Health</h2><div id="health"></div></div>
    </div>
  </section>
  <section id="tab-trades" hidden>
    <div class="card">
      <div class="filters">
        <label>Race <select id="f-race"></select></label>
        <label>Strategy <select id="f-strategy"></select></label>
        <label>Why <select id="f-reason"></select></label>
        <label>From <input id="f-from" type="date"></label>
      </div>
      <p id="trades-count" class="muted"></p>
      <div id="trades-table"></div>
    </div>
  </section>
  <section id="tab-results" hidden>
    <div class="card">
      <h2>Realized profit per day (UTC)</h2>
      <div id="days-legend" class="legend"></div>
      <div id="days-chart" class="chart"></div>
      <details><summary>Numbers</summary><div id="days-table"></div></details>
    </div>
    <div class="pair">
      <div class="card"><h2>Totals</h2><div id="totals"></div></div>
      <div class="card"><h2>Fair-value round trips</h2><div id="trip-stats"></div></div>
    </div>
    <div class="card"><h2>Round trips, newest first</h2><div id="trips"></div></div>
    <div class="card"><h2>Baskets held</h2><div id="baskets"></div></div>
  </section>
</main>
</body>
</html>
```

- [ ] **Step 5: Write `app.css`**

Create `src/sigbot/dash/static/app.css` (colours: the dataviz reference palette — series slots 1-2 and the chart
chrome, light and dark):

```css
:root {
  color-scheme: light;
  --page: #f9f9f7; --surface: #fcfcfb; --tile: #f1f0ec; --ink: #0b0b0b; --ink-2: #52514e; --muted: #898781;
  --grid: #e1e0d9; --axis: #c3c2b7; --border: rgba(11, 11, 11, 0.10);
  --series-1: #2a78d6; --series-2: #eb6834;
  --good: #006300; --good-bg: #e3f1e3; --bad: #b42828; --bad-bg: #fbe9e9;
  --warn: #8a5a00; --warn-bg: #fdf3dc; --info: #1c5cab; --info-bg: #e7f0fb;
}
@media (prefers-color-scheme: dark) {
  :root {
    color-scheme: dark;
    --page: #0d0d0d; --surface: #1a1a19; --tile: #242422; --ink: #ffffff; --ink-2: #c3c2b7; --muted: #898781;
    --grid: #2c2c2a; --axis: #383835; --border: rgba(255, 255, 255, 0.10);
    --series-1: #3987e5; --series-2: #d95926;
    --good: #0ca30c; --good-bg: #13291a; --bad: #e66767; --bad-bg: #331a1a;
    --warn: #fab219; --warn-bg: #2f2510; --info: #86b6ef; --info-bg: #142338;
  }
}
* { box-sizing: border-box; }
body { margin: 0; background: var(--page); color: var(--ink);
  font: 14px/1.5 system-ui, -apple-system, "Segoe UI", sans-serif; }
.top { position: sticky; top: 0; z-index: 2; background: var(--page); border-bottom: 1px solid var(--border);
  padding: 10px 16px 0; }
.bar { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
.name { font-size: 16px; font-weight: 600; margin-right: 4px; }
.grow { flex: 1; }
.pill { font-size: 12px; padding: 2px 10px; border-radius: 999px; background: var(--tile); color: var(--ink-2);
  white-space: nowrap; }
.pill:empty { display: none; }
.pill.good { background: var(--good-bg); color: var(--good); }
.pill.warn { background: var(--warn-bg); color: var(--warn); }
.pill.bad { background: var(--bad-bg); color: var(--bad); }
.pill.info { background: var(--info-bg); color: var(--info); }
#flags { display: contents; }
button { font: inherit; color: inherit; background: transparent; border: 1px solid var(--border);
  border-radius: 6px; padding: 3px 10px; cursor: pointer; }
.switch button[aria-pressed="true"], .ranges button[aria-pressed="true"] { background: var(--ink);
  color: var(--page); border-color: var(--ink); }
.tabs { display: flex; gap: 18px; margin-top: 8px; }
.tabs button { border: 0; border-radius: 0; padding: 6px 0; color: var(--ink-2);
  border-bottom: 2px solid transparent; }
.tabs button[aria-selected="true"] { color: var(--ink); border-bottom-color: var(--ink); font-weight: 600; }
.banner { margin: 0 0 10px; padding: 8px 12px; border-radius: 6px; background: var(--warn-bg); color: var(--warn); }
main { padding: 12px 16px 40px; max-width: 1200px; margin: 0 auto; }
.tiles { display: grid; grid-template-columns: repeat(auto-fit, minmax(170px, 1fr)); gap: 10px;
  margin-bottom: 12px; }
.tile { background: var(--tile); border-radius: 8px; padding: 10px 12px; }
.tile .label, .note, .muted { color: var(--ink-2); }
.tile .label, .note { font-size: 12px; }
.tile .value { font-size: 22px; font-weight: 600; }
.card { background: var(--surface); border: 1px solid var(--border); border-radius: 12px; padding: 12px 14px;
  margin-bottom: 12px; min-width: 0; }
.card h2 { font-size: 14px; font-weight: 600; margin: 0 0 8px; }
.card-head { display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 8px;
  margin-bottom: 6px; }
.card-head h2 { margin: 0; }
.pair { display: grid; grid-template-columns: repeat(auto-fit, minmax(320px, 1fr)); gap: 12px; }
.pos { color: var(--good); }
.neg { color: var(--bad); }
.warn { color: var(--warn); }
.scroll { overflow-x: auto; }
table { width: 100%; border-collapse: collapse; font-size: 13px; }
th, td { text-align: left; padding: 5px 8px; border-bottom: 1px solid var(--border); white-space: nowrap; }
th { font-weight: 500; color: var(--ink-2); }
td.num, th.num { text-align: right; font-variant-numeric: tabular-nums; }
.empty { color: var(--ink-2); margin: 6px 0; }
.chart { position: relative; }
.chart svg { display: block; width: 100%; height: auto; }
.grid { stroke: var(--grid); stroke-width: 1; }
.axisline { stroke: var(--axis); stroke-width: 1; }
.axis { fill: var(--muted); font-size: 11px; }
.base { stroke: var(--axis); stroke-dasharray: 4 4; }
.line { fill: none; stroke: var(--series-1); stroke-width: 2; stroke-linejoin: round; }
.cross { stroke: var(--axis); }
.dot { fill: var(--series-1); stroke: var(--surface); stroke-width: 2; }
.hit { fill: transparent; pointer-events: all; }
.s-arb { fill: var(--series-1); }
.s-conv { fill: var(--series-2); }
.tip { position: absolute; transform: translate(-50%, -100%); background: var(--surface);
  border: 1px solid var(--border); border-radius: 6px; padding: 4px 8px; font-size: 12px; pointer-events: none;
  white-space: nowrap; }
.legend { display: flex; gap: 14px; font-size: 12px; color: var(--ink-2); margin-bottom: 4px; }
.swatch { display: inline-block; width: 10px; height: 10px; border-radius: 2px; margin-right: 6px;
  vertical-align: -1px; }
.swatch.s-arb { background: var(--series-1); }
.swatch.s-conv { background: var(--series-2); }
.hbar { display: flex; justify-content: space-between; font-size: 13px; }
.track { display: block; width: 100%; height: 8px; margin: 3px 0 2px; }
.track-bg { fill: var(--tile); }
.filters { display: flex; flex-wrap: wrap; gap: 12px; margin-bottom: 6px; font-size: 13px; }
.filters select, .filters input { font: inherit; color: inherit; background: var(--surface);
  border: 1px solid var(--border); border-radius: 6px; padding: 3px 6px; margin-left: 4px; }
ul.events, ul.checks { list-style: none; padding: 0; margin: 6px 0; font-size: 13px; }
ul.events li, ul.checks li { padding: 2px 0; }
details { margin-top: 8px; font-size: 13px; }
summary { cursor: pointer; color: var(--ink-2); }
body.stale main { filter: grayscale(1); }
body.stale .tile .value, body.stale td { color: var(--muted); }
```

- [ ] **Step 6: Write `app.js`**

Create `src/sigbot/dash/static/app.js`:

```javascript
"use strict";
// The sigbot dashboard (Plan 2c). Every 2 s the page asks /api/version whether the bot's database changed; when it
// did (or every 30 s), it reads the open tab again. Ages count up here between reads, against the server's clock.
// Charts are SVG drawn by this file: no library, nothing from other sites (the page's CSP forbids both).

const POLL_MS = 2000;
const REFRESH_MS = 30000;
const LABELS = {arb: "Baskets", conv: "Fair value"};
const REASONS = {
  "arb-entry": "basket entry", "arb-exit": "basket exit", "arb-repair": "basket repair",
  "arb-unwind": "basket unwind", "conv-entry": "fair-value entry", "conv-half": "fair-value half exit",
  "conv-exit": "fair-value exit", "conv-stop": "fair-value stop", "conv-time": "fair-value time limit",
};
const RANGES = {"1d": 86400, "7d": 7 * 86400, all: Infinity};
const S = {
  mode: null, tab: "overview", seen: null, loadedAt: 0, offset: 0, status: null, feed: null, data: {},
  range: "7d", filters: {race: "", strategy: "", reason: "", from: ""},
};

const $ = (sel) => document.querySelector(sel);
const esc = (v) => String(v ?? "").replace(/[&<>"']/g,
  (c) => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"})[c]);
const num = (v, d = 0) => v == null || v === "" || !Number.isFinite(Number(v)) ? "—"
  : Number(v).toLocaleString("en-US", {minimumFractionDigits: d, maximumFractionDigits: d});
function signed(v, d = 0) {
  if (v == null || !Number.isFinite(v)) return "—";
  const zero = Number(Math.abs(v).toFixed(d)) === 0;
  return (zero ? "" : v > 0 ? "+" : "−") + num(Math.abs(v), d);
}
const tone = (v) => v == null || Math.abs(v) < 0.5 ? "" : v > 0 ? "pos" : "neg";
const why = (r) => REASONS[r] || (String(r).startsWith("settled-") ? "settled " + r.slice(8).toUpperCase() : r);
const utc = (ts) => new Date(ts * 1000).toISOString();
const stamp = (ts) => utc(ts).slice(5, 16).replace("T", " ");
const serverNow = () => Date.now() / 1000 + S.offset;
const uniq = (xs) => [...new Set(xs)].sort();

function ago(ts) {
  const s = Math.max(0, serverNow() - ts);
  if (s < 90) return `${Math.round(s)} s`;
  if (s < 5400) return `${Math.round(s / 60)} min`;
  if (s < 172800) return `${Math.round(s / 3600)} h`;
  return `${Math.round(s / 86400)} d`;
}
const agoSpan = (ts) => ts ? `<span data-ago="${ts}">${ago(ts)}</span>` : "—";

function banner(text) {
  const el = $("#banner");
  el.textContent = text;
  el.hidden = !text;
}

const failed = (part) => part && part.error
  ? `<p class="empty">This part couldn't be worked out (${esc(part.error)}). The rest of the page is unaffected.</p>`
  : "";

async function getJSON(url) {
  const r = await fetch(url, {cache: "no-store"});
  const body = await r.json().catch(() => ({error: `HTTP ${r.status}`}));
  if (!r.ok) throw Object.assign(new Error(body.error || `HTTP ${r.status}`), {status: r.status});
  return body;
}

async function poll() {
  try {
    const v = await getJSON("/api/version");
    S.offset = v.now - Date.now() / 1000;
    if (S.mode === null) setMode(v.live_begun ? "live" : "paper", false);
    if (v.bot === null) {
      banner("The bot hasn't created its records yet. This page checks again every 2 seconds.");
    } else if (v.bot !== S.seen || Date.now() - S.loadedAt > REFRESH_MS) {
      await load();
      S.seen = v.bot;
    }
    document.body.classList.remove("stale");
  } catch (e) {
    document.body.classList.add("stale");
    banner(e.status ? `The dashboard answered ${e.status} (${e.message}). Trying again.`
      : "Can't reach the dashboard. Is the SSH tunnel open? The numbers below are from the last update.");
  } finally {
    setTimeout(poll, POLL_MS);
  }
}

async function load() {
  const tab = S.tab, mode = S.mode;
  const d = await getJSON(`/api/${tab}?mode=${mode}`);
  if (tab !== S.tab || mode !== S.mode) return;  // switched while it loaded: that view loads itself
  S.data[tab] = d;
  S.loadedAt = Date.now();
  S.status = d.status;
  S.feed = d.feed;
  RENDER[tab](d);
  paintHeader();
  banner("");
  $("#updated").textContent = "updated " + utc(d.now).slice(11, 19) + " UTC";
}

function refresh() {
  load().catch((e) => banner(`Couldn't read this view (${e.message}). Trying again.`));
}

function setMode(mode, reload = true) {
  S.mode = mode;
  S.data = {};
  document.querySelectorAll("[data-mode]").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.mode === mode)));
  if (reload) refresh();
}

function showTab(tab) {
  S.tab = tab;
  document.querySelectorAll("[data-tab]").forEach((b) => b.setAttribute("aria-selected", String(b.dataset.tab === tab)));
  for (const t of ["overview", "trades", "results"]) $(`#tab-${t}`).hidden = t !== tab;
  if (S.data[tab]) RENDER[tab](S.data[tab]);
  if (S.mode) refresh();
}

function pill(sel, kind, text) {
  const el = $(sel);
  el.className = "pill " + kind;
  el.textContent = text;
}

function paintHeader() {
  const st = S.status, feed = S.feed;
  if (st && st.error) pill("#bot", "bad", `status unavailable (${st.error})`);
  else if (st) {
    const age = st.last_cycle == null ? null : serverNow() - st.last_cycle;
    const state = age == null || age > st.stopped_s ? "stopped" : age > st.running_s ? "late" : "running";
    pill("#bot", {running: "good", late: "warn", stopped: "bad"}[state],
      st.last_cycle == null ? "stopped · no cycle recorded" : `${state} · last cycle ${ago(st.last_cycle)} ago`);
    pill("#stage", "info", `stage ${st.stage}`);
    const flags = [st.paused && "paused", st.stop_on && "stopped from Telegram", st.kill && "KILL file",
      st.loss_stopped && "loss stop on"].filter(Boolean);
    $("#flags").innerHTML = flags.map((f) => `<span class="pill bad">${esc(f)}</span>`).join("");
  }
  if (feed && feed.error) pill("#feed", "warn", `feed unknown (${feed.error})`);
  else if (feed && feed.state === "not installed") pill("#feed", "", "feed not installed");
  else if (feed) {
    const silent = feed.last == null || serverNow() - feed.last > feed.silent_s;
    pill("#feed", silent ? "warn" : "", silent ? "feed silent" + (feed.last ? ` for ${ago(feed.last)}` : "")
      : "feed recording");
  }
}

function table(cols, rows, empty) {
  if (!rows.length) return `<p class="empty">${esc(empty)}</p>`;
  const head = cols.map((c) => `<th class="${c.num ? "num" : ""}">${esc(c.label)}</th>`).join("");
  const body = rows.map((r) => "<tr>" + cols.map((c) =>
    `<td class="${c.num ? "num " : ""}${c.cls ? c.cls(r) : ""}">${c.html ? c.html(r) : esc(c.get(r))}</td>`).join("")
    + "</tr>").join("");
  return `<div class="scroll"><table><thead><tr>${head}</tr></thead><tbody>${body}</tbody></table></div>`;
}

const TRADE_COLS = [
  {label: "Time (UTC)", html: (t) => `<span title="${esc(utc(t.ts))}">${esc(stamp(t.ts))}</span>`},
  {label: "Race", get: (t) => t.race},
  {label: "Strategy", get: (t) => LABELS[t.strategy] || t.strategy},
  {label: "Why", get: (t) => why(t.reason) + (t.contested ? " · contested" : "")},
  {label: "Trade", get: (t) => `${t.action} ${String(t.side).toUpperCase()}`},
  {label: "Qty", num: true, get: (t) => num(t.qty)},
  {label: "Price", num: true, get: (t) => num(t.price, 3)},
  {label: "Fair", num: true, get: (t) => num(t.fair, 3)},
  {label: "Profit", num: true, cls: (t) => tone(t.profit), get: (t) => t.action === "sell" ? signed(t.profit) : ""},
];
const POSITION_COLS = [
  {label: "Race", get: (p) => p.race},
  {label: "Strategy", get: (p) => LABELS[p.strategy] || p.strategy},
  {label: "Side", get: (p) => p.strategy === "arb" ? `NO × ${p.legs} legs` : String(p.side).toUpperCase()},
  {label: "Qty", num: true, get: (p) => num(p.qty)},
  {label: "Paid", num: true, get: (p) => num(p.avg, 3) + (p.strategy === "arb" ? " / set" : "")},
  {label: "Now", num: true, get: (p) => p.strategy === "arb" ? "locked" : num(p.now, 3)},
  {label: "Profit", num: true, cls: (p) => tone(p.pnl), get: (p) => signed(p.pnl)},
  {label: "Held", num: true, html: (p) => agoSpan(p.opened_at)},
];
const ORDER_COLS = [
  {label: "Placed", get: (o) => stamp(o.placed_at)},
  {label: "Race", get: (o) => o.race},
  {label: "Order", get: (o) => `${o.action} ${String(o.side).toUpperCase()}`},
  {label: "Qty", num: true, get: (o) => num(o.qty)},
  {label: "Limit", num: true, get: (o) => num(o.limit, 3)},
  {label: "State", get: (o) => o.state},
];
const DAY_COLS = [
  {label: "Day", get: (r) => r.day},
  {label: "Baskets", num: true, cls: (r) => tone(r.arb), get: (r) => signed(r.arb)},
  {label: "Fair value", num: true, cls: (r) => tone(r.conv), get: (r) => signed(r.conv)},
  {label: "Total", num: true, cls: (r) => tone(r.arb + r.conv), get: (r) => signed(r.arb + r.conv)},
];
const TRIP_COLS = [
  {label: "Opened", get: (t) => stamp(t.opened)},
  {label: "Closed", get: (t) => stamp(t.closed)},
  {label: "Race", get: (t) => t.race},
  {label: "Side", get: (t) => String(t.side).toUpperCase()},
  {label: "Qty", num: true, get: (t) => num(t.qty)},
  {label: "Ended", get: (t) => t.ending},
  {label: "Profit", num: true, cls: (t) => tone(t.profit), get: (t) => signed(t.profit)},
];
const BASKET_COLS = [
  {label: "Race", get: (b) => b.race},
  {label: "Legs", num: true, get: (b) => num(b.legs)},
  {label: "Sets", num: true, get: (b) => num(b.sets)},
  {label: "Cost", num: true, get: (b) => num(b.cost)},
  {label: "Locked profit", num: true, cls: (b) => tone(b.locked), get: (b) => signed(b.locked)},
  {label: "Held", num: true, html: (b) => agoSpan(b.opened_at)},
];

function niceTicks(lo, hi, n) {
  const raw = (hi - lo) / n, mag = 10 ** Math.floor(Math.log10(raw)), f = raw / mag;
  const step = (f < 1.5 ? 1 : f < 3 ? 2 : f < 7 ? 5 : 10) * mag;
  const out = [];
  for (let v = Math.ceil(lo / step) * step; v <= hi + step * 1e-9; v += step) out.push(Math.round(v / step) * step);
  return out;
}

function lineChart(el, points, base) {
  if (points.length < 2) {
    el.innerHTML = `<p class="empty">The chart starts after the first 5-minute snapshot.</p>`;
    return;
  }
  const W = 800, H = 220, L = 64, R = 12, T = 12, B = 26;
  const ys = points.map((p) => p[1]).concat(base == null ? [] : [base]);
  const x0 = points[0][0], x1 = points[points.length - 1][0];
  let lo = Math.min(...ys), hi = Math.max(...ys);
  const pad = (hi - lo) * 0.1 || Math.max(1, Math.abs(hi) * 0.001);
  lo -= pad;
  hi += pad;
  const X = (t) => L + (t - x0) / (x1 - x0 || 1) * (W - L - R);
  const Y = (v) => T + (hi - v) / (hi - lo) * (H - T - B);
  let svg = niceTicks(lo, hi, 4).map((v) => `<line class="grid" x1="${L}" x2="${W - R}" y1="${Y(v)}" y2="${Y(v)}"/>`
    + `<text class="axis" x="${L - 6}" y="${Y(v) + 4}" text-anchor="end">${esc(num(v))}</text>`).join("");
  svg += [x0, (x0 + x1) / 2, x1].map((t, i) => `<text class="axis" x="${X(t)}" y="${H - 6}" `
    + `text-anchor="${["start", "middle", "end"][i]}">${esc(stamp(t))}</text>`).join("");
  if (base != null) {
    svg += `<line class="base" x1="${L}" x2="${W - R}" y1="${Y(base)}" y2="${Y(base)}"/>`
      + `<text class="axis" x="${W - R}" y="${Y(base) - 5}" text-anchor="end">start ${esc(num(base))}</text>`;
  }
  const d = points.map((p, i) => `${i ? "L" : "M"}${X(p[0]).toFixed(1)},${Y(p[1]).toFixed(1)}`).join("");
  svg += `<path class="line" d="${d}"/><line class="cross" y1="${T}" y2="${H - B}" visibility="hidden"/>`
    + `<circle class="dot" r="4" visibility="hidden"/>`
    + `<rect class="hit" x="${L}" y="${T}" width="${W - L - R}" height="${H - T - B}"/>`;
  el.innerHTML = `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="Account value over time">${svg}</svg>`
    + `<div class="tip" hidden></div>`;
  hover(el, points, X, Y, W, H);
}

function hover(el, points, X, Y, W, H) {
  const svg = el.querySelector("svg"), hit = svg.querySelector(".hit"), cross = svg.querySelector(".cross");
  const dot = svg.querySelector(".dot"), tip = el.querySelector(".tip");
  hit.addEventListener("mousemove", (ev) => {
    const box = svg.getBoundingClientRect(), vx = (ev.clientX - box.left) / box.width * W;
    let best = points[0];
    for (const p of points) if (Math.abs(X(p[0]) - vx) < Math.abs(X(best[0]) - vx)) best = p;
    const px = X(best[0]), py = Y(best[1]);
    cross.setAttribute("x1", px);
    cross.setAttribute("x2", px);
    cross.setAttribute("visibility", "visible");
    dot.setAttribute("cx", px);
    dot.setAttribute("cy", py);
    dot.setAttribute("visibility", "visible");
    tip.innerHTML = `${esc(stamp(best[0]))} UTC<br><strong>${esc(num(best[1]))}</strong>`;
    tip.hidden = false;
    // CSSOM writes: the page's CSP allows them (it blocks style attributes in markup)
    tip.style.left = Math.min(Math.max(px / W * box.width, 70), box.width - 70) + "px";
    tip.style.top = (py / H * box.height - 8) + "px";
  });
  hit.addEventListener("mouseleave", () => {
    cross.setAttribute("visibility", "hidden");
    dot.setAttribute("visibility", "hidden");
    tip.hidden = true;
  });
}

function dayChart(el, days) {
  if (!days.length) {
    el.innerHTML = `<p class="empty">No realized profit yet.</p>`;
    return;
  }
  const W = 800, H = 220, L = 64, R = 12, T = 12, B = 26, keys = ["arb", "conv"];
  const vals = days.flatMap((d) => keys.map((k) => d[k] || 0));
  let lo = Math.min(0, ...vals), hi = Math.max(0, ...vals);
  if (hi - lo < 1) hi = lo + 1;
  const pad = (hi - lo) * 0.08;
  if (lo < 0) lo -= pad;
  hi += pad;
  const Y = (v) => T + (hi - v) / (hi - lo) * (H - T - B);
  const band = (W - L - R) / days.length, bw = Math.max(2, Math.min(24, band * 0.4));
  const every = Math.ceil(days.length / 10);
  let svg = niceTicks(lo, hi, 4).map((v) => `<line class="grid" x1="${L}" x2="${W - R}" y1="${Y(v)}" y2="${Y(v)}"/>`
    + `<text class="axis" x="${L - 6}" y="${Y(v) + 4}" text-anchor="end">${esc(num(v))}</text>`).join("");
  days.forEach((d, i) => {
    const cx = L + band * (i + 0.5);
    keys.forEach((k, j) => {
      const v = d[k] || 0, y = Math.min(Y(v), Y(0)), h = Math.max(v ? 1 : 0, Math.abs(Y(v) - Y(0)));
      const x = j === 0 ? cx - bw - 1 : cx + 1;  // a 2 px gap between the pair
      svg += `<rect class="s-${k}" x="${x.toFixed(1)}" y="${y.toFixed(1)}" width="${bw.toFixed(1)}" `
        + `height="${h.toFixed(1)}" rx="2"><title>${esc(d.day)} · ${LABELS[k]}: ${esc(signed(v))}</title></rect>`;
    });
    if (i % every === 0) svg += `<text class="axis" x="${cx}" y="${H - 6}" text-anchor="middle">${esc(d.day.slice(5))}</text>`;
  });
  svg += `<line class="axisline" x1="${L}" x2="${W - R}" y1="${Y(0)}" y2="${Y(0)}"/>`;
  el.innerHTML = `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="Realized profit per day, by strategy">${svg}</svg>`;
}

function tiles(a, score) {
  if (failed(a)) return failed(a);
  const tile = (label, value, note, cls = "") => `<div class="tile"><div class="label">${esc(label)}</div>`
    + `<div class="value ${cls}">${value}</div><div class="note">${note}</div></div>`;
  const sc = score && !score.error ? score : null;
  return [
    tile("Account value", num(a.value), a.change == null ? "counted from the first live snapshot"
      : `<span class="${tone(a.change)}">${signed(a.change)}</span> since the start (${num(a.start)})`),
    tile("Today", signed(a.today), a.loss_stop == null ? "baseline taken at 00:00 UTC"
      : `loss stop at ${signed(a.loss_stop)}`, tone(a.today)),
    tile("Money at work", num(a.at_work), a.cap == null ? "no stage cap here" : `of the ${num(a.cap)} cap`),
    tile("Cash", num(a.cash), `floor ${num(a.floor)}` + (a.owner_positions ? ` · your own positions: ${a.owner_positions}` : "")),
    tile("Smart Score", sc ? num(sc.score, 2) : "—", sc ? `rank ${num(sc.rank)} of ${num(sc.total)}`
      + (sc.elite ? " · elite" : "") : "saved daily at 00:00 UTC"),
  ].join("");
}

function tripLine(t) {
  if (!t.count) return "No fair-value round trip closed yet.";
  const ends = Object.entries(t.endings).map(([k, n]) => `${n} ${esc(k)}`).join(" · ");
  return `Fair-value round trips closed: ${t.count} (${ends}) · win rate ${Math.round(t.win_rate * 100)}%`;
}

function strategies(s, trips) {
  const rows = ["arb", "conv"].map((k) => ({k, ...s[k], total: s[k].realized + s[k].open}));
  const max = Math.max(1, ...rows.map((r) => Math.abs(r.total)));
  return rows.map((r) => `<div class="hbar"><span>${LABELS[r.k]}</span><span class="${tone(r.total)}">`
    + `${signed(r.total)}</span></div><svg class="track" viewBox="0 0 100 8" preserveAspectRatio="none" `
    + `aria-hidden="true"><rect class="track-bg" width="100" height="8" rx="2"/><rect class="s-${r.k}" `
    + `width="${(Math.abs(r.total) / max * 100).toFixed(1)}" height="8" rx="2"/></svg><div class="note">realized `
    + `${signed(r.realized)} · ${r.k === "arb" ? "locked in held baskets" : "open positions"} ${signed(r.open)}</div>`
  ).join("") + (failed(trips) || `<p class="note">${tripLine(trips)}</p>`);
}

function gateHtml(g) {
  if (g === null) return `<p class="muted">live80 is the last stage.</p>`;
  if (failed(g)) return failed(g);
  const verdict = g.open === true ? "open" : g.open === false ? "closed" : "check with sigbot gate";
  const mark = (ok) => ok === true ? `<span class="pos">ok</span>` : ok === false ? `<span class="neg">not yet</span>`
    : `<span class="muted">?</span>`;
  return `<p>Next gate, ${esc(g.stage)}: <strong>${verdict}</strong></p><ul class="checks">`
    + g.checks.map((c) => `<li>${mark(c.ok)} ${esc(c.text)}</li>`).join("") + "</ul>";
}

function health(h) {
  const events = h.events.map((e) => `<li><span class="muted">${esc(stamp(e.ts))}</span> `
    + `<span class="${e.level === "error" ? "neg" : "warn"}">${esc(e.level)}</span> ${esc(e.kind)}: `
    + `${esc(e.message)}</li>`).join("");
  return `<p>Errors in the last 24 h: <strong class="${h.errors ? "neg" : "pos"}">${h.errors}</strong> · `
    + `warnings ${h.warnings}</p>` + (events ? `<ul class="events">${events}</ul>` : "")
    + `<p>Orders on the book: ${h.orders.length}</p>` + (h.orders.length ? table(ORDER_COLS, h.orders, "") : "")
    + gateHtml(h.gate);
}

function dailyLast(points) {
  const by = new Map();
  for (const [ts, v] of points) by.set(utc(ts).slice(0, 10), v);
  return [...by.entries()].reverse();
}

function renderEquity() {
  const d = S.data.overview;
  if (!d) return;
  const el = $("#equity-chart");
  if (failed(d.equity)) {
    el.innerHTML = failed(d.equity);
    return;
  }
  const from = serverNow() - RANGES[S.range];
  const pts = d.equity.filter((p) => p[0] >= from);
  const a = d.account && !d.account.error ? d.account : null;
  if (a) pts.push([d.now, a.value]);
  lineChart(el, pts, a ? a.start : null);
  $("#equity-table").innerHTML = table([{label: "Day (UTC)", get: (r) => r[0]},
    {label: "Last snapshot", num: true, get: (r) => num(r[1])}], dailyLast(d.equity), "No snapshots yet.");
}

function renderOverview(d) {
  $("#tiles").innerHTML = tiles(d.account, d.smart_score);
  renderEquity();
  $("#positions").innerHTML = failed(d.positions) || table(POSITION_COLS, d.positions, "Nothing held.");
  $("#recent").innerHTML = failed(d.recent) || table(TRADE_COLS, d.recent, "No trades yet.");
  $("#strategies").innerHTML = failed(d.strategies) || strategies(d.strategies, d.round_trips);
  $("#health").innerHTML = failed(d.health) || health(d.health);
}

function fillSelect(sel, values, current, all, label = (v) => v) {
  const el = $(sel);
  el.innerHTML = `<option value="">${esc(all)}</option>`
    + values.map((v) => `<option value="${esc(v)}">${esc(label(v))}</option>`).join("");
  el.value = values.includes(current) ? current : "";
  return el.value;
}

function renderTrades(d) {
  const all = d.trades, f = S.filters;
  f.race = fillSelect("#f-race", uniq(all.map((t) => t.race)), f.race, "All races");
  f.strategy = fillSelect("#f-strategy", uniq(all.map((t) => t.strategy)), f.strategy, "All strategies",
    (k) => LABELS[k] || k);
  f.reason = fillSelect("#f-reason", uniq(all.map((t) => t.reason)), f.reason, "All reasons", why);
  const from = f.from ? Date.parse(f.from + "T00:00:00Z") / 1000 : null;
  const rows = all.filter((t) => (!f.race || t.race === f.race) && (!f.strategy || t.strategy === f.strategy)
    && (!f.reason || t.reason === f.reason) && (from == null || t.ts >= from));
  const total = rows.reduce((s, t) => s + (t.profit || 0), 0);
  $("#trades-count").textContent = `${rows.length} trades shown · realized ${signed(total)}`
    + (d.total > all.length ? ` (the newest ${all.length} of ${d.total})` : "");
  $("#trades-table").innerHTML = table(TRADE_COLS, rows, "No trades match these filters.");
}

function totals(d) {
  const r = d.realized, p = d.practice, l = d.live;
  const lines = [`Realized: baskets ${signed(r.arb)} · fair value ${signed(r.conv)}`];
  if (p && p.error) lines.push(`Practice figures unavailable (${esc(p.error)})`);
  else if (p) {
    lines.push(`Round trips: uncontested ${signed(p.trips.uncontested)} · contested ${signed(p.trips.contested)}`);
    lines.push(`Locked in baskets: uncontested ${signed(p.locked.uncontested)} · contested `
      + signed(p.locked.contested));
    lines.push(p.checked ? `Contested fills: ${p.contested} of ${p.checked} `
      + `(${Math.round(p.contested / p.checked * 100)}%); practice profit on those is optimistic`
      : "Contested fills: none checked yet");
    lines.push(`<strong>Uncontested simulated P&amp;L: <span class="${tone(p.uncontested_pnl)}">`
      + `${signed(p.uncontested_pnl)}</span></strong> (what the live10 gate reads)`);
  }
  if (l && l.error) lines.push(`Live profit unavailable (${esc(l.error)})`);
  else if (l) lines.push(`<strong>Live P&amp;L as the gates count it: <span class="${tone(l.pnl)}">`
    + `${signed(l.pnl)}</span></strong>`);
  return lines.map((x) => `<p>${x}</p>`).join("");
}

function renderResults(d) {
  $("#days-legend").innerHTML = ["arb", "conv"].map((k) =>
    `<span><span class="swatch s-${k}"></span>${LABELS[k]}</span>`).join("");
  dayChart($("#days-chart"), d.days);
  $("#days-table").innerHTML = table(DAY_COLS, d.days.slice().reverse(), "No realized profit yet.");
  $("#totals").innerHTML = totals(d);
  const t = d.round_trips;
  $("#trip-stats").innerHTML = t.count ? `<p>${tripLine(t)}</p><p>Average win <span class="pos">`
    + `${signed(t.avg_win)}</span> · average loss <span class="neg">${signed(t.avg_loss)}</span> · ${t.wins} won, `
    + `${t.losses} lost, ${t.count - t.wins - t.losses} even</p>` : `<p class="empty">No fair-value round trip `
    + "closed yet.</p>";
  $("#trips").innerHTML = table(TRIP_COLS, t.list, "None yet.");
  $("#baskets").innerHTML = table(BASKET_COLS, d.baskets, "No basket held.");
}

const RENDER = {overview: renderOverview, trades: renderTrades, results: renderResults};

setInterval(() => {
  paintHeader();
  document.querySelectorAll("[data-ago]").forEach((el) => { el.textContent = ago(Number(el.dataset.ago)); });
}, 1000);

document.addEventListener("DOMContentLoaded", () => {
  document.querySelectorAll("[data-tab]").forEach((b) => b.addEventListener("click", () => showTab(b.dataset.tab)));
  document.querySelectorAll("[data-mode]").forEach((b) => b.addEventListener("click", () => setMode(b.dataset.mode)));
  document.querySelectorAll("[data-range]").forEach((b) => b.addEventListener("click", () => {
    S.range = b.dataset.range;
    document.querySelectorAll("[data-range]").forEach((x) => x.setAttribute("aria-pressed", String(x === b)));
    renderEquity();
  }));
  for (const [id, key] of [["#f-race", "race"], ["#f-strategy", "strategy"], ["#f-reason", "reason"],
    ["#f-from", "from"]]) {
    $(id).addEventListener("change", (e) => {
      S.filters[key] = e.target.value;
      if (S.data.trades) renderTrades(S.data.trades);
    });
  }
  poll();
});
```

- [ ] **Step 7: Write the demo**

Create `tests/dash_demo.py`:

```python
"""A made-up database for looking at the dashboard without the bot.

  .venv/Scripts/python tests/dash_demo.py [port]

builds one in a new temporary folder and serves it on http://localhost:<port> (default 8765) until Ctrl+C. Every
20 seconds it records a status, and every minute a small trade, so the page's live updates can be watched. It reads
no .env and never goes to the network. (Not a test module: pytest collects only test_*.py.)
"""
from __future__ import annotations

import json
import random
import sys
import tempfile
import threading
import time
from dataclasses import replace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from sigbot.config import load_settings  # noqa: E402
from sigbot.dash import server as dash_server  # noqa: E402
from sigbot.feed.store import FeedStore  # noqa: E402
from sigbot.ledger import Ledger  # noqa: E402
from sigbot.ledger_types import Fill  # noqa: E402
from sigbot.sig.models import Quote  # noqa: E402
from sigbot.store import Store  # noqa: E402

DAY = 86_400.0
RACES = ["S-TX", "S-NC", "G-AZ", "H-PA-07", "S-MI", "G-WI"]


def _trades(store: Store, led: Ledger, mode: str, t0: float, now: float, rnd: random.Random) -> None:
    n_trips = 14 if mode == "paper" else 5
    ts = t0 + 600
    for n in range(n_trips):
        race, ex = RACES[n % len(RACES)], f"{mode}-{n}"
        buy = round(rnd.uniform(0.35, 0.6), 3)
        led.apply(Fill(ts, mode, "conv", race, ex, "yes", "buy", 500, buy, "conv-entry", None, round(buy + 0.04, 3)))
        if mode == "paper" and n % 4 == 0:
            store.record_paper_check(ts + 15, ex, "yes", "buy", buy, True, ts)
        ts += (now - t0) / (n_trips * 2.5)
        if n < n_trips - 2:  # the last two stay open
            reason = rnd.choice(["conv-exit", "conv-exit", "conv-exit", "conv-stop", "conv-time"])
            out = buy + {"conv-exit": 0.04, "conv-stop": -0.03, "conv-time": 0.0}[reason]
            led.apply(Fill(ts, mode, "conv", race, ex, "yes", "sell", 500, round(out, 3), reason))
            ts += (now - t0) / (n_trips * 5)
        else:
            store.record_sig_quotes(now - 30, [Quote(ex, "m", round(buy + 0.02, 3), round(buy + 0.04, 3), None)])
    for ex, px in ((f"{mode}-oh-d", 0.31), (f"{mode}-oh-r", 0.33), (f"{mode}-oh-i", 0.32)):
        led.apply(Fill(now - 5 * 3600, mode, "arb", "S-OH", ex, "no", "buy", 400, px, "arb-entry"))


def build(folder: Path, now: float) -> None:
    """Practice over 3 days and live over the last day: trades, baskets, snapshots, events, a status and a feed."""
    rnd = random.Random(7)
    store = Store(folder / "sigbot.db")
    for mode, start, days in (("paper", 100_000.0, 3), ("live", 99_500.0, 1)):
        led = Ledger(store, mode, start)
        t0 = now - days * DAY
        _trades(store, led, mode, t0, now, rnd)
        end = led.cash + sum(h.cost for h in led.snapshot())
        steps = int((now - t0) / 300)
        for i in range(steps):  # the 5-minute snapshots, drifting from the start to about where the trades ended
            value = start + (end - start) * i / steps + rnd.gauss(0, 12)
            store.record_equity(t0 + i * 300, mode, value, 0.0)
        store.set_kv(f"{mode}:day_start_equity", repr(end - 120))
    store.record_event(now - 3 * 3600, "warning", "cycle-error", "Kalshi slow to answer: fair values kept")
    store.record_event(now - 40 * 60, "warning", "order-problem", "an order expired unfilled")
    store.set_kv("status:live", json.dumps({"ts": now - 9, "stage": "live10", "loss_stopped": False}))
    store.set_kv("stage:entered:live10", repr(now - DAY))
    store.set_kv("smart_score", json.dumps([{"marketType": "global", "smartScoreDecayed": 0.71, "rank": 312,
                                             "totalTraders": 4120, "isElite": False}]))
    feed = FeedStore(folder / "feed.db")
    with feed.db:
        feed.db.executemany("INSERT INTO feed_minutes (minute) VALUES (?)", [(now - 60 * k,) for k in range(2, 60)])


def _keep_moving(folder: Path, stop: threading.Event) -> None:
    store = Store(folder / "sigbot.db")
    led = Ledger(store, "live", 0.0)
    held = False
    while not stop.wait(20):
        now = time.time()
        store.set_kv("status:live", json.dumps({"ts": now, "stage": "live10", "loss_stopped": False}))
        if int(now) % 60 < 20:
            px = round(random.uniform(0.45, 0.55), 3)
            led.apply(Fill(now, "live", "conv", "S-NV", "live-nv", "yes", "sell" if held else "buy", 100, px,
                           "conv-exit" if held else "conv-entry"))
            held = not held


def main() -> None:
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8765
    folder = Path(tempfile.mkdtemp(prefix="sigbot-dash-demo-"))
    build(folder, time.time())
    cfg = replace(load_settings({"SIG_API_KEY": "demo", "TOURNAMENT_SLUG": "demo", "STAGE": "live10"}),
                  db_path=folder / "sigbot.db", feed_db_path=folder / "feed.db", kill_file=folder / "KILL",
                  dash_port=port)
    server = dash_server.make_server(cfg)
    stop = threading.Event()
    threading.Thread(target=_keep_moving, args=(folder, stop), daemon=True).start()
    print(f"Demo dashboard on http://localhost:{port} (made-up data in {folder}). Ctrl+C to stop.", flush=True)
    try:
        dash_server.serve(server, stop)
    except KeyboardInterrupt:
        stop.set()


if __name__ == "__main__":
    main()
```

- [ ] **Step 8: Check the JavaScript parses and the colours pass**

Run: `node --check src/sigbot/dash/static/app.js`
Expected: no output, exit 0.

Load the dataviz skill for its base directory, then run its validator on the two series colours in each mode:
`node <dataviz>/scripts/validate_palette.js "#2a78d6,#eb6834" --mode light` and
`node <dataviz>/scripts/validate_palette.js "#3987e5,#d95926" --mode dark`
Expected: no FAIL (these are slots 1-2 of the skill's validated reference palette). A contrast WARN is answered by
the legend and the "Numbers" tables. If either FAILs, ledger it and use the next passing slot.

- [ ] **Step 9: Run the page tests and the suite**

Run: `.venv/Scripts/python -m pytest tests/test_dash_page.py -q` → 4 passed.
Run: `.venv/Scripts/python -m pytest -q` → all pass.

- [ ] **Step 10: Look at it**

Add to `.git/info/exclude` the line `.claude/launch.json` (never committed), and create `.claude/launch.json`:

```json
{
  "version": "0.0.1",
  "configurations": [
    {"name": "dash-demo", "runtimeExecutable": ".venv/Scripts/python.exe", "runtimeArgs": ["tests/dash_demo.py", "8765"], "port": 8765}
  ]
}
```

Start it with the browser pane (`preview_start` name `dash-demo`), then check, in light and in dark
(`resize_window` colorScheme):
- The header shows `running · last cycle … ago`, `stage live10`, `feed recording`; the switch opens on Live.
- Overview: five tiles; the account chart with its dashed start line, a crosshair and tooltip on hover, the 1 day /
  7 days / All buttons; positions (a basket row and two fair-value rows); 10 latest trades; strategy bars; health
  with two warnings and the live40 gate (gap study "?").
- Trades: filters change the list and the count; Practice shows "· contested" on some trades.
- Results: the per-day bars by strategy with a legend and tooltips; totals; round trips; baskets.
- Within about a minute a new S-NV trade appears without reloading.
- `read_console_messages` with `onlyErrors`: none.
Stop the preview when done. Anything wrong: fix it, rerun steps 8-9.

- [ ] **Step 11: Commit**

```bash
git add src/sigbot/dash/static pyproject.toml tests/dash_demo.py tests/test_dash_page.py
git commit -m "feat: the dashboard page - overview, trades and results, updating itself; a demo database"
```

---

### Task 6: Deploy and docs

**Files:**
- Create: `deploy/sigbot-dash.service`
- Modify: `deploy/install.sh`, `tests/test_deploy.py`, `README.md`, `.env.example`

**Interfaces:**
- Consumes: `sigbot dash` (Task 4); exit code 2 for a configuration error.
- Produces: the `sigbot-dash` unit, installed, enabled and (re)started by `install.sh` with the other two.

- [ ] **Step 1: Write the failing deploy tests**

Replace the two tests in `tests/test_deploy.py` with:

```python
def test_the_feed_and_dashboard_services_are_hardened_like_the_bot():
    bot = (DEPLOY / "sigbot.service").read_text()
    feed = (DEPLOY / "sigbot-feed.service").read_text()
    dash = (DEPLOY / "sigbot-dash.service").read_text()
    for line in ("User=sigbot", "WorkingDirectory=/opt/sigbot", "Restart=always", "RestartPreventExitStatus=2",
                 "NoNewPrivileges=true", "ProtectSystem=strict", "ProtectHome=true",
                 "ReadWritePaths=/opt/sigbot/data", "UMask=0077"):
        assert line in bot and line in feed and line in dash, line
    assert "ExecStart=/opt/sigbot/.venv/bin/sigbot feed\n" in feed and "MemoryMax=300M" in feed
    assert "ExecStart=/opt/sigbot/.venv/bin/sigbot dash\n" in dash
    for line in ("MemoryMax=150M", "CPUQuota=25%", "IPAddressDeny=any", "IPAddressAllow=localhost"):
        assert line in dash, line


def test_the_install_handles_all_three_services():
    script = (DEPLOY / "install.sh").read_text()
    assert 'UNITS="sigbot sigbot-feed sigbot-dash"' in script
    assert "cp deploy/sigbot.service deploy/sigbot-feed.service deploy/sigbot-dash.service /etc/systemd/system/" in script
    assert "[ ! -f deploy/sigbot-dash.service ]" in script
    assert "systemctl start sigbot sigbot-feed sigbot-dash" in script
```

- [ ] **Step 2: Run them to see them fail**

Run: `.venv/Scripts/python -m pytest tests/test_deploy.py -q`
Expected: FAIL — `FileNotFoundError: …deploy/sigbot-dash.service`.

- [ ] **Step 3: Write the unit**

Create `deploy/sigbot-dash.service`:

```ini
[Unit]
Description=sigbot dashboard - a private page on 127.0.0.1 (view only, never trades)
After=network.target

[Service]
Type=simple
User=sigbot
WorkingDirectory=/opt/sigbot
ExecStart=/opt/sigbot/.venv/bin/sigbot dash
Restart=always
RestartSec=30
# Exit code 2 is a configuration error (DASH_PORT): restarting cannot fix it, so stay stopped
RestartPreventExitStatus=2
Environment=PYTHONUNBUFFERED=1
# A page must never starve the trader on a small server
MemoryMax=150M
CPUQuota=25%
# It answers the owner's SSH tunnel on this machine and needs nothing else: no internet, even by mistake
IPAddressDeny=any
IPAddressAllow=localhost
# Reads the bot's records (SQLite may add its -wal/-shm files in data/); the same sandbox as the other units
NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=strict
ProtectHome=true
ReadWritePaths=/opt/sigbot/data
UMask=0077

[Install]
WantedBy=multi-user.target
```

- [ ] **Step 4: Install it with the others**

In `deploy/install.sh`:
- line 4: `# Two services: sigbot (the trader) and sigbot-feed (the realtime feed recorder; it never trades).` →
  `# Three services: sigbot (the trader), sigbot-feed (the realtime feed recorder) and sigbot-dash (the dashboard,
  # a private page on 127.0.0.1); the last two never trade.`
- the folder check: `if [ ! -f pyproject.toml ] || [ ! -f deploy/sigbot.service ] || [ ! -f deploy/sigbot-feed.service ]; then`
  → `if [ ! -f pyproject.toml ] || [ ! -f deploy/sigbot.service ] || [ ! -f deploy/sigbot-feed.service ] || [ ! -f deploy/sigbot-dash.service ]; then`
- `UNITS="sigbot sigbot-feed"` → `UNITS="sigbot sigbot-feed sigbot-dash"`
- `cp deploy/sigbot.service deploy/sigbot-feed.service /etc/systemd/system/` →
  `cp deploy/sigbot.service deploy/sigbot-feed.service deploy/sigbot-dash.service /etc/systemd/system/`
- `echo "from /opt/sigbot, then: systemctl start sigbot sigbot-feed"` →
  `echo "from /opt/sigbot, then: systemctl start sigbot sigbot-feed sigbot-dash"`

(The per-unit loop already needs only `.env` for any unit but `sigbot`: the dashboard needs nothing more.)

Run: `.venv/Scripts/python -m pytest tests/test_deploy.py -q` → 2 passed.
Run: `bash -n deploy/install.sh` → no output.

- [ ] **Step 5: Document it**

In `.env.example`, append:

```
# Dashboard (the sigbot-dash service; a private page on 127.0.0.1):
# DASH_PORT=8080             # its port on the server (1024-65535)
```

In `README.md`:
1. In "Run it on your PC", after the `feed-report` line, add:
   `.venv/Scripts/sigbot dash         # the dashboard on http://localhost:8080 (Ctrl+C to stop)`
2. Step 6: `systemctl start sigbot sigbot-feed && journalctl -u sigbot -f` →
   `systemctl start sigbot sigbot-feed sigbot-dash && journalctl -u sigbot -f`
3. Step 7: replace `The install stops both services (the bot and the feed recorder, see
   [Realtime feed](#realtime-feed-recording-only)), replaces the code and starts them again;` with `The install
   stops all three services (the bot, the feed recorder and the dashboard, see
   [Realtime feed](#realtime-feed-recording-only) and [Dashboard](#dashboard-view-only)), replaces the code and
   starts them again;`, `If the install stops with an error, both stay stopped` with `If the install stops with an
   error, all three stay stopped`, and `` `systemctl start sigbot sigbot-feed`). `` with
   `` `systemctl start sigbot sigbot-feed sigbot-dash`). ``
4. "Day to day": after the `feed-report` line add
   `systemctl status sigbot-dash --no-pager    # the dashboard running?`
5. Add this section before `## Telegram (alerts + remote control)`:

````markdown
## Dashboard (view only)

A third service, `sigbot-dash`, serves a private page with what the bot is doing: its state, account value,
positions, trades and results, for practice and live separately. While the page is open it updates itself within
about 2 seconds of anything the bot records. It only reads the bot's records: it cannot change, slow or stop the
trader, and it makes no API calls.

It listens on the server itself only (127.0.0.1:8080), so nothing is open to the internet. To look at it from your
PC, open a tunnel in a terminal and leave that window open while you use the page:

```bash
ssh -N -L 8080:127.0.0.1:8080 root@SERVER
```

then open http://localhost:8080 in your browser. Ctrl+C in the terminal closes the tunnel. If port 8080 is taken on
your PC, change the first number (`-L 8081:127.0.0.1:8080`, then http://localhost:8081).

- To see it on your PC without the bot: `.venv/Scripts/python tests/dash_demo.py`, then http://localhost:8765
  (made-up records).
- `DASH_PORT` changes the server's port (1024–65535). The dashboard checks it when it starts, so it never stops the
  bot; a bad value stops the dashboard (exit code 2).
- To do without it: `systemctl disable --now sigbot-dash`. The bot runs the same without it.
````

- [ ] **Step 6: Run the suite**

Run: `.venv/Scripts/python -m pytest -q`
Expected: all pass.

- [ ] **Step 7: Commit**

```bash
git add deploy/sigbot-dash.service deploy/install.sh tests/test_deploy.py README.md .env.example
git commit -m "feat: sigbot-dash service (local only, no internet, capped); install and README"
```

---

## After the plan (not tasks)

- Deploy as for Plan 2b: pack, `scp`, `install.sh` (it restarts all three services; in practice mode that is
  harmless). Then `journalctl -u sigbot-dash -n 20 --no-pager` shows `Dashboard on http://127.0.0.1:8080`, and the
  owner opens the tunnel from the PC.
- Plan 3 may switch the held positions' prices to the feed's, and add election-night views.
