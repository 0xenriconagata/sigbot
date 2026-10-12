"""Live trading: every RECONCILE_S the exchange's positions and balance are compared with the bot's books.

Per exchange, the exchange's signed position (YES +, NO -) should equal the bot's own net position plus the
owner's (`external`, saved in the store). Exchanges with a resting order, or an uncertain one not yet past its
expiry, are skipped until the executor has accounted for them; settled or closed markets are left to the
market-list refresh, which books the payout. Position reports can lag the fills for a moment, so a difference must
be seen twice in a row, unchanged, before anything is done about it:
  - an uncertain placement (live.py) whose exchange moved its way is resolved: up to its size is booked at its
    limit; one that left no trace is dropped;
  - a difference on an exchange where the bot held nothing is the owner trading by hand: it joins `external`,
    and the engine keeps out of that race from then on;
  - a bot position that vanished entirely most likely settled before the market list showed it: the engine
    re-reads the list (which books the payout), and only a later sighting counts as a mismatch;
  - any other difference is a real mismatch: the bot's books are set to what the exchange holds (a position on
    the opposite side goes to the owner's), new entries pause, and the owner is asked to look and /resume.
The first reconciliation of a live ledger takes every position the bot does not hold as the owner's.
Cash is then set to the exchange's balance, except while the balance already shows something the books are about
to book (a recent order's fills, a payout the market list has not shown yet): that would count it twice. An
uncertain order on a market that has closed is dropped: the settlement reaches the cash through the balance.
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set

from .ledger import Ledger
from .ledger_types import Fill, Holding
from .live import COLLECT_GRACE_S, LiveExecutor

log = logging.getLogger(__name__)
EXTERNAL_KEY = "live:external"
RECHECK_S = 600.0  # before a mismatch: the fills of orders that expired this recently are read again
PENDING_SYNC_S = 300.0  # an order placed this recently and not yet accounted for holds the cash sync


@dataclass
class ReconcileResult:
    mismatches: List[str] = field(default_factory=list)  # pause entries and alert
    notes: List[str] = field(default_factory=list)  # worth a message, nothing to fix
    cash_drift: float = 0.0
    refresh_catalog: bool = False  # a held position vanished or settled: re-read the market list (it pays out)
    fills: List[Fill] = field(default_factory=list)  # late fills found by reading recent orders' fills again


class Reconciler:
    def __init__(self, api, ledger: Ledger, executor: LiveExecutor):
        self.api, self.ledger, self.executor = api, ledger, executor
        self.store = ledger.store
        saved = self.store.get_kv(EXTERNAL_KEY)
        self.external: Optional[Dict[str, float]] = None if saved is None else json.loads(saved)
        self._vanished: Set[str] = set()  # exchanges whose position vanished once already (settled?)
        self._seen: Dict[str, float] = {}  # exchange → the difference found last time
        self._avg: Dict[str, float] = {}  # exchange → average cost, from the last positions read
        self._settled_asked: Set[str] = set()  # held exchanges reported settled, market list already re-read

    def blocked_exchanges(self) -> Set[str]:
        """Exchanges where the owner holds a position: the engine keeps out of their races."""
        return {ex for ex, q in (self.external or {}).items() if abs(q) >= 0.5}

    def external_holdings(self) -> List[Holding]:
        """The owner's positions, to value the whole account (cash includes what they cost)."""
        return [Holding("owner", "", ex, "yes" if q > 0 else "no", abs(q), abs(q) * self._avg.get(ex, 0.0))
                for ex, q in (self.external or {}).items() if abs(q) >= 0.5]

    def run(self, now: float, closed: Set[str] = frozenset()) -> ReconcileResult:
        """`closed`: exchanges whose market is no longer open in the bot's market list. Raises SigError when the
        positions cannot be read (the API answers 409 while a holding has no valuation): retried next time."""
        positions = self.api.positions()
        actual = {p.exchange_id: p.quantity for p in positions if not p.settled}
        skip = {p.exchange_id for p in positions if p.settled} | set(closed)
        avg_cost = {p.exchange_id: p.avg_cost for p in positions}
        self._avg = {ex: a for ex, a in avg_cost.items() if 0 < a < 1}
        bot = self.ledger.net_by_exchange()
        result = ReconcileResult()
        if self.external is None:  # the live ledger's first look: whatever the bot does not hold is the owner's
            self.external = {ex: q for ex, q in actual.items() if abs(q) >= 0.5 and abs(bot.get(ex, 0.0)) < 0.5}
            if self.external:
                result.notes.append(f"Your own positions on {len(self.external)} exchanges are left alone: "
                                    "the bot stays out of those races.")
        external = self.external
        for ex in [ex for ex in external if ex in skip]:  # settled: the position is gone
            del external[ex]
        settled_held = {p.exchange_id for p in positions if p.settled} & {ex for ex, q in bot.items() if abs(q) >= 0.5}
        if settled_held - self._settled_asked:  # paid out on the exchange, still held in the books
            result.refresh_catalog = True
        self._settled_asked = settled_held
        for o in [o for o in self.executor.uncertain()
                  if o.exchange_id in skip and now >= o.expires_at + COLLECT_GRACE_S]:
            self.executor.drop(o)  # nothing left to read there: whatever it did reaches the cash through the balance
            result.notes.append(f"{o.race}: an order whose outcome was unknown is on a market that has closed; "
                                "left to the settlement")
        busy = {o.exchange_id for o in self.executor.orders.values() if o.state == "open"}
        busy |= {o.exchange_id for o in self.executor.uncertain() if now < o.expires_at + COLLECT_GRACE_S}
        uncertain = {o.exchange_id for o in self.executor.uncertain()}
        for ex in sorted(set(actual) | set(bot) | set(external) | uncertain):
            if ex in skip or ex in busy:
                self._seen.pop(ex, None)
                continue
            diff = round(actual.get(ex, 0.0) - external.get(ex, 0.0) - bot.get(ex, 0.0), 6)
            pending = [o for o in self.executor.uncertain() if o.exchange_id == ex]
            if abs(diff) < 0.5 and not pending:
                self._seen.pop(ex, None)
                self._vanished.discard(ex)
                continue
            if self._seen.get(ex) != diff:  # first sighting: the reports may still be catching up
                self._seen[ex] = diff
                continue
            del self._seen[ex]
            self._settle(ex, diff, pending, actual.get(ex, 0.0), avg_cost.get(ex), bot, result, now)
        for ex in [ex for ex in self._seen
                   if ex not in actual and ex not in bot and ex not in external and ex not in uncertain]:
            del self._seen[ex]
        self.store.set_kv(EXTERNAL_KEY, json.dumps(external, sort_keys=True))
        recent = [o for o in self.executor.orders.values() if o.placed_at >= now - PENDING_SYNC_S]
        if recent or settled_held or result.refresh_catalog:
            log.info("cash sync waits: the balance may already show fills or a payout the books will book shortly")
            return result
        result.cash_drift = self.ledger.sync_cash(self.api.balance())
        if abs(result.cash_drift) >= 1:
            log.info("cash synced to the exchange balance (%+.2f)", result.cash_drift)
        return result

    def _settle(self, ex: str, diff: float, pending, actual: float, avg_cost: Optional[float],
                bot: Dict[str, float], result: ReconcileResult, now: float) -> None:
        held = [h for h in self.ledger.snapshot() if h.exchange_id == ex]
        source = held[0] if held else pending[0] if pending else None
        owner = (source.strategy, source.race) if source else None
        for o in pending:  # an uncertain placement explains a move its way, up to its size
            sign = (1 if o.side == "yes" else -1) * (1 if o.action == "buy" else -1)
            qty = min(o.qty, int(diff * sign)) if diff * sign >= 1 else 0
            if qty and o.action == "sell":
                h = self.ledger.holdings.get((o.strategy, o.race, o.exchange_id, o.side))
                qty = min(qty, int(h.qty) if h else 0)
            self.executor.resolve(o, qty, now)
            diff = round(diff - sign * qty, 6)
            if qty:
                result.notes.append(f"{o.race}: an order whose outcome was unknown went through ({o.action} "
                                    f"{qty} {o.side.upper()} on {ex}); booked at its limit {o.limit:.3f}")
        if abs(diff) < 0.5:
            return
        late = self.executor.recheck(ex, now - RECHECK_S)  # the fills report may have lagged when it was read
        if late:
            result.fills += late
            bot = self.ledger.net_by_exchange()
            diff = round(actual - (self.external or {}).get(ex, 0.0) - bot.get(ex, 0.0), 6)
            if abs(diff) < 0.5:
                return
        if abs(bot.get(ex, 0.0)) < 0.5 and not pending:  # the bot held nothing here: the owner traded by hand
            self.external[ex] = round(self.external.get(ex, 0.0) + diff, 6)  # type: ignore[index]
            result.notes.append(f"Exchange {ex}: you traded {diff:+.0f} by hand; the bot stays out of that race.")
            return
        if abs(actual) < 0.5 and not pending and ex not in self._vanished:
            self._vanished.add(ex)  # gone entirely: most likely settled; the market list decides first
            result.refresh_catalog = True
            return
        self._vanished.discard(ex)
        expected = round(actual - diff, 6)
        external = self.external if self.external is not None else {}
        self._correct(ex, round(actual - external.get(ex, 0.0), 6), avg_cost, now)
        result.mismatches.append(f"{owner[1] if owner else ex}: the exchange holds {actual:+.0f} on {ex}, the books "
                                 f"said {expected:+.0f}. Books corrected; new entries paused. Check, then /resume.")

    def _correct(self, ex: str, target: float, avg_cost: Optional[float], now: float) -> None:
        """Set the bot's position on `ex` to `target` (signed). Shares on the opposite side go to the owner's."""
        side = "yes" if target > 0 else "no"
        want = abs(target)
        price = avg_cost if avg_cost is not None and 0 < avg_cost < 1 else 0.5
        kept = False
        for h in [h for h in self.ledger.snapshot() if h.exchange_id == ex]:
            if h.side == side and not kept:
                kept = True
                if want > h.qty + 1e-9:
                    self._fill(h.strategy, h.race, ex, side, "buy", want - h.qty, price, now)
                elif want < h.qty - 1e-9:
                    self._fill(h.strategy, h.race, ex, side, "sell", h.qty - want, h.avg, now)
            else:
                self._fill(h.strategy, h.race, ex, h.side, "sell", h.qty, h.avg, now)
        if not kept and want >= 0.5:  # what is left is on a side the bot never chose: the owner's to decide
            self.external[ex] = round(self.external.get(ex, 0.0) + target, 6)  # type: ignore[index]

    def _fill(self, strategy: str, race: str, ex: str, side: str, action: str, qty: float, price: float,
              now: float) -> None:
        self.ledger.apply(Fill(now, self.ledger.mode, strategy, race, ex, side, action, qty, round(price, 6),
                               "reconcile"))
