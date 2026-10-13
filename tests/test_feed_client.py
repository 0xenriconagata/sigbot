import json
import logging
import threading
import time
from collections import deque
from types import SimpleNamespace

import pytest

from sigbot.config import load_settings
from sigbot.feed.client import FeedClient, Worker
from sigbot.feed.protocol import Closed
from sigbot.feed.state import FeedState
from sigbot.feed.store import FeedStore
from sigbot.sig.api import iso
from sigbot.sig.client import SigError
from sigbot.sig.models import MarketInfo, Quote, RealtimeToken

CFG = load_settings({"SIG_API_KEY": "k", "TOURNAMENT_SLUG": "t"})
T0 = 1_792_000_000.0
TOPIC = "realtime:tournament:t-1:markets"


class Clock:
    def __init__(self):
        self.t = T0

    def __call__(self):
        return self.t


class FakeApi:
    tournament_id = "t-1"

    def __init__(self, clock):
        self.clock = clock
        self.minted = 0
        self.life = 3 * 3600.0
        self.token_error = None
        self.quotes_error = None
        self.prices = {"11": Quote("11", "1", 0.40, 0.45, None), "12": Quote("12", "2", 0.55, 0.60, None)}
        self.asked = []

    def realtime_token(self):
        if self.token_error:
            raise self.token_error
        self.minted += 1
        return RealtimeToken(f"tok{self.minted}", self.clock() + self.life, "https://rt.test", "anon")

    def markets(self, status="open"):
        return [MarketInfo("1", "D", "open", ("11",), None), MarketInfo("2", "R", "open", ("12",), None)]

    def quotes(self, ids):
        if self.quotes_error:
            raise self.quotes_error
        self.asked.append(list(ids))
        return {i: self.prices[i] for i in ids if i in self.prices}


class InlineWorker:
    """Runs each job at once; the loop collects the result on its next pass (the real Worker uses a thread)."""

    def __init__(self):
        self.busy = set()
        self._done = []

    def submit(self, kind, job):
        try:
            self._done.append((kind, job(), None))
        except Exception as e:
            self._done.append((kind, None, e))

    def results(self):
        out, self._done = self._done, []
        return out


class FakeServer:
    """Plays the realtime server: answers joins and heartbeats, delivers queued frames once the clock reaches
    them, and stops the client once the clock passes `until`."""

    def __init__(self, clock, stop, until):
        self.clock, self.stop, self.until = clock, stop, until
        self.join_status = "ok"
        self.join_reason = "Unauthorized: not a member"
        self.answer_heartbeats = True
        self.sessions = []  # what the client sent, one list per connection
        self.frames = deque()  # (at, raw frame or exception to raise)
        self.urls = []

    def connect(self, url):
        self.urls.append(url)
        self.sessions.append([])
        return FakeConn(self, self.sessions[-1])

    def push(self, at, item):
        self.frames.append((at, item))


class FakeConn:
    def __init__(self, server, sent):
        self.server, self.sent, self.inbox, self.closed = server, sent, deque(), False

    def send(self, text):
        d = json.loads(text)
        self.sent.append(d)
        s = self.server
        if d["event"] == "phx_join":
            ok = s.join_status == "ok"
            self.inbox.append(json.dumps({"topic": d["topic"], "event": "phx_reply", "ref": d["ref"], "payload": {
                "status": s.join_status, "response": {} if ok else {"reason": s.join_reason}}}))
        if d["event"] == "heartbeat" and s.answer_heartbeats:
            self.inbox.append(json.dumps({"topic": "phoenix", "event": "phx_reply", "ref": d["ref"],
                                          "payload": {"status": "ok", "response": {}}}))

    def recv(self, timeout):
        s = self.server
        if self.inbox:
            return self.inbox.popleft()
        if s.frames and s.frames[0][0] <= s.clock.t:
            item = s.frames.popleft()[1]
            if isinstance(item, Exception):
                raise item
            return item
        s.clock.t += timeout
        if s.clock.t >= s.until:
            s.stop.set()
        return None

    def close(self):
        self.closed = True


def book(ex, bid, ask, seq, at):
    return {"exchangeId": int(ex), "asOf": {"sequence": seq, "at": iso(at)}, "nextExpiryAt": None,
            "bids": [{"price": bid, "quantity": 100}], "asks": [{"price": ask, "quantity": 200}]}


def entry(market, rev, prev, books=(), trades=()):
    return {"marketId": market, "batch": {
        "trades": list(trades), "bookDirty": [], "marketSettled": [], "books": list(books),
        "delivery": {"model": "best-effort-authoritative-resync", "correlationId": "c", "revision": rev,
                     "previousRevision": prev}}}


def frame(*entries, event="markets_batch"):
    return json.dumps({"topic": TOPIC, "event": "broadcast", "ref": None,
                       "payload": {"type": "broadcast", "event": event, "payload": {"markets": list(entries)}}})


def events(store, kind=None):
    rows = store.db.execute("SELECT ts, kind, detail FROM feed_events ORDER BY rowid").fetchall()
    return [r for r in rows if kind is None or r[1] == kind]


