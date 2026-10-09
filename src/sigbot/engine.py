"""One trading cycle every SIG_POLL_S seconds:

  1. bulk SIG prices (1 read per 100 exchanges); Kalshi + Polymarket every REF_POLL_S (their budget, not ours);
     the market list every CATALOG_REFRESH_S (new markets appear, settled ones pay out)
  2. fair values for every mapped race
  3. intents: exits first (they may always read a book), then basket entries, then fair-value entries
     (best first); entries read books only for candidates that pass a top-of-book screen, at most
     MAX_BOOKS_PER_TICK a cycle
  4. risk limits → executor (paper or live) → ledger → Telegram

The daily loss stop compares mid-marked equity with the baseline taken at 00:00 UTC, which is
saved in the store so a restart cannot reset it. The daily summary also records the platform's
own Smart Score for this account.
"""
from __future__ import annotations

import json
import logging
import math
import threading
import time
from datetime import datetime, timezone
from typing import Callable, Dict, List, Mapping, Optional, Sequence

import httpx

from .catalog import Catalog
from .config import Settings
from .fair import FairValue, fair_value
from .ledger import Ledger
from .ledger_types import Fill, Intent
from .notify import Control, Telegram
from .refs.mapping import MapRow
from .risk import RiskManager, RiskState
from .sig.client import SigError
from .sig.models import Book, Quote
from .store import Store
from .strategies import arb, convergence as conv

log = logging.getLogger(__name__)
EQUITY_EVERY = 300.0
FAIR_LOG_EVERY = 300.0


