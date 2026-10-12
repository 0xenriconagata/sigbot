"""Riskless NO baskets across the party markets of one race.

At most one party wins, so NO on every one of a race's k legs pays at least k − 1 per set.
Cost per set = Σ(1 − YES bid). Profit = Σ YES bids − 1: riskless whenever the bids sum above 1.
Exit: selling the basket pays Σ(1 − YES ask) now. Always sell when that beats the k − 1
settlement payout by ARB_MIN_PROFIT (riskless extra profit). Otherwise baskets are held to
settlement: an early sale doubles the traded volume for a fraction of the locked profit, which
hurts ROI. The one exception (the engine decides): when baskets are using most of their cap and a
sale returns at least ARB_EARLY_SHARE of the locked profit, free the capital for a better basket.
Live, each leg of a basket order fills on its own, so a basket can come out uneven: the engine repairs it.
"""
from __future__ import annotations

from typing import Dict, List, Mapping, Optional, Tuple

from ..catalog import Race
from ..config import Settings
from ..ledger_types import Holding, Intent
from ..sig.models import Book, Level, Quote
from .book import walk_sets

REPAIR = "arb-repair"
UNWIND = "arb-unwind"
UNWIND_SLIP = 0.01  # an unwind sells at most this far under the best bid now; the rest waits for the next cycles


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


def _no_legs(race: Race, holdings: List[Holding]) -> Dict[str, Holding]:
    return {h.exchange_id: h for h in holdings if h.strategy == "arb" and h.race == race.key and h.side == "no"}


def uneven(race: Race, holdings: List[Holding]) -> bool:
    """The arb strategy holds NO on the race, but not the same number of shares on every leg."""
    by_ex = _no_legs(race, holdings)
    if not by_ex:
        return False
    qty = [by_ex[l.exchange_id].qty if l.exchange_id in by_ex else 0.0 for l in race.legs]
    return max(qty) - min(qty) >= 1


def _take(ladder: List[Level], qty: int, floor: float = 0.0) -> Tuple[int, float, float]:
    """(shares, notional, worst price) taking up to `qty` from the top of `ladder` (a sell ladder: no lower than
    `floor`)."""
    got, notional, worst = 0, 0.0, 0.0
    for lv in ladder:
        if got >= qty or lv.price < floor - 1e-9:
            break
        n = int(min(lv.quantity, qty - got))
        if n <= 0:
            continue
        got, notional, worst = got + n, notional + n * lv.price, lv.price
    return got, notional, worst


def repair_intents(race: Race, holdings: List[Holding], books: Mapping[str, Book], cfg: Settings,
                   give_up: bool) -> List[Intent]:
    """Even out an uneven basket. Before `give_up`: buy every short leg up to the longest, all at once and only
    if the completed sets cost at most break-even (k - 1 each) + ARB_REPAIR_SLACK at what the books offer now;
    otherwise wait for a better book. After: sell each leg's excess over the shortest into what its book bids, no
    more than UNWIND_SLIP under the best bid (a thin book is not swept: the rest is sold over the next cycles)."""
    by_ex = _no_legs(race, holdings)
    qty = {l.exchange_id: int(by_ex[l.exchange_id].qty) if l.exchange_id in by_ex else 0 for l in race.legs}
    top, low = max(qty.values()), min(qty.values())
    if top - low < 1 or any(l.exchange_id not in books for l in race.legs):
        return []
    out: List[Intent] = []
    if not give_up:
        budget = top * (len(race.legs) - 1 + cfg.arb_repair_slack) - sum(h.cost for h in by_ex.values())
        spend = 0.0
        for l in race.legs:
            need = top - qty[l.exchange_id]
            if need < 1:
                continue
            got, notional, worst = _take(books[l.exchange_id].ladder("no", "buy"), need)
            if got < need:  # the book cannot complete it now
                return []
            spend += notional
            out.append(Intent("arb", race.key, l.exchange_id, "no", "buy", need, worst, REPAIR,
                              group=f"repair:{race.key}"))
        return out if spend <= budget + 1e-9 else []
    for l in race.legs:
        excess = qty[l.exchange_id] - low
        if excess < 1:
            continue
        ladder = books[l.exchange_id].ladder("no", "sell")
        got, _, worst = _take(ladder, excess, ladder[0].price - UNWIND_SLIP if ladder else 1.0)
        if got >= 1:
            out.append(Intent("arb", race.key, l.exchange_id, "no", "sell", got, worst, UNWIND,
                              group=f"unwind:{race.key}"))
    return out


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
