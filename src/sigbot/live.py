"""Live trading: approved intents become real limit orders on the tournament's book.

Orders take what the book shows, like practice mode, and expire LIVE_ORDER_EXPIRY_S after placement, so
nothing rests for long. What an order fills at placement is booked at once from the reply. An order still
resting is kept (in the store, so a restart keeps it too) and its later fills are read once the exchange's
expiry sweep has closed it (`collect`). Until then its race is busy: the engine sends nothing else there, so an
exit can never oversell a position that a resting order is still changing.
A basket's legs go out as one multi-leg order (all placed or none). Each leg then fills on its own, so a basket
can come out uneven; the engine repairs that.
Every order is on record as `uncertain` before it is sent, and updated from the reply: a placement that failed in
a way that may still have traded (network, 5xx, unknown status after the client's retries), or a process that died
mid-request, leaves it `uncertain`, and its exchange stays busy until the reconciliation reads the position.
At most MAX_ORDERS_PER_TICK requests go out per cycle (the account allows 30 writes a minute). The engine lists
exits first, so they go first.
An order's fills are read from a reporting projection that can lag the engine: before the reconciliation calls a
difference a mismatch, it asks for the fills of recent orders on that exchange again (`recheck`).
"""
from __future__ import annotations

import logging
import math
import time
from dataclasses import replace
from typing import Callable, Dict, List, Mapping, Optional, Set

from .config import Settings
from .ledger import Ledger
from .ledger_types import Fill, Intent, LiveOrder
from .sig.api import OrderLeg
from .sig.client import SigError, new_idempotency_key
from .sig.models import TICK, Book, OrderFills, OrderResult, check_side
from .strategies.book import tick_down, tick_up

log = logging.getLogger(__name__)
COLLECT_GRACE_S = 10.0  # the exchange closes expired orders in a sweep that runs every few seconds


def placed_nothing(e: SigError) -> bool:
    """True when the API's answer says the order was not placed: a 429 (throttled before placing) or another 4xx
    (rejected). A 5xx, a lost connection or a request still in flight may have traded."""
    if e.code == "REQUEST_IN_FLIGHT":
        return False
    return e.status == 429 or 400 <= e.status < 500


