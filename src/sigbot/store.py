"""SQLite store: market history for later analysis, plus the bot's own ledger (holdings, cash, fills).

`mode` ("paper" or "live") keeps practice records apart from real ones.
"""
from __future__ import annotations

import sqlite3
import threading
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Set, Tuple

from .ledger_types import Fill, Holding, LiveOrder

SCHEMA = """
CREATE TABLE IF NOT EXISTS sig_quotes (ts REAL, exchange_id TEXT, bid REAL, ask REAL, last REAL);
CREATE INDEX IF NOT EXISTS sig_quotes_ex ON sig_quotes (exchange_id, ts);
CREATE TABLE IF NOT EXISTS ref_quotes (ts REAL, source TEXT, key TEXT, bid REAL, ask REAL, depth REAL);
CREATE INDEX IF NOT EXISTS ref_quotes_key ON ref_quotes (key, ts);
CREATE TABLE IF NOT EXISTS fair_values (ts REAL, race TEXT, party TEXT, p REAL, uncertainty REAL, sources TEXT);
CREATE TABLE IF NOT EXISTS fills (ts REAL, mode TEXT, strategy TEXT, race TEXT, exchange_id TEXT, side TEXT,
                                  action TEXT, qty REAL, price REAL, reason TEXT, order_id TEXT, fair REAL);
CREATE TABLE IF NOT EXISTS holdings (mode TEXT, strategy TEXT, race TEXT, exchange_id TEXT, side TEXT, qty REAL,
                                     cost REAL, half_taken INTEGER, opened_at REAL, fair_entry REAL,
                                     PRIMARY KEY (mode, strategy, race, exchange_id, side));
CREATE TABLE IF NOT EXISTS paper_checks (ts REAL, exchange_id TEXT, side TEXT, action TEXT, price REAL,
                                         contested INTEGER, fill_ts REAL);
CREATE TABLE IF NOT EXISTS cash (mode TEXT PRIMARY KEY, amount REAL);
CREATE TABLE IF NOT EXISTS equity (ts REAL, mode TEXT, cash REAL, holdings REAL, equity REAL);
CREATE TABLE IF NOT EXISTS events (ts REAL, level TEXT, kind TEXT, message TEXT);
CREATE TABLE IF NOT EXISTS kv (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS live_orders (key TEXT PRIMARY KEY, order_id TEXT, strategy TEXT, race TEXT,
                                        exchange_id TEXT, side TEXT, action TEXT, qty INTEGER, limit_px REAL,
                                        reason TEXT, placed_at REAL, expires_at REAL, fair REAL, booked_qty REAL,
                                        booked_notional REAL, state TEXT);
"""


def connect_read_only(path: Path, timeout: float = 1.0) -> sqlite3.Connection:
    """An existing database opened with SQLite's read-only mode: every write is refused and the file is never
    created. (To read a WAL database SQLite may create its -wal and -shm files beside it; the file itself stays
    untouched.) `timeout`: how long a read waits for a busy database."""
    path = Path(path)
    if not path.is_file():
        raise FileNotFoundError(f"no database at {path}")
    return sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True, timeout=timeout, check_same_thread=False)


