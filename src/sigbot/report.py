"""What `sigbot report` prints, computed from the store (read only), and what the stage gates read.

Practice: only uncontested profit of the strategies STRATEGIES lists counts towards going live (spec §4, Plan 2e).
A realized sale is contested when it, or any buy since its holding was last opened, was checked contested; a held
basket is contested when any of its legs' buys since then was. Live: realized profit per strategy and the equity since live trading began; for the
gates, the bot's own P&L (`live_pnl`). For /status: what the holdings should pay at settlement (`settlement_value`).
"""
from __future__ import annotations

import json
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from typing import Dict, List, Mapping, Optional, Tuple

from .config import Settings
from .ledger import Ledger, value_of
from .ledger_types import Holding
from .sig.models import Quote
from .store import Store


def locked_profit(legs: List[Holding]) -> Tuple[float, float]:
    """(sets, profit) of a held basket: NO on every leg pays legs − 1 per complete set, against what all legs cost."""
    sets = min(h.qty for h in legs)
    return sets, sets * (len(legs) - 1) - sum(h.cost for h in legs)


def fav_key(h: Holding) -> str:
    return f"{h.exchange_id}:{h.side}"


def fav_fair_now(store: Store, mode: str) -> Dict[str, float]:
    """The latest fair value of each favourite held (`fav_key` -> fair of the held side), as the engine saved it."""
    try:
        saved = json.loads(store.get_kv(f"{mode}:fav_fair") or "{}")
    except ValueError:
        return {}
    return {k: float(v) for k, v in saved.items() if isinstance(v, (int, float))}


def expected_at_settlement(holdings: List[Holding], fair_now: Optional[Mapping[str, float]] = None) -> float:
    """What the favourites held should pay at settlement beyond their cost, if the reference is right: at the latest
    fair value of each, or the one it was bought at when none is known (marked at the bid they look worse: the
    spread and the bias they are held through). The stop sells only near the fair value, so a favourite whose
    reference fell may be held to settlement: the entry fair value alone would overstate it."""
    now = fair_now or {}
    return sum(h.qty * now.get(fav_key(h), h.fair_entry) - h.cost for h in holdings
               if h.strategy == "fav" and (fav_key(h) in now or h.fair_entry is not None))


def settlement_value(holdings: List[Holding], quotes: Mapping[str, Quote], fair_now: Mapping[str, float]) -> float:
    """What `holdings` should pay at settlement: a basket its cost plus its locked profit (legs beyond the complete
    sets count for nothing, as in `locked_profit`), a favourite its latest fair value (the one it was bought at when
    none is saved), anything else its bid now (`value_of`)."""
    baskets: Dict[str, List[Holding]] = defaultdict(list)
    total = 0.0
    for h in holdings:
        if h.strategy == "arb":
            baskets[h.race].append(h)
        elif h.strategy == "fav" and (fav_key(h) in fair_now or h.fair_entry is not None):
            total += h.qty * fair_now.get(fav_key(h), h.fair_entry)
        else:
            total += value_of([h], quotes)
    return total + sum(sum(h.cost for h in legs) + locked_profit(legs)[1] for legs in baskets.values())


def favourites_line(holdings: List[Holding], fair_now: Optional[Mapping[str, float]] = None) -> Optional[str]:
    favs = [h for h in holdings if h.strategy == "fav"]
    if not favs:
        return None
    known = sum(fav_key(h) in (fair_now or {}) for h in favs)
    basis = ("at the latest fair values" if known == len(favs) else "at the fair values they were bought at"
             if known == 0 else f"at the latest fair values, {len(favs) - known} at the one it was bought at")
    return (f"Favourites held to settlement: {len(favs)} races, cost {sum(h.cost for h in favs):,.0f}, expected at "
            f"settlement {expected_at_settlement(favs, fair_now):+,.0f} ({basis})")


@dataclass
class PracticeResults:
    cash: float
    holdings: List[Holding]
    last_equity: Optional[float]
    realized: Dict[str, float]
    trips: Dict[bool, float]  # realized round trips: uncontested (False), contested (True)
    locked: Dict[bool, float]  # profit locked in held baskets, split the same way
    basket_lines: List[str]
    counts: Counter
    contested: int
    checked: int
    # what the live10 gate counts: the strategies STRATEGIES lists, uncontested: realized sales, locked baskets, and
    # other open positions at their last recorded bid (a favourite's fair value is unproven until settlement)
    uncontested_pnl: float


