"""Fair-value trades with short holds.

Entry: buy a side whose price sits below its fair value by more than
CONV_MIN_EDGE + CONV_UNC_MULT × uncertainty; one position per race, best return beyond the bar
first; size = CONV_KELLY × Kelly on the stage's deploy cap (halved when only one reference
source backs the fair value), limited by what the book offers within the bar. A side whose exit
price is already within one tick of its own price stop is skipped (it would stop out at once and
re-enter, again and again); the engine also skips a race for CONV_STOP_COOLDOWN_H after a stop.
Exits, checked every tick. Stops are anchored to the fair value at entry (`Holding.fair_entry`),
so a position opened 3 points under fair does not need a 6-point move to stop out:
  - price stop (needs no fair value): the tournament's own bid is CONV_PRICE_STOP below the anchor,
    confirmed by the last trade, or (the last trade carries no time and may be old news) by the bid staying
    there CONV_STOP_CONFIRM_S → sell everything;
  - fair stop: the fair value fell CONV_STOP below the anchor → sell everything;
  - take profit: sell everything once the bid is within CONV_EXIT_BAND of fair, at a profit;
  - time stop: after CONV_MAX_HOLD_H, sell everything once the bid is within the uncertainty of fair,
    profit or not — a gap that has not closed in three days is a bet, not a convergence trade;
  - take half once the bid has closed CONV_TAKE_HALF_AT of the gap from entry to fair.
With no fresh fair value only the price stop can act.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import List, Mapping, Optional

from ..catalog import Race
from ..config import Settings
from ..fair import FairValue
from ..ledger_types import Holding, Intent
from ..sig.models import Book, Quote, flip
from .book import TICK, tick_down, walk


@dataclass(frozen=True)
class Opportunity:
    race: str
    exchange_id: str
    side: str
    price: float  # best entry price now
    fair: float  # fair value of that side
    required: float
    edge: float
    uncertainty: float = 0.0
    single_source: bool = False

    @property
    def ret(self) -> float:
        """Return beyond the bar, per unit of capital."""
        return (self.edge - self.required) / self.price


def opportunities(race: Race, fv: FairValue, quotes: Mapping[str, Quote], cfg: Settings) -> List[Opportunity]:
    required = cfg.conv_min_edge + cfg.conv_unc_mult * fv.uncertainty
    single = len(fv.sources) == 1
    out = []
    for leg in race.legs:
        p = fv.probs.get(leg.party)
        q = quotes.get(leg.exchange_id)
        if p is None or q is None:
            continue
        for side, fair in (("yes", p), ("no", 1 - p)):
            price, x = q.entry_price(side), q.exit_price(side)
            if x is None or x < fair - cfg.conv_price_stop + TICK - 1e-9:
                continue
            if price is not None and price > 0 and fair - price > required + 1e-9:
                out.append(Opportunity(race.key, leg.exchange_id, side, price, fair, required, fair - price,
                                       fv.uncertainty, single))
    return sorted(out, key=lambda o: -o.ret)


def kelly_qty(fair: float, price: float, kelly: float, bankroll: float) -> int:
    if price <= 0 or price >= 1 or fair <= price:
        return 0
    f = (fair - price) / (1 - price)
    return int(kelly * f * bankroll / price)


def entry_intent(opp: Opportunity, book: Book, cfg: Settings) -> Optional[Intent]:
    limit = tick_down(opp.fair - opp.required)
    if limit < TICK:
        return None
    target = kelly_qty(opp.fair, opp.price, cfg.conv_kelly, cfg.deploy_cap)
    if opp.single_source:
        target //= 2
    qty, _ = walk(book.ladder(opp.side, "buy"), limit, target, buy=True, depth_frac=cfg.conv_depth_frac)
    if qty < cfg.min_order_qty:
        return None
    return Intent("conv", opp.race, opp.exchange_id, opp.side, "buy", qty, limit, "conv-entry", fair=opp.fair)


def price_stop_level(h: Holding, cfg: Settings) -> float:
    """The exit price under which the price stop fires: CONV_PRICE_STOP below the fair value at entry."""
    anchor = h.fair_entry if h.fair_entry is not None else h.avg
    return anchor - cfg.conv_price_stop


def _sell(h: Holding, qty: int, limit: float, reason: str) -> Intent:
    return Intent("conv", h.race, h.exchange_id, h.side, "sell", qty, max(TICK, limit), reason)


def exit_intent(h: Holding, fair: Optional[float], unc: float, quote: Optional[Quote], cfg: Settings,
                now: Optional[float] = None, below_since: Optional[float] = None) -> Optional[Intent]:
    """`fair` is the fair value of the held side (None when no fresh one exists). `below_since`: when the exit
    price went under the price stop, if it has stayed there since (the engine keeps track)."""
    if quote is None:
        return None
    x = quote.exit_price(h.side)
    if x is None:
        return None
    entry, qty = h.avg, int(h.qty)
    anchor = h.fair_entry if h.fair_entry is not None else entry
    last = quote.last if h.side == "yes" or quote.last is None else flip(quote.last)
    stop_level = price_stop_level(h, cfg)
    held_there = below_since is not None and now is not None and now - below_since >= cfg.conv_stop_confirm_s
    if x < stop_level and (last is None or last < stop_level or held_there):  # one thin bid alone is not enough
        return _sell(h, qty, tick_down(x - 0.01), "conv-stop")
    if fair is None:
        return None
    if fair < anchor - cfg.conv_stop:
        return _sell(h, qty, tick_down(fair - cfg.conv_stop), "conv-stop")
    aged = now is not None and h.opened_at > 0 and now - h.opened_at >= cfg.conv_max_hold_h * 3600
    if x > entry and x >= fair - cfg.conv_exit_band - 1e-9:
        return _sell(h, qty, x, "conv-exit")
    if aged and x >= fair - unc - 1e-9:
        return _sell(h, qty, x, "conv-time")
    if x <= entry:
        return None
    if (not h.half_taken and x - entry >= cfg.conv_take_half_at * (fair - entry) - 1e-9
            and qty // 2 >= cfg.min_order_qty):
        return _sell(h, qty // 2, x, "conv-half")
    return None
