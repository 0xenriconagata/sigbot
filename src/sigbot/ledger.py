"""The bot's own book of holdings and cash, saved in the store.

Each race is owned by at most one strategy at a time (the one holding shares in it), so an
arbitrage basket and a fair-value position never net against each other on the exchange.
Readers on other threads (the Telegram status) iterate a snapshot of the holdings, never the
live dict, so a fill landing mid-iteration cannot raise.
"""
from __future__ import annotations

from dataclasses import replace
from typing import Dict, Iterable, List, Mapping, Optional

from .ledger_types import Fill, Holding, direction
from .sig.models import Quote
from .store import Store

WIDE_SPREAD = 0.10  # a book this wide says nothing about value: mark such a holding at cost


def value_of(holdings: Iterable[Holding], quotes: Mapping[str, Quote], mark: str = "exit") -> float:
    """What holdings are worth now: at the best sell price (`mark="exit"`, conservative, for reporting) or at
    the mid (`mark="mid"`, for the daily loss stop, so the spread alone cannot trip it). A holding with no
    price, or a book wider than WIDE_SPREAD, counts at cost."""
    if mark not in ("exit", "mid"):
        raise ValueError(f"mark must be 'exit' or 'mid', not {mark!r}")
    total = 0.0
    for h in holdings:
        q = quotes.get(h.exchange_id)
        px = None
        if q:
            px = q.exit_price(h.side)
            entry = q.entry_price(h.side)
            if mark == "mid":
                if px is None or entry is None or round(entry - px, 9) > WIDE_SPREAD:
                    px = None
                else:
                    px = (px + entry) / 2
        total += h.qty * px if px is not None else h.cost
    return total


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
        """Book a fill; returns the realized profit (0 for buys). Memory changes only after the database has
        committed the holding, the cash and the fill together."""
        if f.mode != self.mode:
            raise ValueError(f"a {f.mode} fill cannot be booked in the {self.mode} ledger")
        if f.action not in ("buy", "sell") or not f.qty > 0:
            raise ValueError(f"bad fill: action {f.action!r}, qty {f.qty!r}")
        key = (f.strategy, f.race, f.exchange_id, f.side)
        old = self.holdings.get(key)
        h = replace(old) if old else Holding(f.strategy, f.race, f.exchange_id, f.side, 0.0, 0.0, False, f.ts)
        cash, realized = self.cash, 0.0
        if f.action == "buy":
            if f.fair is not None:  # fair value at entry, averaged over the shares bought
                known = h.fair_entry if h.fair_entry is not None else f.fair
                h.fair_entry = (known * h.qty + f.fair * f.qty) / (h.qty + f.qty)
            h.qty += f.qty
            h.cost += f.qty * f.price
            cash -= f.qty * f.price
        else:
            if old is None or h.qty < f.qty - 1e-9:
                raise ValueError(f"cannot sell {f.qty} of {key}: holding {0 if old is None else old.qty}")
            avg, before = h.avg, h.qty
            realized = f.qty * (f.price - avg)
            h.qty -= f.qty
            h.cost -= f.qty * avg
            cash += f.qty * f.price
            if f.reason == "conv-half" and f.qty >= int(before) // 2:  # only a complete half counts
                h.half_taken = True
        self._commit(h, cash, f)
        return realized

    def settle(self, h: Holding, payout_per_share: float, ts: float, settled_with: str) -> float:
        """A market settled: every share pays `payout_per_share` (1, 0, or the average cost for a refund)."""
        held = self.holdings.get(h.key)
        if held is None or held.qty < 1e-9:
            raise ValueError(f"nothing held to settle for {h.key}")
        realized = held.qty * (payout_per_share - held.avg)
        f = Fill(ts, self.mode, held.strategy, held.race, held.exchange_id, held.side, "sell", held.qty,
                 payout_per_share, f"settled-{settled_with.lower()}")
        self._commit(replace(held, qty=0.0, cost=0.0), self.cash + held.qty * payout_per_share, f)
        return realized

    def _commit(self, h: Holding, cash: float, f: Fill) -> None:
        self.store.commit_fill(self.mode, h, cash, f)  # raises before memory changes if the write fails
        if h.qty < 1e-9:
            self.holdings.pop(h.key, None)
        else:
            self.holdings[h.key] = h
        self.cash = cash

    def sync_cash(self, amount: float) -> float:
        """Live trading: the exchange's balance is the truth (settlement payouts, fees, anything missed). Returns the
        drift corrected."""
        drift = amount - self.cash
        self.store.set_cash(self.mode, amount)
        self.cash = amount
        return drift

    def mark_half_taken(self, key: tuple) -> None:
        """A live half-exit can fill in pieces (at placement, then while resting): the executor marks the half
        taken once the whole order has filled."""
        h = self.holdings.get(key)
        if h is None or h.half_taken:
            return
        h = replace(h, half_taken=True)
        self.store.save_holding(self.mode, h)
        self.holdings[key] = h

    def net_by_exchange(self) -> Dict[str, float]:
        """Shares per exchange as the exchange counts them: YES positive, NO negative."""
        out: Dict[str, float] = {}
        for h in self.snapshot():
            out[h.exchange_id] = out.get(h.exchange_id, 0.0) + (h.qty if h.side == "yes" else -h.qty)
        return out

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
        """The bot's holdings at `mark` (see value_of)."""
        return value_of(self.snapshot(), quotes, mark)
