"""Client-side rate limit, so the bot never trips the account's per-minute budget."""
from __future__ import annotations

import threading
import time
from typing import Callable


class TokenBucket:
    """`per_minute` tokens a minute, refilled continuously, with a small burst.

    The burst is a tenth of the budget, so any 60-second window holds at most
    per_minute + burst requests: 80 reads → ≤ 88 (limit 100), 25 writes → ≤ 27 (limit 30).
    """

    def __init__(self, per_minute: int, clock: Callable[[], float] = time.monotonic,
                 sleep: Callable[[float], None] = time.sleep):
        self.rate = per_minute / 60.0
        self.capacity = max(1, per_minute // 10)
        self.tokens = float(self.capacity)
        self.clock = clock
        self.sleep = sleep
        self.updated = clock()
        self._lock = threading.Lock()

    def _refill(self) -> None:
        now = self.clock()
        self.tokens = min(self.capacity, self.tokens + (now - self.updated) * self.rate)
        self.updated = now

    def available(self) -> float:
        with self._lock:
            self._refill()
            return self.tokens

    def acquire(self) -> None:
        while True:
            with self._lock:
                self._refill()
                if self.tokens >= 1 - 1e-9:
                    self.tokens -= 1
                    return
                wait = max((1 - self.tokens) / self.rate, 1e-3)
            self.sleep(wait)

    def drain(self, seconds: float) -> None:
        """After a 429: spend nothing for `seconds` (never shortens a longer drain already running)."""
        with self._lock:
            self._refill()
            self.tokens = min(self.tokens, -self.rate * seconds)
