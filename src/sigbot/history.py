"""`sigbot history`: the gap study run on what already happened (the spec's go/no-go check).

`sigbot analyze` needs days of recorded quotes; this reads the tournament's hourly trade candles
(GET /exchanges/{id}/price-history) and Kalshi's hourly candles since the tournament began, for every mapped
party with a Kalshi ticker, and runs the same episode study. The tournament side is the last trade of each hour
(there is no bid/ask history), carried forward through hours without trades; Kalshi's side is the mid of its
closing bid and ask, skipped while wider than REF_MAX_SPREAD. Both are stamped at the end of their hour.
Reads: one per party on the tournament API, paced by the caller's client (a running bot keeps its budget), and
one per party on Kalshi's public API.
"""
from __future__ import annotations

import logging
from typing import Dict, List, Sequence

from . import analyze
from .config import Settings
from .sig.models import Candle

log = logging.getLogger(__name__)
HOUR = 3600.0


def sig_points(candles: Sequence[Candle]) -> List[analyze.Point]:
    """End-of-hour trade prices; an hour without trades adds nothing (the last price carries forward)."""
    return [(c.ts + HOUR, c.close, c.close) for c in candles if c.close is not None]


def run(api, kalshi, mapping: Dict[str, list], catalog_legs: Dict[str, Dict[str, str]], cfg: Settings,
        start: float, now: float) -> str:
    eps: List[analyze.Episode] = []
    failed = parties = 0
    for race, rows in sorted(mapping.items()):
        for row in rows:
            ex = catalog_legs.get(race, {}).get(row.party)
            if not ex or not row.kalshi or row.status == "off":
                continue
            parties += 1
            try:
                sig = sig_points(api.price_history(ex, start))
                ref = kalshi.candles(row.kalshi, start, now)
            except Exception as e:  # one unreadable party must not cost the whole study
                failed += 1
                log.warning("history of %s/%s not read: %s: %s", race, row.party, type(e).__name__, e)
                continue
            if sig and ref:
                eps += analyze.episodes(f"{race}/{row.party}", sig, ref, now, cfg.ref_max_spread)
    head = f"History since the tournament began: {parties} parties with a Kalshi market"
    if failed:
        head += f" ({failed} parties could not be read)"
    return head + "\n" + analyze.summary(eps)