@pytest.fixture
def w(tmp_path):
    clock = Clock()
    stop = threading.Event()
    server = FakeServer(clock, stop, until=T0 + 60)
    api = FakeApi(clock)
    store = FeedStore(tmp_path / "feed.db", free_bytes=lambda: 10 ** 12)
    delays = []

    def wait(stop_, seconds):
        delays.append(seconds)
        clock.t += seconds
        if clock.t >= server.until:
            stop.set()

    fc = FeedClient(CFG, api, FeedState(), store, connect=server.connect, clock=clock, worker=InlineWorker(),
                    wait=wait)
    return SimpleNamespace(fc=fc, server=server, api=api, store=store, stop=stop, clock=clock, delays=delays)


def test_a_session_joins_privately_and_records_pushed_books(w, caplog):
    caplog.set_level(logging.DEBUG)
    w.server.push(T0 + 5, frame(entry("1", 10, 9, books=[book("11", 0.41, 0.44, 500, T0 + 4.5)], trades=[
        {"id": "t1", "sequence": 501, "exchangeId": "11", "marketId": "1", "price": 0.44, "quantity": 30,
         "executedAt": iso(T0 + 4.4)}])))
    w.fc.run(w.stop)
    join = w.server.sessions[0][0]
    assert join["event"] == "phx_join" and join["topic"] == TOPIC and join["payload"]["access_token"] == "tok1"
    assert join["payload"]["config"]["private"] is True
    assert w.server.urls == ["wss://rt.test/realtime/v1/websocket?apikey=anon&vsn=1.0.0"]
    assert w.store.db.execute("SELECT exchange_id, bid, bid_qty, ask, ask_qty, seq, source FROM feed_tops "
                              "WHERE source = 'push'").fetchall() == [("11", 0.41, 100.0, 0.44, 200.0, 500, "push")]
    assert w.store.db.execute("SELECT trade_id, seq, price FROM feed_trades").fetchall() == [("t1", 501, 0.44)]
    assert [e[1] for e in events(w.store)][:3] == ["token", "connect", "subscribed"]
    assert events(w.store)[-1][1] == "stopped"
    up, messages = w.store.db.execute("SELECT SUM(up_s), SUM(messages) FROM feed_minutes").fetchone()
    assert round(up) == 60 and messages >= 4  # join reply, the batch, two heartbeat replies
    assert w.fc.state.fresh("11") and w.fc.state.fresh("12")  # the first REST check filled in the rest
    assert "tok1" not in json.dumps(events(w.store)) and "tok1" not in caplog.text
    assert "apikey" not in caplog.text


def test_heartbeats_go_out_every_25_s_and_an_unanswered_one_ends_the_session(w):
    w.server.answer_heartbeats = False
    w.server.until = T0 + 100
    w.fc.run(w.stop)
    assert [m["event"] for m in w.server.sessions[0]] == ["phx_join", "heartbeat"]
    assert [e[2] for e in events(w.store, "disconnect")] == ["heartbeat not answered"]
    assert w.delays == [1.0] and len(w.server.sessions) == 2 and w.api.minted == 1  # the token is still good


def test_a_refused_join_waits_for_a_fresh_token(w):
    w.server.join_status = "error"
    w.server.until = T0 + 3600
    w.fc.run(w.stop)
    assert w.delays == [300.0, 600.0, 1200.0, 2400.0]
    assert [s[0]["payload"]["access_token"] for s in w.server.sessions] == ["tok1", "tok2", "tok3", "tok4"]
    assert [e[2] for e in events(w.store, "refused")] == ["Unauthorized: not a member"] * 4


def test_the_token_is_refreshed_before_it_expires_and_sent_on_the_channel(w):
    w.api.life = 1200.0  # refresh due 15 minutes before: at T0 + 300
    w.server.until = T0 + 400
    w.fc.run(w.stop)
    sent = w.server.sessions[0]
    refresh = [m for m in sent if m["event"] == "access_token"]
    assert len(w.server.sessions) == 1 and w.api.minted == 2 and len(refresh) == 1
    assert refresh[0]["topic"] == TOPIC and refresh[0]["payload"] == {"access_token": "tok2"}
    assert refresh[0]["join_ref"] == sent[0]["ref"]
    assert [e[2] for e in events(w.store, "token")] == ["minted", "refreshed"]
    assert len(w.api.asked) >= 2  # the refresh put every book in doubt: another REST check followed


def test_a_closed_channel_reconnects_with_a_fresh_token(w):
    w.server.push(T0 + 10, json.dumps({"topic": TOPIC, "event": "phx_close", "ref": None, "payload": {}}))
    w.server.until = T0 + 30
    w.fc.run(w.stop)
    assert len(w.server.sessions) == 2 and w.api.minted == 2 and w.delays == [1.0]
    assert w.server.sessions[1][0]["payload"]["access_token"] == "tok2"


