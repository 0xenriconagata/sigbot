"""Stage gates (spec §4): when the bot may put more to work.

  live40  at least 2 days of practice, uncontested simulated P&L above 0 (of the strategies STRATEGIES lists, open
          positions at their last bid: report.practice_results), and no error events in the last 2 days;
  live80  at least 2 days in live40, no error events (crashes, position mismatches, unhedged baskets) in the last
          2 days, and the bot's live P&L >= 0;
  live100 at least 1 day in live80, no error events in the last day, and live P&L >= 0.
Plan 2e shortened the ladder (14 days were left) and dropped the live40 gap study (it tested the fair-value short
holds, which are off) and the live80 date (it was for election-week fair-value risk). On 2026-10-21 the owner chose
to start live trading at live40 (live10 removed) and to add live100, the whole balance.
Live P&L is the bot's own (report.live_pnl): realized, locked basket profit, open positions at their last bid; not
the owner's positions, and not baskets marked down by the spread.
A gate is checked when `sigbot run` starts a stage; once live trading in it has begun, a restart (a crash, a
reboot, an update) does not ask again. FORCE_STAGE=<stage> starts that one stage although its gate is closed: the
owner's call (it does not carry over to the next stage).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Optional, Tuple

from .config import Settings
from .report import live_pnl, practice_results
from .store import Store

DAY = 86_400.0
NEXT = {"paper": "live40", "live40": "live80", "live80": "live100"}
PREVIOUS = {"live40": "paper", "live80": "live40", "live100": "live80"}
DAYS_IN_PREVIOUS = {"live80": 2.0, "live100": 1.0}  # days of clean, profitable trading in the stage before


@dataclass
class Gate:
    stage: str
    checks: List[Tuple[bool, str]] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return all(ok for ok, _ in self.checks)

    def text(self) -> str:
        lines = [f"Gate for {self.stage}: {'OPEN' if self.ok else 'CLOSED'}"]
        lines += [f"  {'ok  ' if ok else 'FAIL'} {why}" for ok, why in self.checks]
        return "\n".join(lines)


def entered(store: Store, stage: str) -> Optional[float]:
    """When `sigbot run` first started in `stage` (None: never)."""
    v = store.get_kv(f"stage:entered:{stage}")
    return float(v) if v else None


def enter(store: Store, stage: str, now: float) -> None:
    if entered(store, stage) is None:
        store.set_kv(f"stage:entered:{stage}", repr(now))


def _clean(store: Store, since: float, what: str) -> Tuple[bool, str]:
    errors = store.events_since(since, "error")
    kinds = sorted({e[2] for e in errors})
    return not errors, f"no error events {what}" + (f" ({len(errors)}: {', '.join(kinds)})" if errors else "")


def check(stage: str, store: Store, cfg: Settings, now: float) -> Gate:
    g = Gate(stage)
    if stage == "paper":
        return g
    if PREVIOUS[stage] == "paper":
        first = store.first_equity("paper")
        start = first[0] if first else now
        days = (now - start) / DAY
        pnl = practice_results(store, cfg).uncontested_pnl
        g.checks += [(days >= 2, f"{days:.1f} days of practice (need 2)"),
                     (pnl > 0, f"uncontested simulated P&L {pnl:+,.0f} (need above 0)"),
                     _clean(store, max(start, now - 2 * DAY), "in the last 2 days of practice")]
        return g
    prev = PREVIOUS[stage]
    since = entered(store, prev)
    if since is None:
        g.checks.append((False, f"{prev} has never run"))
        return g
    days, need = (now - since) / DAY, DAYS_IN_PREVIOUS[stage]
    g.checks.append((days >= need, f"{days:.1f} days in {prev} (need {need:g})"))
    g.checks.append(_clean(store, max(since, now - need * DAY),
                           "in the last day" if need == 1 else f"in the last {need:g} days"))
    pnl = live_pnl(store)
    g.checks.append((pnl >= 0, f"live P&L {pnl:+,.0f} (realized, locked basket profit, open positions at their last "
                               "bid; need >= 0)"))
    return g
