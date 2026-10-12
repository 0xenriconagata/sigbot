"""Kalshi public market data (no account): https://api.elections.kalshi.com/trade-api/v2

Prices arrive as dollar strings ("0.6200"); a bid of 0 or an ask of 1 means that side is empty.
Race series: SENATE{ST} (+S for specials), GOVPARTY{ST}, HOUSE{ST}{N}, CONTROLH / CONTROLS, each
with a KX-prefixed variant. Market tickers end in -D / -R for the parties.
"""
from __future__ import annotations

import logging
import time
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

import httpx

from .models import RefQuote, first_keys, source_down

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

    def _get(self, path: str, *, attempts: int = 4, **params: Any) -> Dict[str, Any]:
        """Retries a 429 or 5xx with back-off. Price reads use one attempt: the engine retries the source later."""
        for attempt in range(attempts):
            r = self.http.get(path, params={k: v for k, v in params.items() if v is not None})
            if (r.status_code == 429 or r.status_code >= 500) and attempt + 1 < attempts:
                self.sleep(2.0 ** attempt)
                continue
            r.raise_for_status()
            return r.json()
        raise ValueError("attempts must be at least 1")

    def quotes(self, tickers: Iterable[str]) -> Dict[str, RefQuote]:
        """A failed chunk or a malformed market is logged and skipped: one bad ticker must not cost every race its
        fair value. An outage (source_down) ends the run and keeps what came before it. Raises (the last error)
        when no chunk succeeded."""
        ids = list(dict.fromkeys(t for t in tickers if t))
        out: Dict[str, RefQuote] = {}
        now = self.clock()
        chunks = [ids[i:i + CHUNK] for i in range(0, len(ids), CHUNK)]
        failed, last_error = 0, None
        for n, chunk in enumerate(chunks):
            try:
                markets = self._get("/markets", attempts=1, tickers=",".join(chunk), limit=200).get("markets") or []
                if not isinstance(markets, list):
                    raise ValueError(f"markets is a {type(markets).__name__}, not a list")
            except Exception as e:
                failed, last_error = failed + 1, e
                log.warning("Kalshi prices for %s failed: %s: %s", first_keys(chunk), type(e).__name__, e)
                if source_down(e):
                    failed += len(chunks) - n - 1  # not requested this cycle
                    break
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

    def candles(self, ticker: str, start: float, end: float,
                period: int = 60) -> List[Tuple[float, Optional[float], Optional[float]]]:
        """(end of period, closing YES bid, closing YES ask) per period of `period` minutes; an empty side (a bid
        of 0, an ask of 1) is None. The series is the ticker's first part (SENATETX-26-D → SENATETX)."""
        series = ticker.split("-")[0]
        d = self._get(f"/series/{series}/markets/{ticker}/candlesticks", start_ts=int(start), end_ts=int(end),
                      period_interval=period)
        out = []
        for c in d.get("candlesticks") or []:
            bid = _price((c.get("yes_bid") or {}).get("close_dollars"))
            ask = _price((c.get("yes_ask") or {}).get("close_dollars"))
            out.append((float(c["end_period_ts"]), bid if bid and bid > 0 else None, ask if ask and ask < 1 else None))
        return out

    def series_tickers(self) -> List[str]:
        d = self._get("/series", category="Elections")
        return [s["ticker"] for s in d.get("series") or []]

    def open_events(self, series_ticker: str) -> List[Dict[str, Any]]:
        d = self._get("/events", series_ticker=series_ticker, status="open", with_nested_markets="true")
        return d.get("events") or []
