"""Records shared by the store, the ledger, the strategies and the executors."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional


@dataclass
class Holding:
    """Shares of one side of one exchange, owned by one strategy."""
    strategy: str  # "arb" | "fav" | "conv"
    race: str
    exchange_id: str
    side: str  # "yes" | "no"
    qty: float
    cost: float  # total paid for the shares still held
    half_taken: bool = False
    opened_at: float = 0.0
    fair_entry: Optional[float] = None  # fair value of this side when bought (stops are anchored to it)

    @property
    def avg(self) -> float:
        return self.cost / self.qty if self.qty else 0.0

    @property
    def key(self):
        return (self.strategy, self.race, self.exchange_id, self.side)


@dataclass(frozen=True)
class Fill:
    ts: float
    mode: str
    strategy: str
    race: str
    exchange_id: str
    side: str
    action: str  # "buy" | "sell"
    qty: float
    price: float  # side-relative average price
    reason: str
    order_id: Optional[str] = None
    fair: Optional[float] = None


@dataclass(frozen=True)
class Intent:
    """An order a strategy wants. `limit` is the worst side-relative price it accepts."""
    strategy: str
    race: str
    exchange_id: str
    side: str
    action: str
    qty: int
    limit: float
    # arb-entry | arb-exit | arb-repair | arb-unwind | fav-entry | fav-exit | fav-stop |
    # conv-entry | conv-half | conv-exit | conv-stop | conv-time
    reason: str
    group: str = ""  # legs of one basket share a group: filled together or not at all
    fair: Optional[float] = None  # fair value of the side bought (conv entries)

    @property
    def is_entry(self) -> bool:
        """New risk. A repair buy completes a basket that is already held (it removes risk), so it is not one."""
        return self.action == "buy" and self.reason != "arb-repair"

    @property
    def max_cost(self) -> float:
        return self.qty * self.limit


@dataclass
class LiveOrder:
    """A live order the bot still has to account for, kept in the store so a restart still does.
    `open`: it rested after placement, so what it fills before it expires is collected afterwards.
    `uncertain`: the placement failed in a way that may still have traded (no order id): the next
    reconciliation decides. `done`: accounted for."""
    key: str  # the idempotency key it was placed with
    order_id: Optional[str]
    strategy: str
    race: str
    exchange_id: str
    side: str
    action: str
    qty: int
    limit: float
    reason: str
    placed_at: float
    expires_at: float
    fair: Optional[float] = None
    booked_qty: float = 0.0  # shares already booked in the ledger
    booked_notional: float = 0.0
    state: str = "open"  # open | uncertain | done

    @classmethod
    def of(cls, i: Intent, key: str, order_id: Optional[str], placed_at: float, expires_at: float,
           state: str = "open") -> "LiveOrder":
        return cls(key, order_id, i.strategy, i.race, i.exchange_id, i.side, i.action, i.qty, i.limit, i.reason,
                   placed_at, expires_at, i.fair, state=state)


def direction(party: Optional[str], side: str) -> int:
    """+1 if the position wins when Democrats win, −1 for Republicans, 0 otherwise."""
    if party == "D":
        return 1 if side == "yes" else -1
    if party == "R":
        return -1 if side == "yes" else 1
    return 0
