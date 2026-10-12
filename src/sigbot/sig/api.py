"""The tournament the bot trades: reads, and (live trading) orders.

Every order carries a client idempotency key, so the client's retries can never place it twice, and the
tournament id, so it trades this tournament's book and balance. Prices are side-relative limits on the 0.005 tick.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Sequence

from .client import SigClient, SigError
from .models import (TICK, Book, Candle, HeldPosition, MarketInfo, OrderFills, OrderResult, Quote, RealtimeToken,
                     Tournament, _f, check_side)

PRICES_CHUNK = 100  # GET /exchanges/prices takes at most 100 ids
MAX_LEGS = 10  # POST /orders/multi-leg
log = logging.getLogger(__name__)


def iso(ts: float) -> str:
    """Epoch seconds as the API's ISO-8601 UTC form, e.g. 2026-10-12T20:00:15.000Z."""
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def on_tick(price: float) -> float:
    """The price itself, cleaned of float noise. Anything off the tick or outside [TICK, 1 - TICK] is a bug upstream
    (the API would answer 400), so it raises before anything is sent."""
    r = round(round(price / TICK) * TICK, 3)
    if abs(r - price) > 1e-6 or not TICK - 1e-9 <= r <= 1 - TICK + 1e-9:
        raise ValueError(f"limit price {price!r} is not on the {TICK} tick within [{TICK}, {1 - TICK}]")
    return r


@dataclass(frozen=True)
class OrderLeg:
    exchange_id: str
    side: str
    action: str
    qty: int
    price: float  # side-relative limit


def _quote(r: Any) -> Optional[Quote]:
    """One price record, or None when it lacks its ids or carries a number that does not parse (a value that is
    present but not a finite number: a missing side is fine)."""
    if not isinstance(r, dict) or r.get("exchangeId") is None or r.get("marketId") is None:
        return None
    raw = [r.get("bestBid"), r.get("bestAsk"), r.get("latestPrice")]
    nums = [_f(x) for x in raw]
    if any(x is not None and n is None for x, n in zip(raw, nums)):
        return None
    return Quote(str(r["exchangeId"]), str(r["marketId"]), *nums)


