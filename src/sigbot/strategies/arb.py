"""Riskless NO baskets across the party markets of one race.

At most one party wins, so NO on every one of a race's k legs pays at least k − 1 per set.
Cost per set = Σ(1 − YES bid). Profit = Σ YES bids − 1: riskless whenever the bids sum above 1.
Exit: selling the basket pays Σ(1 − YES ask) now. Always sell when that beats the k − 1
settlement payout by ARB_MIN_PROFIT (riskless extra profit). Otherwise baskets are held to
settlement: an early sale doubles the traded volume for a fraction of the locked profit, which
hurts ROI. The one exception (the engine decides): when baskets are using most of their cap and a
sale returns at least ARB_EARLY_SHARE of the locked profit, free the capital for a better basket.
"""
from __future__ import annotations

from typing import Dict, List, Mapping, Optional, Tuple

from ..catalog import Race
from ..config import Settings
from ..ledger_types import Holding, Intent
from ..sig.models import Book, Quote
from .book import walk_sets


def screen_entry(race: Race, quotes: Mapping[str, Quote], cfg: Settings) -> Optional[float]:
    """Top-of-book profit per set, if it clears ARB_MIN_PROFIT (deeper levels can only be worse)."""
    if len(race.legs) < 2:
        return None
    bids = [quotes[l.exchange_id].bid if l.exchange_id in quotes else None for l in race.legs]
    if any(b is None for b in bids):
        return None
    edge = sum(bids) - 1  # type: ignore[arg-type]
    return edge if edge > cfg.arb_min_profit + 1e-9 else None


def size_entry(race: Race, books: Mapping[str, Book], cfg: Settings, max_sets: Optional[int] = None) -> List[Intent]:
    """NO on every leg, walked together while each set still clears ARB_MIN_PROFIT. Never more than
    ARB_MAX_SETS; nothing when max_sets is 0 or a leg has no book."""
    if any(l.exchange_id not in books for l in race.legs):
        return []
    payout = len(race.legs) - 1
    cap = cfg.arb_max_sets if max_sets is None else min(max_sets, cfg.arb_max_sets)
    ladders = [books[l.exchange_id].ladder("no", "buy") for l in race.legs]
    r = walk_sets(ladders, lambda prices: payout - sum(prices) > cfg.arb_min_profit + 1e-9,
                  cap, cfg.arb_depth_frac)
    if r is None or r[0] < cfg.min_order_qty:
        return []
    sets, limits = r
    return [Intent("arb", race.key, l.exchange_id, "no", "buy", sets, limits[i], "arb-entry", group=f"arb:{race.key}")
            for i, l in enumerate(race.legs)]


def held_sets(race: Race, holdings: List[Holding]) -> Optional[Tuple[int, float]]:
    """(sets, cost per set) when the arb strategy holds NO evenly on every leg of the race, else None."""
    by_ex: Dict[str, Holding] = {h.exchange_id: h for h in holdings
                                 if h.strategy == "arb" and h.race == race.key and h.side == "no"}
    if len(race.legs) < 2 or any(l.exchange_id not in by_ex for l in race.legs):
        return None
    qty = [by_ex[l.exchange_id].qty for l in race.legs]
    if min(qty) < 1 or max(qty) - min(qty) >= 1:
        return None
    return int(min(qty)), sum(by_ex[l.exchange_id].avg for l in race.legs)


def exit_bar(race: Race, cost_per_set: float, cfg: Settings, allow_early: bool = False) -> float:
    """Proceeds per set a sale must reach: beat holding to settlement by ARB_MIN_PROFIT, or, when the
    engine allows an early exit, return the cost plus ARB_EARLY_SHARE of the locked-in profit."""
    payout = len(race.legs) - 1
    beats_holding = payout + cfg.arb_min_profit
    if not allow_early:
        return beats_holding
    return min(beats_holding, cost_per_set + cfg.arb_early_share * (payout - cost_per_set))


def screen_exit(race: Race, quotes: Mapping[str, Quote], bar: float) -> bool:
    asks = [quotes[l.exchange_id].ask if l.exchange_id in quotes else None for l in race.legs]
    if any(a is None for a in asks):
        return False
    return sum(1 - a for a in asks) >= bar - 1e-9  # type: ignore[operator]


def size_exit(race: Race, books: Mapping[str, Book], sets_held: int, bar: float, cfg: Settings) -> List[Intent]:
    if any(l.exchange_id not in books for l in race.legs):
        return []
    ladders = [books[l.exchange_id].ladder("no", "sell") for l in race.legs]
    r = walk_sets(ladders, lambda prices: sum(prices) >= bar - 1e-9, sets_held, cfg.arb_depth_frac)
    if r is None:
        return []
    sets, limits = r
    return [Intent("arb", race.key, l.exchange_id, "no", "sell", sets, limits[i], "arb-exit", group=f"arb:{race.key}")
            for i, l in enumerate(race.legs)]
