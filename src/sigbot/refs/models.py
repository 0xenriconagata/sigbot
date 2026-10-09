"""A quote from a real-money market (Kalshi or Polymarket) for one party's YES contract."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional, Sequence


def first_keys(keys: Sequence[str], n: int = 3) -> str:
    """The first few keys of a request, for a log line."""
    return ", ".join(keys[:n]) + (f" and {len(keys) - n} more" if len(keys) > n else "")


@dataclass(frozen=True)
class RefQuote:
    source: str  # "kalshi" | "poly"
    key: str  # Kalshi ticker or Polymarket YES token id
    bid: Optional[float]
    ask: Optional[float]
    depth: float  # Kalshi: open interest (contracts); Polymarket: shares at best bid + best ask
    fetched_at: float  # wall-clock seconds

    @property
    def mid(self) -> Optional[float]:
        return None if self.bid is None or self.ask is None else (self.bid + self.ask) / 2

    @property
    def spread(self) -> Optional[float]:
        return None if self.bid is None or self.ask is None else self.ask - self.bid