class SigApi:
    def __init__(self, client: SigClient, slug: str):
        self.client = client
        self.slug = slug
        self._tournament_id: Optional[str] = None

    def tournament(self) -> Tournament:
        t = Tournament.from_json(self.client.get(f"/tournaments/{self.slug}"))
        self._tournament_id = t.id
        return t

    @property
    def tournament_id(self) -> str:
        if self._tournament_id is None:
            self.tournament()
        return self._tournament_id  # type: ignore[return-value]

    def markets(self, status: str = "open") -> List[MarketInfo]:
        out: List[MarketInfo] = []
        cursor = None
        seen = set()
        while True:
            page = self.client.get(f"/tournaments/{self.slug}/markets", limit=100, status=status, cursor=cursor)
            out += [MarketInfo.from_json(m) for m in page.get("data") or []]
            pg = page.get("pagination") or {}
            if not pg.get("hasMore") or not pg.get("nextCursor"):
                return out
            cursor = pg["nextCursor"]
            if cursor in seen:  # a server bug must not hang the bot
                raise SigError(0, "BAD_PAGINATION", f"market list cursor repeated: {cursor!r}")
            seen.add(cursor)

    def quotes(self, exchange_ids: Sequence[str]) -> Dict[str, Quote]:
        """A reply of the wrong shape raises SigError BAD_JSON (the cycle fails and is retried); a record without
        its ids or with a number that does not parse is logged and skipped."""
        out: Dict[str, Quote] = {}
        ids = list(dict.fromkeys(exchange_ids))
        for i in range(0, len(ids), PRICES_CHUNK):
            chunk = ids[i:i + PRICES_CHUNK]
            d = self.client.get("/exchanges/prices", ids=",".join(chunk), tournamentId=self.tournament_id)
            if not isinstance(d, dict) or not isinstance(d.get("data") or [], list):
                raise SigError(0, "BAD_JSON", f"prices reply is not an object with a data list: {str(d)[:80]!r}")
            if d.get("missingIds"):
                log.info("exchanges without a quote (closed or settled?): %s", ",".join(map(str, d["missingIds"])))
            for r in d.get("data") or []:
                q = _quote(r)
                if q is None:
                    log.warning("price record skipped (missing ids or a bad number): %.200r", r)
                    continue
                out[q.exchange_id] = q
        return out

    def book(self, exchange_id: str, depth: int = 50) -> Book:
        d = self.client.get(f"/exchanges/{exchange_id}/orderbook", depth=depth, tournamentId=self.tournament_id)
        return Book.from_json(d)

    def smart_score(self) -> List[Dict]:
        """The platform's own trader score for this account (empty until the first snapshot)."""
        return list(self.client.get(f"/tournaments/{self.slug}/me/smart-score") or [])

    def positions(self) -> List[HeldPosition]:
        d = self.client.get(f"/tournaments/{self.slug}/portfolio/positions")
        return [HeldPosition.from_json(p) for p in d.get("positions") or []]

    def balance(self) -> float:
        return self.tournament().my_balance

    def realtime_token(self) -> RealtimeToken:
        """A token for the realtime feed (one write). Safe to repeat: a repeat only mints another token."""
        d = self.client.post("/realtime/token", {}, retry_safe=True)
        try:
            return RealtimeToken.from_json(d)
        except ValueError:
            has = sorted(d) if isinstance(d, dict) else type(d).__name__  # names only: the values are secrets
            raise SigError(0, "BAD_JSON",
                           f"realtime token reply lacks token, supabaseUrl or anonKey (has {has})") from None

    # ---- orders (they need the key's `trade` scope) ----

    def _leg(self, leg: OrderLeg, expires_at: Optional[float]) -> Dict[str, Any]:
        check_side(leg.side, leg.action)
        if isinstance(leg.qty, bool) or not isinstance(leg.qty, int) or leg.qty < 1:
            raise ValueError(f"quantity must be a whole number of shares >= 1, not {leg.qty!r}")
        d: Dict[str, Any] = {"exchangeId": leg.exchange_id, "side": leg.side, "action": leg.action,
                             "quantity": leg.qty, "price": on_tick(leg.price), "tournamentId": self.tournament_id}
        if expires_at is not None:
            d["expirationDate"] = iso(expires_at)
        return d

    def place_order(self, leg: OrderLeg, key: str, expires_at: Optional[float] = None) -> OrderResult:
        return OrderResult.from_json(self.client.post("/orders", {"idempotencyKey": key, **self._leg(leg, expires_at)}))

    def place_multi_leg(self, legs: Sequence[OrderLeg], key: str,
                        expires_at: Optional[float] = None) -> List[OrderResult]:
        """All legs are placed or none is; each leg then fills on its own. Results come back in leg order."""
        if not 1 <= len(legs) <= MAX_LEGS:
            raise ValueError(f"a multi-leg order takes 1 to {MAX_LEGS} legs, not {len(legs)}")
        body = {"idempotencyKey": key, "legs": [self._leg(l, expires_at) for l in legs]}
        d = self.client.post("/orders/multi-leg", body)
        results = d.get("results") if isinstance(d, dict) else None
        if (not isinstance(results, list) or not all(isinstance(r, dict) for r in results)
                or sorted(r.get("index", -1) for r in results) != list(range(len(legs)))):
            raise SigError(0, "BAD_JSON", f"multi-leg reply does not have one result per leg: {str(d)[:120]!r}")
        return [OrderResult.from_json(r["data"]) for r in sorted(results, key=lambda r: r["index"])]

    def cancel_all(self) -> int:
        """Every resting order of this tournament. Safe to repeat until it answers 200."""
        d = self.client.post("/orders/cancel-all", {"tournamentId": self.tournament_id}, retry_safe=True)
        return int((d or {}).get("cancelled") or 0)

    def order_fills(self, order_id: str) -> OrderFills:
        """Lifetime totals of one order (one read: the totals cover every page)."""
        return OrderFills.from_json(self.client.get(f"/orders/{order_id}/fills", limit=1))

    def price_history(self, exchange_id: str, start: float, resolution: str = "1h", limit: int = 1000) -> List[Candle]:
        d = self.client.get(f"/exchanges/{exchange_id}/price-history", tournamentId=self.tournament_id,
                            resolution=resolution, limit=limit, **{"from": iso(start)})
        return [Candle.from_json(c) for c in d.get("candles") or []]
