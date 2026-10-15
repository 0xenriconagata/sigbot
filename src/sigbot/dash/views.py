"""What the dashboard shows (spec 2c §2), computed from the bot's database opened read only, and the feed's.

Profit comes from the code `sigbot report` and `sigbot gate` use: report.py's functions, and a Ledger replay of the
fills on an in-memory store, as report.py does. Nothing here writes to the bot's database or calls the API. Each
view takes (store, cfg, mode, now) and returns plain dicts and lists, ready for JSON.
"""
from __future__ import annotations

import json
import logging
import sqlite3
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from .. import gate
from ..config import STAGE_CAPS, Settings
from ..feed.report import READY_FRESH_S
from ..ledger import Ledger, value_of
from ..ledger_types import Holding
from ..reconcile import EXTERNAL_KEY
from ..report import expected_at_settlement, fav_fair_now, live_pnl, locked_profit, practice_results
from ..sig.models import Quote
from ..store import Store

log = logging.getLogger(__name__)

TRADES_SHOWN = 5000  # newest first; the page says how many there are in all
ENDINGS = {"conv-exit": "target", "conv-stop": "stop", "conv-time": "time limit"}
EPS = 1e-9
RUNNING_S = 60.0  # the bot's last cycle at most this long ago: running (4 cycles)
STOPPED_S = 300.0  # late up to this; stopped beyond
DAY = 86_400.0
RECENT = 10  # trades on the overview
EVENTS = 5  # warnings and errors on the overview
GAP_STUDY = "gap study: run `sigbot gate` on the server (it needs the market list from the API)"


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
    out = {"arb": 0.0, "fav": 0.0, "conv": 0.0}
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
    days: Dict[str, Dict[str, float]] = defaultdict(lambda: {"arb": 0.0, "fav": 0.0, "conv": 0.0})
    for t in r.trades:
        if t["profit"] is not None:
            day = days[utc_day(t["ts"])]
            day[t["strategy"]] = day.get(t["strategy"], 0.0) + t["profit"]
    return {"days": [{"day": d, **v} for d, v in sorted(days.items())], "realized": realized(r.trades),
            "round_trips": {**trip_stats(r.trips), "list": r.trips[::-1]}, "baskets": baskets(r.holdings),
            "practice": section(_practice, store, cfg) if mode == "paper" else None,
            "live": section(_live, store) if mode == "live" else None}


def _kv_json(store: Store, key: str) -> Any:
    raw = store.get_kv(key)
    try:
        return json.loads(raw) if raw else None
    except ValueError:
        return None


def status(store: Store, cfg: Settings, now: float) -> Dict[str, Any]:
    """The bot's state from the status its last cycle saved (engine._save_status), and its controls. The page ages
    `last_cycle` itself between updates, with the same thresholds."""
    beats = [b for b in (_kv_json(store, f"status:{m}") for m in ("live", "paper"))
             if isinstance(b, dict) and isinstance(b.get("ts"), (int, float))]
    beat = max(beats, key=lambda b: b["ts"], default=None)
    last = float(beat["ts"]) if beat else None
    age = None if last is None else now - last
    state = "stopped" if age is None or age > STOPPED_S else "late" if age > RUNNING_S else "running"
    return {"state": state, "last_cycle": last, "stage": str(beat.get("stage")) if beat else cfg.stage,
            "loss_stopped": bool(beat and beat.get("loss_stopped")),
            "paused": store.get_kv("control:paused") == "1", "stop_on": store.get_kv("control:stopped") == "1",
            "kill": Path(cfg.kill_file).exists(), "running_s": RUNNING_S, "stopped_s": STOPPED_S}


def feed_status(feed: Optional[sqlite3.Connection], now: float) -> Dict[str, Any]:
    """The feed recorder: recording while its last recorded minute ended at most READY_FRESH_S ago (feed-report's
    cut). `feed` is its database opened read only, or None when there is none."""
    if feed is None:
        return {"state": "not installed", "last": None, "silent_s": READY_FRESH_S}
    last = feed.execute("SELECT MAX(minute) FROM feed_minutes").fetchone()[0]
    end = None if last is None else float(last) + 60
    state = "recording" if end is not None and now - end <= READY_FRESH_S else "silent"
    return {"state": state, "last": end, "silent_s": READY_FRESH_S}


