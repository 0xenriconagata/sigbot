"""The feed's recordings (data/feed.db), apart from the bot's database: what the feed saw, for `sigbot feed-report`
and for rehearsing election night on recorded data (Plan 3).

feed_tops     one row per change of an exchange's top of book (pushed, or taken from the REST prices)
feed_trades   every trade the feed carried
feed_events   connections, subscriptions, refusals, token refreshes, gaps, mismatches, errors
feed_minutes  traffic per minute (subscribed seconds, messages, sizes, books, trades, gaps)
feed_checks   each comparison with the REST prices
Rows older than FEED_KEEP_DAYS are deleted; with less than 2 GB free, tops and trades are not recorded.
"""
from __future__ import annotations

import logging
import shutil
import sqlite3
from dataclasses import astuple, dataclass
from pathlib import Path
from typing import Callable, Dict, Iterable, List, Optional, Tuple

from .state import CheckResult, Held, Top, Trade

log = logging.getLogger(__name__)
MIN_FREE_BYTES = 2 * 1024 ** 3
TABLES = {"feed_tops": "recv", "feed_trades": "recv", "feed_events": "ts", "feed_minutes": "minute",
          "feed_checks": "ts"}
SCHEMA = """
CREATE TABLE IF NOT EXISTS feed_tops (recv REAL, exchange_id TEXT, bid REAL, bid_qty REAL, ask REAL, ask_qty REAL,
                                      seq INTEGER, engine_at REAL, source TEXT);
CREATE INDEX IF NOT EXISTS feed_tops_recv ON feed_tops (recv);
CREATE INDEX IF NOT EXISTS feed_tops_ex ON feed_tops (exchange_id, recv);
CREATE TABLE IF NOT EXISTS feed_trades (recv REAL, trade_id TEXT, seq INTEGER, exchange_id TEXT, market_id TEXT,
                                        price REAL, qty REAL, executed_at REAL);
CREATE INDEX IF NOT EXISTS feed_trades_recv ON feed_trades (recv);
CREATE TABLE IF NOT EXISTS feed_events (ts REAL, kind TEXT, detail TEXT);
CREATE TABLE IF NOT EXISTS feed_minutes (minute REAL, up_s REAL, messages INTEGER, bytes INTEGER, max_bytes INTEGER,
                                         batches INTEGER, books INTEGER, trades INTEGER, gaps INTEGER,
                                         too_large INTEGER, duplicates INTEGER);
CREATE TABLE IF NOT EXISTS feed_checks (ts REAL, asked INTEGER, compared INTEGER, agreed INTEGER, applied INTEGER,
                                        missing INTEGER);
"""


@dataclass
class Minute:
    start: float
    up_s: float = 0.0
    messages: int = 0
    bytes: int = 0
    max_bytes: int = 0
    batches: int = 0
    books: int = 0
    trades: int = 0
    gaps: int = 0
    too_large: int = 0
    duplicates: int = 0


class FeedStore:
    def __init__(self, path, free_bytes: Optional[Callable[[], int]] = None):
        folder = Path(".") if str(path) == ":memory:" else Path(path).parent
        folder.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(path), check_same_thread=False)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript(SCHEMA)
        self._free = free_bytes or (lambda: shutil.disk_usage(folder).free)
        self._last: Dict[str, Top] = {}
        self.recording = True
        self.check_disk()

    def check_disk(self) -> bool:
        """Books and trades are recorded only while at least 2 GB are free (events and counters always)."""
        ok = self._free() >= MIN_FREE_BYTES
        if ok != self.recording:
            log.warning("feed recording of books and trades %s", "resumed" if ok else "paused: under 2 GB free")
        self.recording = ok
        return ok

    def record(self, now: float, tops: Iterable[Tuple[str, Held]], trades: Iterable[Trade]) -> int:
        """Top-of-book changes and trades, in one transaction. Returns the rows written."""
        if not self.recording:
            return 0
        latest: Dict[str, Top] = {}
        rows: List[Tuple] = []
        for ex, h in tops:
            if latest.get(ex, self._last.get(ex)) == h.top:
                continue
            latest[ex] = h.top
            seq, at = h.version if h.version is not None else (None, None)
            rows.append((h.received, ex, *h.top, seq, at, h.source))
        trade_rows = [(now, t.id, t.sequence, t.exchange_id, t.market_id, t.price, t.quantity, t.executed_at)
                      for t in trades]
        if rows or trade_rows:
            with self.db:
                self.db.executemany("INSERT INTO feed_tops VALUES (?,?,?,?,?,?,?,?,?)", rows)
                self.db.executemany("INSERT INTO feed_trades VALUES (?,?,?,?,?,?,?,?)", trade_rows)
        self._last.update(latest)
        return len(rows) + len(trade_rows)

    def event(self, ts: float, kind: str, detail: str = "") -> None:
        with self.db:
            self.db.execute("INSERT INTO feed_events VALUES (?,?,?)", (ts, kind, detail[:300]))

    def minute(self, m: Minute) -> None:
        with self.db:
            self.db.execute("INSERT INTO feed_minutes VALUES (?,?,?,?,?,?,?,?,?,?,?)", astuple(m))

    def check(self, ts: float, c: CheckResult) -> None:
        with self.db:
            self.db.execute("INSERT INTO feed_checks VALUES (?,?,?,?,?,?)",
                            (ts, c.asked, c.compared, c.agreed, len(c.applied), c.missing))

    def prune(self, before: float) -> int:
        n = 0
        with self.db:
            for table, column in TABLES.items():
                n += self.db.execute(f"DELETE FROM {table} WHERE {column} < ?", (before,)).rowcount
        return n
