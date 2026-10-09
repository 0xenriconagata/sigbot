"""Read endpoints of the tournament the bot trades. Order placement arrives with live trading."""
from __future__ import annotations

import logging
from typing import Dict, List, Optional, Sequence

from .client import SigClient, SigError
from .models import Book, HeldPosition, MarketInfo, Quote, Tournament, _f

PRICES_CHUNK = 100  # GET /exchanges/prices takes at most 100 ids
log = logging.getLogger(__name__)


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
        out: Dict[str, Quote] = {}
        ids = list(dict.fromkeys(exchange_ids))
        for i in range(0, len(ids), PRICES_CHUNK):
            chunk = ids[i:i + PRICES_CHUNK]
            d = self.client.get("/exchanges/prices", ids=",".join(chunk), tournamentId=self.tournament_id)
            if d.get("missingIds"):
                log.info("exchanges without a quote (closed or settled?): %s", ",".join(map(str, d["missingIds"])))
            for r in d.get("data") or []:
                q = Quote(str(r["exchangeId"]), str(r["marketId"]), _f(r.get("bestBid")), _f(r.get("bestAsk")),
                          _f(r.get("latestPrice")))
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
