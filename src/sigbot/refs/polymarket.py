"""Polymarket public data (no account).

Discovery: Gamma API events tagged "midterms" (each party is one Yes/No market; its first CLOB
token is YES). Prices: CLOB POST /books, a batch of full books per token.
"""
from __future__ import annotations

import time
from typing import Any, Callable, Dict, Iterable, List, Optional

import httpx

from .models import RefQuote

GAMMA = "https://gamma-api.polymarket.com"
CLOB = "https://clob.polymarket.com"
CHUNK = 50
PAGE = 100


class PolyClient:
    def __init__(self, gamma: Optional[httpx.Client] = None, clob: Optional[httpx.Client] = None,
                 clock: Callable[[], float] = time.time):
        self.gamma = gamma or httpx.Client(base_url=GAMMA, timeout=15.0)
        self.clob = clob or httpx.Client(base_url=CLOB, timeout=15.0)
        self.clock = clock

    def quotes(self, token_ids: Iterable[str]) -> Dict[str, RefQuote]:
        ids = list(dict.fromkeys(t for t in token_ids if t))
        out: Dict[str, RefQuote] = {}
        now = self.clock()
        for i in range(0, len(ids), CHUNK):
            r = self.clob.post("/books", json=[{"token_id": t} for t in ids[i:i + CHUNK]])
            r.raise_for_status()
            for b in r.json() or []:
                bids = [(float(l["price"]), float(l["size"])) for l in b.get("bids") or []]
                asks = [(float(l["price"]), float(l["size"])) for l in b.get("asks") or []]
                best_bid = max(bids, default=None)
                best_ask = min(asks, default=None)
                depth = (best_bid[1] if best_bid else 0.0) + (best_ask[1] if best_ask else 0.0)
                key = str(b["asset_id"])
                out[key] = RefQuote("poly", key, best_bid[0] if best_bid else None,
                                    best_ask[0] if best_ask else None, depth, now)
        return out

    def midterm_events(self) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        offset = 0
        while True:
            r = self.gamma.get("/events", params={"tag_slug": "midterms", "closed": "false",
                                                  "limit": PAGE, "offset": offset})
            r.raise_for_status()
            page = r.json() or []
            out += page
            if len(page) < PAGE:
                return out
            offset += PAGE
