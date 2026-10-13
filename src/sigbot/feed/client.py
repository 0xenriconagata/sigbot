"""The realtime feed recorder (Plan 2b): one private subscription to the tournament's markets topic kept alive
24/7, every exchange's book held as the feed pushes it, checked against the REST prices, and recorded.

A session: mint a token (one write), connect, join `tournament:{id}:markets` with it, read. A heartbeat goes out
every 25 s; one still unanswered when the next is due means the connection is dead. The token is refreshed 15
minutes before it expires and sent on the channel. Any failure ends the session, and the next one starts after a
backoff (1 s growing to 60 s; back to 1 s after a session that stayed subscribed for a minute). A refused join is
never retried on the same token: the next session mints a new one after 5 minutes (growing to an hour).
On each subscription and token refresh every book is in doubt until the REST prices have been read; they are also
read every FEED_CHECK_S, and a few seconds after a gap. REST calls (prices, the market list, token refreshes) run on
a worker thread, so a call waiting for the budget never holds up the socket or skews the receive times.
"""
from __future__ import annotations

import logging
import math
import queue
import re
import threading
import time
from typing import Any, Callable, List, Optional, Set, Tuple

from ..config import Settings
from ..sig.api import SigApi
from ..sig.client import KEY_PROBLEMS, SigError
from ..sig.models import RealtimeToken
from . import protocol
from .protocol import Closed, Conn
from .state import BatchResult, FeedState
from .store import FeedStore, Minute

log = logging.getLogger(__name__)
HEARTBEAT_S = 25.0
JOIN_TIMEOUT_S = 15.0
RECV_S = 1.0
REFRESH_BEFORE_S = 900.0  # refresh the token this long before it expires
TOKEN_LIFE_S = 3 * 3600.0  # when the reply's expiresAt does not parse
RETRY_S = 60.0  # a failed token refresh or market list is tried again after this
RESYNC_DELAY_S = 3.0  # a book in doubt is read over REST once the REST cache (2 s) is past the doubt
RESYNC_GAP_S = 10.0  # at most one extra REST check this often
CATALOG_S = 3600.0
PRUNE_S = 3600.0
STABLE_S = 60.0  # a session subscribed this long resets the backoff
BACKOFF_S = (1.0, 2.0, 5.0, 10.0, 30.0, 60.0)
REFUSED_BACKOFF_S = (300.0, 600.0, 1200.0, 2400.0, 3600.0)
MAX_MISMATCH_EVENTS = 5  # per check
MAX_UNKNOWN = 20  # unexpected messages recorded per process
REFUSALS = re.compile(r"Unauthorized|Too many channels", re.IGNORECASE)  # the doc's joins that never fix themselves
DAY = 86400.0


class Disconnected(Exception):
    """The session ended: the socket, the channel or the heartbeat failed."""


class Refused(Exception):
    """The server refused the join (a token that does not authorize the topic, or too many channels)."""


class Worker:
    """REST calls off the socket loop, one at a time, on a daemon thread. `busy` holds the kinds in flight; only
    the loop's thread touches it."""

    def __init__(self) -> None:
        self.busy: Set[str] = set()
        self._jobs: "queue.Queue[Tuple[str, Callable[[], Any]]]" = queue.Queue()
        self._done: "queue.Queue[Tuple[str, Any, Optional[BaseException]]]" = queue.Queue()
        threading.Thread(target=self._loop, name="feed-rest", daemon=True).start()

    def _loop(self) -> None:
        while True:
            kind, job = self._jobs.get()
            try:
                self._done.put((kind, job(), None))
            except Exception as e:  # noqa: BLE001 - handed back to the loop, which records it
                self._done.put((kind, None, e))

    def submit(self, kind: str, job: Callable[[], Any]) -> None:
        self.busy.add(kind)
        self._jobs.put((kind, job))

    def results(self) -> List[Tuple[str, Any, Optional[BaseException]]]:
        out = []
        while True:
            try:
                item = self._done.get_nowait()
            except queue.Empty:
                return out
            self.busy.discard(item[0])
            out.append(item)


def _wait(stop: threading.Event, seconds: float) -> None:
    stop.wait(seconds)


