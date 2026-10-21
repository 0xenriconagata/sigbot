"""Stage gates (spec §4): when the bot may put more to work.

  live10  at least 2 days of practice, uncontested simulated P&L above 0 (of the strategies STRATEGIES lists, open
          positions at their last bid: report.practice_results), and no error events in the last 2 days;
  live40  at least 3 days in live10, no error events (crashes, position mismatches, unhedged baskets) in the last
          3 days, the bot's live P&L >= 0, and the gap study showing the tournament's price doing at least half
          of the closing (what pays a fair-value trade);
  live80  at least 3 days in live40, no error events in the last 3 days, live P&L >= 0, and not before
          LIVE80_FROM (election week).
Live P&L is the bot's own (report.live_pnl): realized, locked basket profit, open positions at their last bid; not
the owner's positions, and not baskets marked down by the spread.
A gate is checked when `sigbot run` starts a stage; once live trading in it has begun, a restart (a crash, a
reboot, an update) does not ask again. FORCE_STAGE=<stage> starts that one stage although its gate is closed: the
owner's call (it does not carry over to the next stage).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from typing import Callable, List, Optional, Tuple

from .config import Settings
from .report import live_pnl, practice_results
from .store import Store

DAY = 86_400.0
NEXT = {"paper": "live10", "live10": "live40", "live40": "live80"}
PREVIOUS = {"live10": "paper", "live40": "live10", "live80": "live40"}
TOURNAMENT_SHARE = 0.5  # live40: the tournament's price must do at least half of the closing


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


def check(stage: str, store: Store, cfg: Settings, now: float,
          tournament_share: Callable[[], Optional[float]] = lambda: None) -> Gate:
    """`tournament_share` (read only for live40): the average share of gap closing done by the tournament's price."""
    g = Gate(stage)
    if stage == "paper":
        return g
    if stage == "live10":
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
    days = (now - since) / DAY
    g.checks.append((days >= 3, f"{days:.1f} days in {prev} (need 3)"))
    g.checks.append(_clean(store, max(since, now - 3 * DAY), "in the last 3 days"))
    pnl = live_pnl(store)
    g.checks.append((pnl >= 0, f"live P&L {pnl:+,.0f} (realized, locked basket profit, open positions at their last "
                               "bid; need >= 0)"))
    if stage == "live40":
        share = tournament_share()
        g.checks.append((share is not None and share >= TOURNAMENT_SHARE,
                         "gap study: " + ("no closed gaps yet" if share is None else
                                          f"the tournament's price did {share:.0%} of the closing")
                         + f" (need {TOURNAMENT_SHARE:.0%})"))
    else:
        today = datetime.fromtimestamp(now, timezone.utc).date()
        opens = date.fromisoformat(cfg.live80_from)
        g.checks.append((today >= opens, f"today {today} (opens {opens}, election week)"))
    return g
