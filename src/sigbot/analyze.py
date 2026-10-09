"""`sigbot analyze`: does the tournament's price follow real money, and how fast?

From the recorded quote changes, for each mapped party: a gap episode opens when the tournament's
mid and the reference mid are more than OPEN_GAP apart, and closes when they are within CLOSED_GAP.
For each episode: hours to close, and how much of the closing came from the tournament's price
moving (what pays a convergence trade) versus the reference moving (holding would not have paid).
This, not practice P&L alone, is what the live decision should rest on.
"""
from __future__ import annotations

import statistics
from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence, Tuple

Point = Tuple[float, Optional[float], Optional[float]]  # (ts, bid, ask)
OPEN_GAP = 0.03
CLOSED_GAP = 0.015


@dataclass
class Episode:
    key: str
    start: float
    gap0: float  # tournament mid − reference mid at the start
    closed_after_h: Optional[float] = None
    by_sig: Optional[float] = None  # share of the closing done by the tournament's price
    observed_h: float = 0.0


def _mid(p: Optional[Point]) -> Optional[float]:
    if p is None or p[1] is None or p[2] is None:
        return None
    return (p[1] + p[2]) / 2


def episodes(key: str, sig: Sequence[Point], ref: Sequence[Point]) -> List[Episode]:
    """Walk both step series in time order."""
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
        s, r = _mid(cur_sig), _mid(cur_ref)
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
            moved_sig, moved_ref = abs(s - sig0), abs(r - ref0)
            open_ep.closed_after_h = open_ep.observed_h
            open_ep.by_sig = moved_sig / (moved_sig + moved_ref) if moved_sig + moved_ref > 0 else None
            open_ep = None
    return out


def summary(eps: List[Episode]) -> str:
    if not eps:
        return "No gap episodes recorded yet (a gap is a tournament mid more than 3 points from the reference)."
    lines = [f"{len(eps)} gap episodes across {len({e.key for e in eps})} party markets"]
    closed = [e for e in eps if e.closed_after_h is not None]
    if closed:
        lines.append(f"closed: {len(closed)} of {len(eps)}, median after {statistics.median(e.closed_after_h for e in closed):.1f} h")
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


def run(store, mapping: Dict[str, list], catalog_legs: Dict[str, Dict[str, str]]) -> str:
    """mapping: race → [MapRow]; catalog_legs: race → {party: exchange_id}."""
    eps: List[Episode] = []
    for race, rows in mapping.items():
        for row in rows:
            ex = catalog_legs.get(race, {}).get(row.party)
            if not ex or not row.kalshi or row.status == "off":
                continue
            sig, ref = store.sig_series(ex), store.ref_series(row.kalshi)
            if sig and ref:
                eps += episodes(f"{race}/{row.party}", sig, ref)
    return summary(eps)
