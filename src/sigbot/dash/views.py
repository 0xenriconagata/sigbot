"""What the dashboard shows (spec 2c §2), computed from the bot's database opened read only, and the feed's.

Profit comes from the code `sigbot report` and `sigbot gate` use: report.py's functions, and a Ledger replay of the
fills on an in-memory store, as report.py does. Nothing here writes to the bot's database or calls the API. Each
view takes (store, cfg, mode, now) and returns plain dicts and lists, ready for JSON.
"""
from __future__ import annotations

import logging
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional

from ..config import Settings
from ..ledger import Ledger
from ..ledger_types import Holding
from ..report import live_pnl, locked_profit, practice_results
from ..store import Store

log = logging.getLogger(__name__)

TRADES_SHOWN = 5000  # newest first; the page says how many there are in all
ENDINGS = {"conv-exit": "target", "conv-stop": "stop", "conv-time": "time limit"}
EPS = 1e-9


def utc_day(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%d")


def ending(reason: str) -> str:
    """How a fair-value round trip ended, from the reason of the trade that closed it."""
    return ENDINGS.get(reason) or ("settled" if reason.startswith("settled") else reason)


def section(fn: Callable[..., Any], *args: Any) -> Any:
    """One part of an answer: its value, or {"error": kind} when it fails, so the rest of the page still works."""
    try:
        return fn(*args)
    except Exception as e:  # noqa: BLE001 - only the kind leaves the server: the text could quote a secret
        log.warning("dashboard: %s failed: %s", getattr(fn, "__name__", "a section"), type(e).__name__)
        return {"error": type(e).__name__}


@dataclass
class Replay:
    trades: List[Dict[str, Any]]  # every fill, oldest first, with the profit a sale realized
    trips: List[Dict[str, Any]]  # closed fair-value round trips, oldest first
    holdings: List[Holding]  # what the fills add up to (report.py values these)


def replay(store: Store, mode: str) -> Replay:
    """The fills of `mode` booked again on an in-memory ledger, as report.py does. A sale the replay cannot match
    (the books were corrected by reconciliation) is listed without a profit and does not end a round trip."""
    ledger = Ledger(Store(":memory:"), mode, 0.0)
    contested = store.contested_fills() if mode == "paper" else set()
    trades: List[Dict[str, Any]] = []
    trips: List[Dict[str, Any]] = []
    open_trips: Dict[tuple, Dict[str, Any]] = {}
    for f in store.fills(mode):
        try:
            profit: Optional[float] = ledger.apply(f)
        except ValueError:
            profit = None
        trades.append({"ts": f.ts, "strategy": f.strategy, "race": f.race, "exchange": f.exchange_id,
                       "side": f.side, "action": f.action, "qty": f.qty, "price": f.price, "reason": f.reason,
                       "fair": f.fair, "profit": profit if f.action == "sell" else None,
                       "contested": (f.ts, f.exchange_id, f.side, f.action) in contested})
        if f.strategy != "conv" or profit is None:
            continue
        key = (f.strategy, f.race, f.exchange_id, f.side)
        trip = open_trips.setdefault(key, {"race": f.race, "side": f.side, "exchange": f.exchange_id,
                                           "opened": f.ts, "qty": 0.0, "profit": 0.0})
        if f.action == "buy":
            trip["qty"] += f.qty
        trip["profit"] += profit
        if key not in ledger.holdings:  # sold out: the round trip is over
            trip.update(closed=f.ts, ending=ending(f.reason))
            trips.append(open_trips.pop(key))
    return Replay(trades, trips, ledger.snapshot())


def realized(trades: List[Dict[str, Any]]) -> Dict[str, float]:
    out = {"arb": 0.0, "conv": 0.0}
    for t in trades:
        if t["profit"] is not None:
            out[t["strategy"]] = out.get(t["strategy"], 0.0) + t["profit"]
    return out


def trip_stats(trips: List[Dict[str, Any]]) -> Dict[str, Any]:
    wins = [t["profit"] for t in trips if t["profit"] > EPS]
    losses = [t["profit"] for t in trips if t["profit"] < -EPS]
    endings: Dict[str, int] = defaultdict(int)
    for t in trips:
        endings[t["ending"]] += 1
    return {"count": len(trips), "wins": len(wins), "losses": len(losses),
            "win_rate": len(wins) / len(trips) if trips else None,
            "avg_win": sum(wins) / len(wins) if wins else None,
            "avg_loss": sum(losses) / len(losses) if losses else None, "endings": dict(endings)}


def baskets(holdings: List[Holding]) -> List[Dict[str, Any]]:
    """One row per race with a basket held, with the profit it locks (report.locked_profit)."""
    by_race: Dict[str, List[Holding]] = defaultdict(list)
    for h in holdings:
        if h.strategy == "arb":
            by_race[h.race].append(h)
    out = []
    for race, legs in sorted(by_race.items()):
        sets, profit = locked_profit(legs)
        out.append({"race": race, "legs": len(legs), "sets": sets, "cost": sum(h.cost for h in legs),
                    "locked": profit, "opened_at": min(h.opened_at for h in legs) or None})
    return out


def trades_view(store: Store, cfg: Settings, mode: str, now: float) -> Dict[str, Any]:
    """Every trade of `mode`, newest first (at most TRADES_SHOWN), with the profit each sale realized."""
    rows = replay(store, mode).trades
    return {"total": len(rows), "trades": rows[::-1][:TRADES_SHOWN]}


def _practice(store: Store, cfg: Settings) -> Dict[str, Any]:
    p = practice_results(store, cfg)
    return {"trips": {"uncontested": p.trips[False], "contested": p.trips[True]},
            "locked": {"uncontested": p.locked[False], "contested": p.locked[True]},
            "uncontested_pnl": p.uncontested_pnl, "contested": p.contested, "checked": p.checked}


def _live(store: Store) -> Dict[str, Any]:
    return {"pnl": live_pnl(store)}


def results_view(store: Store, cfg: Settings, mode: str, now: float) -> Dict[str, Any]:
    r = replay(store, mode)
    days: Dict[str, Dict[str, float]] = defaultdict(lambda: {"arb": 0.0, "conv": 0.0})
    for t in r.trades:
        if t["profit"] is not None:
            day = days[utc_day(t["ts"])]
            day[t["strategy"]] = day.get(t["strategy"], 0.0) + t["profit"]
    return {"days": [{"day": d, **v} for d, v in sorted(days.items())], "realized": realized(r.trades),
            "round_trips": {**trip_stats(r.trips), "list": r.trips[::-1]}, "baskets": baskets(r.holdings),
            "practice": section(_practice, store, cfg) if mode == "paper" else None,
            "live": section(_live, store) if mode == "live" else None}
