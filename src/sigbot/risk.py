"""Hard limits that override whatever the strategies want.

Exits always pass: they only reduce risk. Entries are taken in the order given and shrunk to fit:
  - nothing new while paused / stopped / the KILL file exists, or after the daily loss stop;
  - cash never drops below CASH_FLOOR;
  - total open cost ≤ the stage's deploy cap; per race ≤ RACE_CAP_FRAC of it; baskets ≤ ARB_CAP_FRAC;
  - |Democrat-direction minus Republican-direction cost| ≤ NET_CAP_FRAC of it (one national bet);
  - a basket's legs are scaled together, and anything under MIN_ORDER_QTY is dropped.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, replace
from typing import Dict, List, Mapping, Tuple

from .config import Settings
from .ledger import Ledger
from .ledger_types import Intent, direction


@dataclass(frozen=True)
class RiskState:
    cash: float
    equity: float
    day_start_equity: float
    paused: bool


class RiskManager:
    def __init__(self, cfg: Settings, ledger: Ledger, party_of_exchange: Mapping[str, str]):
        self.cfg = cfg
        self.ledger = ledger
        self.party_of = party_of_exchange

    def loss_stopped(self, s: RiskState) -> bool:
        return s.equity <= s.day_start_equity * (1 - self.cfg.daily_loss_frac) + 1e-6  # trips at exactly 3%

    def approve(self, intents: List[Intent], s: RiskState) -> Tuple[List[Intent], List[str]]:
        exits = [i for i in intents if not i.is_entry]
        entries = [i for i in intents if i.is_entry]
        if not entries:
            return exits, []
        if s.paused or self.cfg.kill_file.exists():
            return exits, ["paused: no new entries"]
        if self.loss_stopped(s):
            return exits, ["daily loss stop: no new entries until 00:00 UTC"]
        cfg, cap = self.cfg, self.cfg.deploy_cap
        spendable = s.cash - cfg.cash_floor
        total = self.ledger.cost()
        arb_cost = self.ledger.cost(strategy="arb")
        race_cost: Dict[str, float] = defaultdict(float)
        for h in self.ledger.holdings.values():
            race_cost[h.race] += h.cost
        net = self.ledger.net_direction(self.party_of)
        approved: List[Intent] = []
        notes: List[str] = []
        for group in _groups(entries):
            first = group[0]
            cost = sum(i.max_cost for i in group)
            room = min(spendable, cap - total, cap * cfg.race_cap_frac - race_cost[first.race])
            if first.strategy == "arb":
                room = min(room, cap * cfg.arb_cap_frac - arb_cost)
                d = 0
            else:
                d = direction(self.party_of.get(first.exchange_id), first.side)
                if d:
                    room = min(room, cap * cfg.net_cap_frac - d * net)
            scale = min(1.0, max(0.0, room) / cost) if cost > 0 else 0.0
            qty = int(min(i.qty for i in group) * scale)
            if qty < cfg.min_order_qty:
                notes.append(f"{first.race} {first.reason}: no room ({room:.0f} for {cost:.0f})")
                continue
            scaled = [replace(i, qty=qty) for i in group]
            used = sum(i.max_cost for i in scaled)
            spendable -= used
            total += used
            race_cost[first.race] += used
            if first.strategy == "arb":
                arb_cost += used
            net += d * used
            approved += scaled
        return exits + approved, notes


def _groups(entries: List[Intent]) -> List[List[Intent]]:
    out: Dict[str, List[Intent]] = {}
    for n, i in enumerate(entries):
        out.setdefault(i.group or f"single:{n}", []).append(i)
    return list(out.values())