def _quotes(store: Store, exchanges) -> Dict[str, Quote]:
    """The last prices the bot recorded for these exchanges."""
    out = {}
    for ex in sorted(exchanges):
        row = store.latest_sig_quote(ex)
        if row:
            out[ex] = Quote(ex, "", *row)
    return out


def _owner(store: Store) -> List[Holding]:
    """Your own live positions as reconciliation saved them (exchange → shares, YES positive). Their cost is not
    saved: one without a recorded price counts at 0."""
    saved = _kv_json(store, EXTERNAL_KEY)
    if not isinstance(saved, dict):
        return []
    return [Holding("owner", "", ex, "yes" if q > 0 else "no", abs(q), 0.0) for ex, q in sorted(saved.items())
            if isinstance(q, (int, float)) and abs(q) >= 0.5]


def account(store: Store, cfg: Settings, mode: str, now: float) -> Dict[str, Any]:
    """The tiles: the bot's equity formula (cash, its holdings and, live, your positions, at the last recorded exit
    prices), today's change at the mid against the 00:00 UTC baseline (as the loss stop marks it), the caps."""
    holdings = store.load_holdings(mode)
    owner = _owner(store) if mode == "live" else []
    quotes = _quotes(store, {h.exchange_id for h in holdings + owner})
    saved = store.get_cash(mode)
    cash = saved if saved is not None else (cfg.paper_start_cash if mode == "paper" else 0.0)
    value = cash + value_of(holdings, quotes) + value_of(owner, quotes)
    mid = cash + value_of(holdings, quotes, "mid") + value_of(owner, quotes, "mid")
    if mode == "paper":
        start: Optional[float] = cfg.paper_start_cash
    else:
        first = store.first_equity("live")
        start = first[2] if first else None
    raw = store.get_kv(f"{mode}:day_start_equity")
    day_start = float(raw) if raw else None
    return {"value": value, "start": start, "change": None if start is None else value - start,
            "today": None if day_start is None else mid - day_start,
            "loss_stop": None if day_start is None else -cfg.daily_loss_frac * day_start,
            "at_work": sum(h.cost for h in holdings),
            "cap": STAGE_CAPS["paper"] if mode == "paper" else (cfg.deploy_cap if cfg.live else None),
            "cash": cash, "floor": cfg.cash_floor, "owner_positions": len(owner)}


def positions(store: Store, mode: str) -> List[Dict[str, Any]]:
    """What the bot holds now: fair-value holdings at their last recorded exit price; one row per basket."""
    holdings = store.load_holdings(mode)
    quotes = _quotes(store, {h.exchange_id for h in holdings if h.strategy != "arb"})
    rows = []
    for h in holdings:
        if h.strategy == "arb":
            continue
        q = quotes.get(h.exchange_id)
        px = q.exit_price(h.side) if q else None
        rows.append({"race": h.race, "strategy": h.strategy, "exchange": h.exchange_id, "side": h.side,
                     "qty": h.qty, "avg": h.avg, "now": px, "pnl": None if px is None else h.qty * px - h.cost,
                     "opened_at": h.opened_at or None, "fair_entry": h.fair_entry})
    for b in baskets(holdings):
        rows.append({"race": b["race"], "strategy": "arb", "exchange": None, "side": "no", "legs": b["legs"],
                     "qty": b["sets"], "avg": b["cost"] / b["sets"] if b["sets"] else None, "now": None,
                     "pnl": b["locked"], "opened_at": b["opened_at"], "fair_entry": None})
    return sorted(rows, key=lambda r: (r["race"], r["strategy"]))


