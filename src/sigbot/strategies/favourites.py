"""Favourites held to settlement.

The practice review (2026-10-15) found that the tournament prices favourites below the real-money markets and long
shots above them, steadily: favourites ~3.5 points under Kalshi/Polymarket and long shots ~4.5 over, for days. So a
fair-value trade waiting for the price to come back lost on every stop. The final rank is the balance after every
market settles: when the reference is right, a favourite bought under its fair value is paid the gap at settlement.

Entry: a side whose fair value is at least FAV_MIN_FAIR and whose ask sits at least FAV_MIN_EDGE + the fair value's
uncertainty under it; the best expected return per race; FAV_STAKE_FRAC of the deploy cap, counted at most
FAV_SIZING_CAP (half when only one source backs the fair value), taking at most FAV_DEPTH_FRAC of each book level up
to the bar. Never a chamber race, never a state on FAV_SKIP_STATES (slow counts and runoffs: the race may be
unresolved when the tournament ends). A race already held as a favourite is topped up to the stake (Plan 3: the
stake grows on election night).
A gap over FAV_MAX_GAP is not bought: the engine alerts instead (a swapped mapping row looks like a huge bargain).
Exits, checked every cycle:
  - the gap paid now: sell everything once the tournament bids at least the fair value less FAV_EXIT_UNDER_FAIR
    (0 by default; and above the cost);
  - the reference changed its mind: sell everything once the fair value falls under FAV_EXIT_FAIR, but never more
    than FAV_MIN_EDGE under that fair value (below it, holding is worth more by the reference: a pulled book must
    not turn the stop into a dump).
No price stop and no time stop: the tournament's own price wandering is what this strategy is paid to sit through.
With no fresh fair value nothing is done.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping, Optional

from ..catalog import Race
from ..config import Settings
from ..fair import FairValue
from ..ledger_types import Holding, Intent
from ..sig.models import Book, Quote
from .book import TICK, tick_down, walk

STOP_SLIP = 0.01  # a stop sells at most this far under the best bid now


@dataclass(frozen=True)
class Pick:
    race: str
    exchange_id: str
    side: str
    price: float  # the ask of that side now
    fair: float  # the fair value of that side
    required: float  # how far under the fair value the price must be
    single_source: bool

    @property
    def ret(self) -> float:
        """Expected return at settlement per unit of capital, if the fair value is right."""
        return (self.fair - self.price) / self.price


def eligible(race_key: str, cfg: Settings) -> bool:
    """A Senate, governor or House race in a state not on FAV_SKIP_STATES."""
    parts = race_key.split("-")
    return parts[0] in ("S", "G", "H") and len(parts) >= 2 and parts[1] not in cfg.fav_skipped


def pick(race: Race, fv: FairValue, quotes: Mapping[str, Quote], cfg: Settings) -> Optional[Pick]:
    """The favourite in `race` worth buying now with the best expected return, or None."""
    if not eligible(race.key, cfg):
        return None
    required = cfg.fav_min_edge + fv.uncertainty
    best: Optional[Pick] = None
    for leg in race.legs:
        p, q = fv.probs.get(leg.party), quotes.get(leg.exchange_id)
        if p is None or q is None:
            continue
        for side, fair in (("yes", p), ("no", 1 - p)):
            price = q.entry_price(side)
            if price is None or price <= 0 or fair < cfg.fav_min_fair - 1e-9 or fair - price < required - 1e-9:
                continue
            c = Pick(race.key, leg.exchange_id, side, price, fair, required, len(fv.sources) == 1)
            if best is None or c.ret > best.ret:
                best = c
    return best


def entry_intent(p: Pick, book: Book, cfg: Settings, held_cost: float = 0.0) -> Optional[Intent]:
    """Buy up to the stake (less what the race's favourite already cost), never above fair − required."""
    limit = tick_down(p.fair - p.required)
    if limit < TICK:
        return None
    stake = cfg.fav_base * cfg.fav_stake_frac / (2 if p.single_source else 1) - held_cost
    qty, _ = walk(book.ladder(p.side, "buy"), limit, int(stake / limit), buy=True, depth_frac=cfg.fav_depth_frac)
    if qty < cfg.min_order_qty:
        return None
    return Intent("fav", p.race, p.exchange_id, p.side, "buy", qty, limit, "fav-entry", fair=p.fair)


def exit_intent(h: Holding, fair: Optional[float], quote: Optional[Quote], cfg: Settings) -> Optional[Intent]:
    """`fair`: the fair value of the held side now (None without a fresh one: hold)."""
    if fair is None or quote is None:
        return None
    x = quote.exit_price(h.side)
    qty = int(h.qty)
    if x is None or qty < 1:
        return None
    if fair < cfg.fav_exit_fair - 1e-9:
        floor = tick_down(fair - cfg.fav_min_edge)
        if x < floor - 1e-9:
            return None  # no bid near the fair value: hold (no order, so no book read every cycle)
        return Intent("fav", h.race, h.exchange_id, h.side, "sell", qty,
                      max(TICK, floor, tick_down(x - STOP_SLIP)), "fav-stop")
    if x >= fair - cfg.fav_exit_under_fair - 1e-9 and x > h.avg + 1e-9:
        return Intent("fav", h.race, h.exchange_id, h.side, "sell", qty, x, "fav-exit")
    return None