def _err(e: BaseException) -> str:
    return f"{e.code}: {e.message}" if isinstance(e, SigError) else protocol.describe(e)


class FeedClient:
    def __init__(self, cfg: Settings, api: SigApi, state: FeedState, store: FeedStore,
                 connect: Callable[[str], Conn] = protocol.connect, clock: Callable[[], float] = time.time,
                 worker: Any = None, wait: Callable[[threading.Event, float], Any] = _wait):
        self.cfg, self.api, self.state, self.store = cfg, api, state, store
        self.connect, self.clock, self.wait = connect, clock, wait
        self.worker = worker if worker is not None else Worker()
        self._token: Optional[RealtimeToken] = None
        self._token_at = 0.0
        self._ref = 0
        self._backoff = 0
        self._refusals = 0
        self._joined_at: Optional[float] = None
        self._catalog_at = -math.inf
        self._catalog_tried = -math.inf
        self._token_tried = -math.inf
        self._next_check = math.inf
        self._extra_at = -math.inf
        self._pruned_at = -math.inf
        self._minute: Optional[Minute] = None
        self._bad_logged = -math.inf
        self._unknowns = 0

    # ---- sessions ----

    def run(self, stop: threading.Event) -> None:
        """Sessions until `stop`. A key problem (only the owner can fix it) is raised; everything else is retried."""
        while not stop.is_set():
            delay: Optional[float] = None
            try:
                self._session(stop)
            except SigError as e:
                self._end("error", f"{e.code}: {e.message}")
                if e.code in KEY_PROBLEMS:
                    raise
            except Refused as e:
                self._token = None  # a fresh token may be allowed what this one was not
                self._end("refused", str(e))
                delay = REFUSED_BACKOFF_S[min(self._refusals, len(REFUSED_BACKOFF_S) - 1)]
                self._refusals += 1
            except (Disconnected, Closed) as e:
                self._end("disconnect", str(e))
            except Exception as e:  # noqa: BLE001 - the recorder outlives surprises; the log has the traceback
                log.exception("feed session failed")
                self._end("error", protocol.describe(e))
            else:
                self._end("stopped", "")
            if stop.is_set():
                return
            if delay is None:
                if self._joined_at is not None and self.clock() - self._joined_at >= STABLE_S:
                    self._backoff, self._refusals = 0, 0
                delay = BACKOFF_S[min(self._backoff, len(BACKOFF_S) - 1)]
                self._backoff += 1
            self.wait(stop, delay)

    def _session(self, stop: threading.Event) -> None:
        self._joined_at = None
        now = self.clock()
        if self._token is None or self._expiring(now):
            self._token, self._token_at = self.api.realtime_token(), now
            self.store.event(now, "token", "minted")
        topic = protocol.channel_topic(f"tournament:{self.api.tournament_id}:markets")
        conn = self.connect(protocol.ws_url(self._token.supabase_url, self._token.anon_key))
        try:
            self._serve(conn, topic, stop)
        finally:
            conn.close()

    def _expiring(self, now: float) -> bool:
        t = self._token
        expires = t.expires_at if t is not None and t.expires_at is not None else self._token_at + TOKEN_LIFE_S
        return now >= expires - REFRESH_BEFORE_S

    def _next_ref(self) -> str:
        self._ref += 1
        return str(self._ref)

    def _serve(self, conn: Conn, topic: str, stop: threading.Event) -> None:
        join_ref = self._next_ref()
        conn.send(protocol.join(topic, self._token.token, join_ref))  # type: ignore[union-attr]
        started = last = self.clock()
        self.store.event(started, "connect", topic[len("realtime:"):])
        joined = False
        hb_ref: Optional[str] = None
        hb_due = started + HEARTBEAT_S
        while not stop.is_set():
            raw = conn.recv(RECV_S)
            now = self.clock()
            m = self._stats(now)
            if joined:
                m.up_s += now - last
            last = now
            if raw is not None:
                m.messages += 1
                m.bytes += len(raw)
                m.max_bytes = max(m.max_bytes, len(raw))
                msg = protocol.parse(raw)
                if msg is None:
                    self._unknown("a frame that is not a Phoenix message", raw)
                elif msg.event == "phx_reply" and msg.ref == join_ref:
                    status, reason = protocol.reply_status(msg)
                    if status != "ok":
                        why = reason or f"join answered {status}"
                        if REFUSALS.search(reason):
                            raise Refused(why)
                        raise Disconnected(f"join failed: {why}")  # anything else passes: the usual backoff
                    joined, self._joined_at = True, now
                    self._on_subscribed(now)
                elif msg.event == "phx_reply" and msg.ref == hb_ref:
                    hb_ref = None
                elif msg.event == "phx_reply":
                    status, reason = protocol.reply_status(msg)
                    if status != "ok":
                        self.store.event(now, "rejected", reason)
                elif msg.topic == topic:
                    try:
                        self._on_channel(msg, now)
                    except Disconnected:
                        raise
                    except Exception as e:  # noqa: BLE001 - one bad message must not end the recording
                        self._bad(now, e)
                else:
                    self._unknown(f"event {msg.event} on {msg.topic}", msg.payload)
            if not joined and now - started > JOIN_TIMEOUT_S:
                raise Disconnected("no answer to the join")
            if now >= hb_due:
                if hb_ref is not None:
                    raise Disconnected("heartbeat not answered")
                hb_ref = self._next_ref()
                conn.send(protocol.heartbeat(hb_ref))
                hb_due = now + HEARTBEAT_S
            if joined:
                self._housekeeping(now, conn, topic, join_ref)

    def _end(self, kind: str, detail: str) -> None:
        now = self.clock()
        self._flush()
        self.store.event(now, kind, detail)
        if kind != "stopped":
            log.warning("feed %s: %s", kind, detail)

    # ---- what the channel says ----

    def _on_subscribed(self, now: float) -> None:
        self.store.event(now, "subscribed", "")
        log.info("feed subscribed")
        self.state.mark_all_stale(now)
        self._next_check = now + RESYNC_DELAY_S

    def _on_channel(self, msg: protocol.Msg, now: float) -> None:
        if msg.event == "phx_close":
            self._token = None  # a channel the server closed comes back only with a fresh token
            raise Disconnected("the server closed the channel")
        if msg.event == "phx_error":
            raise Disconnected("the channel failed on the server")
        if msg.event == "system":
            p = msg.payload if isinstance(msg.payload, dict) else {}
            if p.get("status") == "error":
                self.store.event(now, "system", str(p.get("message") or "")[:200])
            return
        b = protocol.broadcast(msg)
        if b is None:
            if msg.event not in ("presence_state", "presence_diff"):
                self._unknown(f"event {msg.event}", msg.payload)
            return
        event, payload = b
        p = payload if isinstance(payload, dict) else {}
        if event == "markets_batch":
            if not isinstance(p.get("markets"), list):
                self._unknown("markets_batch without a market list", payload)
                return
            tops, trades = [], []
            for item in p["markets"]:
                batch = item.get("batch") if isinstance(item, dict) else None
                if not isinstance(batch, dict) or item.get("marketId") is None:
                    self._unknown("a markets_batch entry", item)
                    continue
                r = self.state.on_batch(str(item["marketId"]), batch, now)
                self._count(r, now)
                tops += [(ex, self.state.books[ex]) for ex in r.changed]
                trades += r.trades
            self.store.record(now, tops, trades)
        elif event == "book_dirty":
            if p.get("exchangeId") is not None:
                self.state.mark_stale([str(p["exchangeId"])], now)
        elif event == "market_settled":
            market = str(p.get("marketId"))
            self.store.event(now, "settled", f"market {market}: {p.get('settledWith')}")
            self.state.mark_stale(self.state.exchanges.get(market, ()), now)
        else:
            self._unknown(f"broadcast {event}", payload)

    def _count(self, r: BatchResult, now: float) -> None:
        m = self._stats(now)
        m.batches += 1
        m.books += r.books
        m.trades += len(r.trades)
        m.gaps += r.gap
        m.too_large += r.too_large
        m.duplicates += r.duplicate
        for kind, on in (("gap", r.gap), ("too-large", r.too_large), ("no-revision", r.unordered),
                         ("no-sequence", r.no_sequence)):
            if on:
                self.store.event(now, kind, f"market {r.market_id}")
        if r.settled:
            self.store.event(now, "settled", f"market {r.market_id}: {', '.join(r.settled)}")
        if r.bad:
            self.store.event(now, "bad-items", f"market {r.market_id}: {r.bad}")

    # ---- REST checks, token refresh, upkeep ----

    def _housekeeping(self, now: float, conn: Conn, topic: str, join_ref: str) -> None:
        for kind, value, error in self.worker.results():
            if error is not None:
                self.store.event(now, "rest-error", f"{kind}: {_err(error)}")
                log.warning("feed REST %s failed: %s", kind, _err(error))
                if isinstance(error, SigError) and error.code in KEY_PROBLEMS:
                    raise error
            elif kind == "markets":
                self.state.set_markets(value)
                self._catalog_at = now
            elif kind == "prices":
                self._on_prices(now, *value)
            elif kind == "token":
                self._token, self._token_at = value, now
                conn.send(protocol.access_token(topic, value.token, self._next_ref(), join_ref))
                self.store.event(now, "token", "refreshed")
                self.state.mark_all_stale(now)
                self._next_check = min(self._next_check, now + RESYNC_DELAY_S)
        busy = self.worker.busy
        if self._expiring(now) and "token" not in busy and now - self._token_tried >= RETRY_S:
            self._token_tried = now
            self.worker.submit("token", self.api.realtime_token)
        if now - self._catalog_at >= CATALOG_S and "markets" not in busy and now - self._catalog_tried >= RETRY_S:
            self._catalog_tried = now
            self.worker.submit("markets", self.api.markets)
        if "prices" not in busy and self._catalog_at > -math.inf:
            if now >= self._next_check:
                self._next_check = now + self.cfg.feed_check_s
                self._read_prices(self.state.known())
            else:
                due = self.state.due(now, RESYNC_DELAY_S)
                if due and now - self._extra_at >= RESYNC_GAP_S:
                    self._extra_at = now
                    self._read_prices(due)
        if now - self._pruned_at >= PRUNE_S:
            self._pruned_at = now
            self.store.prune(now - self.cfg.feed_keep_days * DAY)
            self.store.check_disk()

    def _read_prices(self, ids: List[str]) -> None:
        ids = list(ids)

        def job() -> Tuple[List[str], Any, float]:
            requested_at = self.clock()  # before any wait for the budget: the read is at least this fresh
            return ids, self.api.quotes(ids), requested_at

        self.worker.submit("prices", job)

    def _on_prices(self, now: float, ids: List[str], quotes: Any, requested_at: float) -> None:
        c = self.state.on_prices(ids, quotes, requested_at, now)
        self.store.record(now, [(ex, self.state.books[ex]) for ex in c.applied], [])
        self.store.check(now, c)
        for ex, held, rest in c.differed[:MAX_MISMATCH_EVENTS]:
            self.store.event(now, "mismatch", f"exchange {ex}: feed {held[0]}/{held[2]}, REST {rest[0]}/{rest[1]}")

    # ---- counters and oddities ----

    def _stats(self, now: float) -> Minute:
        start = now - now % 60
        if self._minute is None or self._minute.start != start:
            self._flush()
            self._minute = Minute(start)
        return self._minute

    def _flush(self) -> None:
        if self._minute is not None and (self._minute.messages or self._minute.up_s):
            self.store.minute(self._minute)
        self._minute = None

    def _unknown(self, what: str, value: Any) -> None:
        if self._unknowns >= MAX_UNKNOWN:
            return
        self._unknowns += 1
        detail = f"{what}: {protocol.shape(value)}"
        self.store.event(self.clock(), "unknown", detail)
        log.warning("feed: unexpected %s", detail)

    def _bad(self, now: float, e: Exception) -> None:
        self.store.event(now, "bad-message", type(e).__name__)
        if now - self._bad_logged >= 60:  # one traceback a minute at most
            self._bad_logged = now
            log.exception("feed message could not be handled")
