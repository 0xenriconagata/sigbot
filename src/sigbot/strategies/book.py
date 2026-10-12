"""Walking order books: how much can be traded within a price limit. Pure functions."""
from __future__ import annotations

import math
from typing import Callable, List, Optional, Sequence, Tuple

from ..sig.models import TICK, Level  # noqa: F401  (TICK is re-exported for the strategies)


def tick_down(p: float) -> float:
    return round(math.floor(p / TICK + 1e-9) * TICK, 3)


def tick_up(p: float) -> float:
    return round(math.ceil(p / TICK - 1e-9) * TICK, 3)


def within(price: float, limit: float, buy: bool) -> bool:
    return price <= limit + 1e-9 if buy else price >= limit - 1e-9


def walk(levels: Sequence[Level], limit: float, max_qty: float, buy: bool,
         depth_frac: float = 1.0) -> Tuple[int, float]:
    """(shares, notional) takeable from `levels` (best first) without passing `limit`."""
    qty, notional = 0, 0.0
    for lv in levels:
        if qty >= max_qty or not within(lv.price, limit, buy):
            break
        take = int(min(lv.quantity * depth_frac, max_qty - qty))
        if take <= 0:
            continue
        qty += take
        notional += take * lv.price
    return qty, notional


def walk_sets(ladders: List[Sequence[Level]], ok: Callable[[List[float]], bool], max_sets: int,
              depth_frac: float = 1.0) -> Optional[Tuple[int, List[float]]]:
    """Walk several ladders together, one set = one share of every leg, while ok(prices of the
    current levels) holds. Returns (sets, worst price reached per leg), or None."""
    max_sets = int(max_sets)  # a fractional cap would leave `take` at 0 and loop forever
    ladders = [[Level(l.price, int(l.quantity * depth_frac)) for l in lad] for lad in ladders]
    ladders = [[l for l in lad if l.quantity >= 1] for lad in ladders]
    if not ladders or any(not lad for lad in ladders):
        return None
    idx = [0] * len(ladders)
    left = [lad[0].quantity for lad in ladders]
    sets = 0
    limits = [0.0] * len(ladders)
    while sets < max_sets:
        prices = [lad[i].price for lad, i in zip(ladders, idx)]
        if not ok(prices):
            break
        take = int(min(min(left), max_sets - sets))
        sets += take
        exhausted = False
        for j in range(len(ladders)):  # update every leg before stopping, so no limit is left stale
            limits[j] = prices[j]
            left[j] -= take
            if left[j] < 1:
                idx[j] += 1
                if idx[j] >= len(ladders[j]):
                    exhausted = True
                else:
                    left[j] = ladders[j][idx[j]].quantity
        if exhausted:
            break
    return (sets, limits) if sets else None
