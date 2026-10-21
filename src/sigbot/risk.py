"""Hard limits that override whatever the strategies want.

Exits always pass: they only reduce risk. Entries are taken in the order given and shrunk to fit:
  - nothing new while paused / stopped / the KILL file exists, or after the daily loss stop;
  - cash never drops below CASH_FLOOR (0 by default);
  - total open cost ≤ the stage's deploy cap; per race ≤ RACE_CAP_FRAC of it; favourites ≤ Settings.fav_cap
    (FAV_CAP_FRAC of the cap, at most of FAV_SIZING_CAP); baskets ≤ Settings.arb_cap (what the favourites leave);
  - |Democrat-direction minus Republican-direction cost| ≤ NET_CAP_FRAC of it (one national bet);
  - a basket's legs are scaled together, and anything under MIN_ORDER_QTY is dropped.
`room` gives the same answer for one candidate, so the engine can skip a race already at its caps before it spends
a book read on it (practice review 2026-10-15: two capped baskets took every read for days).
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field, replace
from typing import Dict, List, Mapping, Optional, Tuple

from .config import Settings
from .ledger import Ledger
from .ledger_types import Intent, direction


@dataclass(frozen=True)
class RiskState:
    cash: float
    equity: float
    day_start_equity: float
    paused: bool


@dataclass
class _AtWork:
    """What is at work, kept up to date while one call approves entries one after another."""
    spendable: float
    total: float
    net: float
    by_race: Dict[str, float] = field(default_factory=lambda: defaultdict(float))
    by_strategy: Dict[str, float] = field(default_factory=lambda: defaultdict(float))

    def add(self, strategy: str, race: str, d: int, cost: float) -> None:
        self.spendable -= cost
        self.total += cost
        self.net += d * cost
        self.by_race[race] += cost
        self.by_strategy[strategy] += cost


class RiskManager:
    def __init__(self, cfg: Settings, ledger: Ledger, party_of_exchange: Mapping[str, str]):
        self.cfg = cfg
        self.ledger = ledger
        self.party_of = party_of_exchange

    def loss_stopped(self, s: RiskState) -> bool:
        return s.equity <= s.day_start_equity * (1 - self.cfg.daily_loss_frac) + 1e-6  # trips at exactly 3%

    def _at_work(self, cash: float) -> _AtWork:
        w = _AtWork(cash - self.cfg.cash_floor, self.ledger.cost(), self.ledger.net_direction(self.party_of))
        for h in self.ledger.snapshot():
            w.by_race[h.race] += h.cost
            w.by_strategy[h.strategy] += h.cost
        return w

    def _direction(self, strategy: str, exchange_id: Optional[str], side: Optional[str]) -> int:
        if strategy == "arb" or exchange_id is None or side is None:
            return 0  # a basket is hedged; an unnamed side is left out (room() can then only be too generous)
        return direction(self.party_of.get(exchange_id), side)

    def _room(self, w: _AtWork, strategy: str, race: str, d: int) -> float:
        cfg, cap = self.cfg, self.cfg.deploy_cap
        room = min(w.spendable, cap - w.total, cap * cfg.race_cap_frac - w.by_race[race])
        limit = {"arb": cfg.arb_cap, "fav": cfg.fav_cap}.get(strategy)
        if limit is not None:
            room = min(room, limit - w.by_strategy[strategy])
        if d:
            room = min(room, cap * cfg.net_cap_frac - d * w.net)
        return room

    def room(self, strategy: str, race: str, cash: float, exchange_id: Optional[str] = None,
             side: Optional[str] = None) -> float:
        """The most a new entry in `race` may cost now (0 or less: nothing). Pause, KILL and the daily loss stop are
        approve()'s business: they block every entry alike."""
        return self._room(self._at_work(cash), strategy, race, self._direction(strategy, exchange_id, side))

    def approve(self, intents: List[Intent], s: RiskState) -> Tuple[List[Intent], List[str]]:
        exits = [i for i in intents if not i.is_entry]
        entries = [i for i in intents if i.is_entry]
        if not entries:
            return exits, []
        if s.paused or self.cfg.kill_file.exists():
            return exits, ["paused: no new entries"]
        if self.loss_stopped(s):
            return exits, ["daily loss stop: no new entries until 00:00 UTC"]
        w = self._at_work(s.cash)
        approved: List[Intent] = []
        notes: List[str] = []
        for group in _groups(entries):
            first = group[0]
            cost = sum(i.max_cost for i in group)
            d = self._direction(first.strategy, first.exchange_id, first.side)
            room = self._room(w, first.strategy, first.race, d)
            scale = min(1.0, max(0.0, room) / cost) if cost > 0 else 0.0
            qty = int(min(i.qty for i in group) * scale)
            if qty < self.cfg.min_order_qty:
                notes.append(f"{first.race} {first.reason}: no room ({room:.0f} for {cost:.0f})")
                continue
            scaled = [replace(i, qty=qty) for i in group]
            w.add(first.strategy, first.race, d, sum(i.max_cost for i in scaled))
            approved += scaled
        return exits + approved, notes


def _groups(entries: List[Intent]) -> List[List[Intent]]:
    out: Dict[str, List[Intent]] = {}
    for n, i in enumerate(entries):
        out.setdefault(i.group or f"single:{n}", []).append(i)
    return list(out.values())
