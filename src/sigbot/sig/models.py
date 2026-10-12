"""Typed views of the API's JSON. Prices are YES prices unless a name says otherwise.

Order books are YES-normalized: `bids` are YES buy orders, `asks` YES sell orders. Buying NO at
q is the same trade as selling YES at 1 − q, so NO prices are read off the opposite YES side.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

TICK = 0.005  # every limit price sits on this tick, between TICK and 1 - TICK


def _f(x: Any) -> Optional[float]:
    """A finite float, or None for a missing, unparseable, NaN or infinite value: never a price to trade on."""
    if x is None:
        return None
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


Version = Tuple[int, float]  # an engine book version: (sequence, engine clock in epoch seconds)


def parse_instant(s: Any) -> Optional[float]:
    """An ISO-8601 instant ("2026-10-14T21:00:00.000Z") as epoch seconds; no zone means UTC. None if it does not
    parse."""
    if not isinstance(s, str) or not s:
        return None
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None
    return (dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)).timestamp()


def parse_version(d: Any) -> Optional[Version]:
    """A book's `asOf` {sequence, at} as a comparable (sequence, at), or None when missing or malformed: a book
    without a version gives way to any versioned one."""
    if not isinstance(d, dict):
        return None
    seq, at = d.get("sequence"), parse_instant(d.get("at"))
    if isinstance(seq, bool) or not isinstance(seq, int) or at is None:
        return None
    return seq, at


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
    as_of: Optional[Version] = None  # engine version: realtime pushes and exchange order books carry one

    @classmethod
    def from_json(cls, d: Dict[str, Any]) -> "Book":
        bids = sorted((Level(float(l["price"]), float(l["quantity"])) for l in d.get("bids") or []),
                      key=lambda l: -l.price)
        asks = sorted((Level(float(l["price"]), float(l["quantity"])) for l in d.get("asks") or []),
                      key=lambda l: l.price)
        return cls(str(d["exchangeId"]), tuple(bids), tuple(asks), parse_version(d.get("asOf")))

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
class RealtimeToken:
    """POST /realtime/token: `token` authorizes the private realtime channels for 3 hours; `supabase_url` and
    `anon_key` open the connection (each reply's values, never stored ones). Neither secret shows in a repr."""
    token: str = field(repr=False)
    expires_at: Optional[float]
    supabase_url: str
    anon_key: str = field(repr=False)

    @classmethod
    def from_json(cls, d: Any) -> "RealtimeToken":
        if not isinstance(d, dict) or not all(isinstance(d.get(k), str) and d[k]
                                              for k in ("token", "supabaseUrl", "anonKey")):
            raise ValueError("the reply lacks token, supabaseUrl or anonKey")
        return cls(d["token"], parse_instant(d.get("expiresAt")), d["supabaseUrl"], d["anonKey"])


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


@dataclass(frozen=True)
class OrderResult:
    """One placed order, or one leg of a multi-leg order, as the engine reports it. `action`/`side` are canonical
    (absent on non-engine routes): a sell beyond the holding comes back as its complement buy. `order_id` is None
    for a buy the engine accepted as a no-op (resting buys there already commit the balance)."""
    order_id: Optional[str]
    exchange_id: str
    open: bool
    quantity_traded: float
    total_cost: float  # side-relative notional of what traded at placement
    action: Optional[str] = None
    side: Optional[str] = None
    remaining: Optional[float] = None
    terminal_reason: Optional[str] = None

    @classmethod
    def from_json(cls, d: Dict[str, Any]) -> "OrderResult":
        oid = d.get("orderId")
        return cls(None if oid is None else str(oid), str(d["exchangeId"]), bool(d.get("open")),
                   _f(d.get("quantityTraded")) or 0.0, _f(d.get("totalCost")) or 0.0, d.get("action"),
                   d.get("side"), _f(d.get("remainingQuantity")), d.get("terminalReasonCode"))

    @property
    def avg_price(self) -> Optional[float]:
        return self.total_cost / self.quantity_traded if self.quantity_traded > 0 else None


@dataclass(frozen=True)
class OrderFills:
    """Lifetime totals of one order: what it filled at placement and while it rested."""
    order_id: str
    filled: float  # shares (the API signs NO quantities negative; this is the size)
    avg_price: Optional[float]  # side-relative, None before the first fill

    @classmethod
    def from_json(cls, d: Dict[str, Any]) -> "OrderFills":
        return cls(str(d["orderId"]), abs(_f(d.get("totalQuantityFilled")) or 0.0), _f(d.get("avgFillPrice")))


@dataclass(frozen=True)
class Candle:
    """One price-history bucket from the tournament's trades: `close` is None for an hour without trades."""
    ts: float  # bucket start, epoch seconds
    close: Optional[float]

    @classmethod
    def from_json(cls, d: Dict[str, Any]) -> "Candle":
        return cls(datetime.fromisoformat(str(d["time"]).replace("Z", "+00:00")).timestamp(), _f(d.get("close")))
