"""The bot's own book of holdings and cash, saved in the store.

Each race is owned by at most one strategy at a time (the one holding shares in it), so an
arbitrage basket and a fair-value position never net against each other on the exchange.
Readers on other threads (the Telegram status) iterate a snapshot of the holdings, never the
live dict, so a fill landing mid-iteration cannot raise.
"""
from __future__ import annotations

from typing import Dict, List, Mapping, Optional

from .ledger_types import Fill, Holding, direction
from .sig.models import Quote
from .store import Store

WIDE_SPREAD = 0.10  # a book this wide says nothing about value: mark such a holding at cost


class Ledger:
    def __init__(self, store: Store, mode: str, start_cash: float):
        self.store = store
        self.mode = mode
        self.holdings: Dict[tuple, Holding] = {h.key: h for h in store.load_holdings(mode)}
        saved = store.get_cash(mode)
        self.cash = start_cash if saved is None else saved
        if saved is None:
            store.set_cash(mode, self.cash)

    def apply(self, f: Fill) -> float:
        """Book a fill; returns the realized profit (0 for buys)."""
        key = (f.strategy, f.race, f.exchange_id, f.side)
        h = self.holdings.get(key)
        realized = 0.0
        if f.action == "buy":
            if h is None:
                h = self.holdings[key] = Holding(f.strategy, f.race, f.exchange_id, f.side, 0.0, 0.0, False, f.ts)
            if f.fair is not None:  # fair value at entry, averaged over the shares bought
                known = h.fair_entry if h.fair_entry is not None else f.fair
                h.fair_entry = (known * h.qty + f.fair * f.qty) / (h.qty + f.qty)
            h.qty += f.qty
            h.cost += f.qty * f.price
            self.cash -= f.qty * f.price
        else:
            if h is None or h.qty < f.qty - 1e-9:
                raise ValueError(f"cannot sell {f.qty} of {key}: holding {0 if h is None else h.qty}")
            avg, before = h.avg, h.qty
            realized = f.qty * (f.price - avg)
            h.qty -= f.qty
            h.cost -= f.qty * avg
            self.cash += f.qty * f.price
            if f.reason == "conv-half" and f.qty >= int(before) // 2:  # only a complete half counts
                h.half_taken = True
        self._store(h)
        self.store.record_fill(f)
        return realized

    def settle(self, h: Holding, payout_per_share: float, ts: float, settled_with: str) -> float:
        """A market settled: every share pays `payout_per_share` (1, 0, or the cost for a refund)."""
        h = self.holdings.get(h.key, h)
        realized = h.qty * (payout_per_share - h.avg)
        self.cash += h.qty * payout_per_share
        self.store.record_fill(Fill(ts, self.mode, h.strategy, h.race, h.exchange_id, h.side, "sell", h.qty,
                                    payout_per_share, f"settled-{settled_with.lower()}"))
        h.qty, h.cost = 0.0, 0.0
        self._store(h)
        return realized

    def _store(self, h: Holding) -> None:
        if h.qty < 1e-9:
            self.holdings.pop(h.key, None)
            self.store.delete_holding(self.mode, h)
        else:
            self.store.save_holding(self.mode, h)
        self.store.set_cash(self.mode, self.cash)

    def snapshot(self) -> List[Holding]:
        return list(self.holdings.values())  # one atomic copy of the dict view

    def of(self, strategy: str, race: Optional[str] = None) -> List[Holding]:
        return [h for h in self.snapshot() if h.strategy == strategy and (race is None or h.race == race)]

    def owner(self, race: str) -> Optional[str]:
        return next((h.strategy for h in self.snapshot() if h.race == race), None)

    def cost(self, race: Optional[str] = None, strategy: Optional[str] = None) -> float:
        return sum(h.cost for h in self.snapshot()
                   if (race is None or h.race == race) and (strategy is None or h.strategy == strategy))

    def net_direction(self, party_of_exchange: Mapping[str, str]) -> float:
        """Cost riding on Democrats minus cost riding on Republicans (baskets are hedged: excluded)."""
        return sum(direction(party_of_exchange.get(h.exchange_id), h.side) * h.cost
                   for h in self.snapshot() if h.strategy != "arb")

    def value(self, quotes: Mapping[str, Quote], mark: str = "exit") -> float:
        """What the holdings are worth now: at the best sell price (`mark="exit"`, conservative, for
        reporting) or at the mid (`mark="mid"`, for the daily loss stop, so the spread alone cannot
        trip it). A holding with no price, or a book wider than WIDE_SPREAD, counts at cost."""
        total = 0.0
        for h in self.snapshot():
            q = quotes.get(h.exchange_id)
            px = None
            if q:
                px = q.exit_price(h.side)
                entry = q.entry_price(h.side)
                if mark == "mid":
                    if px is None or entry is None or entry - px > WIDE_SPREAD:
                        px = None
                    else:
                        px = (px + entry) / 2
            total += h.qty * px if px is not None else h.cost
        return total
