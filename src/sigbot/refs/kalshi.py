"""Kalshi public market data (no account): https://api.elections.kalshi.com/trade-api/v2

Prices arrive as dollar strings ("0.6200"); a bid of 0 or an ask of 1 means that side is empty.
Race series: SENATE{ST} (+S for specials), GOVPARTY{ST}, HOUSE{ST}{N}, CONTROLH / CONTROLS, each
with a KX-prefixed variant. Market tickers end in -D / -R for the parties.
"""
from __future__ import annotations

import logging
import time
from typing import Any, Callable, Dict, Iterable, List, Optional

import httpx

from .models import RefQuote, first_keys

BASE = "https://api.elections.kalshi.com/trade-api/v2"
CHUNK = 50
log = logging.getLogger(__name__)


def _price(x: Any) -> Optional[float]:
    if x is None or x == "":
        return None
    return float(x)


class KalshiClient:
    def __init__(self, http: Optional[httpx.Client] = None, clock: Callable[[], float] = time.time,
                 sleep: Callable[[float], None] = time.sleep):
        self.http = http or httpx.Client(base_url=BASE, timeout=15.0)
        self.clock = clock
        self.sleep = sleep

    def _get(self, path: str, **params: Any) -> Dict[str, Any]:
        for attempt in range(4):
            r = self.http.get(path, params={k: v for k, v in params.items() if v is not None})
            if r.status_code == 429 or r.status_code >= 500:
                self.sleep(2.0 ** attempt)
                continue
            r.raise_for_status()
            return r.json()
        r.raise_for_status()
        return r.json()

    def quotes(self, tickers: Iterable[str]) -> Dict[str, RefQuote]:
        """A failed chunk or a malformed market is logged and skipped: one bad ticker must not cost every race its
        fair value. Raises (the last error) only when every chunk failed."""
        ids = list(dict.fromkeys(t for t in tickers if t))
        out: Dict[str, RefQuote] = {}
        now = self.clock()
        chunks = [ids[i:i + CHUNK] for i in range(0, len(ids), CHUNK)]
        failed, last_error = 0, None
        for chunk in chunks:
            try:
                markets = self._get("/markets", tickers=",".join(chunk), limit=200).get("markets") or []
                if not isinstance(markets, list):
                    raise ValueError(f"markets is a {type(markets).__name__}, not a list")
            except Exception as e:
                failed, last_error = failed + 1, e
                log.warning("Kalshi prices for %s failed: %s: %s", first_keys(chunk), type(e).__name__, e)
                continue
            for m in markets:
                try:
                    bid, ask = _price(m.get("yes_bid_dollars")), _price(m.get("yes_ask_dollars"))
                    bid = bid if bid and bid > 0 else None
                    ask = ask if ask and ask < 1 else None
                    oi = _price(m.get("open_interest_fp")) or 0.0
                    out[m["ticker"]] = RefQuote("kalshi", m["ticker"], bid, ask, oi, now)
                except Exception as e:
                    key = m.get("ticker") if isinstance(m, dict) else None
                    log.warning("Kalshi market %s skipped: %s: %s", key, type(e).__name__, e)
        if chunks and failed == len(chunks):
            raise last_error  # type: ignore[misc]
        return out

    def series_tickers(self) -> List[str]:
        d = self._get("/series", category="Elections")
        return [s["ticker"] for s in d.get("series") or []]

    def open_events(self, series_ticker: str) -> List[Dict[str, Any]]:
        d = self._get("/events", series_ticker=series_ticker, status="open", with_nested_markets="true")
        return d.get("events") or []