class Store:
    def __init__(self, path: Path, read_only: bool = False):
        self._lock = threading.Lock()
        self._last_sig: Dict[str, Tuple] = {}
        self._last_ref: Dict[str, Tuple] = {}
        if read_only:  # a reader that must never change the bot's records (the dashboard): no schema, no writes
            self.db = connect_read_only(Path(path))
            return
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(path), check_same_thread=False)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript(SCHEMA)
        if "fill_ts" not in [r[1] for r in self.db.execute("PRAGMA table_info(paper_checks)")]:
            with self.db:  # a database made before checks named their fill
                self.db.execute("ALTER TABLE paper_checks ADD COLUMN fill_ts REAL")

    @classmethod
    def read_only(cls, path: Path) -> "Store":
        """The bot's database for a reader that must never change it: see connect_read_only."""
        return cls(path, read_only=True)

    def data_version(self) -> int:
        """SQLite's change counter for this connection: it moves when another connection (the bot) commits."""
        with self._lock:
            return int(self.db.execute("PRAGMA data_version").fetchone()[0])

    def _write(self, sql: str, rows: Iterable[Tuple]) -> None:
        rows = list(rows)
        if not rows:
            return
        with self._lock, self.db:  # one transaction: a batch that fails partway leaves no rows behind
            self.db.executemany(sql, rows)

    # ---- market history (only changes are stored) ----

    def record_sig_quotes(self, ts: float, quotes: Iterable) -> None:
        rows = []
        pending_updates = {}
        for q in quotes:
            v = (q.bid, q.ask, q.last)
            cached = pending_updates.get(q.exchange_id, self._last_sig.get(q.exchange_id))
            if cached != v:
                pending_updates[q.exchange_id] = v
                rows.append((ts, q.exchange_id, *v))
        self._write("INSERT INTO sig_quotes VALUES (?,?,?,?,?)", rows)
        self._last_sig.update(pending_updates)

    def record_ref_quotes(self, quotes: Iterable) -> None:
        rows = []
        pending_updates = {}
        for q in quotes:
            v = (q.bid, q.ask)
            cached = pending_updates.get(q.key, self._last_ref.get(q.key))
            if cached != v:
                pending_updates[q.key] = v
                rows.append((q.fetched_at, q.source, q.key, q.bid, q.ask, q.depth))
        self._write("INSERT INTO ref_quotes VALUES (?,?,?,?,?,?)", rows)
        self._last_ref.update(pending_updates)

    def record_fair(self, ts: float, fair_values: Iterable) -> None:
        self._write("INSERT INTO fair_values VALUES (?,?,?,?,?,?)",
                    [(ts, fv.race, party, p, fv.uncertainty, "+".join(fv.sources))
                     for fv in fair_values for party, p in fv.probs.items()])

    def record_equity(self, ts: float, mode: str, cash: float, holdings: float) -> None:
        self._write("INSERT INTO equity VALUES (?,?,?,?,?)", [(ts, mode, cash, holdings, cash + holdings)])

    def record_event(self, ts: float, level: str, kind: str, message: str) -> None:
        self._write("INSERT INTO events VALUES (?,?,?,?)", [(ts, level, kind, message)])

    def events_since(self, since: float, level: Optional[str] = None) -> List[Tuple[float, str, str, str]]:
        """(ts, level, kind, message) in time order; `level` keeps only that level."""
        with self._lock:
            return self.db.execute("SELECT ts, level, kind, message FROM events WHERE ts>=? AND (? IS NULL OR level=?) "
                                   "ORDER BY ts, rowid", (since, level, level)).fetchall()

    # ---- ledger ----

    def record_fill(self, f: Fill) -> None:
        self._write("INSERT INTO fills VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                    [(f.ts, f.mode, f.strategy, f.race, f.exchange_id, f.side, f.action, f.qty, f.price, f.reason,
                      f.order_id, f.fair)])

    def commit_fill(self, mode: str, h: Holding, cash: float, f: Fill) -> None:
        """The holding (deleted when empty), the cash and the fill in ONE transaction: a crash can never leave
        them out of step."""
        with self._lock:
            with self.db:  # commits on success, rolls everything back on any error
                if h.qty < 1e-9:
                    self.db.execute("DELETE FROM holdings WHERE mode=? AND strategy=? AND race=? AND exchange_id=? "
                                    "AND side=?", (mode, h.strategy, h.race, h.exchange_id, h.side))
                else:
                    self.db.execute("INSERT OR REPLACE INTO holdings VALUES (?,?,?,?,?,?,?,?,?,?)",
                                    (mode, h.strategy, h.race, h.exchange_id, h.side, h.qty, h.cost,
                                     int(h.half_taken), h.opened_at, h.fair_entry))
                self.db.execute("INSERT OR REPLACE INTO cash VALUES (?,?)", (mode, cash))
                self.db.execute("INSERT INTO fills VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                                (f.ts, f.mode, f.strategy, f.race, f.exchange_id, f.side, f.action, f.qty, f.price,
                                 f.reason, f.order_id, f.fair))

    def record_paper_check(self, ts: float, exchange_id: str, side: str, action: str, price: float,
                           contested: bool, fill_ts: float) -> None:
        self._write("INSERT INTO paper_checks (ts, exchange_id, side, action, price, contested, fill_ts) "
                    "VALUES (?,?,?,?,?,?,?)", [(ts, exchange_id, side, action, price, int(contested), fill_ts)])

    def paper_checks(self) -> Tuple[int, int]:
        """(contested, total) paper fills checked one cycle later."""
        with self._lock:
            row = self.db.execute("SELECT COALESCE(SUM(contested), 0), COUNT(*) FROM paper_checks").fetchone()
        return int(row[0]), int(row[1])

    def contested_fills(self) -> Set[Tuple[float, str, str, str]]:
        """(fill ts, exchange id, side, action) of every paper fill checked contested (older checks name no fill)."""
        with self._lock:
            rows = self.db.execute("SELECT fill_ts, exchange_id, side, action FROM paper_checks "
                                   "WHERE contested=1 AND fill_ts IS NOT NULL").fetchall()
        return {(float(t), e, s, a) for t, e, s, a in rows}

    def save_holding(self, mode: str, h: Holding) -> None:
        self._write("INSERT OR REPLACE INTO holdings VALUES (?,?,?,?,?,?,?,?,?,?)",
                    [(mode, h.strategy, h.race, h.exchange_id, h.side, h.qty, h.cost, int(h.half_taken),
                      h.opened_at, h.fair_entry)])

    def delete_holding(self, mode: str, h: Holding) -> None:
        self._write("DELETE FROM holdings WHERE mode=? AND strategy=? AND race=? AND exchange_id=? AND side=?",
                    [(mode, h.strategy, h.race, h.exchange_id, h.side)])

    def load_holdings(self, mode: str) -> List[Holding]:
        with self._lock:
            rows = self.db.execute("SELECT strategy, race, exchange_id, side, qty, cost, half_taken, opened_at, "
                                   "fair_entry FROM holdings WHERE mode=?", (mode,)).fetchall()
        return [Holding(s, r, e, sd, q, c, bool(ht), oa, fe) for s, r, e, sd, q, c, ht, oa, fe in rows]

    def get_cash(self, mode: str) -> Optional[float]:
        with self._lock:
            row = self.db.execute("SELECT amount FROM cash WHERE mode=?", (mode,)).fetchone()
        return None if row is None else float(row[0])

    def set_cash(self, mode: str, amount: float) -> None:
        self._write("INSERT OR REPLACE INTO cash VALUES (?,?)", [(mode, amount)])

    def fills(self, mode: str, since: float = 0.0) -> List[Fill]:
        with self._lock:
            rows = self.db.execute("SELECT ts, mode, strategy, race, exchange_id, side, action, qty, price, reason, "
                                   "order_id, fair FROM fills WHERE mode=? AND ts>=? ORDER BY ts, rowid",
                                   (mode, since)).fetchall()
        return [Fill(*r) for r in rows]

    def stopped_races(self, mode: str, since: float) -> Set[str]:
        """Races with a fair-value stop since `since`: read from the fills, so a restart keeps the cooldown."""
        with self._lock:
            rows = self.db.execute("SELECT DISTINCT race FROM fills WHERE mode=? AND reason='conv-stop' AND ts>=?",
                                   (mode, since)).fetchall()
        return {r[0] for r in rows}

    def latest_sig_quote(self, exchange_id: str) -> Optional[Tuple[Optional[float], Optional[float], Optional[float]]]:
        """(bid, ask, last) last recorded for `exchange_id`."""
        with self._lock:
            row = self.db.execute("SELECT bid, ask, last FROM sig_quotes WHERE exchange_id=? ORDER BY ts DESC LIMIT 1",
                                  (exchange_id,)).fetchone()
        return None if row is None else (row[0], row[1], row[2])

    def last_fill_ts(self, mode: str, strategy: str, race: str) -> Optional[float]:
        with self._lock:
            row = self.db.execute("SELECT MAX(ts) FROM fills WHERE mode=? AND strategy=? AND race=?",
                                  (mode, strategy, race)).fetchone()
        return None if row is None or row[0] is None else float(row[0])

    def get_kv(self, key: str) -> Optional[str]:
        with self._lock:
            row = self.db.execute("SELECT value FROM kv WHERE key=?", (key,)).fetchone()
        return None if row is None else str(row[0])

    def set_kv(self, key: str, value: str) -> None:
        self._write("INSERT OR REPLACE INTO kv VALUES (?,?)", [(key, value)])

    def sig_series(self, exchange_id: str) -> List[Tuple[float, Optional[float], Optional[float]]]:
        with self._lock:
            return self.db.execute("SELECT ts, bid, ask FROM sig_quotes WHERE exchange_id=? ORDER BY ts",
                                   (exchange_id,)).fetchall()

    def ref_series(self, key: str) -> List[Tuple[float, Optional[float], Optional[float]]]:
        with self._lock:
            return self.db.execute("SELECT ts, bid, ask FROM ref_quotes WHERE key=? ORDER BY ts", (key,)).fetchall()

    def last_ts(self) -> Optional[float]:
        """The latest recorded quote or equity heartbeat: the bot was running at least until then."""
        with self._lock:
            stamps = [self.db.execute(f"SELECT MAX(ts) FROM {table}").fetchone()[0]
                      for table in ("sig_quotes", "ref_quotes", "equity")]
        return max((float(t) for t in stamps if t is not None), default=None)

    def first_equity(self, mode: str) -> Optional[Tuple[float, float, float]]:
        """(ts, cash, equity) of the first heartbeat in `mode`: when practice (or live trading) began."""
        return self.equity_since(mode, float("-inf"))

    def equity_since(self, mode: str, since: float) -> Optional[Tuple[float, float, float]]:
        """The first heartbeat at or after `since`."""
        with self._lock:
            row = self.db.execute("SELECT ts, cash, equity FROM equity WHERE mode=? AND ts>=? ORDER BY ts LIMIT 1",
                                  (mode, since)).fetchone()
        return None if row is None else (float(row[0]), float(row[1]), float(row[2]))

    # ---- live orders still to account for ----

    def save_order(self, o: LiveOrder) -> None:
        self._write("INSERT OR REPLACE INTO live_orders VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    [(o.key, o.order_id, o.strategy, o.race, o.exchange_id, o.side, o.action, o.qty, o.limit,
                      o.reason, o.placed_at, o.expires_at, o.fair, o.booked_qty, o.booked_notional, o.state)])

    def _orders(self, where: str, params: Tuple = ()) -> List[LiveOrder]:
        with self._lock:
            rows = self.db.execute("SELECT key, order_id, strategy, race, exchange_id, side, action, qty, limit_px, "
                                   "reason, placed_at, expires_at, fair, booked_qty, booked_notional, state "
                                   f"FROM live_orders WHERE {where} ORDER BY placed_at, rowid", params).fetchall()
        return [LiveOrder(k, oid, s, r, e, sd, a, int(q), lp, rs, pa, ea, fr, bq, bn, st)
                for k, oid, s, r, e, sd, a, q, lp, rs, pa, ea, fr, bq, bn, st in rows]

    def pending_orders(self) -> List[LiveOrder]:
        """Orders not yet accounted for (open or uncertain), oldest first."""
        return self._orders("state!='done'")

    def recent_orders(self, exchange_id: str, since: float) -> List[LiveOrder]:
        """Orders on `exchange_id` already accounted for that expired at or after `since`, oldest first."""
        return self._orders("state='done' AND order_id IS NOT NULL AND exchange_id=? AND expires_at>=?",
                            (exchange_id, since))

    def latest_equity(self, mode: str) -> Optional[Tuple[float, float, float]]:
        with self._lock:
            row = self.db.execute("SELECT ts, cash, equity FROM equity WHERE mode=? ORDER BY ts DESC LIMIT 1",
                                  (mode,)).fetchone()
        return None if row is None else (float(row[0]), float(row[1]), float(row[2]))

    def equity_series(self, mode: str, since: float = float("-inf")) -> List[Tuple[float, float]]:
        """(ts, equity) of every heartbeat in `mode` at or after `since`, oldest first."""
        with self._lock:
            rows = self.db.execute("SELECT ts, equity FROM equity WHERE mode=? AND ts>=? ORDER BY ts, rowid",
                                   (mode, since)).fetchall()
        return [(float(t), float(e)) for t, e in rows]
