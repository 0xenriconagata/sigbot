"""Typed views of the API's JSON. Prices are YES prices unless a name says otherwise.

Order books are YES-normalized: `bids` are YES buy orders, `asks` YES sell orders. Buying NO at
q is the same trade as selling YES at 1 − q, so NO prices are read off the opposite YES side.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple


def _f(x: Any) -> Optional[float]:
    """A finite float, or None for a missing, unparseable, NaN or infinite value: never a price to trade on."""
    if x is None:
        return None
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


def flip(p: float) -> float:
    """YES price ↔ NO price."""
    return round(1.0 - p, 6)


SIDES = ("yes", "no")
ACTIONS = ("buy", "sell")


def check_side(side: str, action: Optional[str] = None) -> None:
    """Fail loudly on anything but the lower-case API values: a silent YES/NO mix-up inverts every price."""
    if side not in SIDES:
        raise ValueError(f"side must be 'yes' or 'no', not {side!r}")
    if action is not None and action not in ACTIONS:
        raise ValueError(f"action must be 'buy' or 'sell', not {action!r}")


@dataclass(frozen=True)
class Level:
    price: float
    quantity: float


@dataclass(frozen=True)
class Book:
    exchange_id: str
    bids: Tuple[Level, ...]  # YES bids, best (highest) first
    asks: Tuple[Level, ...]  # YES asks, best (lowest) first

    @classmethod
    def from_json(cls, d: Dict[str, Any]) -> "Book":
        bids = sorted((Level(float(l["price"]), float(l["quantity"])) for l in d.get("bids") or []),
                      key=lambda l: -l.price)
        asks = sorted((Level(float(l["price"]), float(l["quantity"])) for l in d.get("asks") or []),
                      key=lambda l: l.price)
        return cls(str(d["exchangeId"]), tuple(bids), tuple(asks))

    def ladder(self, side: str, action: str) -> List[Level]:
        """Levels a `side`/`action` order trades against, in that side's prices, best first."""
        check_side(side, action)
        if side == "yes":
            return list(self.asks if action == "buy" else self.bids)
        if action == "buy":  # buy NO = sell YES into the bids
            return [Level(flip(l.price), l.quantity) for l in self.bids]
        return [Level(flip(l.price), l.quantity) for l in self.asks]  # sell NO = buy YES from the asks


@dataclass(frozen=True)
class Quote:
    """Top of book from the bulk price endpoint."""
    exchange_id: str
    market_id: str
    bid: Optional[float]
    ask: Optional[float]
    last: Optional[float]

    def entry_price(self, side: str) -> Optional[float]:
        """Best price to buy `side` now."""
        check_side(side)
        if side == "yes":
            return self.ask
        return None if self.bid is None else flip(self.bid)

    def exit_price(self, side: str) -> Optional[float]:
        """Best price to sell `side` now."""
        check_side(side)
        if side == "yes":
            return self.bid
        return None if self.ask is None else flip(self.ask)


@dataclass(frozen=True)
class MarketInfo:
    id: str
    title: str
    status: str
    exchange_ids: Tuple[str, ...]
    settled_with: Optional[str]

    @classmethod
    def from_json(cls, d: Dict[str, Any]) -> "MarketInfo":
        return cls(str(d["id"]), str(d["title"]), str(d.get("status", "")),
                   tuple(str(e["id"]) for e in d.get("exchanges") or []), d.get("settledWith"))


@dataclass(frozen=True)
class Tournament:
    id: str
    slug: str
    name: str
    status: str
    end_date: Optional[str]
    my_balance: float
    market_count: int

    @classmethod
    def from_json(cls, d: Dict[str, Any]) -> "Tournament":
        return cls(str(d["id"]), str(d["slug"]), str(d["name"]), str(d.get("status", "")),
                   d.get("endDate"), float(d.get("myBalance") or 0.0), int(d.get("marketCount") or 0))


@dataclass(frozen=True)
class HeldPosition:
    exchange_id: str
    market_id: str
    title: str
    quantity: float  # + YES shares, − NO shares
    avg_cost: float
    current_price: Optional[float]
    settled: bool

    @classmethod
    def from_json(cls, d: Dict[str, Any]) -> "HeldPosition":
        return cls(str(d["exchangeId"]), str(d["marketId"]), str(d.get("marketTitle", "")),
                   float(d["quantity"]), float(d.get("avgCost") or 0.0), _f(d.get("currentPrice")),
                   bool(d.get("settled")))
