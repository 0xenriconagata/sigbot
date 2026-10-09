"""Polymarket public data (no account).

Discovery: Gamma API events tagged "midterms" (each party is one Yes/No market; its first CLOB
token is YES). Prices: CLOB POST /books, a batch of full books per token.
"""
from __future__ import annotations

import logging
import time
from typing import Any, Callable, Dict, Iterable, List, Optional

import httpx

from .models import RefQuote, first_keys, source_down

GAMMA = "https://gamma-api.polymarket.com"
CLOB = "https://clob.polymarket.com"
CHUNK = 50
PAGE = 100
log = logging.getLogger(__name__)


class PolyClient:
    def __init__(self, gamma: Optional[httpx.Client] = None, clob: Optional[httpx.Client] = None,
                 clock: Callable[[], float] = time.time):
        self.gamma = gamma or httpx.Client(base_url=GAMMA, timeout=15.0)
        self.clob = clob or httpx.Client(base_url=CLOB, timeout=15.0)
        self.clock = clock

    def quotes(self, token_ids: Iterable[str]) -> Dict[str, RefQuote]:
        """A failed chunk or a malformed book is logged and skipped: one bad token must not cost every race its
        fair value. An outage (source_down) ends the run and keeps what came before it. Raises (the last error)
        when no chunk succeeded."""
        ids = list(dict.fromkeys(t for t in token_ids if t))
        out: Dict[str, RefQuote] = {}
        now = self.clock()
        chunks = [ids[i:i + CHUNK] for i in range(0, len(ids), CHUNK)]
        failed, last_error = 0, None
        for n, chunk in enumerate(chunks):
            try:
                r = self.clob.post("/books", json=[{"token_id": t} for t in chunk])
                r.raise_for_status()
                books = r.json() or []
                if not isinstance(books, list):
                    raise ValueError(f"the reply is a {type(books).__name__}, not a list of books")
            except Exception as e:
                failed, last_error = failed + 1, e
                log.warning("Polymarket prices for %s failed: %s: %s", first_keys(chunk), type(e).__name__, e)
                if source_down(e):
                    failed += len(chunks) - n - 1  # not requested this cycle
                    break
                continue
            for b in books:
                try:
                    bids = [(float(l["price"]), float(l["size"])) for l in b.get("bids") or []]
                    asks = [(float(l["price"]), float(l["size"])) for l in b.get("asks") or []]
                    best_bid = max(bids, default=None)
                    best_ask = min(asks, default=None)
                    depth = (best_bid[1] if best_bid else 0.0) + (best_ask[1] if best_ask else 0.0)
                    key = str(b["asset_id"])
                    out[key] = RefQuote("poly", key, best_bid[0] if best_bid else None,
                                        best_ask[0] if best_ask else None, depth, now)
                except Exception as e:
                    key = b.get("asset_id") if isinstance(b, dict) else None
                    log.warning("Polymarket book %s skipped: %s: %s", key, type(e).__name__, e)
        if chunks and failed == len(chunks):
            raise last_error  # type: ignore[misc]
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
