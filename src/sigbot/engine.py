"""One trading cycle every SIG_POLL_S seconds:

  1. bulk SIG prices (1 read per 100 exchanges); Kalshi + Polymarket every REF_POLL_S (their budget, not ours);
     the market list every CATALOG_REFRESH_S (new markets appear, settled ones pay out)
  2. fair values for every mapped race
  3. intents: exits first (they may always read a book), then basket entries, then favourites, then fair-value
     entries (best first). Only the strategies STRATEGIES lists open positions; exits and repairs run for every
     strategy that holds something. Entries read books only for candidates that pass a top-of-book screen and
     still have room under the risk limits, at most MAX_BOOKS_PER_TICK a cycle
  4. risk limits → executor (paper or live) → ledger → Telegram

The daily loss stop compares mid-marked equity with the baseline taken at 00:00 UTC, which is
saved in the store so a restart cannot reset it. The daily summary also records the platform's
own Smart Score for this account.

Live trading adds: at start-up, every resting order is cancelled and what the last run's orders filled
is booked; each cycle, late fills of expired orders are booked and races with an order still resting are
left alone; every RECONCILE_S the exchange's positions and balance are compared with the books (a
mismatch pauses entries); races where the owner holds a position by hand get no new entries; a basket
whose legs filled unevenly is repaired. Crashes, cycle failures, mismatches and unhedged baskets are
recorded as events: the stage gates read them.
"""
from __future__ import annotations

import json
import logging
import math
import threading
import time
from datetime import datetime, timezone
from typing import Callable, Dict, List, Mapping, Optional, Sequence, Set

import httpx

from .catalog import Catalog, Race
from .config import Settings
from .fair import FairValue, fair_value
from .ledger import Ledger, value_of
from .report import settlement_value
from .ledger_types import Fill, Holding, Intent
from .notify import Control, Telegram
from .refs.mapping import MapRow
from .risk import RiskManager, RiskState
from .sig.client import SigError
from .sig.models import Book, Quote
from .store import Store
from .strategies import arb, convergence as conv, favourites as fav

log = logging.getLogger(__name__)
EQUITY_EVERY = 300.0
FAIR_LOG_EVERY = 300.0
# a candidate whose books held nothing to buy is not read again for this long while its quotes stand (a stray
# small order at the top of a book must not take the cycle's reads every cycle: practice review 2026-10-15)
UNSIZABLE_S = 300.0
REF_RETRY_S = 60.0  # after a reference failure: a source stuck in its retries must not slow every cycle's exits
CATALOG_SUSPECT_MAX = 4  # a list missing known markets is refused this many refreshes in a row (~1 h), then accepted
RECONCILE_STALE_N = 5  # live: new entries wait while the positions have gone unread this many RECONCILE_S
BASKET_LEG_WINDOW_S = 3600.0  # a basket leg held at 0 counts as missing this long after the race's last basket fill


