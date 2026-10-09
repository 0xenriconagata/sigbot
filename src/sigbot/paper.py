"""Practice mode: fill intents against the real order books, without sending anything.

Every strategy only takes liquidity that is already on the book, so walking the book at decision
time is a fair simulation of the order itself. What it cannot see is whether that liquidity would
still be there a few seconds later (the market maker and other bots race for the same orders), so
each paper fill is checked one cycle later: if the price it got is no longer available, the fill
is marked "contested". `sigbot report` shows the contested share; only uncontested practice profit
should count towards going live.
Liquidity used by one intent is gone for the next one in the same tick, and for later ticks too:
an unchanged book shows the shares the bot already took, so they are subtracted from that price
level until the price leaves the book (refreshed or traded away). No refill is assumed, which errs
on the small side; the memory is lost on a restart. A basket's legs fill the same number of sets,
the smallest any leg can do.
"""
from __future__ import annotations

import time
from typing import Callable, Dict, List, Mapping, Optional, Tuple

from .ledger import Ledger
from .ledger_types import Fill, Intent
from .sig.models import Book, Quote, check_side, flip
from .strategies.book import within


class PaperExecutor:
    mode = "paper"

    def __init__(self, ledger: Ledger, clock: Callable[[], float] = time.time):
        self.ledger = ledger
        self.clock = clock
        self.pending: List[Fill] = []  # fills to check against the next cycle's quotes
        self.consumed: Dict[Tuple[str, str, float], float] = {}  # (exchange, "bids"|"asks", yes price) → shares taken

    def execute(self, intents: List[Intent], books: Mapping[str, Book]) -> List[Fill]:
        depth: Dict[Tuple[str, str], List[List[float]]] = {}  # (exchange, "bids"|"asks") → [[yes price, qty]]

        def book_side(i: Intent) -> Tuple[str, str]:
            check_side(i.side, i.action)  # a YES/NO mix-up inverts every price: fail loudly
            return i.exchange_id, "asks" if (i.side == "yes") == (i.action == "buy") else "bids"

        def levels(i: Intent) -> Optional[List[List[float]]]:
            key = book_side(i)
            b = books.get(i.exchange_id)
            if b is None:
                return None
            if key not in depth:
                shown = b.asks if key[1] == "asks" else b.bids
                prices = {l.price for l in shown}
                for gone in [k for k in self.consumed if k[:2] == key and k[2] not in prices]:
                    del self.consumed[gone]  # that level was refreshed or traded away: a new one is fresh
                left = [[l.price, l.quantity - self.consumed.get((*key, l.price), 0.0)] for l in shown]
                depth[key] = [l for l in left if l[1] > 1e-9]
            return depth[key]

        def fillable(i: Intent) -> int:
            lv = levels(i)
            if lv is None:
                return 0
            qty = 0.0
            for yes_px, q in lv:
                px = yes_px if i.side == "yes" else flip(yes_px)
                if not within(px, i.limit, i.action == "buy"):
                    break
                qty += q
            if i.action == "sell":  # never more than is held: an oversell would abort the whole batch
                held = self.ledger.holdings.get((i.strategy, i.race, i.exchange_id, i.side))
                qty = min(qty, held.qty if held else 0.0)
            return int(min(qty, i.qty))

        def take(i: Intent, qty: int) -> Optional[Fill]:
            lv = levels(i)
            key = book_side(i)
            left, notional = qty, 0.0
            for level in lv or []:
                if left <= 0:
                    break
                px = level[0] if i.side == "yes" else flip(level[0])
                n = min(level[1], left)
                level[1] -= n
                left -= n
                notional += n * px
                self.consumed[(*key, level[0])] = self.consumed.get((*key, level[0]), 0.0) + n
            if lv is not None:
                lv[:] = [l for l in lv if l[1] > 1e-9]
            if qty <= 0:
                return None
            return Fill(self.clock(), self.mode, i.strategy, i.race, i.exchange_id, i.side, i.action, qty,
                        round(notional / qty, 6), i.reason, fair=i.fair)

        fills: List[Fill] = []
        groups: Dict[str, List[Intent]] = {}
        for n, i in enumerate(intents):
            groups.setdefault(i.group or f"single:{n}", []).append(i)
        try:
            for group in groups.values():
                qty = min(fillable(i) for i in group)
                for i in group:
                    f = take(i, qty)
                    if f is not None:
                        self.ledger.apply(f)
                        fills.append(f)
        finally:  # fills already booked are still checked next cycle if a later write fails
            self.pending += fills
        return fills

    def check_fills(self, quotes: Mapping[str, Quote], now: float) -> int:
        """Mark last cycle's fills contested when their price is gone. Returns how many were."""
        contested = 0
        for f in self.pending:
            q = quotes.get(f.exchange_id)
            available = (q.entry_price(f.side) if f.action == "buy" else q.exit_price(f.side)) if q else None
            gone = available is None or not within(available, f.price, f.action == "buy")
            contested += gone
            self.ledger.store.record_paper_check(now, f.exchange_id, f.side, f.action, f.price, gone, f.ts)
        self.pending = []
        return contested
