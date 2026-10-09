"""Fair value of each party in a race, from Kalshi and Polymarket.

Per source: each mapped party's mid. The tournament's "Will party X win" market pays on the
unconditional probability, so mids are NOT scaled up when they sum to less than 1 (the remainder
is an unlisted candidate); they are only scaled down when they sum to more than 1 (overround).
A source is used only when every mapped party has a usable quote (spread ≤ REF_MAX_SPREAD, enough
depth, fresh) and the listed parties hold at least 1 − REF_MAX_OTHER of the probability. A long
shot with no bid but an ask ≤ 0.05 counts as mid = ask / 2.
Blend: log-odds average weighted by 1 / spread², no source above 70%. Uncertainty: the widest
half-spread plus half the disagreement between sources, + 0.01 when only one source is usable.
Sources disagreeing by more than REF_MAX_DISAGREE usually means a mapping mistake, so no fair
value is given.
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
    if q.bid is not None and q.ask is not None:
        return (q.bid + q.ask) / 2, q.ask - q.bid
    if q.bid is None and q.ask is not None and q.ask <= 0.05:
        return q.ask / 2, q.ask
    if q.ask is None and q.bid is not None and q.bid >= 0.95:
        return (q.bid + 1) / 2, 1 - q.bid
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


def fair_value(race: str, rows: Sequence[MapRow], quotes: Mapping[str, RefQuote], now: float,
               cfg: Settings) -> Optional[FairValue]:
    rows = [r for r in rows if r.status != "off"]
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
    weights = {s: 1 / max(v[1], 0.01) ** 2 for s, v in got.items()}
    total_w = sum(weights.values())
    if len(weights) > 1:  # no single source dominates: a one-tick Polymarket book is not worth 10× Kalshi
        weights = {s: min(w, 0.7 * total_w) for s, w in weights.items()}
        total_w = sum(weights.values())
    probs = {p: sigmoid(sum(weights[s] * logit(got[s][0][p]) for s in got) / total_w) for p in parties}
    norm = sum(probs.values())
    if norm > 1:
        probs = {p: v / norm for p, v in probs.items()}
    uncertainty = max(v[1] for v in got.values()) / 2 + disagreement / 2 + (0.01 if len(got) == 1 else 0.0)
    return FairValue(race, probs, uncertainty, tuple(sorted(got)), min(v[2] for v in got.values()), disagreement)