def utc_day(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%d")


class Engine:
    def __init__(self, cfg: Settings, api, catalog: Catalog, mapping: Mapping[str, Sequence[MapRow]], kalshi, poly,
                 store: Store, ledger: Ledger, executor, telegram: Telegram, control: Control,
                 clock: Callable[[], float] = time.time):
        self.cfg, self.api = cfg, api
        self.all_mapping = {race: list(rows) for race, rows in mapping.items()}
        self.kalshi, self.poly = kalshi, poly
        self.store, self.ledger, self.executor = store, ledger, executor
        self.telegram, self.control, self.clock = telegram, control, clock
        self.risk = RiskManager(cfg, ledger, {})
        self._use_catalog(catalog)
        self.quotes: Dict[str, Quote] = {}
        self.ref: Dict[str, object] = {}
        self.fair: Dict[str, FairValue] = {}
        self.books: Dict[str, Book] = {}
        self._book_budget = 0
        self._next_ref = -math.inf
        self._next_equity = -math.inf
        self._next_fair_log = -math.inf
        self._next_catalog: Optional[float] = None  # the catalog was built just before start-up
        self._last_fair_at: Optional[float] = None
        self.day: Optional[str] = store.get_kv(f"{ledger.mode}:day")  # per mode: a paper baseline must not carry into live
        saved = store.get_kv(f"{ledger.mode}:day_start_equity")
        self.day_start_equity: Optional[float] = float(saved) if saved else None
        self.last_tick: Optional[float] = None

    def _use_catalog(self, catalog: Catalog) -> None:
        self.catalog = catalog
        self.mapping = {race: rows for race, rows in self.all_mapping.items() if race in catalog.races}
        self.risk.party_of = catalog.party_of_exchange()
        reads = (60 / self.cfg.sig_poll_s) * (math.ceil(len(catalog.by_exchange) / 100) + self.cfg.max_books_per_tick)
        if reads > self.cfg.read_budget:
            log.warning("up to %.0f reads/min planned vs READ_BUDGET %d: raise SIG_POLL_S", reads,
                        self.cfg.read_budget)

    # ---- data ----

    def _refresh_refs(self, now: float) -> None:
        rows = [r for rs in self.mapping.values() for r in rs if r.status != "off"]
        try:
            fresh = {**self.kalshi.quotes(r.kalshi for r in rows), **self.poly.quotes(r.poly for r in rows)}
        except Exception as e:  # an outage or a malformed payload: keep the last quotes, keep running
            log.warning("reference prices failed: %s: %s", type(e).__name__, e)
            self.telegram.alert("ref-error", f"Reference prices failed (keeping the last ones): {type(e).__name__}")
            return
        self.ref.update(fresh)
        self.store.record_ref_quotes(fresh.values())
        self._next_ref = now + self.cfg.ref_poll_s

    def _refresh_catalog(self, now: float) -> None:
        """Re-read the market list: pay out holdings in settled markets, pick up new ones."""
        try:
            catalog = Catalog.build(self.api.markets(status="any"))
        except (SigError, httpx.HTTPError) as e:
            log.warning("market list refresh failed: %s", e)
            return
        for h in self.ledger.snapshot():
            m = catalog.market_of_exchange.get(h.exchange_id)
            if m is None or m.status != "settled":
                continue
            outcome = (m.settled_with or "").upper()
            if outcome in ("YES", "NO"):
                payout = 1.0 if outcome == h.side.upper() else 0.0
            elif outcome == "REFUND":
                payout = h.avg
            else:
                log.warning("%s settled with %r: holding left as is", m.title, m.settled_with)
                continue
            realized = self.ledger.settle(h, payout, now, outcome)
            self.telegram.send(f"Settled {outcome}: {h.race} {h.side.upper()} x{h.qty:.0f} paid {payout:.2f} "
                               f"({realized:+,.0f})")
        self._use_catalog(catalog)

    def _fair_values(self, now: float) -> Dict[str, FairValue]:
        out = {}
        for race, rows in self.mapping.items():
            fv = fair_value(race, rows, self.ref, now, self.cfg)  # type: ignore[arg-type]
            if fv is not None:
                out[race] = fv
        if now >= self._next_fair_log:
            self.store.record_fair(now, out.values())
            self._next_fair_log = now + FAIR_LOG_EVERY
        if out or not self.mapping:
            self._last_fair_at = now
        elif self._last_fair_at is not None and now - self._last_fair_at >= self.cfg.fair_outage_alert_s:
            self.telegram.alert("fair-outage", f"No fair value for {(now - self._last_fair_at) / 60:.0f} min: "
                                               "reference prices stale or the mapping is broken. Only price stops "
                                               "protect open positions.", every=3600)
        return out

    def _book(self, exchange_id: str, force: bool = False) -> Optional[Book]:
        """Read a book once per cycle. Entries stop at the budget; exits (`force`) never do."""
        if exchange_id not in self.books:
            if self._book_budget <= 0 and not force:
                return None
            self._book_budget -= 1
            self.books[exchange_id] = self.api.book(exchange_id)
        return self.books[exchange_id]

    def _books_for(self, exchange_ids: Sequence[str], force: bool = False) -> Optional[Dict[str, Book]]:
        missing = [e for e in exchange_ids if e not in self.books]
        if len(missing) > self._book_budget and not force:
            return None
        return {e: self._book(e, force) for e in exchange_ids}  # type: ignore[misc]

    # ---- intents ----

    def _exits(self, now: float, claimed: set) -> List[Intent]:
        out: List[Intent] = []
        for h in self.ledger.of("conv"):
            fv = self.fair.get(h.race)
            leg = self.catalog.by_exchange.get(h.exchange_id)
            p = fv.probs.get(leg.party) if fv and leg else None
            fair_side = None if p is None else (p if h.side == "yes" else 1 - p)
            unc = fv.uncertainty if fv else 0.0
            i = conv.exit_intent(h, fair_side, unc, self.quotes.get(h.exchange_id), self.cfg, now)
            if i and self._book(h.exchange_id, force=True):
                out.append(i)
        cap = self.cfg.deploy_cap * self.cfg.arb_cap_frac
        capital_bound = self.ledger.cost(strategy="arb") >= self.cfg.arb_capital_bound_frac * cap
        for race_key in sorted({h.race for h in self.ledger.of("arb")}):
            race = self.catalog.races.get(race_key)
            held = arb.held_sets(race, self.ledger.of("arb", race_key)) if race else None
            if not held:
                continue
            # Selling a basket that is still a buy, then re-buying it, only loses the spread.
            still_a_buy = arb.screen_entry(race, self.quotes, self.cfg) is not None
            bar = arb.exit_bar(race, held[1], self.cfg, allow_early=capital_bound and not still_a_buy)
            if arb.screen_exit(race, self.quotes, bar):
                books = self._books_for([l.exchange_id for l in race.legs], force=True)
                intents = arb.size_exit(race, books, held[0], bar, self.cfg) if books else []
                if intents:
                    claimed.add(race_key)
                    out += intents
        return out

    def _arb_entries(self, claimed: set) -> List[Intent]:
        out: List[Intent] = []
        candidates = []
        for race in self.catalog.races.values():
            if race.key not in claimed and self.ledger.owner(race.key) in (None, "arb"):
                edge = arb.screen_entry(race, self.quotes, self.cfg)
                if edge is not None:
                    candidates.append((edge, race))
        for _, race in sorted(candidates, key=lambda c: -c[0]):
            books = self._books_for([l.exchange_id for l in race.legs])
            if books is None:
                break
            intents = arb.size_entry(race, books, self.cfg)
            if intents:
                claimed.add(race.key)
                out += intents
        return out

    def _conv_entries(self, claimed: set) -> List[Intent]:
        best = []
        for race_key, fv in self.fair.items():
            if race_key in claimed or self.ledger.owner(race_key) is not None:
                continue
            opps = conv.opportunities(self.catalog.races[race_key], fv, self.quotes, self.cfg)
            if opps:
                best.append(opps[0])
        out: List[Intent] = []
        for opp in sorted(best, key=lambda o: -o.ret):
            book = self._book(opp.exchange_id)
            if book is None:
                break
            i = conv.entry_intent(opp, book, self.cfg)
            if i:
                out.append(i)
        return out

    # ---- the cycle ----

    def equity(self, mark: str = "exit") -> float:
        return self.ledger.cash + self.ledger.value(self.quotes, mark)

    def tick(self) -> List[Fill]:
        now = self.clock()
        if self.control.take_cancel():
            getattr(self.executor, "cancel_all", lambda: None)()
        if self._next_catalog is None:
            self._next_catalog = now + self.cfg.catalog_refresh_s
        elif now >= self._next_catalog:
            self._refresh_catalog(now)
            self._next_catalog = now + self.cfg.catalog_refresh_s
        self.quotes = self.api.quotes(self.catalog.exchange_ids())
        self.store.record_sig_quotes(now, self.quotes.values())
        check = getattr(self.executor, "check_fills", None)
        if check:
            check(self.quotes, now)
        if now >= self._next_ref:
            self._refresh_refs(now)
        self.fair = self._fair_values(now)
        self.books, self._book_budget = {}, self.cfg.max_books_per_tick
        claimed: set = set()
        intents = self._exits(now, claimed) + self._arb_entries(claimed) + self._conv_entries(claimed)
        risk_equity = self.equity("mid")
        self._roll_day(now, risk_equity)
        state = RiskState(self.ledger.cash, risk_equity, self.day_start_equity or risk_equity,
                          self.control.paused or self.control.stopped)
        approved, notes = self.risk.approve(intents, state)
        fills = self.executor.execute(approved, self.books)
        self._report(now, fills, notes, risk_equity)
        self.last_tick = now
        return fills

    def _roll_day(self, now: float, equity: float) -> None:
        day = utc_day(now)
        if day == self.day and self.day_start_equity is not None:
            return
        if self.day is not None and self.day_start_equity is not None and day != self.day:
            self.telegram.send(f"Daily summary {self.day}: equity {equity:,.0f} "
                               f"({equity - self.day_start_equity:+,.0f} today)\n{self.status_text()}"
                               f"\n{self._smart_score_line()}")
        self.day, self.day_start_equity = day, equity
        self.store.set_kv(f"{self.ledger.mode}:day", day)
        self.store.set_kv(f"{self.ledger.mode}:day_start_equity", repr(equity))

    def _smart_score_line(self) -> str:
        try:
            rows = self.api.smart_score()
        except (SigError, httpx.HTTPError) as e:
            return f"Smart Score: unavailable ({e})"
        self.store.set_kv("smart_score", json.dumps(rows))
        if not rows:
            return "Smart Score: no snapshot yet"
        r = rows[0]
        return (f"Smart Score ({r.get('marketType')}): {r.get('smartScoreDecayed')} | rank {r.get('rank')}"
                f"/{r.get('totalTraders')} | elite: {r.get('isElite')} (cut {r.get('minimumEliteScore')})")

    def _report(self, now: float, fills: List[Fill], notes: List[str], equity: float) -> None:
        if fills:
            lines = [f"{f.race} {f.reason}: {f.action} {f.qty:.0f} {f.side.upper()} @ {f.price:.3f}" for f in fills]
            self.telegram.send(f"{self.executor.mode.upper()} fills\n" + "\n".join(lines))
        for n in notes:
            if "loss stop" in n:
                self.telegram.alert("loss-stop", f"Daily loss stop hit: equity {equity:,.0f} vs "
                                                 f"{self.day_start_equity:,.0f} at 00:00 UTC. Entries paused.")
            log.info("risk: %s", n)
        if now >= self._next_equity:
            self.store.record_equity(now, self.executor.mode, self.ledger.cash, self.equity() - self.ledger.cash)
            self._next_equity = now + EQUITY_EVERY

    def status_text(self) -> str:
        age = "never" if self.last_tick is None else f"{self.clock() - self.last_tick:.0f}s ago"
        flags = " | STOPPED" if self.control.stopped else " | PAUSED" if self.control.paused else ""
        return (f"{self.executor.mode.upper()} stage={self.cfg.stage}{flags}\n"
                f"equity {self.equity():,.0f} | cash {self.ledger.cash:,.0f} | at work {self.ledger.cost():,.0f}\n"
                f"net direction {self.ledger.net_direction(self.catalog.party_of_exchange()):+,.0f} | "
                f"positions {len(self.ledger.snapshot())} | fair values {len(self.fair)}/{len(self.mapping)} races\n"
                f"last cycle {age}")

    def run(self, stop: threading.Event, sleep: Callable[[float], None] = time.sleep) -> None:
        self.telegram.send(f"sigbot started\n{self.status_text()}")
        while not stop.is_set():
            started = time.monotonic()
            try:
                self.tick()
            except (SigError, httpx.HTTPError) as e:
                log.warning("cycle failed: %s", e)
                self.telegram.alert("cycle-error", f"Cycle failed (will retry): {e}")
            except Exception as e:  # never die silently: report, then let systemd restart us
                log.exception("unexpected error")
                self.telegram.send(f"sigbot crashed: {type(e).__name__}: {e}. systemd will restart it.")
                raise
            sleep(max(0.0, self.cfg.sig_poll_s - (time.monotonic() - started)))
        self.telegram.send("sigbot stopped")