def utc_day(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%d")


class Engine:
    def __init__(self, cfg: Settings, api, catalog: Catalog, mapping: Mapping[str, Sequence[MapRow]], kalshi, poly,
                 store: Store, ledger: Ledger, executor, telegram: Telegram, control: Control,
                 clock: Callable[[], float] = time.time, reconciler=None):
        self.cfg, self.api = cfg, api
        self.reconciler = reconciler  # live only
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
        self._next_ref: Dict[str, float] = {}  # per reference source
        self._suspect_lists = 0  # market-list refreshes in a row that were missing known markets
        self._next_equity = -math.inf
        self._next_fair_log = -math.inf
        self._next_catalog: Optional[float] = None  # the catalog was built just before start-up
        self._last_fair_at: Optional[float] = None
        # per mode: a paper baseline must not carry into live
        self.day: Optional[str] = store.get_kv(f"{ledger.mode}:day")
        saved = store.get_kv(f"{ledger.mode}:day_start_equity")
        self.day_start_equity: Optional[float] = float(saved) if saved else None
        self.last_tick: Optional[float] = None
        self.loss_stopped = False  # as of the last cycle, for /status
        self._next_reconcile = -math.inf
        self._reconciled_at: Optional[float] = None  # live: the last time the positions were read and compared
        self._uneven_since: Dict[str, float] = {}  # basket race → when its legs were first seen uneven
        self._unhedged_reported: Set[str] = set()
        self._exiting: Set[str] = set()  # basket races whose exit filled (partly): the rest is sold, not bought back
        self._stop_watch: Dict[tuple, float] = {}  # conv holding → since when its exit price is under the stop
        self._blocked: Set[str] = set()  # races where the owner holds a position: no new entries
        self._unsizable: Dict[str, tuple] = {}  # race -> (the quotes it was read at, until when it is skipped)
        self._fav_fair_saved: Optional[Dict[str, float]] = None  # what _save_fav_fair last wrote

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
        """Each source on its own schedule: one source's outage must neither throw away nor slow down the other."""
        rows = [r for rs in self.mapping.values() for r in rs if r.status != "off"]
        for name, client, keys in (("Kalshi", self.kalshi, [r.kalshi for r in rows]),
                                   ("Polymarket", self.poly, [r.poly for r in rows])):
            if now < self._next_ref.get(name, -math.inf):
                continue
            try:
                fresh = client.quotes(keys)
            except Exception as e:  # an outage or a malformed payload: keep the last quotes, keep running
                log.warning("%s prices failed: %s: %s", name, type(e).__name__, e)
                self.telegram.alert(f"ref-error-{name}", f"{name} prices failed (keeping the last ones): "
                                                         f"{type(e).__name__}")
                self._next_ref[name] = now + max(REF_RETRY_S, self.cfg.ref_poll_s)
                continue
            self.ref.update(fresh)
            self.store.record_ref_quotes(fresh.values())
            self._next_ref[name] = now + self.cfg.ref_poll_s

    def _refresh_catalog(self, now: float) -> None:
        """Re-read the market list: pay out holdings in settled markets, pick up new ones. A list from which
        known markets (held, or in the current catalog) are simply absent is not trusted for up to
        CATALOG_SUSPECT_MAX refreshes in a row; markets that are present but settled or closed are fine."""
        try:
            catalog = Catalog.build(self.api.markets(status="any"))
        except Exception as e:  # an outage or a malformed payload: keep the current list
            log.warning("market list refresh failed: %s: %s", type(e).__name__, e)
            self.telegram.alert("catalog-error", f"Market list refresh failed (keeping the current one): "
                                                 f"{type(e).__name__}")
            return
        for h in self.ledger.snapshot():
            m = catalog.market_of_exchange.get(h.exchange_id)
            if m is None or m.status.lower() != "settled":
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
        known = {h.exchange_id for h in self.ledger.snapshot()} | set(self.catalog.by_exchange)
        missing = sorted(known - set(catalog.market_of_exchange))
        if missing:
            self._suspect_lists += 1
            shown = ", ".join(missing[:5]) + (" ..." if len(missing) > 5 else "")
            log.warning("market list missing %d known markets (%s), refresh %d", len(missing), shown,
                        self._suspect_lists)
            if self._suspect_lists < CATALOG_SUSPECT_MAX:
                self.telegram.alert("catalog-suspect", f"Market list looks incomplete ({len(missing)} known "
                                                       f"markets missing: {shown}): keeping the current one.",
                                    every=3600)
                return
            self.telegram.send(f"Market list still missing {len(missing)} known markets after "
                               f"{self._suspect_lists} refreshes: accepted. Held ones stay quoted (price stops).")
        self._suspect_lists = 0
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
        if out or not (self.catalog.races or self.ledger.of("conv")):  # nothing to value: no outage
            self._last_fair_at = now
        elif self._last_fair_at is None:
            self._last_fair_at = now  # the outage clock starts at the first cycle without one, start-up included
        elif now - self._last_fair_at >= self.cfg.fair_outage_alert_s:
            self.telegram.alert("fair-outage", f"No fair value for {(now - self._last_fair_at) / 60:.0f} min: "
                                               "reference prices stale or the mapping is broken. Only price stops "
                                               "protect open positions.", every=3600)
        return out

    def _book(self, exchange_id: str, force: bool = False) -> Optional[Book]:
        """Read a book once per cycle. Entries stop at the budget; exits (`force`) never do. A failed read skips
        only the order that needed it: it must never cost the cycle its other exits."""
        if exchange_id not in self.books:
            if self._book_budget <= 0 and not force:
                return None
            self._book_budget -= 1
            try:
                self.books[exchange_id] = self.api.book(exchange_id)
            except Exception as e:
                log.warning("book %s failed: %s: %s", exchange_id, type(e).__name__, e)
                self.telegram.alert("book-error", f"Order book read failed for {exchange_id}: {type(e).__name__}")
                return None
        return self.books[exchange_id]

    def _books_for(self, exchange_ids: Sequence[str], force: bool = False) -> Optional[Dict[str, Book]]:
        """Every leg's book, or None when over the budget or a read failed."""
        missing = [e for e in exchange_ids if e not in self.books]
        if len(missing) > self._book_budget and not force:
            return None
        books = {e: self._book(e, force) for e in exchange_ids}
        return None if any(b is None for b in books.values()) else books  # type: ignore[return-value]

    def _room_for(self, strategy: str, race: str, min_cost: float, exchange_id: Optional[str] = None,
                  side: Optional[str] = None) -> bool:
        """The risk limits could still approve an entry costing `min_cost` there. Asked before a candidate's books are
        read: a race already at its caps must not spend the cycle's reads (practice review 2026-10-15: G-RI and S-MT,
        both at their race cap, took all 6 reads in 10,449 of ~12,700 cycles)."""
        return self.risk.room(strategy, race, self.ledger.cash, exchange_id, side) >= min_cost - 1e-9

    # ---- intents ----

    def _below_stop_since(self, h: Holding, q: Optional[Quote], now: float) -> Optional[float]:
        x = q.exit_price(h.side) if q else None
        if x is None or x >= conv.price_stop_level(h, self.cfg):
            self._stop_watch.pop(h.key, None)
            return None
        return self._stop_watch.setdefault(h.key, now)

    def _side_fair(self, h: Holding) -> Optional[float]:
        """The fair value now of the side `h` holds (None without a fresh one)."""
        fv = self.fair.get(h.race)
        leg = self.catalog.by_exchange.get(h.exchange_id)
        p = fv.probs.get(leg.party) if fv and leg else None
        return None if p is None else (p if h.side == "yes" else 1 - p)

    def _exits(self, now: float, claimed: set) -> List[Intent]:
        """`claimed` comes in holding the races with an order still resting: nothing more is sent there."""
        out: List[Intent] = []
        convs = self.ledger.of("conv")
        for key in [k for k in self._stop_watch if k not in {h.key for h in convs}]:
            del self._stop_watch[key]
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
        # what baskets can reach: their cap, or less while other strategies' holdings use the rest of the deploy cap
        cap = min(self.cfg.arb_cap, self.cfg.deploy_cap - (self.ledger.cost() - self.ledger.cost(strategy="arb")))
        capital_bound = self.ledger.cost(strategy="arb") >= self.cfg.arb_capital_bound_frac * cap
        for race_key in sorted({h.race for h in self.ledger.of("arb")}):
            if race_key in claimed:
                continue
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

    def _basket_race(self, race: Race, holdings: List[Holding], now: float) -> Race:
        """The legs a held basket is made of. A leg the bot holds nothing on is part of it only within
        BASKET_LEG_WINDOW_S of the race's last basket fill (a leg an entry or exit left at 0); later it is a market
        listed after the basket was bought, which the basket does not need: it pays the same whoever wins."""
        held = {h.exchange_id for h in holdings}
        if all(l.exchange_id in held for l in race.legs):
            return race
        last = self.store.last_fill_ts(self.ledger.mode, "arb", race.key)
        if last is not None and now - last <= BASKET_LEG_WINDOW_S:
            return race
        return Race(race.key, tuple(l for l in race.legs if l.exchange_id in held))

    def _note_exits(self, fills: List[Fill]) -> None:
        self._exiting |= {f.race for f in fills if f.reason == "arb-exit"}

    def _repairs(self, now: float, claimed: set) -> List[Intent]:
        """Live baskets whose legs filled unevenly: completed within ARB_REPAIR_S if that stays near break-even,
        otherwise the excess is sold (and reported: an unhedged basket counts against the stage gates). A basket
        left uneven by its own exit finishes selling at once: buying the sold leg back would only pay the spread."""
        out: List[Intent] = []
        held_races = {h.race for h in self.ledger.of("arb")}
        self._exiting &= held_races
        for race_key in sorted(held_races):
            race = self.catalog.races.get(race_key)
            holdings = self.ledger.of("arb", race_key)
            race = self._basket_race(race, holdings, now) if race else None
            if race is None or not arb.uneven(race, holdings):
                self._uneven_since.pop(race_key, None)
                self._unhedged_reported.discard(race_key)
                self._exiting.discard(race_key)
                continue
            if race_key in claimed:  # an order there is still resting: judge the legs once it is accounted for
                continue
            exiting = race_key in self._exiting
            give_up = exiting or now - self._uneven_since.setdefault(race_key, now) >= self.cfg.arb_repair_s
            if give_up and not exiting and race_key not in self._unhedged_reported:
                self._unhedged_reported.add(race_key)
                legs = ", ".join(f"{h.exchange_id} x{h.qty:.0f}" for h in holdings)
                text = f"{race_key}: basket legs still uneven after {self.cfg.arb_repair_s:.0f} s ({legs}): " \
                       "selling the excess."
                self.store.record_event(now, "error", "unhedged-basket", text)
                self.telegram.send(text)
            books = self._books_for([l.exchange_id for l in race.legs], force=True)
            intents = arb.repair_intents(race, holdings, books, self.cfg, give_up) if books else []
            claimed.add(race_key)
            out += intents
        return out

    def _skip_unsizable(self, race: str, seen: tuple, now: float) -> bool:
        """The race's books were read at these same quotes lately and held nothing to buy."""
        memo = self._unsizable.get(race)
        return memo is not None and memo[0] == seen and now < memo[1]

    def _arb_entries(self, claimed: set, now: float) -> List[Intent]:
        if "arb" not in self.cfg.enabled:
            return []
        out: List[Intent] = []
        candidates = []
        for race in self.catalog.races.values():
            if (race.key not in claimed and race.key not in self._blocked
                    and self.ledger.owner(race.key) in (None, "arb")):
                edge = arb.screen_entry(race, self.quotes, self.cfg)
                if edge is not None and self._skip_unsizable(race.key, self._seen(race), now):
                    continue
                # the cheapest possible basket: MIN_ORDER_QTY sets at the top of the books (deeper sets cost more)
                if edge is not None and self._room_for("arb", race.key,
                                                       self.cfg.min_order_qty * (len(race.legs) - 1 - edge)):
                    candidates.append((edge, race))
        for _, race in sorted(candidates, key=lambda c: -c[0]):
            legs = [l.exchange_id for l in race.legs]
            if sum(e not in self.books for e in legs) > self._book_budget:
                if len(legs) <= self.cfg.max_books_per_tick:  # over the budget: keep the race for its basket
                    claimed.add(race.key)  # (a favourite there would lock the basket out until it settles)
                continue
            books = self._books_for(legs)
            if books is None:  # a failed read: try the next candidate
                continue
            intents = arb.size_entry(race, books, self.cfg)
            if intents:
                claimed.add(race.key)
                out += intents
            else:
                self._unsizable[race.key] = (self._seen(race), now + UNSIZABLE_S)
        return out

    def _seen(self, race) -> tuple:
        """The top-of-book bids a basket screen looked at."""
        return tuple(q.bid if q else None for q in (self.quotes.get(l.exchange_id) for l in race.legs))

    def _fav_entries(self, claimed: set, now: float) -> List[Intent]:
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
            if p and p.fair - p.price > fav.MAX_GAP:
                self.telegram.alert(f"fav-gap-{race_key}", f"{race_key}: the tournament sells {p.side.upper()} at "
                                    f"{p.price:.3f} against a fair value of {p.fair:.3f}: not bought. Check the "
                                    "race's rows in mapping.csv.", every=6 * 3600)
                continue
            if p and self._skip_unsizable(race_key, (p.exchange_id, p.side, p.price), now):
                continue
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
            else:
                self._unsizable[p.race] = ((p.exchange_id, p.side, p.price), now + UNSIZABLE_S)
        return out

    def _save_fav_fair(self) -> None:
        """The latest fair value of each favourite held, for the report's and the dashboard's "expected at
        settlement" (a favourite whose reference fell is held, so the fair value it was bought at goes stale)."""
        last = self._fav_fair_saved or {}
        fresh = {}
        for h in self.ledger.of("fav"):
            key, fair_now = f"{h.exchange_id}:{h.side}", self._side_fair(h)
            if fair_now is not None or key in last:  # without a fresh fair value the last one stands
                fresh[key] = round(fair_now if fair_now is not None else last[key], 4)
        if fresh != self._fav_fair_saved:
            self.store.set_kv(f"{self.ledger.mode}:fav_fair", json.dumps(fresh))
            self._fav_fair_saved = fresh

    def _conv_entries(self, claimed: set, now: float) -> List[Intent]:
        if "conv" not in self.cfg.enabled:
            return []
        cooldown = self.cfg.conv_stop_cooldown_h * 3600
        stopped = self.store.stopped_races(self.ledger.mode, now - cooldown) if cooldown > 0 else set()
        best = []
        for race_key, fv in self.fair.items():
            if (race_key in claimed or race_key in stopped or race_key in self._blocked
                    or self.ledger.owner(race_key) is not None):
                continue
            opps = conv.opportunities(self.catalog.races[race_key], fv, self.quotes, self.cfg)
            if opps and self._room_for("conv", race_key, self.cfg.min_order_qty * opps[0].price,
                                       opps[0].exchange_id, opps[0].side):
                best.append(opps[0])
        out: List[Intent] = []
        for opp in sorted(best, key=lambda o: -o.ret):
            book = self._book(opp.exchange_id)
            if book is None:  # over the budget or a failed read: try the next candidate
                continue
            i = conv.entry_intent(opp, book, self.cfg)
            if i:
                out.append(i)
        return out

    # ---- the cycle ----

    def _owner_exchanges(self) -> Set[str]:
        return self.reconciler.blocked_exchanges() if self.reconciler else set()

    def equity(self, mark: str = "exit") -> float:
        """Cash plus the bot's holdings, plus (live) the owner's own positions: the cash paid for them too."""
        owner = self.reconciler.external_holdings() if self.reconciler else []
        return self.ledger.cash + self.ledger.value(self.quotes, mark) + value_of(owner, self.quotes, mark)

    def _take_cancel(self) -> None:
        """/stop pulls resting orders. A cancel that fails keeps the request, so the next cycle tries again."""
        if not self.control.take_cancel():
            return
        cancel = getattr(self.executor, "cancel_all", None)
        if cancel is None:
            return
        try:
            cancel()
        except Exception as e:
            self.control.request_cancel()
            log.warning("cancel-all failed: %s: %s", type(e).__name__, e)
            self.telegram.alert("cancel-error", f"Pulling resting orders failed (will retry): {type(e).__name__}")

    def _reconcile(self, now: float, force: bool = False) -> List[Fill]:
        """Returns the late fills it found (fills the report showed late)."""
        if self.reconciler is None or (now < self._next_reconcile and not force):
            return []
        self._next_reconcile = now + self.cfg.reconcile_s
        closed = {ex for ex, m in self.catalog.market_of_exchange.items() if m.status.lower() not in ("open", "")}
        try:
            r = self.reconciler.run(now, closed)
        except (SigError, httpx.HTTPError) as e:  # e.g. 409 while a holding has no valuation: next time
            log.warning("reconciliation failed: %s", e)
            self.telegram.alert("reconcile-error", f"Positions could not be read (will retry): {e}", every=1800)
            return []
        self._reconciled_at = now
        for note in r.notes:
            self.telegram.send(note)
        if r.refresh_catalog:  # a held position vanished: if its market settled, the refresh pays it out
            self._refresh_catalog(now)
            self._next_catalog = now + self.cfg.catalog_refresh_s
        if r.mismatches:
            self.control.paused = True
            text = "\n".join(r.mismatches)
            self.store.record_event(now, "error", "reconcile-mismatch", text)
            self.telegram.send(f"Positions did not match the books:\n{text}")
        return r.fills

    def _unchecked(self, now: float) -> bool:
        """Live: the books have not been compared with the exchange since start-up, or not for RECONCILE_STALE_N
        periods. New entries wait: the owner's positions are unknown (their races are not blocked yet) and nothing
        the bot holds has been checked. Exits and repairs go on."""
        if self.reconciler is None:
            return False
        stale = self.cfg.reconcile_s * RECONCILE_STALE_N
        if self._reconciled_at is not None and now - self._reconciled_at <= stale:
            return False
        since = "since start-up" if self._reconciled_at is None else f"for {(now - self._reconciled_at) / 60:.0f} min"
        self.telegram.alert("reconcile-stale", f"Positions not read {since}: new entries paused until they can be. "
                                               "Exits go on.", every=1800)
        return True

    def _problems(self, now: float) -> None:
        problems = getattr(self.executor, "problems", None)
        if problems:
            text = "\n".join(problems)
            problems.clear()
            self.store.record_event(now, "warning", "order-problem", text)
            self.telegram.alert("order-problem", f"Order problems:\n{text}", every=300)  # each is in the log

    def tick(self) -> List[Fill]:
        now = self.clock()
        self._take_cancel()
        if self._next_catalog is None:
            self._next_catalog = now + self.cfg.catalog_refresh_s
        elif now >= self._next_catalog:
            self._refresh_catalog(now)
            self._next_catalog = now + self.cfg.catalog_refresh_s
        if not self.catalog.races:  # the tournament ended, or the market list changed shape: worth a look
            self.telegram.alert("catalog-empty", "The market list has no open races: nothing new can be bought. "
                                                 "Tournament over, or an API change? Run `sigbot check`.",
                                every=6 * 3600)
        # held markets are quoted even if they left the list; the owner's too (they count in equity)
        held = {h.exchange_id for h in self.ledger.snapshot()} | self._owner_exchanges()
        self.quotes = self.api.quotes(sorted(set(self.catalog.exchange_ids()) | held))
        self.store.record_sig_quotes(now, self.quotes.values())
        check = getattr(self.executor, "check_fills", None)
        if check:
            check(self.quotes, now)
        collect = getattr(self.executor, "collect", None)
        late = collect(now) if collect else []
        late += self._reconcile(now)
        self._note_exits(late)
        self._blocked = {self.catalog.by_exchange[ex].race for ex in self._owner_exchanges()
                         if ex in self.catalog.by_exchange}
        self._refresh_refs(now)  # each source when it is due
        self.fair = self._fair_values(now)
        self._save_fav_fair()
        self.books, self._book_budget = {}, self.cfg.max_books_per_tick
        claimed: set = set(getattr(self.executor, "busy_races", set)())
        intents = (self._exits(now, claimed) + self._repairs(now, claimed) + self._arb_entries(claimed, now)
                   + self._fav_entries(claimed, now) + self._conv_entries(claimed, now))
        risk_equity = self.equity("mid")
        self._roll_day(now, risk_equity)
        state = RiskState(self.ledger.cash, risk_equity, self.day_start_equity or risk_equity,
                          self.control.paused or self.control.stopped or self._unchecked(now))
        self.loss_stopped = self.risk.loss_stopped(state)
        approved, notes = self.risk.approve(intents, state)
        fills = self.executor.execute(approved, self.books)
        self._note_exits(fills)
        self._problems(now)
        self._report(now, late + fills, notes, risk_equity)
        self.last_tick = now
        self._save_status(now)
        return late + fills

    def _roll_day(self, now: float, equity: float) -> None:
        day = utc_day(now)
        if day == self.day and self.day_start_equity is not None:
            return
        last_day, last_start = self.day, self.day_start_equity
        # the new baseline is saved first: nothing in the summary below can leave the day un-rolled
        self.day, self.day_start_equity = day, equity
        self.store.set_kv(f"{self.ledger.mode}:day", day)
        self.store.set_kv(f"{self.ledger.mode}:day_start_equity", repr(equity))
        if last_day is not None and last_start is not None and day != last_day:
            self.telegram.send(f"Daily summary {last_day}: equity at mid {equity:,.0f} "
                               f"({equity - last_start:+,.0f} today)\n{self.status_text()}"
                               f"\n{self._smart_score_line(last_day)}")

    def _smart_score_line(self, day: str) -> str:
        """Never raises: an unexpected reply must not be able to stop the trading cycle. The score is kept as the
        latest and under the day being summarised, so its history survives."""
        try:
            rows = self.api.smart_score()
            if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
                raise ValueError(f"unexpected reply shape: {type(rows).__name__}")
            self.store.set_kv("smart_score", json.dumps(rows))
            self.store.set_kv(f"smart_score:{day}", json.dumps(rows))
            if not rows:
                return "Smart Score: no snapshot yet"
            r = rows[0]
            return (f"Smart Score ({r.get('marketType')}): {r.get('smartScoreDecayed')} | rank {r.get('rank')}"
                    f"/{r.get('totalTraders')} | elite: {r.get('isElite')} (cut {r.get('minimumEliteScore')})")
        except Exception as e:
            log.warning("smart score failed: %s: %s", type(e).__name__, e)
            return f"Smart Score: unavailable ({type(e).__name__})"

    def _report(self, now: float, fills: List[Fill], notes: List[str], equity: float) -> None:
        if fills:
            lines = [f"{f.race} {f.reason}: {f.action} {f.qty:.0f} {f.side.upper()} @ {f.price:.3f}" for f in fills]
            self.telegram.send(f"{self.executor.mode.upper()} fills\n" + "\n".join(lines))
        for n in notes:
            if "loss stop" in n:  # once per UTC day: the stop lasts until midnight anyway
                self.telegram.alert(f"loss-stop-{self.day}", f"Daily loss stop hit: equity {equity:,.0f} vs "
                                                             f"{self.day_start_equity:,.0f} at 00:00 UTC. "
                                                             "Entries paused.", every=86400)
            log.info("risk: %s", n)
        if now >= self._next_equity:
            self.store.record_equity(now, self.executor.mode, self.ledger.cash, self.equity() - self.ledger.cash)
            self._next_equity = now + EQUITY_EVERY

    def _save_status(self, now: float) -> None:
        """What the dashboard shows as the bot's state (Plan 2c): this cycle's time, the stage and the loss stop.
        Never raises: the dashboard must not be able to stop or fail a cycle."""
        try:
            self.store.set_kv(f"status:{self.executor.mode}",
                              json.dumps({"ts": now, "stage": self.cfg.stage, "loss_stopped": self.loss_stopped}))
        except Exception as e:  # noqa: BLE001 - logged; the next cycle tries again
            log.warning("status for the dashboard not saved: %s: %s", type(e).__name__, e)

    def status_text(self) -> str:
        age = "never" if self.last_tick is None else f"{self.clock() - self.last_tick:.0f}s ago"
        flags = " | STOPPED" if self.control.stopped else " | PAUSED" if self.control.paused else ""
        flags += (" | KILL" if self.cfg.kill_file.exists() else "") + (" | LOSS-STOPPED" if self.loss_stopped else "")
        if self.reconciler is not None:
            flags += f" | resting orders {len(getattr(self.executor, 'orders', {}))}"
            flags += f" | your positions {len(self._owner_exchanges())}"
        owner = self.reconciler.external_holdings() if self.reconciler else []
        settled = (self.ledger.cash + settlement_value(self.ledger.snapshot(), self.quotes, self._fav_fair_saved or {})
                   + value_of(owner, self.quotes))
        first = self.store.first_equity("live") if self.reconciler else None
        start = self.cfg.paper_start_cash if self.reconciler is None else first[2] if first else None
        since = f" ({settled - start:+,.0f} since start)" if start is not None else ""
        return (f"{self.executor.mode.upper()} stage={self.cfg.stage}{flags}\n"
                f"equity {self.equity():,.0f} at sell prices | cash {self.ledger.cash:,.0f} | at work "
                f"{self.ledger.cost():,.0f}\n"
                f"at settlement {settled:,.0f}{since}: baskets at their locked profit, favourites at their fair value\n"
                f"net direction {self.ledger.net_direction(self.catalog.party_of_exchange()):+,.0f} | "
                f"positions {len(self.ledger.snapshot())} | fair values {len(self.fair)}/{len(self.mapping)} races\n"
                f"last cycle {age}")

    def _start_live(self) -> None:
        """Live start-up: pull every resting order, book what the last run's orders filled, read the positions."""
        start = getattr(self.executor, "start", None)
        if start is None:
            return
        late = start()
        now = self.clock()
        late += self._reconcile(now, force=True)
        self._note_exits(late)
        if late:
            self._report(now, late, [], self.equity("mid"))

    def _crash(self, e: Exception) -> None:
        log.exception("unexpected error")
        self.store.record_event(self.clock(), "error", "crash", f"{type(e).__name__}: {e}")
        self.telegram.send(f"sigbot crashed: {type(e).__name__}: {e}. systemd will restart it.")

    def run(self, stop: threading.Event, sleep: Callable[[float], None] = time.sleep) -> None:
        try:
            self._start_live()
        except Exception as e:  # never die silently: report, then let systemd restart us
            self._crash(e)
            raise
        self.telegram.send(f"sigbot started\n{self.status_text()}")
        while not stop.is_set():
            started = time.monotonic()
            try:
                self.tick()
            except (SigError, httpx.HTTPError) as e:
                log.warning("cycle failed: %s", e)
                self.store.record_event(self.clock(), "warning", "cycle-error", str(e))
                self.telegram.alert("cycle-error", f"Cycle failed (will retry): {e}")
            except Exception as e:
                self._crash(e)
                raise
            sleep(max(0.0, self.cfg.sig_poll_s - (time.monotonic() - started)))
        self.telegram.send("sigbot stopped")
