"""Fair value of each party in a race, from Kalshi and Polymarket.

Per source: each mapped party's mid. The tournament's "Will party X win" market pays on the
unconditional probability, so mids are NOT scaled up when they sum to less than 1 (the remainder
is an unlisted candidate); they are only scaled down when they sum to more than 1 (overround).
A source is used only when every mapped party has a usable quote (spread ≤ REF_MAX_SPREAD, enough
depth, fresh) and the listed parties hold at least 1 − REF_MAX_OTHER of the probability. A long
shot with no bid but an ask ≤ 0.05 counts as mid = ask / 2 with spread ask / 2 (and a bid ≥ 0.95
with no ask as mid (1 + bid) / 2); a crossed or non-finite quote is unusable.
Blend: log-odds average weighted by 1 / spread² (spreads floored at 0.01), with no source above
70% of the weight. Uncertainty: the widest half-spread plus half the disagreement between sources,
+ 0.01 when only one source is usable. Sources disagreeing by more than REF_MAX_DISAGREE usually
means a mapping mistake, so no fair value is given.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Dict, Mapping, Optional, Sequence, Tuple

from .config import Settings
from .refs.mapping import MapRow
from .refs.models import RefQuote

SOURCES = ("kalshi", "poly")


@dataclass(frozen=True)
class FairValue:
    race: str
    probs: Dict[str, float]  # party → P(that party wins), unconditional; may sum to slightly under 1
    uncertainty: float
    sources: Tuple[str, ...]
    as_of: float  # wall-clock time of the oldest quote used
    disagreement: float


def logit(p: float) -> float:
    p = min(max(p, 1e-4), 1 - 1e-4)
    return math.log(p / (1 - p))


def sigmoid(x: float) -> float:
    return 1 / (1 + math.exp(-x))


def _mid_spread(q: RefQuote) -> Optional[Tuple[float, float]]:
    """(mid, spread) of one quote, or None when it says nothing usable. A one-sided long shot (or near-certainty)
    counts half-way to 0 (or 1), with half that gap as its spread."""
    if any(p is not None and not math.isfinite(p) for p in (q.bid, q.ask)):
        return None
    if q.bid is not None and q.ask is not None:
        return ((q.bid + q.ask) / 2, q.ask - q.bid) if q.bid <= q.ask else None
    if q.bid is None and q.ask is not None and q.ask <= 0.05:
        return q.ask / 2, q.ask / 2
    if q.ask is None and q.bid is not None and q.bid >= 0.95:
        return (q.bid + 1) / 2, (1 - q.bid) / 2
    return None


def source_probs(rows: Sequence[MapRow], quotes: Mapping[str, RefQuote], source: str,
                 cfg: Settings) -> Optional[Tuple[Dict[str, float], float, float]]:
    """(party → normalized probability, widest spread, oldest fetch time) for one source."""
    mids: Dict[str, float] = {}
    widest, oldest = 0.0, math.inf
    for row in rows:
        key = row.kalshi if source == "kalshi" else row.poly
        if not key:
            continue
        q = quotes.get(key)
        if q is None:
            return None
        ms = _mid_spread(q)
        min_depth = cfg.kalshi_min_oi if source == "kalshi" else cfg.poly_min_depth
        if ms is None or ms[1] > cfg.ref_max_spread + 1e-9 or q.depth < min_depth:
            return None
        mids[row.party] = ms[0]
        widest, oldest = max(widest, ms[1]), min(oldest, q.fetched_at)
    total = sum(mids.values())
    if len(mids) < 2 or total < 1 - cfg.ref_max_other:
        return None
    probs = {p: m / total for p, m in mids.items()} if total > 1 else dict(mids)
    return probs, widest, oldest


def capped_shares(weights: Dict[str, float], cap: float = 0.7) -> Dict[str, float]:
    """Weights normalised to sum to 1 with no source above `cap`; any excess goes to the others in proportion."""
    total = sum(weights.values())
    shares = {s: w / total for s, w in weights.items()}
    if len(shares) < 2:
        return shares
    fixed: Dict[str, float] = {}
    while True:
        free = {s: v for s, v in shares.items() if s not in fixed}
        if not free:
            return fixed
        scale = (1 - sum(fixed.values())) / sum(free.values())
        over = [s for s, v in free.items() if v * scale > cap + 1e-12]
        if not over:
            return {**fixed, **{s: v * scale for s, v in free.items()}}
        fixed.update({s: cap for s in over})


def fair_value(race: str, rows: Sequence[MapRow], quotes: Mapping[str, RefQuote], now: float,
               cfg: Settings) -> Optional[FairValue]:
    rows = [r for r in rows if r.status != "off" and r.race == race]
    got = {}
    for s in SOURCES:
        sp = source_probs(rows, quotes, s, cfg)
        if sp is not None and now - sp[2] <= cfg.ref_max_age_s:
            got[s] = sp
    if not got:
        return None
    parties = set.intersection(*(set(v[0]) for v in got.values()))
    if len(parties) < 2:
        return None
    disagreement = max(max(v[0][p] for v in got.values()) - min(v[0][p] for v in got.values()) for p in parties)
    if disagreement > cfg.ref_max_disagree:
        return None
    # 1/spread² weights (spreads floored at 0.01, so a one-tick book is not infinitely precise), capped at 70% each
    shares = capped_shares({s: 1 / max(v[1], 0.01) ** 2 for s, v in got.items()})
    probs = {p: sigmoid(sum(shares[s] * logit(got[s][0][p]) for s in got)) for p in parties}
    norm = sum(probs.values())
    if norm > 1:
        probs = {p: v / norm for p, v in probs.items()}
    uncertainty = max(v[1] for v in got.values()) / 2 + disagreement / 2 + (0.01 if len(got) == 1 else 0.0)
    return FairValue(race, probs, uncertainty, tuple(sorted(got)), min(v[2] for v in got.values()), disagreement)
