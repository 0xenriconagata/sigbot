"""Kalshi public market data (no account): https://api.elections.kalshi.com/trade-api/v2

Prices arrive as dollar strings ("0.6200"); a bid of 0 or an ask of 1 means that side is empty.
Race series: SENATE{ST} (+S for specials), GOVPARTY{ST}, HOUSE{ST}{N}, CONTROLH / CONTROLS, each
with a KX-prefixed variant. Market tickers end in -D / -R for the parties.
"""
from __future__ import annotations

import time
from typing import Any, Callable, Dict, Iterable, List, Optional

import httpx

from .models import RefQuote

BASE = "https://api.elections.kalshi.com/trade-api/v2"
CHUNK = 50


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
        ids = list(dict.fromkeys(t for t in tickers if t))
        out: Dict[str, RefQuote] = {}
        now = self.clock()
        for i in range(0, len(ids), CHUNK):
            d = self._get("/markets", tickers=",".join(ids[i:i + CHUNK]), limit=200)
            for m in d.get("markets") or []:
                bid, ask = _price(m.get("yes_bid_dollars")), _price(m.get("yes_ask_dollars"))
                bid = bid if bid and bid > 0 else None
                ask = ask if ask and ask < 1 else None
                oi = _price(m.get("open_interest_fp")) or 0.0
                out[m["ticker"]] = RefQuote("kalshi", m["ticker"], bid, ask, oi, now)
        return out

    def series_tickers(self) -> List[str]:
        d = self._get("/series", category="Elections")
        return [s["ticker"] for s in d.get("series") or []]

    def open_events(self, series_ticker: str) -> List[Dict[str, Any]]:
        d = self._get("/events", series_ticker=series_ticker, status="open", with_nested_markets="true")
        return d.get("events") or []