def practice_results(store: Store, cfg: Settings) -> PracticeResults:
    cash = store.get_cash("paper")
    replay = Ledger(Store(":memory:"), "paper", cfg.paper_start_cash)  # no Ledger on `store`: it would seed cash
    checked_contested = store.contested_fills()
    realized: Dict[str, float] = defaultdict(float)
    counts: Counter = Counter()
    trips = {False: 0.0, True: 0.0}
    pnl = 0.0
    tainted: Dict[tuple, bool] = {}  # holding → a buy since it was last opened was checked contested
    for f in store.fills("paper"):
        key = (f.strategy, f.race, f.exchange_id, f.side)
        hit = (f.ts, f.exchange_id, f.side, f.action) in checked_contested
        if f.action == "buy":
            tainted[key] = (key in replay.holdings and tainted.get(key, False)) or hit
        profit = replay.apply(f)
        realized[f.strategy] += profit
        if f.action == "sell":
            trips[tainted.get(key, False) or hit] += profit
            if f.strategy in cfg.enabled and not (tainted.get(key, False) or hit):
                pnl += profit
        counts[f.reason] += 1
    baskets: Dict[str, list] = defaultdict(list)
    for h in replay.snapshot():
        if h.strategy == "arb":
            baskets[h.race].append(h)
        elif h.strategy in cfg.enabled and not tainted.get(h.key, False):
            pnl += _open_gain(store, h)
    locked = {False: 0.0, True: 0.0}
    lines = []
    for race, legs in sorted(baskets.items()):
        sets, profit = locked_profit(legs)
        bad = any(tainted.get(h.key, False) for h in legs)
        locked[bad] += profit
        if not bad and "arb" in cfg.enabled:
            pnl += profit
        lines.append(f"  {race}: {sets:.0f} sets, {profit:+,.0f} locked{' (contested)' if bad else ''}")
    eq = store.latest_equity("paper")
    contested, checked = store.paper_checks()
    return PracticeResults(cfg.paper_start_cash if cash is None else cash, store.load_holdings("paper"),
                           eq[2] if eq else None, dict(realized), trips, locked, lines, counts, contested, checked,
                           pnl)


@dataclass
class LiveResults:
    started: Optional[float]  # first live heartbeat
    first_equity: Optional[float]
    last_equity: Optional[float]
    cash: Optional[float]
    holdings: List[Holding]
    realized: Dict[str, float] = field(default_factory=dict)
    counts: Counter = field(default_factory=Counter)
    errors: int = 0

    @property
    def active(self) -> bool:
        return self.started is not None or bool(self.counts) or bool(self.holdings)


def _open_gain(store: Store, h: Holding) -> float:
    """An open position at its last recorded exit price, against its cost (0 without a price)."""
    row = store.latest_sig_quote(h.exchange_id)
    px = Quote(h.exchange_id, "", *row).exit_price(h.side) if row else None
    return h.qty * px - h.cost if px is not None else 0.0


def live_pnl(store: Store) -> float:
    """The bot's own live P&L: realized, plus the profit locked in the baskets it holds, plus open fair-value
    positions at their last recorded exit price (at cost when none). The owner's positions are not in it, and a
    basket held to settlement is not marked down by the spread it would pay if sold now."""
    replay = Ledger(Store(":memory:"), "live", 0.0)
    total = sum(replay.apply(f) for f in store.fills("live"))
    baskets: Dict[str, List[Holding]] = defaultdict(list)
    for h in replay.snapshot():
        if h.strategy == "arb":
            baskets[h.race].append(h)
            continue
        total += _open_gain(store, h)
    for legs in baskets.values():
        total += locked_profit(legs)[1]
    return total


def live_results(store: Store) -> LiveResults:
    first, last = store.first_equity("live"), store.latest_equity("live")
    replay = Ledger(Store(":memory:"), "live", 0.0)
    realized: Dict[str, float] = defaultdict(float)
    counts: Counter = Counter()
    for f in store.fills("live"):
        realized[f.strategy] += replay.apply(f)
        counts[f.reason] += 1
    return LiveResults(first[0] if first else None, first[2] if first else None, last[2] if last else None,
                       store.get_cash("live"), store.load_holdings("live"), dict(realized), counts,
                       len(store.events_since(first[0], "error")) if first else 0)