class LiveExecutor:
    mode = "live"

    def __init__(self, api, ledger: Ledger, cfg: Settings, clock: Callable[[], float] = time.time,
                 new_key: Callable[[], str] = new_idempotency_key):
        self.api, self.ledger, self.cfg, self.clock, self.new_key = api, ledger, cfg, clock, new_key
        self.store = ledger.store
        self.orders: Dict[str, LiveOrder] = {o.key: o for o in self.store.pending_orders()}
        self.problems: List[str] = []  # for the engine to report

    # ---- what the engine must leave alone ----

    def busy_exchanges(self) -> Set[str]:
        return {o.exchange_id for o in self.orders.values()}

    def busy_races(self) -> Set[str]:
        return {o.race for o in self.orders.values()}

    def uncertain(self) -> List[LiveOrder]:
        return [o for o in self.orders.values() if o.state == "uncertain"]

    # ---- start-up and /stop ----

    def start(self) -> List[Fill]:
        """Pull everything resting (a crash may have left orders), then book what the last run's orders filled."""
        self.api.cancel_all()
        return self.collect(math.inf)

    def cancel_all(self) -> None:
        self.api.cancel_all()

    # ---- placing ----

    def _leg(self, i: Intent) -> Optional[OrderLeg]:
        """The order to send, or None when there is nothing sensible to send. Limits move to the tick in the safe
        direction (a buy never pays more, a sell never takes less than the intent allows)."""
        check_side(i.side, i.action)
        qty = int(i.qty)
        if i.action == "sell":  # never more than held: the exchange would turn the rest into a buy of the other side
            held = self.ledger.holdings.get((i.strategy, i.race, i.exchange_id, i.side))
            qty = min(qty, int(held.qty) if held else 0)
            limit = max(TICK, tick_up(i.limit))
            if limit > 1 - TICK + 1e-9:
                return None
        else:
            limit = min(1 - TICK, tick_down(i.limit))
            if limit < TICK - 1e-9:
                return None
        return OrderLeg(i.exchange_id, i.side, i.action, qty, round(limit, 3)) if qty >= 1 else None

    def execute(self, intents: List[Intent], books: Mapping[str, Book]) -> List[Fill]:
        """`books` is not needed: the exchange fills each order against its own book."""
        groups: Dict[str, List[Intent]] = {}
        for n, i in enumerate(intents):
            groups.setdefault(i.group or f"single:{n}", []).append(i)
        fills: List[Fill] = []
        sent = 0
        for group in groups.values():
            if sent >= self.cfg.max_orders_per_tick:
                log.info("order cap reached: %d intent groups wait for the next cycle", len(groups) - sent)
                break
            legs = [self._leg(i) for i in group]
            if any(leg is None for leg in legs):
                continue
            sent += 1
            fills += self._place(group, legs)  # type: ignore[arg-type]
        return fills

    def _place(self, group: List[Intent], legs: List[OrderLeg]) -> List[Fill]:
        now = self.clock()
        key = self.new_key()
        expires = now + self.cfg.live_order_expiry_s
        sized = [replace(i, qty=leg.qty, limit=leg.price) for i, leg in zip(group, legs)]
        records = [LiveOrder.of(i, f"{key}#{n}", None, now, expires, state="uncertain") for n, i in enumerate(sized)]
        for o in records:  # on record before it is sent: a process that dies mid-request still leaves a trace
            self._keep(o)
        try:
            if len(legs) == 1:
                results = [self.api.place_order(legs[0], key, expires)]
            else:
                results = self.api.place_multi_leg(legs, key, expires)
        except ValueError as e:  # refused before sending: a bug to report, not a reason to stop trading
            for o in records:
                self._done(o)
            self._problem(f"{group[0].race} {group[0].reason} not sent: {e}")
            return []
        except SigError as e:
            if placed_nothing(e):
                for o in records:
                    self._done(o)
                self._problem(f"{group[0].race} {group[0].reason} rejected: {e.code} {e.message}")
            else:
                self._problem(f"{group[0].race} {group[0].reason}: placement outcome unknown ({e.code}); "
                              "the next reconciliation decides")
            return []
        fills: List[Fill] = []
        for o, i, r in zip(records, sized, results):
            fills += self._book(o, i, r, now)
        return fills

    def _book(self, o: LiveOrder, i: Intent, r: OrderResult, now: float) -> List[Fill]:
        """Book what the reply says traded, then settle the order's record: open (collect its later fills),
        uncertain (leave it to the reconciliation), or done."""
        o.order_id = r.order_id
        if (r.action or i.action) != i.action or (r.side or i.side) != i.side:
            # A sell the exchange canonicalized into the complement buy: it held less than the ledger says. The
            # reconciliation reads the position and fixes the books; until then the exchange is left alone.
            self._keep(o)
            self._problem(f"{i.race}: {i.action} {i.side.upper()} x{i.qty} turned into {r.action} "
                          f"{str(r.side).upper()} by the exchange; the books are fixed at the next reconciliation")
            return []
        fills: List[Fill] = []
        price = r.avg_price
        if r.quantity_traded > 0 and price is not None:
            f = Fill(now, self.mode, i.strategy, i.race, i.exchange_id, i.side, i.action, r.quantity_traded,
                     round(min(1.0, max(0.0, price)), 6), i.reason, r.order_id, i.fair)
            try:
                self.ledger.apply(f)
            except ValueError as e:  # the books disagree with the exchange: leave it to the reconciliation
                self._keep(o)
                self._problem(f"{i.race}: fill of order {r.order_id} not booked ({e})")
                return []
            fills.append(f)
        if r.open and r.order_id is not None:
            o.state, o.booked_qty, o.booked_notional = "open", r.quantity_traded, r.total_cost
            self._keep(o)
            return fills
        if i.reason == "conv-half" and r.quantity_traded >= i.qty - 1e-9:
            self.ledger.mark_half_taken((i.strategy, i.race, i.exchange_id, i.side))
        self._done(o)
        return fills

    # ---- after placement ----

    def collect(self, now: float) -> List[Fill]:
        """Book what resting orders filled after placement, once the expiry sweep has closed them. A failed read is
        retried next cycle; the race stays busy meanwhile."""
        fills: List[Fill] = []
        for o in sorted(self.orders.values(), key=lambda o: o.placed_at):
            if o.state != "open" or now < o.expires_at + COLLECT_GRACE_S:
                continue
            try:
                of = self.api.order_fills(o.order_id)
            except SigError as e:
                log.warning("fills of order %s not read yet: %s", o.order_id, e)
                continue
            fills += self._book_late(o, of)
            self._done(o)
        return fills

    def recheck(self, exchange_id: str, since: float) -> List[Fill]:
        """Read again the fills of the orders on `exchange_id` accounted for since `since` (by expiry), and book
        what the report has caught up with since. The reconciliation asks before it calls a difference a mismatch."""
        fills: List[Fill] = []
        for o in self.store.recent_orders(exchange_id, since):
            try:
                of = self.api.order_fills(o.order_id)
            except SigError as e:
                log.warning("fills of order %s not read again: %s", o.order_id, e)
                continue
            got = self._book_late(o, of)
            if got:
                self.store.save_order(o)
                fills += got
        return fills

    def _book_late(self, o: LiveOrder, of: OrderFills) -> List[Fill]:
        """Book what the order's lifetime totals show beyond what is booked for it already. A report behind what
        is booked (it can lag even the placement reply) changes nothing."""
        extra = of.filled - o.booked_qty
        if extra <= 1e-9 or of.avg_price is None:
            return []
        fills: List[Fill] = []
        price = (of.filled * of.avg_price - o.booked_notional) / extra
        f = Fill(self.clock(), self.mode, o.strategy, o.race, o.exchange_id, o.side, o.action, extra,
                 round(min(1.0, max(0.0, price)), 6), o.reason, o.order_id, o.fair)
        try:
            self.ledger.apply(f)
        except ValueError as e:  # e.g. the holding settled meanwhile: the reconciliation sorts it out
            self._problem(f"{o.race}: late fill of order {o.order_id} not booked ({e})")
        else:
            fills.append(f)
        if o.reason == "conv-half" and of.filled >= o.qty - 1e-9:
            self.ledger.mark_half_taken((o.strategy, o.race, o.exchange_id, o.side))
        o.booked_qty, o.booked_notional = of.filled, of.filled * of.avg_price
        return fills

    def resolve(self, o: LiveOrder, qty: float, now: float) -> Optional[Fill]:
        """The reconciliation found what an uncertain placement did: `qty` shares traded (0 when it never went
        through). They are booked at its limit, the worst price it could have had."""
        f = None
        if qty >= 1:
            f = Fill(now, self.mode, o.strategy, o.race, o.exchange_id, o.side, o.action, qty, o.limit, o.reason,
                     o.order_id, o.fair)
            self.ledger.apply(f)
        self._done(o)
        return f

    def drop(self, o: LiveOrder) -> None:
        """The reconciliation fixed the books another way: nothing more to account for."""
        self._done(o)

    def _keep(self, o: LiveOrder) -> None:
        self.orders[o.key] = o
        self.store.save_order(o)

    def _done(self, o: LiveOrder) -> None:
        o.state = "done"
        self.store.save_order(o)
        self.orders.pop(o.key, None)

    def _problem(self, text: str) -> None:
        log.warning("live: %s", text)
        self.problems.append(text)