def strategies(store: Store, r: Replay, mode: str) -> Dict[str, Dict[str, float]]:
    """Per strategy: realized profit, and what is open (baskets: locked profit; favourites and fair value: open
    positions at their last exit price, 0 without one). Together: report.live_pnl. Favourites also carry the profit
    expected at settlement at their latest fair values (the ones they were bought at when none was saved)."""
    done = realized(r.trades)
    held = [h for h in r.holdings if h.strategy in ("fav", "conv")]
    quotes = _quotes(store, {h.exchange_id for h in held})

    def at_exit(strategy: str) -> float:
        total = 0.0
        for h in held:
            q = quotes.get(h.exchange_id) if h.strategy == strategy else None
            px = q.exit_price(h.side) if q else None
            total += h.qty * px - h.cost if px is not None else 0.0
        return total

    return {"arb": {"realized": done["arb"], "open": sum(b["locked"] for b in baskets(r.holdings))},
            "fav": {"realized": done["fav"], "open": at_exit("fav"),
                    "expected": expected_at_settlement(held, fav_fair_now(store, mode))},
            "conv": {"realized": done["conv"], "open": at_exit("conv")}}


def redact(text: str, cfg: Settings) -> str:
    """An event's message as the page may show it: the API key and the Telegram token blanked, 300 characters."""
    for secret in (cfg.sig_api_key, cfg.telegram_token):
        if secret and len(secret) >= 8:  # a real secret; a short test value would blank ordinary words
            text = text.replace(secret, "<secret>")
    return text[:300]


def next_gate(store: Store, cfg: Settings, now: float) -> Optional[Dict[str, Any]]:
    """The gate `sigbot gate` shows (the next stage's), except the live40 gap study: it needs the market list from
    the API, which the dashboard never calls, so its check is left to `sigbot gate`."""
    stage = cfg.stage if cfg.live and gate.entered(store, cfg.stage) is None else gate.NEXT.get(cfg.stage)
    if stage is None:
        return None
    found = gate.check(stage, store, cfg, now).checks
    checks: List[Dict[str, Any]] = [{"ok": ok, "text": text} for ok, text in found]
    if stage == "live40" and checks and checks[-1]["text"].startswith("gap study"):
        checks[-1] = {"ok": None, "text": GAP_STUDY}
    known = [c["ok"] for c in checks if c["ok"] is not None]
    is_open = False if not all(known) else (None if len(known) < len(checks) else True)
    return {"stage": stage, "open": is_open, "checks": checks}


def health(store: Store, cfg: Settings, mode: str, now: float) -> Dict[str, Any]:
    events = store.events_since(now - DAY)
    shown = [e for e in events if e[1] in ("error", "warning")][-EVENTS:][::-1]
    orders = store.pending_orders() if mode == "live" else []
    return {"errors": sum(1 for e in events if e[1] == "error"),
            "warnings": sum(1 for e in events if e[1] == "warning"),
            "events": [{"ts": ts, "level": lv, "kind": kind, "message": redact(msg, cfg)}
                       for ts, lv, kind, msg in shown],
            "orders": [{"race": o.race, "side": o.side, "action": o.action, "qty": o.qty, "limit": o.limit,
                        "reason": o.reason, "placed_at": o.placed_at, "state": o.state} for o in orders],
            "gate": section(next_gate, store, cfg, now)}


def smart_score(store: Store) -> Optional[Dict[str, Any]]:
    """The latest Smart Score the bot saved (once a day, at 00:00 UTC)."""
    rows = _kv_json(store, "smart_score")
    if not isinstance(rows, list) or not rows or not isinstance(rows[0], dict):
        return None
    r = rows[0]
    return {"score": r.get("smartScoreDecayed"), "rank": r.get("rank"), "total": r.get("totalTraders"),
            "elite": r.get("isElite")}


def overview(store: Store, cfg: Settings, mode: str, now: float) -> Dict[str, Any]:
    r = section(replay, store, mode)
    failed = isinstance(r, dict)
    return {"account": section(account, store, cfg, mode, now),
            "smart_score": section(smart_score, store),
            "equity": section(store.equity_series, mode),
            "positions": section(positions, store, mode),
            "recent": r if failed else r.trades[::-1][:RECENT],
            "strategies": r if failed else section(strategies, store, r, mode),
            "round_trips": r if failed else trip_stats(r.trips),
            "health": section(health, store, cfg, mode, now)}
