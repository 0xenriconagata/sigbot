"""`sigbot analyze`: does the tournament's price follow real money, and how fast?

From the recorded quote changes, for each mapped party: a gap episode opens when the tournament's
mid and the reference mid are more than OPEN_GAP apart, and closes when they are within CLOSED_GAP.
A quote wider than REF_MAX_SPREAD (reference) or 0.10 (tournament) says little about value: while
either side's current quote is that wide, nothing opens or closes.
For each episode: hours to close, and how much of the closing came from the tournament's price
moving towards the reference (what pays a convergence trade) versus the reference moving (holding
would not have paid). A price that moved away from the other gets no credit. An episode still open
counts as observed until the last time the bot was known to be running, not its last price change.
This, not practice P&L alone, is what the live decision should rest on.
"""
from __future__ import annotations

import statistics
from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence, Tuple

from .config import Settings
from .ledger import WIDE_SPREAD

Point = Tuple[float, Optional[float], Optional[float]]  # (ts, bid, ask)
OPEN_GAP = 0.03
CLOSED_GAP = 0.015


@dataclass
class Episode:
    key: str
    start: float
    gap0: float  # tournament mid − reference mid at the start
    closed_after_h: Optional[float] = None
    by_sig: Optional[float] = None  # share of the closing done by the tournament's price, 0..1
    observed_h: float = 0.0


def _mid(p: Optional[Point], max_spread: float) -> Optional[float]:
    if p is None or p[1] is None or p[2] is None or round(p[2] - p[1], 9) > max_spread:
        return None
    return (p[1] + p[2]) / 2


def _share_by_sig(gap0: float, sig0: float, ref0: float, s: float, r: float) -> Optional[float]:
    """Signed: the tournament closes the gap by moving towards the reference, the reference by moving towards
    the tournament. A move away earns no credit, so the share is clipped to 0..1."""
    sign = 1.0 if gap0 > 0 else -1.0
    by_sig, by_ref = -sign * (s - sig0), sign * (r - ref0)
    closed = by_sig + by_ref  # = |gap0| − |gap| > 0 for a closed episode
    if closed <= 0:
        return None
    return min(1.0, max(0.0, by_sig / closed))


def episodes(key: str, sig: Sequence[Point], ref: Sequence[Point], end_ts: Optional[float] = None,
             ref_max_spread: float = Settings.ref_max_spread) -> List[Episode]:
    """Walk both step series in time order. `end_ts`: the last time the bot was known to be running (series
    store only changes, so an unchanged open gap would otherwise look observed for no time at all)."""
    out: List[Episode] = []
    i = j = 0
    cur_sig: Optional[Point] = None
    cur_ref: Optional[Point] = None
    open_ep: Optional[Episode] = None
    sig0 = ref0 = 0.0
    while i < len(sig) or j < len(ref):
        if j >= len(ref) or (i < len(sig) and sig[i][0] <= ref[j][0]):
            cur_sig, i = sig[i], i + 1
            ts = cur_sig[0]
        else:
            cur_ref, j = ref[j], j + 1
            ts = cur_ref[0]
        s, r = _mid(cur_sig, WIDE_SPREAD), _mid(cur_ref, ref_max_spread)
        if s is None or r is None:
            continue
        gap = s - r
        if open_ep is None:
            if abs(gap) > OPEN_GAP:
                open_ep = Episode(key, ts, gap)
                sig0, ref0 = s, r
                out.append(open_ep)
            continue
        open_ep.observed_h = (ts - open_ep.start) / 3600
        if abs(gap) <= CLOSED_GAP:
            open_ep.closed_after_h = open_ep.observed_h
            open_ep.by_sig = _share_by_sig(open_ep.gap0, sig0, ref0, s, r)
            open_ep = None
    if open_ep is not None and end_ts is not None:
        open_ep.observed_h = max(open_ep.observed_h, (end_ts - open_ep.start) / 3600)
    return out


def summary(eps: List[Episode]) -> str:
    if not eps:
        return "No gap episodes recorded yet (a gap is a tournament mid more than 3 points from the reference)."
    lines = [f"{len(eps)} gap episodes across {len({e.key for e in eps})} party markets"]
    closed = [e for e in eps if e.closed_after_h is not None]
    if closed:
        lines.append(f"closed: {len(closed)} of {len(eps)}, median after "
                     f"{statistics.median(e.closed_after_h for e in closed):.1f} h (among the closed ones)")
    for h in (1, 6, 24):
        seen = [e for e in eps if e.observed_h >= h or (e.closed_after_h is not None and e.closed_after_h <= h)]
        if seen:
            n = sum(1 for e in seen if e.closed_after_h is not None and e.closed_after_h <= h)
            lines.append(f"closed within {h:>2} h: {n} of {len(seen)} observed that long ({n / len(seen):.0%})")
    via = [e.by_sig for e in closed if e.by_sig is not None]
    if via:
        lines.append(f"the tournament's price did {statistics.mean(via):.0%} of the closing on average "
                     f"(the rest was the reference moving towards the tournament)")
    lines.append("\nkey                 gap0    closed   by tournament")
    for e in sorted(eps, key=lambda e: e.start)[-25:]:
        c = "    -" if e.closed_after_h is None else f"{e.closed_after_h:5.1f}h"
        b = "   -" if e.by_sig is None else f"{e.by_sig:4.0%}"
        lines.append(f"{e.key:18} {e.gap0:+.3f}  {c}   {b}")
    return "\n".join(lines)


def share_by_tournament(eps: List[Episode]) -> Optional[float]:
    """Of the gaps that closed, the average share the tournament's price did (None: none closed yet)."""
    via = [e.by_sig for e in eps if e.closed_after_h is not None and e.by_sig is not None]
    return statistics.mean(via) if via else None


def run(store, mapping: Dict[str, list], catalog_legs: Dict[str, Dict[str, str]], cfg: Settings) -> str:
    return summary(collect(store, mapping, catalog_legs, cfg))


def collect(store, mapping: Dict[str, list], catalog_legs: Dict[str, Dict[str, str]], cfg: Settings) -> List[Episode]:
    """mapping: race → [MapRow]; catalog_legs: race → {party: exchange_id}. One series in memory at a time."""
    end_ts = store.last_ts()  # the bot was running at least until its last recorded quote or equity heartbeat
    eps: List[Episode] = []
    for race, rows in mapping.items():
        for row in rows:
            ex = catalog_legs.get(race, {}).get(row.party)
            if not ex or not row.kalshi or row.status == "off":
                continue
            sig, ref = store.sig_series(ex), store.ref_series(row.kalshi)
            if sig and ref:
                eps += episodes(f"{race}/{row.party}", sig, ref, end_ts, cfg.ref_max_spread)
    return eps