def test_a_socket_error_backs_off_longer_each_time_until_a_session_lasts(w):
    for at in (T0 + 5, T0 + 7, T0 + 80):
        w.server.push(at, Closed("ConnectionClosedError (close 1006)"))
    w.server.until = T0 + 90
    w.fc.run(w.stop)
    assert w.delays == [1.0, 2.0, 1.0]  # the third session lasted over a minute: back to the shortest wait
    assert len(events(w.store, "disconnect")) == 3


def test_a_gap_brings_an_early_rest_check_of_the_books_in_doubt(w):
    w.server.push(T0 + 20, frame(entry("1", 5, 4)))
    w.server.push(T0 + 30, frame(entry("1", 8, 7)))  # revisions 6 and 7 were missed
    w.server.until = T0 + 50
    w.fc.run(w.stop)
    assert [e[2] for e in events(w.store, "gap")] == ["market 1"]
    assert w.api.asked == [["11", "12"], ["11"]]  # the first full check, then the one book in doubt
    assert w.fc.state.fresh("11")


def test_the_periodic_check_catches_a_change_the_feed_missed(w):
    w.server.push(T0 + 5, frame(entry("1", 1, 0, books=[book("11", 0.41, 0.44, 500, T0 + 5)])))
    w.server.until = T0 + 200
    w.fc.run(w.stop)
    assert [e[2] for e in events(w.store, "mismatch")] == ["exchange 11: feed 0.41/0.44, REST 0.4/0.45"]
    assert w.store.db.execute("SELECT asked, compared, agreed FROM feed_checks ORDER BY ts").fetchall() == [
        (2, 0, 0), (2, 2, 1)]
    assert w.fc.state.books["11"].source == "rest" and w.fc.state.books["11"].top[0] == 0.40


def test_a_message_that_breaks_the_handler_is_recorded_and_the_session_goes_on(w, monkeypatch):
    calls = []
    real = w.fc.state.on_batch

    def flaky(*args):
        calls.append(1)
        if len(calls) == 1:
            raise KeyError("boom")
        return real(*args)

    monkeypatch.setattr(w.fc.state, "on_batch", flaky)
    w.server.push(T0 + 5, frame(entry("1", 1, 0, books=[book("11", 0.41, 0.44, 500, T0 + 5)])))
    w.server.push(T0 + 6, frame(entry("1", 2, 1, books=[book("11", 0.42, 0.44, 501, T0 + 6)])))
    w.fc.run(w.stop)
    assert len(w.server.sessions) == 1 and [e[2] for e in events(w.store, "bad-message")] == ["KeyError"]
    assert w.fc.state.books["11"].top[0] == 0.42


def test_unexpected_messages_are_recorded_by_shape_only(w):
    w.server.push(T0 + 5, json.dumps({"topic": TOPIC, "event": "broadcast", "ref": None, "payload": {
        "type": "broadcast", "event": "mystery", "payload": {"secret": "s3cr3t"}}}))
    w.server.push(T0 + 6, "not json")
    w.fc.run(w.stop)
    details = [e[2] for e in events(w.store, "unknown")]
    assert details == ["broadcast mystery: {secret: str}", "a frame that is not a Phoenix message: str"]
    assert len(w.server.sessions) == 1


def test_rest_failures_are_recorded_and_the_session_goes_on(w):
    w.api.quotes_error = SigError(429, "RATE_LIMITED", "slow down")
    w.fc.run(w.stop)
    assert events(w.store, "rest-error")[0][2] == "prices: RATE_LIMITED: slow down"
    assert len(w.server.sessions) == 1


def test_a_key_problem_stops_the_feed(w):
    w.api.token_error = SigError(401, "API_KEY_REVOKED", "revoked")
    with pytest.raises(SigError):
        w.fc.run(w.stop)
    assert [e[2] for e in events(w.store, "error")] == ["API_KEY_REVOKED: revoked"] and w.server.sessions == []


def test_a_passing_token_failure_is_retried_with_backoff(w):
    w.api.token_error = SigError(503, "SERVICE_UNAVAILABLE", "busy")
    w.server.until = T0 + 20
    w.fc.run(w.stop)
    assert w.delays[:4] == [1.0, 2.0, 5.0, 10.0] and w.server.sessions == []


def test_the_worker_runs_jobs_off_the_calling_thread():
    worker = Worker()
    worker.submit("thread", threading.get_ident)
    worker.submit("broken", lambda: 1 / 0)
    assert worker.busy == {"thread", "broken"}
    out, deadline = [], time.time() + 5
    while len(out) < 2 and time.time() < deadline:
        out += worker.results()
        time.sleep(0.01)
    assert out[0][0] == "thread" and out[0][1] != threading.get_ident() and out[0][2] is None
    assert out[1][0] == "broken" and isinstance(out[1][2], ZeroDivisionError) and worker.busy == set()


def test_a_join_error_that_is_not_a_refusal_is_retried_soon(w):
    w.server.join_status = "error"
    w.server.join_reason = "Realtime was unable to connect to the project database"
    w.server.until = T0 + 10
    w.fc.run(w.stop)
    assert w.delays == [1.0, 2.0, 5.0, 10.0] and w.api.minted == 1  # the usual backoff, the same token
    assert events(w.store, "refused") == [] and len(events(w.store, "disconnect")) == 4
