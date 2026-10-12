# sigbot Plan 2b: Realtime Feed Recorder Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A second service, `sigbot feed`, keeps the tournament's realtime feed open 24/7. It holds every exchange's book as the feed pushes it and checks the books against the REST prices. It records what it sees to `data/feed.db`, and `sigbot feed-report` says whether the feed is reliable and fast enough to carry election night. The feed never trades, and the bot does not use it yet.

**Architecture:** The feed client speaks the Supabase Realtime wire protocol (Phoenix channels, JSON, vsn 1.0.0) over the `websockets` library's sync client. The modules live in a new package, `src/sigbot/feed/`:

| Module | Job |
|---|---|
| `protocol.py` | Frames and transport |
| `state.py` | Revisions, versioned books, books in doubt |
| `store.py` | Recordings |
| `client.py` | Session lifecycle, heartbeats, token refresh, backoff, REST checks on a worker thread |
| `report.py` | Evidence and the readiness verdict |

It runs as its own process (`deploy/sigbot-feed.service`) with its own API budget and database. The trading bot (`engine.py`, `live.py`, the strategies, `risk.py`, `reconcile.py`) is untouched. Plan 3 will run the same `FeedClient` on a thread inside the bot.

**Tech Stack:** Python ≥ 3.11, httpx, python-dotenv, sqlite3 (stdlib), and one new dependency: `websockets>=15,<18` (the sync client; 17.2 is current and supports Python 3.11–3.15). Tests: pytest, respx, and a local `websockets` server on 127.0.0.1.

**Spec:** `docs/superpowers/specs/2026-10-09-sigbot-design.md`: §2 (the Realtime facts), §3.3 (election night needs the feed), and §9 (Plan 2b is the realtime-client prototype, split out of Plan 2 by its Ruling 1). The protocol and payloads follow the API's own Realtime documentation: the `POST /realtime/token` description in `https://sig.thesuper.market/api/v1/openapi.json`, read 2026-10-12. The facts this plan rests on are quoted in "Facts from the API docs" below.

## Global Constraints

- Python ≥ 3.11. Runtime dependencies become `httpx>=0.27`, `python-dotenv>=1.0`, `websockets>=15,<18`; dev stays `pytest>=8`, `respx>=0.21`.
- The account's budget is 100 reads + 30 writes a minute, shared by every key and command. The bot keeps `READ_BUDGET=80`, `WRITE_BUDGET=25`; the feed gets `FEED_READ_BUDGET=10`, `FEED_WRITE_BUDGET=2`; the sums may not exceed 90 and 28. `POST /realtime/token` is one write; open realtime connections cost nothing.
- The feed never places, cancels or changes an order. No file of the trading path changes: `engine.py`, `live.py`, `paper.py`, `risk.py`, `reconcile.py`, `ledger*.py`, `strategies/`.
- Secrets live only in `.env`, never printed, logged, recorded or committed. That now includes the realtime token and the anon key (the anon key rides in the websocket URL). Errors from the websocket library are described by their type, HTTP status or close code, never by their text.
- Tests never contact the network: respx, fakes, or a websocket server on 127.0.0.1.
- `print` output stays ASCII-safe for Windows consoles. Commands are written for Windows (`.venv/Scripts/python`; on Linux `.venv/bin/python`). Run tests with `.venv/Scripts/python -m pytest -q`.
- LF line endings (the repo has `.gitattributes`); new lines ≤ 120 characters; short docstrings that say why.
- Commits are authored by Enrico (the repo's git identity).

## Facts from the API docs (read 2026-10-12)

- `POST /realtime/token` (one write) returns `{token, expiresAt, supabaseUrl, anonKey, channels: {user}}`.
  - The token authorizes private channels for 3 hours.
  - Connect with each reply's `supabaseUrl` + `anonKey`, never stored values.
  - Refresh before expiry and apply the new token on the joined channel. A channel the server closed stays closed: re-create it after a fresh token.
- **Channel `tournament:{tournament_id}:markets`** (private) carries:
  - `markets_batch {markets: [{marketId, batch}]}`, where each `batch` is that market's `market_batch`: `{trades[], bookDirty[], marketSettled[], books[], delivery, resyncRequired?}`;
  - `book_dirty` and `market_settled` sent on their own.
- **`delivery` and revisions.** `delivery = {model, correlationId, revision, previousRevision, sourceSequenceFrom, sourceSequenceThrough}`, with one revision counter per market.
  - `revision` ≤ the last accepted one: a duplicate. Ignore its arrays, but apply its `books`.
  - `previousRevision` > the last accepted one: batches were missed. Resync over REST.
  - `resyncRequired` (over the 768 KiB message limit) keeps only what fits, possibly `{resyncRequired, delivery}` alone. Apply its books, advance the revision, resync.
- **`books`.** One full book per exchange the batch names: `{exchangeId (number), asOf: {sequence, at}, nextExpiryAt, bids[], asks[]}`.
  - Levels are YES-normalized, best first, no depth cap.
  - Apply a book only when its `asOf` is newer (compare `sequence`, then `at`).
  - A held book with a null `asOf` gives way to any pushed one.
- **`trades`.** Each trade is `{id, sequence, exchangeId, marketId, price, quantity, executedAt}` with a YES price. A null `sequence` means: resync that exchange.
- **When to resync.** Delivery is best-effort with no replay. Resync on subscription, reconnect, token refresh, socket error, gap, `resyncRequired`, and periodically: the last batch on a quiet topic can be lost unseen.
- **Joins.**
  - A refused join (`Unauthorized`, `Too many channels`) does not fix itself: do not retry it on the same token.
  - A `CHANNEL_ERROR` from a dropped socket is transient.
  - One connection holds at most 100 channels; this plan uses one.
- **REST.** `GET /exchanges/prices` (≤ 100 ids a read; `bestBid`, `bestAsk`; cached up to 2 s) is what the feed checks against.

## Review Focus

Five inputs that no task's main path exercises and that are most likely to bite first. Each is pinned by a test in the task that owns the code:

1. **A secret in a log line, an event row, an error or a `repr`.** The websocket URL carries the anon key, the join carries the token, and library errors can quote the URL. Expected: never.
   Pinned by:
   - Task 1 `test_realtime_token` and `test_a_token_reply_without_a_token_raises_without_quoting_it`;
   - Task 2 `test_errors_are_described_without_their_text` and `test_a_failed_connection_is_closed_without_the_url`;
   - Task 5 `test_a_session_joins_privately_and_records_pushed_books`.
2. **Server messages that differ from the docs.** Examples: a missing or string `revision`, books that do not parse, an unknown event, a frame that is not JSON, the vsn 2.0.0 array form. Expected: counted, logged by structure only, never a crash, never a book applied out of order.
   Pinned by:
   - Task 2 `test_parse_reads_both_serializer_forms_and_rejects_the_rest`;
   - Task 3 `test_a_trade_without_a_sequence_and_a_batch_without_a_revision_are_in_doubt` and `test_unparseable_items_are_counted_not_raised`;
   - Task 5 `test_unexpected_messages_are_recorded_by_shape_only` and `test_a_message_that_breaks_the_handler_is_recorded_and_the_session_goes_on`.
3. **A lost final batch on a quiet market.** Expected: the periodic REST check finds the difference, records a mismatch and takes the REST price.
   Pinned by Task 3 `test_the_check_compares_only_books_held_as_current` and Task 5 `test_the_periodic_check_catches_a_change_the_feed_missed`.
4. **Days of running.** Expected:
   - recordings older than `FEED_KEEP_DAYS` are deleted;
   - with less than 2 GB free, tops and trades stop being recorded;
   - per-minute counters are flushed, so memory stays flat;
   - a flapping connection does not hammer the server.

   Pinned by Task 4 `test_old_rows_are_pruned` and `test_recording_pauses_when_the_disk_is_nearly_full`, and Task 5 `test_a_socket_error_backs_off_longer_each_time_until_a_session_lasts`.
5. **Living beside the live bot.**
   - The two budgets must fit the account's.
   - A key the feed cannot use stops only the feed (exit 2: it cannot see a new `.env` until restarted).
   - A passing API failure is retried.

   Pinned by Task 5 `test_feed_settings_and_the_shared_budget`, `test_a_key_problem_stops_the_feed` and `test_a_passing_token_failure_is_retried_with_backoff`, and Task 6 `test_feed_runs_on_its_own_budget_and_stops_for_a_key_problem`.

## Rulings

The calls this plan makes, each with what it costs if wrong:

1. **A separate service, not a thread in the bot.** From Oct 14 the bot trades real money; a prototype beside it must not be able to crash it, slow it or eat its budget. The feed has its own process, budget (10 reads + 2 writes), database, log and memory cap (`MemoryMax=300M`). *Cost if wrong: Plan 3 moves `FeedClient.run(stop)` onto a thread in the bot. It is written for that: one thread touches the state, and REST reads already run on a worker.*
2. **The raw protocol over `websockets`, not `supabase-py`.** We get one small library that is synchronous like the rest of the code, and behavior we control. The docs warn that supabase-js re-sends a refused join every 10 s; we stop and mint a new token instead. A local server can test it. *Cost if wrong: three protocol details are taken from supabase-js and unproved until the first live run: the `/realtime/v1/websocket` path, the vsn 1.0.0 JSON form, and the join payload. Unexpected messages are logged by structure, and `feed-report` counts them.*
3. **Resync by bulk REST prices.** Doubtful books are checked with `GET /exchanges/prices` (top of book, 100 exchanges a read), not with one versioned order-book read per exchange. Three reads cover the tournament instead of ~240, and an initial or post-reconnect resync takes seconds instead of 24 minutes at 10 reads a minute. *Cost if wrong: a REST-filled top has no depth and no version (the next push replaces it). Plan 3 reads depth itself before it trades, as the bot does now.*
4. **Agreement counts only books the feed held as current for ≥ 5 s.** Differences right after a disconnect are expected, not a feed fault. A book in doubt is refreshed but not scored. *Cost if wrong: the agreement figure is a little flattering. Gaps and disconnects are reported beside it.*
5. **Only the markets topic.** The `user:{profile_id}` channel (own fills) is left out: the bot's 15-s orders learn their fills at placement and from `GET /orders/{id}/fills`. Plan 3 decides whether election night needs it. *Cost if wrong: one more join and handler in Plan 3.*
6. **Trades lost in a gap are not backfilled.** `GET /exchanges/{id}/trades` costs a read per exchange; the gap is recorded instead. *Cost if wrong: the recorded tape has holes where gaps were. Plan 3's rehearsal replays books, which a later push or the REST check restores.*
7. **A key problem stops the feed with exit 2.** These are `INVALID_API_KEY`, `API_KEY_REVOKED` and the rest of `KEY_PROBLEMS`. A running process cannot see a new `.env`. The README tells the owner to restart both services after changing it. *Cost if wrong: the feed stays down until `systemctl restart sigbot-feed`. The bot is unaffected.*
8. **Retention.** Recordings are kept 14 days (`FEED_KEEP_DAYS`), pruned hourly. Below 2 GB free, books and trades stop being recorded; events and counters go on. *Cost if wrong: a rehearsal wants older data. Raise `FEED_KEEP_DAYS`.*
9. **The readiness verdict.** It needs ≥ 1 day recorded, subscribed ≥ 99% of the time, 95% latency ≤ 3 s, and agreement ≥ 98%. These are this plan's thresholds, printed with the evidence. Plan 3 decides what election night does with a NOT YET. *Cost if wrong: a verdict too strict or too lenient. The numbers above it are what matter.*
10. **Timing.** Code on Oct 13. It can be deployed before live10 opens (Oct 14 ~20:40 UTC), so the feed has a day of evidence when Plan 3 starts on Oct 19. The install restarts the bot as every update does. *Cost if wrong: none for trading. A restart in practice mode is harmless; in live mode it cancels resting orders (which expire within 15 s anyway) and reconciles.*

---

### Task 1: Versioned books, the realtime token, and the websocket library

**Files:**
- Modify: `pyproject.toml` (dependencies)
- Modify: `src/sigbot/sig/models.py` (imports; `Version`, `parse_instant`, `parse_version`; `Book.as_of`; `RealtimeToken`)
- Modify: `src/sigbot/sig/api.py` (`realtime_token`)
- Modify: `src/sigbot/sig/client.py` (`KEY_PROBLEMS` moves here)
- Modify: `src/sigbot/cli.py` (imports `KEY_PROBLEMS` instead of defining it)
- Test: `tests/test_api.py`, `tests/test_client.py`

**Interfaces:**
- Consumes: nothing new.
- Produces:
  - `sigbot.sig.models.Version = Tuple[int, float]` (sequence, engine time in epoch seconds).
  - `parse_instant(s: Any) -> Optional[float]`.
  - `parse_version(d: Any) -> Optional[Version]`.
  - `Book.as_of: Optional[Version] = None` (fourth field; three-argument construction still works).
  - `RealtimeToken(token: str, expires_at: Optional[float], supabase_url: str, anon_key: str)` with `from_json`; `token` and `anon_key` are hidden from `repr`.
  - `SigApi.realtime_token() -> RealtimeToken`: one write, retried on passing failures; a reply without a token raises `SigError(0, "BAD_JSON", ...)` that never quotes the reply's values.
  - `sigbot.sig.client.KEY_PROBLEMS: set[str]`, the same object as `sigbot.cli.KEY_PROBLEMS`.

- [ ] **Step 1: Add the dependency and install it**

In `pyproject.toml` replace:

```toml
dependencies = ["httpx>=0.27", "python-dotenv>=1.0"]
```

with:

```toml
dependencies = ["httpx>=0.27", "python-dotenv>=1.0", "websockets>=15,<18"]
```

Run: `.venv/Scripts/python -m pip install -q -e ".[dev]"` then `.venv/Scripts/python -c "import websockets; print(websockets.__version__)"`
Expected: a version from 15.0 to 17.x (17.2 on 2026-10-12).

- [ ] **Step 2: Write the failing tests**

Append to `tests/test_api.py`. Its imports gain `from datetime import datetime, timezone` at the top and, on the models line, `RealtimeToken, parse_instant, parse_version`:

```python
from datetime import datetime, timezone
```

```python
from sigbot.sig.models import Book, Level, Quote, RealtimeToken, _f, parse_instant, parse_version
```

```python
def test_a_book_carries_its_engine_version():
    b = Book.from_json({"exchangeId": 7, "asOf": {"sequence": 812, "at": "2026-10-14T21:00:01.250Z"},
                        "bids": [{"price": 0.42, "quantity": 5}], "asks": []})
    at = datetime(2026, 10, 14, 21, 0, 1, 250000, tzinfo=timezone.utc).timestamp()
    assert b.exchange_id == "7" and b.as_of == (812, at) and b.bids[0] == Level(0.42, 5)


def test_a_missing_or_malformed_version_is_none():
    assert Book.from_json({"exchangeId": "7", "bids": [], "asks": []}).as_of is None
    for bad in (None, {}, {"sequence": "812", "at": "2026-10-14T21:00:00Z"}, {"sequence": 812, "at": "soon"},
                {"sequence": True, "at": "2026-10-14T21:00:00Z"}, {"sequence": 812}):
        assert parse_version(bad) is None
    assert parse_instant("2026-10-14T21:00:00") == parse_instant("2026-10-14T21:00:00Z")  # no zone means UTC
    assert parse_instant(None) is None and parse_instant("") is None and parse_instant(5) is None


@respx.mock
def test_realtime_token():
    route = respx.post(f"{BASE}/realtime/token").mock(return_value=httpx.Response(200, json={
        "token": "secret-jwt", "expiresAt": "2026-10-14T21:00:00.000Z", "supabaseUrl": "https://rt.test",
        "anonKey": "anon-jwt", "channels": {"user": "user:p-1"}}))
    t = api().realtime_token()
    assert route.call_count == 1 and t.token == "secret-jwt" and t.anon_key == "anon-jwt"
    assert t.supabase_url == "https://rt.test" and t.expires_at == parse_instant("2026-10-14T21:00:00Z")
    assert "secret-jwt" not in repr(t) and "anon-jwt" not in repr(t)


@respx.mock
def test_a_token_reply_without_a_token_raises_without_quoting_it():
    respx.post(f"{BASE}/realtime/token").mock(return_value=httpx.Response(200, json={
        "token": "", "expiresAt": None, "supabaseUrl": "https://rt.test", "anonKey": "anon-jwt"}))
    with pytest.raises(SigError) as e:
        api().realtime_token()
    assert e.value.code == "BAD_JSON" and "anonKey" in str(e.value) and "anon-jwt" not in str(e.value)


@respx.mock
def test_a_passing_failure_of_the_token_request_is_retried():
    route = respx.post(f"{BASE}/realtime/token").mock(side_effect=[
        httpx.Response(503, json={"error": {"code": "SERVICE_UNAVAILABLE", "message": "busy"}}),
        httpx.Response(200, json={"token": "t", "expiresAt": None, "supabaseUrl": "https://rt.test",
                                  "anonKey": "a"})])
    assert api().realtime_token().token == "t" and route.call_count == 2  # a repeat only mints another token
```

Append to `tests/test_client.py`, adding `KEY_PROBLEMS` to its existing `from sigbot.sig.client import ...` line:

```python
def test_key_problems_are_shared_by_the_commands():
    from sigbot import cli
    assert cli.KEY_PROBLEMS is KEY_PROBLEMS and {"API_KEY_REVOKED", "INSUFFICIENT_SCOPES"} <= KEY_PROBLEMS
```

- [ ] **Step 3: Run them to make sure they fail**

Run: `.venv/Scripts/python -m pytest -q tests/test_api.py tests/test_client.py`
Expected: collection errors, `ImportError: cannot import name 'RealtimeToken'` and `cannot import name 'KEY_PROBLEMS'`.

- [ ] **Step 4: Implement**

In `src/sigbot/sig/models.py`, replace the imports:

```python
from dataclasses import dataclass
from datetime import datetime
```

with:

```python
from dataclasses import dataclass, field
from datetime import datetime, timezone
```

After the `_f` function, add:

```python
Version = Tuple[int, float]  # an engine book version: (sequence, engine clock in epoch seconds)


def parse_instant(s: Any) -> Optional[float]:
    """An ISO-8601 instant ("2026-10-14T21:00:00.000Z") as epoch seconds; no zone means UTC. None if it does not
    parse."""
    if not isinstance(s, str) or not s:
        return None
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None
    return (dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)).timestamp()


def parse_version(d: Any) -> Optional[Version]:
    """A book's `asOf` {sequence, at} as a comparable (sequence, at), or None when missing or malformed: a book
    without a version gives way to any versioned one."""
    if not isinstance(d, dict):
        return None
    seq, at = d.get("sequence"), parse_instant(d.get("at"))
    if isinstance(seq, bool) or not isinstance(seq, int) or at is None:
        return None
    return seq, at
```

Replace the `Book` class head and `from_json` return:

```python
@dataclass(frozen=True)
class Book:
    exchange_id: str
    bids: Tuple[Level, ...]  # YES bids, best (highest) first
    asks: Tuple[Level, ...]  # YES asks, best (lowest) first
```

with:

```python
@dataclass(frozen=True)
class Book:
    exchange_id: str
    bids: Tuple[Level, ...]  # YES bids, best (highest) first
    asks: Tuple[Level, ...]  # YES asks, best (lowest) first
    as_of: Optional[Version] = None  # engine version: realtime pushes and exchange order books carry one
```

and:

```python
        return cls(str(d["exchangeId"]), tuple(bids), tuple(asks))
```

with:

```python
        return cls(str(d["exchangeId"]), tuple(bids), tuple(asks), parse_version(d.get("asOf")))
```

After the `Tournament` class, add:

```python
@dataclass(frozen=True)
class RealtimeToken:
    """POST /realtime/token: `token` authorizes the private realtime channels for 3 hours; `supabase_url` and
    `anon_key` open the connection (each reply's values, never stored ones). Neither secret shows in a repr."""
    token: str = field(repr=False)
    expires_at: Optional[float]
    supabase_url: str
    anon_key: str = field(repr=False)

    @classmethod
    def from_json(cls, d: Any) -> "RealtimeToken":
        if not isinstance(d, dict) or not all(isinstance(d.get(k), str) and d[k]
                                              for k in ("token", "supabaseUrl", "anonKey")):
            raise ValueError("the reply lacks token, supabaseUrl or anonKey")
        return cls(d["token"], parse_instant(d.get("expiresAt")), d["supabaseUrl"], d["anonKey"])
```

In `src/sigbot/sig/api.py`, add `RealtimeToken` to the models import:

```python
from .models import (TICK, Book, Candle, HeldPosition, MarketInfo, OrderFills, OrderResult, Quote, RealtimeToken,
                     Tournament, _f, check_side)
```

and add this method after `balance`:

```python
    def realtime_token(self) -> RealtimeToken:
        """A token for the realtime feed (one write). Safe to repeat: a repeat only mints another token."""
        d = self.client.post("/realtime/token", {}, retry_safe=True)
        try:
            return RealtimeToken.from_json(d)
        except ValueError:
            has = sorted(d) if isinstance(d, dict) else type(d).__name__  # names only: the values are secrets
            raise SigError(0, "BAD_JSON",
                           f"realtime token reply lacks token, supabaseUrl or anonKey (has {has})") from None
```

In `src/sigbot/sig/client.py`, after the `SAFE_WITHOUT_KEY` line, add:

```python
# Answers only the owner can fix (a new key, the Terms): a restart would not help, so commands stop with exit 2
KEY_PROBLEMS = {"INSUFFICIENT_SCOPES", "INVALID_API_KEY", "API_KEY_REVOKED", "API_KEY_EXPIRED",
                "TERMS_NOT_ACKNOWLEDGED", "ACCOUNT_BANNED", "FORBIDDEN"}
```

In `src/sigbot/cli.py`, replace:

```python
from .sig.client import SigClient, SigError
```

with:

```python
from .sig.client import KEY_PROBLEMS, SigClient, SigError
```

and delete these three lines (the set now lives in `sig/client.py`):

```python
# answers to the live start-up's cancel-all that only the owner can fix (a restart would not): exit 2
KEY_PROBLEMS = {"INSUFFICIENT_SCOPES", "INVALID_API_KEY", "API_KEY_REVOKED", "API_KEY_EXPIRED",
                "TERMS_NOT_ACKNOWLEDGED", "ACCOUNT_BANNED", "FORBIDDEN"}
```

- [ ] **Step 5: Run the tests**

Run: `.venv/Scripts/python -m pytest -q tests/test_api.py tests/test_client.py`
Expected: all pass.

Run: `.venv/Scripts/python -m pytest -q`
Expected: all pass (374 before this plan, plus this task's 6).

- [ ] **Step 6: Commit**

```bash
git add pyproject.toml src/sigbot/sig/models.py src/sigbot/sig/api.py src/sigbot/sig/client.py src/sigbot/cli.py tests/test_api.py tests/test_client.py
git commit -F - <<'EOF'
feat: versioned books, the realtime token endpoint, websockets dependency
EOF
```

---

### Task 2: The wire protocol and the websocket transport

**Files:**
- Create: `src/sigbot/feed/__init__.py` (empty)
- Create: `src/sigbot/feed/protocol.py`
- Test: `tests/test_feed_protocol.py`

**Interfaces:**
- Consumes: the `websockets` library (Task 1).
- Produces (all in `sigbot.feed.protocol`):
  - `VSN = "1.0.0"`, `HEARTBEAT_TOPIC = "phoenix"`.
  - `ws_url(supabase_url: str, anon_key: str) -> str` (raises `ValueError` for a non-http(s) URL).
  - `channel_topic(channel: str) -> str` (`"realtime:" + channel`).
  - Frame builders returning JSON text: `join(topic, token, ref) -> str`, `heartbeat(ref) -> str`, `access_token(topic, token, ref, join_ref) -> str`.
  - `Msg(topic: str, event: str, payload: Any, ref: Optional[str])` and `parse(raw: Any) -> Optional[Msg]`.
  - `reply_status(msg) -> Tuple[Optional[str], str]` (status, reason).
  - `broadcast(msg) -> Optional[Tuple[str, Any]]` (event, payload).
  - `shape(value) -> str` (structure without content).
  - `describe(e) -> str` (type, HTTP status or close code; never the text).
  - `class Closed(Exception)`.
  - `class Conn(Protocol)` with `send(text: str) -> None`, `recv(timeout: float) -> Optional[str]` (None on timeout; raises `Closed`) and `close() -> None`.
  - `class WsConn` and `connect(url: str) -> WsConn` (raises `Closed`).

- [ ] **Step 1: Write the failing tests**

Create `tests/test_feed_protocol.py`:

```python
import json
import threading

import pytest
from websockets.sync.server import serve

from sigbot.feed import protocol


def test_ws_url_follows_supabase_js():
    assert protocol.ws_url("https://rt.example.com", "anon") == \
        "wss://rt.example.com/realtime/v1/websocket?apikey=anon&vsn=1.0.0"
    assert protocol.ws_url("http://localhost:54321/base/", "a b") == \
        "ws://localhost:54321/base/realtime/v1/websocket?apikey=a+b&vsn=1.0.0"
    with pytest.raises(ValueError):
        protocol.ws_url("rt.example.com", "anon")


def test_join_is_private_and_carries_the_token():
    d = json.loads(protocol.join("realtime:tournament:t-1:markets", "tok", "1"))
    assert d["topic"] == "realtime:tournament:t-1:markets" and d["event"] == "phx_join"
    assert d["ref"] == d["join_ref"] == "1"
    assert d["payload"]["access_token"] == "tok" and d["payload"]["config"]["private"] is True


def test_heartbeat_and_token_refresh_frames():
    hb = json.loads(protocol.heartbeat("7"))
    assert (hb["topic"], hb["event"], hb["payload"], hb["ref"]) == ("phoenix", "heartbeat", {}, "7")
    at = json.loads(protocol.access_token("realtime:x", "new", "8", "1"))
    assert at["event"] == "access_token" and at["payload"] == {"access_token": "new"} and at["join_ref"] == "1"


def test_parse_reads_both_serializer_forms_and_rejects_the_rest():
    m = protocol.parse('{"topic": "realtime:x", "event": "phx_reply", "payload": {"status": "ok"}, "ref": 3}')
    assert m == protocol.Msg("realtime:x", "phx_reply", {"status": "ok"}, "3")
    array_form = protocol.parse('["1", "2", "realtime:x", "broadcast", {}]')
    assert array_form == protocol.Msg("realtime:x", "broadcast", {}, "2")
    for bad in ("not json", "[1, 2]", '{"topic": 5, "event": "x"}', b"\xff", None):
        assert protocol.parse(bad) is None


def test_broadcasts_and_replies_unwrap():
    m = protocol.Msg("realtime:x", "broadcast",
                     {"type": "broadcast", "event": "markets_batch", "payload": {"markets": []}}, None)
    assert protocol.broadcast(m) == ("markets_batch", {"markets": []})
    assert protocol.broadcast(protocol.Msg("realtime:x", "presence_state", {}, None)) is None
    r = protocol.Msg("realtime:x", "phx_reply", {"status": "error", "response": {"reason": "Unauthorized: no"}}, "1")
    assert protocol.reply_status(r) == ("error", "Unauthorized: no")
    assert protocol.reply_status(protocol.Msg("realtime:x", "phx_reply", "junk", "1")) == (None, "")


def test_shape_shows_structure_not_content():
    s = protocol.shape({"token": "secret", "markets": [{"marketId": "9"}], "n": 3})
    assert s == "{token: str, markets: [1 x {marketId: str}], n: int}" and "secret" not in s


def test_errors_are_described_without_their_text():
    class E(Exception):
        pass
    e = E("wss://rt/realtime/v1/websocket?apikey=SECRET")
    assert protocol.describe(e) == "E"


def test_a_real_websocket_round_trip():
    seen = {}

    def handler(ws):
        seen["path"] = ws.request.path
        join = json.loads(ws.recv())
        ws.send(json.dumps({"topic": join["topic"], "event": "phx_reply", "ref": join["ref"],
                            "payload": {"status": "ok", "response": {}}}))
        ws.send(json.dumps({"topic": join["topic"], "event": "broadcast", "ref": None,
                            "payload": {"type": "broadcast", "event": "markets_batch",
                                        "payload": {"markets": []}}}))
        seen["heartbeat"] = json.loads(ws.recv())["event"]

    with serve(handler, "127.0.0.1", 0) as server:
        port = (getattr(server, "sock", None) or server.socket).getsockname()[1]  # `socket` became `sock` in 17.0
        threading.Thread(target=server.serve_forever, daemon=True).start()
        conn = protocol.connect(protocol.ws_url(f"http://127.0.0.1:{port}", "anon"))
        try:
            conn.send(protocol.join("realtime:t", "tok", "1"))
            assert protocol.reply_status(protocol.parse(conn.recv(5))) == ("ok", "")
            assert protocol.broadcast(protocol.parse(conn.recv(5)))[0] == "markets_batch"
            assert conn.recv(0.05) is None  # nothing more: a timeout, not an error
            conn.send(protocol.heartbeat("2"))
            with pytest.raises(protocol.Closed):  # the server's handler returns, closing the socket
                while True:
                    conn.recv(5)
        finally:
            conn.close()
    assert seen == {"path": "/realtime/v1/websocket?apikey=anon&vsn=1.0.0", "heartbeat": "heartbeat"}


def test_a_failed_connection_is_closed_without_the_url():
    with pytest.raises(protocol.Closed) as e:
        protocol.connect("ws://127.0.0.1:9/realtime/v1/websocket?apikey=SECRET&vsn=1.0.0")
    assert "SECRET" not in str(e.value) and str(e.value).startswith("could not connect")
```

- [ ] **Step 2: Run them to make sure they fail**

Run: `.venv/Scripts/python -m pytest -q tests/test_feed_protocol.py`
Expected: collection error, `ModuleNotFoundError: No module named 'sigbot.feed'`.

- [ ] **Step 3: Implement**

Create `src/sigbot/feed/__init__.py` as an empty file.

Create `src/sigbot/feed/protocol.py`:

```python
"""Supabase Realtime's wire protocol (Phoenix channels, JSON serializer vsn 1.0.0) over a websocket, as the API's
Realtime docs describe it (`POST /realtime/token`).

Sent: a private join that carries the realtime token, a heartbeat every 25 s, and a refreshed token on the joined
channel. Read: replies to those, and the channel's broadcasts. Neither the token nor the anon key (it rides in the
URL) is ever logged: errors are described by their kind, never by their text, which can quote the URL.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Optional, Protocol, Tuple
from urllib.parse import urlencode, urlsplit, urlunsplit

from websockets.sync.client import connect as _ws_connect

VSN = "1.0.0"
HEARTBEAT_TOPIC = "phoenix"
WS_SCHEMES = {"https": "wss", "http": "ws", "wss": "wss", "ws": "ws"}
MAX_MESSAGE = 4 * 1024 * 1024  # the server caps a message at 768 KiB


def ws_url(supabase_url: str, anon_key: str) -> str:
    """The realtime websocket of the server `POST /realtime/token` named (as supabase-js builds it)."""
    u = urlsplit(supabase_url.strip())
    scheme = WS_SCHEMES.get(u.scheme.lower())
    if scheme is None or not u.netloc:
        raise ValueError(f"the realtime server is not an http(s) URL: {u.scheme or '?'}://{u.netloc or '?'}")
    path = u.path.rstrip("/") + "/realtime/v1/websocket"
    return urlunsplit((scheme, u.netloc, path, urlencode({"apikey": anon_key, "vsn": VSN}), ""))


def channel_topic(channel: str) -> str:
    return f"realtime:{channel}"


def _frame(topic: str, event: str, payload: Any, ref: str, join_ref: Optional[str] = None) -> str:
    return json.dumps({"topic": topic, "event": event, "payload": payload, "ref": ref, "join_ref": join_ref})


def join(topic: str, token: str, ref: str) -> str:
    config = {"broadcast": {"ack": False, "self": False}, "presence": {"key": "", "enabled": False},
              "postgres_changes": [], "private": True}
    return _frame(topic, "phx_join", {"config": config, "access_token": token}, ref, ref)


def heartbeat(ref: str) -> str:
    return _frame(HEARTBEAT_TOPIC, "heartbeat", {}, ref)


def access_token(topic: str, token: str, ref: str, join_ref: str) -> str:
    return _frame(topic, "access_token", {"access_token": token}, ref, join_ref)


@dataclass(frozen=True)
class Msg:
    topic: str
    event: str
    payload: Any
    ref: Optional[str]


def parse(raw: Any) -> Optional[Msg]:
    """One frame, or None when it is not a Phoenix message (not JSON, or the wrong shape)."""
    try:
        d = json.loads(raw)
    except (TypeError, ValueError):
        return None
    if isinstance(d, list) and len(d) == 5:  # the vsn 2.0.0 array form: [join_ref, ref, topic, event, payload]
        d = {"ref": d[1], "topic": d[2], "event": d[3], "payload": d[4]}
    if not isinstance(d, dict) or not isinstance(d.get("topic"), str) or not isinstance(d.get("event"), str):
        return None
    ref = d.get("ref")
    return Msg(d["topic"], d["event"], d.get("payload"), None if ref is None else str(ref))


def reply_status(msg: Msg) -> Tuple[Optional[str], str]:
    """(status, reason) of a phx_reply."""
    p = msg.payload if isinstance(msg.payload, dict) else {}
    resp = p.get("response") if isinstance(p.get("response"), dict) else {}
    status = p.get("status")
    return (status if isinstance(status, str) else None), str(resp.get("reason") or "")[:200]


def broadcast(msg: Msg) -> Optional[Tuple[str, Any]]:
    """(event, payload) of a server broadcast, or None for any other message."""
    if msg.event != "broadcast" or not isinstance(msg.payload, dict):
        return None
    event = msg.payload.get("event")
    return (event, msg.payload.get("payload")) if isinstance(event, str) else None


def shape(value: Any, depth: int = 0) -> str:
    """A value's structure without its content (keys, types, list lengths): safe to log for an unexpected message."""
    if isinstance(value, dict):
        if depth >= 3:
            return "{...}"
        return "{" + ", ".join(f"{k}: {shape(v, depth + 1)}" for k, v in list(value.items())[:12]) + "}"
    if isinstance(value, list):
        return f"[{len(value)}" + (f" x {shape(value[0], depth + 1)}" if value and depth < 3 else "") + "]"
    return type(value).__name__


class Closed(Exception):
    """The connection could not be opened, or it closed or failed."""


class Conn(Protocol):
    def send(self, text: str) -> None: ...

    def recv(self, timeout: float) -> Optional[str]: ...  # None when nothing arrived in time; raises Closed

    def close(self) -> None: ...


def describe(e: BaseException) -> str:
    """An error's kind and its HTTP status or close code, never its text (it can quote the URL, and the key)."""
    out = type(e).__name__
    status = getattr(getattr(e, "response", None), "status_code", None)
    if status is not None:
        out += f" (HTTP {status})"
    rcvd = getattr(e, "rcvd", None)
    if rcvd is not None:
        out += f" (close {rcvd.code})"
    return out


class WsConn:
    """A `websockets` sync connection behind the Conn interface."""

    def __init__(self, ws: Any) -> None:
        self.ws = ws

    def send(self, text: str) -> None:
        try:
            self.ws.send(text)
        except Exception as e:  # ConnectionClosed, an OSError: the session is over either way
            raise Closed(describe(e)) from None

    def recv(self, timeout: float) -> Optional[str]:
        try:
            return self.ws.recv(timeout=timeout)
        except TimeoutError:
            return None
        except Exception as e:
            raise Closed(describe(e)) from None

    def close(self) -> None:
        try:
            self.ws.close()
        except Exception:  # noqa: BLE001 - closing a dead socket must not hide why it died
            pass


def connect(url: str) -> WsConn:
    try:
        return WsConn(_ws_connect(url, open_timeout=15, close_timeout=5, max_size=MAX_MESSAGE, proxy=None))
    except Exception as e:
        raise Closed("could not connect: " + describe(e)) from None
```

- [ ] **Step 4: Run the tests**

Run: `.venv/Scripts/python -m pytest -q tests/test_feed_protocol.py`
Expected: 9 passed. (The refused connection to port 9 can take ~2 s on Windows.)

Run: `.venv/Scripts/python -m pytest -q`
Expected: all pass.

- [ ] **Step 5: Commit**

```bash
git add src/sigbot/feed/__init__.py src/sigbot/feed/protocol.py tests/test_feed_protocol.py
git commit -F - <<'EOF'
feat: realtime wire protocol (Phoenix vsn 1.0.0) and websocket transport
EOF
```

---

### Task 3: The feed's books: revisions, versions, doubts

**Files:**
- Create: `src/sigbot/feed/state.py`
- Test: `tests/test_feed_state.py`

**Interfaces:**
- Consumes: `Book.from_json` with `as_of`, `Version`, `parse_instant`, `_f`, `MarketInfo`, `Quote` (Task 1).
- Produces (all in `sigbot.feed.state`):
  - `Top = Tuple[Optional[float], Optional[float], Optional[float], Optional[float]]` (bid, bid size, ask, ask size).
  - `top(book: Book) -> Top`.
  - Constants `SETTLE_S = 5.0` and `REST_CACHE_S = 2.0`.
  - `Held(top: Top, version: Optional[Version], received: float, source: str, book: Optional[Book] = None)`.
  - `Trade(id, sequence, exchange_id, market_id, price, quantity, executed_at)`.
  - `BatchResult` with fields `market_id, duplicate, gap, too_large, unordered, trades, changed, books, bad, settled` and properties `no_sequence`, `in_doubt`.
  - `CheckResult` with fields `asked, compared, agreed, differed: List[Tuple[str, Top, Tuple[Optional[float], Optional[float]]]], applied: List[str], missing`.
  - `FeedState` with:
    - `revisions: Dict[str, int]`, `books: Dict[str, Held]`, `stale: Dict[str, float]`, `exchanges: Dict[str, Tuple[str, ...]]`;
    - `set_markets(markets)`, `known() -> List[str]`, `fresh(exchange_id) -> bool`;
    - `mark_stale(exchange_ids, now)`, `mark_all_stale(now)`, `due(now, delay) -> List[str]`;
    - `on_batch(market_id: str, batch: Dict, now: float) -> BatchResult`;
    - `on_prices(asked: Sequence[str], quotes: Dict[str, Quote], requested_at: float, now: float) -> CheckResult`.

- [ ] **Step 1: Write the failing tests**

Create `tests/test_feed_state.py`:

```python
from sigbot.feed.state import REST_CACHE_S, SETTLE_S, FeedState
from sigbot.sig.api import iso
from sigbot.sig.models import MarketInfo, Quote

T0 = 1_792_000_000.0


def book(ex, bid, ask, seq, at=T0, qty=100):
    return {"exchangeId": int(ex), "asOf": None if seq is None else {"sequence": seq, "at": iso(at)},
            "nextExpiryAt": None, "bids": [] if bid is None else [{"price": bid, "quantity": qty}],
            "asks": [] if ask is None else [{"price": ask, "quantity": qty}]}


def batch(rev, prev, books=(), trades=(), **extra):
    return {"trades": list(trades), "books": list(books), "bookDirty": [], "marketSettled": [],
            "delivery": {"model": "best-effort-authoritative-resync", "revision": rev, "previousRevision": prev},
            **extra}


def trade(seq, ex="11", price=0.44):
    return {"id": None if seq is None else f"t{seq}", "sequence": seq, "exchangeId": ex, "marketId": "1",
            "price": price, "quantity": 10, "executedAt": iso(T0)}


def state():
    s = FeedState()
    s.set_markets([MarketInfo("1", "D", "open", ("11", "13"), None), MarketInfo("2", "R", "open", ("12",), None)])
    return s


def test_books_apply_by_version_newest_wins():
    s = state()
    r = s.on_batch("1", batch(1, 0, [book("11", 0.41, 0.44, 500)]), T0)
    assert r.changed == ["11"] and r.books == 1 and s.books["11"].top == (0.41, 100.0, 0.44, 100.0)
    assert s.books["11"].version[0] == 500 and s.books["11"].source == "push" and s.books["11"].book is not None
    r = s.on_batch("1", batch(2, 1, [book("11", 0.30, 0.50, 499)]), T0 + 1)  # an older version arriving late
    assert r.changed == [] and s.books["11"].top[0] == 0.41
    s.on_batch("1", batch(3, 2, [book("11", 0.42, 0.44, 501)]), T0 + 2)
    assert s.books["11"].top[0] == 0.42 and s.books["11"].received == T0 + 2


def test_a_duplicate_revision_still_applies_its_books_but_not_its_trades():
    s = state()
    s.on_batch("1", batch(5, 4, trades=[trade(1)]), T0)
    r = s.on_batch("1", batch(5, 4, [book("11", 0.41, 0.44, 600)], trades=[trade(1)]), T0 + 1)
    assert r.duplicate and r.trades == [] and r.changed == ["11"] and s.revisions["1"] == 5


def test_a_gap_puts_the_books_the_batch_did_not_carry_in_doubt():
    s = state()
    s.on_batch("1", batch(5, 4), T0)
    r = s.on_batch("1", batch(8, 7, [book("11", 0.41, 0.44, 700)]), T0 + 1)
    assert r.gap and r.in_doubt and s.revisions["1"] == 8 and s.stale == {"13": T0 + 1}  # 11 came whole
    assert not s.on_batch("1", batch(9, 8), T0 + 2).gap


def test_the_first_batch_of_a_market_cannot_show_a_gap():
    s = state()
    r = s.on_batch("2", batch(40, 39), T0)
    assert not r.gap and not r.in_doubt and s.revisions["2"] == 40 and s.stale == {}


def test_resync_required_in_compact_form():
    s = state()
    s.on_batch("1", batch(5, 4), T0)
    r = s.on_batch("1", {"resyncRequired": True, "delivery": {"revision": 6, "previousRevision": 5}}, T0 + 1)
    assert r.too_large and s.revisions["1"] == 6 and set(s.stale) == {"11", "13"}
    s.on_batch("1", {"resyncRequired": True, "delivery": {"revision": 4, "previousRevision": 3}}, T0 + 2)
    assert s.revisions["1"] == 6  # a revision never moves back


def test_a_trade_without_a_sequence_and_a_batch_without_a_revision_are_in_doubt():
    s = state()
    r = s.on_batch("1", batch(1, 0, trades=[trade(None)]), T0)
    assert r.no_sequence and r.trades[0].id is None and set(s.stale) == {"11", "13"}
    s2 = state()
    r = s2.on_batch("1", {"trades": [], "books": [], "delivery": {"revision": "7"}}, T0)
    assert r.unordered and "1" not in s2.revisions and set(s2.stale) == {"11", "13"}


def test_unparseable_items_are_counted_not_raised():
    s = state()
    r = s.on_batch("1", batch(1, 0, books=[{"exchangeId": 11, "bids": [{"price": "x"}]}, "junk"],
                              trades=["junk", {"price": 1}]), T0)
    assert r.bad == 4 and r.books == 0 and r.trades == [] and s.books == {}


def test_a_pushed_book_without_a_version_replaces_only_an_unversioned_one():
    s = state()
    s.on_batch("1", batch(1, 0, [book("11", 0.41, 0.44, None)]), T0)
    assert s.books["11"].version is None and s.books["11"].top[0] == 0.41
    s.on_batch("1", batch(2, 1, [book("11", 0.42, 0.44, 5)]), T0 + 1)
    s.on_batch("1", batch(3, 2, [book("11", 0.30, 0.44, None)]), T0 + 2)
    assert s.books["11"].top[0] == 0.42


def test_pushes_name_markets_the_catalog_did_not():
    s = state()
    s.on_batch("3", batch(1, 0, [book("31", 0.20, 0.25, 9)]), T0)
    assert s.exchanges["3"] == ("31",) and "31" in s.known()
    s.on_batch("3", batch(5, 4), T0 + 1)
    assert s.stale == {"31": T0 + 1}


def test_a_settled_market_puts_its_books_in_doubt():
    s = state()
    r = s.on_batch("2", batch(1, 0, marketSettled=[{"marketId": "2", "settledWith": "YES"}]), T0)
    assert r.settled == ["YES"] and s.stale == {"12": T0}


def test_rest_prices_fill_in_and_settle_doubts():
    s = state()
    s.mark_all_stale(T0)
    q = {"11": Quote("11", "1", 0.40, 0.45, None), "12": Quote("12", "2", 0.55, 0.60, None)}
    c = s.on_prices(["11", "12", "13"], q, T0 + REST_CACHE_S, T0 + 3)
    assert c.asked == 3 and c.applied == ["11", "12"] and c.missing == 1 and c.compared == 0 and s.stale == {}
    assert s.books["11"].top == (0.40, None, 0.45, None) and s.books["11"].source == "rest" and s.fresh("11")
    assert "13" not in s.books


def test_a_doubt_newer_than_the_rest_read_stays():
    s = state()
    s.mark_stale(["11"], T0 + 1)
    s.on_prices(["11"], {"11": Quote("11", "1", 0.40, 0.45, None)}, T0 + 2, T0 + 3)  # REST may predate the doubt
    assert "11" in s.stale and not s.fresh("11")


def test_the_check_compares_only_books_held_as_current():
    s = state()
    s.on_batch("1", batch(1, 0, [book("11", 0.41, 0.44, 500)]), T0)
    s.on_batch("2", batch(1, 0, [book("12", 0.55, 0.60, 900)]), T0)
    s.mark_stale(["12"], T0)
    q = {"11": Quote("11", "1", 0.40, 0.45, None), "12": Quote("12", "2", 0.50, 0.60, None)}
    c = s.on_prices(["11", "12"], q, T0 + SETTLE_S, T0 + 6)
    assert (c.compared, c.agreed) == (1, 0) and c.differed == [("11", (0.41, 100.0, 0.44, 100.0), (0.40, 0.45))]
    assert c.applied == ["11", "12"] and s.books["11"].version is None and s.stale == {}


def test_matching_prices_keep_the_pushed_book():
    s = state()
    s.on_batch("1", batch(1, 0, [book("11", 0.40, 0.45, 500)]), T0)
    c = s.on_prices(["11"], {"11": Quote("11", "1", 0.40, 0.45, None)}, T0 + SETTLE_S, T0 + 6)
    assert (c.compared, c.agreed, c.applied) == (1, 1, []) and s.books["11"].version[0] == 500


def test_a_book_pushed_during_the_rest_read_is_kept():
    s = state()
    s.on_batch("1", batch(1, 0, [book("11", 0.41, 0.44, 500)]), T0 + 10)
    c = s.on_prices(["11"], {"11": Quote("11", "1", 0.40, 0.45, None)}, T0 + 9, T0 + 11)
    assert c.compared == 0 and c.applied == [] and s.books["11"].top[0] == 0.41


def test_due_waits_for_the_rest_cache_and_orders_by_age():
    s = state()
    s.mark_stale(["13"], T0 + 2)
    s.mark_stale(["11"], T0)
    assert s.due(T0 + 4, 3.0) == ["11"] and s.due(T0 + 5, 3.0) == ["11", "13"]
```

- [ ] **Step 2: Run them to make sure they fail**

Run: `.venv/Scripts/python -m pytest -q tests/test_feed_state.py`
Expected: collection error, `ModuleNotFoundError: No module named 'sigbot.feed.state'`.

- [ ] **Step 3: Implement**

Create `src/sigbot/feed/state.py`:

```python
"""The realtime feed's view of the tournament's books (the API's Realtime docs, `POST /realtime/token`).

Each market's batches carry a revision. A revision at or below the last accepted one is a duplicate (its trades are
ignored); a `previousRevision` above it means batches were missed (a gap). A gap, a batch flagged `resyncRequired`
(too large to carry everything), a batch without a usable revision, a trade without a sequence, or a settlement
leaves the market's books that the batch did not carry in doubt ("stale"), until a newer book arrives or the REST
prices confirm them. Books apply by their engine version (`asOf`), newest wins, even from a duplicate batch; a book
held without a version gives way to any pushed one.

Only the feed's thread touches this object.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from ..sig.models import Book, MarketInfo, Quote, Version, _f, parse_instant

Top = Tuple[Optional[float], Optional[float], Optional[float], Optional[float]]  # bid, bid size, ask, ask size
SETTLE_S = 5.0  # a held book is compared with the REST prices only once it is at least this old
REST_CACHE_S = 2.0  # the REST prices can be this old (the API caches them)


def top(book: Book) -> Top:
    b = book.bids[0] if book.bids else None
    a = book.asks[0] if book.asks else None
    return (b.price if b else None, b.quantity if b else None, a.price if a else None, a.quantity if a else None)


def _prices(t: Top) -> Tuple[Optional[float], Optional[float]]:
    """A top's bid and ask, rounded off float noise, for comparing the feed with the REST prices."""
    return (None if t[0] is None else round(t[0], 4), None if t[2] is None else round(t[2], 4))


def _int(x: Any) -> Optional[int]:
    return x if isinstance(x, int) and not isinstance(x, bool) else None


@dataclass(frozen=True)
class Held:
    top: Top
    version: Optional[Version]  # None for a top read from the REST prices, which carry none
    received: float  # our clock when it arrived or was read
    source: str  # "push" or "rest"
    book: Optional[Book] = None  # the full depth, for pushed books


@dataclass(frozen=True)
class Trade:
    id: Optional[str]
    sequence: Optional[int]
    exchange_id: str
    market_id: str
    price: Optional[float]  # YES price
    quantity: Optional[float]
    executed_at: Optional[float]


@dataclass
class BatchResult:
    market_id: str
    duplicate: bool = False
    gap: bool = False
    too_large: bool = False  # resyncRequired
    unordered: bool = False  # no usable revision
    trades: List[Trade] = field(default_factory=list)
    changed: List[str] = field(default_factory=list)  # exchanges whose held book was replaced
    books: int = 0  # books the batch carried
    bad: int = 0  # books or trades that did not parse
    settled: List[str] = field(default_factory=list)  # settledWith of each marketSettled signal

    @property
    def no_sequence(self) -> bool:
        return any(t.sequence is None for t in self.trades)

    @property
    def in_doubt(self) -> bool:
        return self.gap or self.too_large or self.unordered or self.no_sequence or bool(self.settled)


@dataclass
class CheckResult:
    asked: int = 0
    compared: int = 0
    agreed: int = 0
    differed: List[Tuple[str, Top, Tuple[Optional[float], Optional[float]]]] = field(default_factory=list)
    applied: List[str] = field(default_factory=list)
    missing: int = 0


def _trade(d: Any, market_id: str) -> Optional[Trade]:
    if not isinstance(d, dict) or d.get("exchangeId") is None:
        return None
    return Trade(None if d.get("id") is None else str(d["id"]), _int(d.get("sequence")), str(d["exchangeId"]),
                 str(d.get("marketId") or market_id), _f(d.get("price")), _f(d.get("quantity")),
                 parse_instant(d.get("executedAt")))


class FeedState:
    def __init__(self) -> None:
        self.revisions: Dict[str, int] = {}  # last accepted revision per market
        self.books: Dict[str, Held] = {}  # per exchange
        self.stale: Dict[str, float] = {}  # exchange -> since when its book is in doubt
        self.exchanges: Dict[str, Tuple[str, ...]] = {}  # market -> its exchanges (catalog, then pushes)

    def set_markets(self, markets: Iterable[MarketInfo]) -> None:
        """The tournament's open markets (replacing the last list; pushes add to it)."""
        self.exchanges = {m.id: tuple(m.exchange_ids) for m in markets}

    def _note(self, market_id: str, exchange_id: str) -> None:
        if exchange_id not in self.exchanges.get(market_id, ()):
            self.exchanges[market_id] = self.exchanges.get(market_id, ()) + (exchange_id,)

    def known(self) -> List[str]:
        """Every exchange the feed knows of: the catalog's, then held and doubted ones."""
        out = dict.fromkeys(ex for exs in self.exchanges.values() for ex in exs)
        out.update(dict.fromkeys(self.books))
        out.update(dict.fromkeys(self.stale))
        return list(out)

    def fresh(self, exchange_id: str) -> bool:
        return exchange_id in self.books and exchange_id not in self.stale

    def mark_stale(self, exchange_ids: Iterable[str], now: float) -> None:
        for ex in exchange_ids:
            self.stale[ex] = now  # the latest doubt counts: a REST read must postdate it

    def mark_all_stale(self, now: float) -> None:
        """After a (re)subscription or a token refresh nothing held can be trusted until checked."""
        self.mark_stale(self.known(), now)

    def due(self, now: float, delay: float) -> List[str]:
        """Exchanges in doubt for at least `delay` (the REST prices have caught up with the doubt), oldest first."""
        return [ex for ex, since in sorted(self.stale.items(), key=lambda kv: kv[1]) if since <= now - delay]

    def _push(self, book: Book, now: float) -> bool:
        held = self.books.get(book.exchange_id)
        if held is not None and held.version is not None and (book.as_of is None or book.as_of <= held.version):
            return False
        self.books[book.exchange_id] = Held(top(book), book.as_of, now, "push", book)
        self.stale.pop(book.exchange_id, None)  # a pushed book is the whole current book
        return True

    def on_batch(self, market_id: str, batch: Dict[str, Any], now: float) -> BatchResult:
        r = BatchResult(market_id)
        carried = set()
        for d in batch.get("books") or []:
            try:
                book = Book.from_json(d)
            except (AttributeError, KeyError, TypeError, ValueError):
                r.bad += 1
                continue
            r.books += 1
            carried.add(book.exchange_id)
            self._note(market_id, book.exchange_id)
            if self._push(book, now):
                r.changed.append(book.exchange_id)
        delivery = batch.get("delivery") if isinstance(batch.get("delivery"), dict) else {}
        rev, prev = _int(delivery.get("revision")), _int(delivery.get("previousRevision"))
        last = self.revisions.get(market_id)
        if rev is None:
            r.unordered = True
        elif batch.get("resyncRequired"):
            r.too_large = True
            if last is None or rev > last:
                self.revisions[market_id] = rev
        elif last is not None and rev <= last:
            r.duplicate = True
            return r
        else:
            self.revisions[market_id] = rev
            r.gap = last is not None and (prev is None or prev > last)
        for d in batch.get("trades") or []:
            t = _trade(d, market_id)
            if t is None:
                r.bad += 1
                continue
            r.trades.append(t)
            self._note(t.market_id, t.exchange_id)
        for d in batch.get("marketSettled") or []:
            if isinstance(d, dict):
                r.settled.append(str(d.get("settledWith")))
        if r.in_doubt:
            self.mark_stale([ex for ex in self.exchanges.get(market_id, ()) if ex not in carried], now)
        return r

    def on_prices(self, asked: Sequence[str], quotes: Dict[str, Quote], requested_at: float,
                  now: float) -> CheckResult:
        """Compare the held books with REST prices read from `requested_at`, and take the REST price where the
        feed's is wrong or missing. A book pushed while the read was under way is newer than it: left alone."""
        c = CheckResult(asked=len(asked))
        for ex in asked:
            q = quotes.get(ex)
            if q is None:  # closed or settled: REST has nothing to say about it
                c.missing += 1
                self.books.pop(ex, None)
                self.stale.pop(ex, None)
                continue
            rest = _prices((q.bid, None, q.ask, None))
            held = self.books.get(ex)
            if held is not None and ex not in self.stale and held.received <= requested_at - SETTLE_S:
                c.compared += 1
                if _prices(held.top) == rest:
                    c.agreed += 1
                else:
                    c.differed.append((ex, held.top, rest))
            if held is None or held.received <= requested_at - REST_CACHE_S:
                if held is None or _prices(held.top) != rest:
                    self.books[ex] = Held((q.bid, None, q.ask, None), None, now, "rest")
                    c.applied.append(ex)
                if self.stale.get(ex, float("inf")) <= requested_at - REST_CACHE_S:
                    del self.stale[ex]
        return c
```

- [ ] **Step 4: Run the tests**

Run: `.venv/Scripts/python -m pytest -q tests/test_feed_state.py`
Expected: 16 passed.

Run: `.venv/Scripts/python -m pytest -q`
Expected: all pass.

- [ ] **Step 5: Commit**

```bash
git add src/sigbot/feed/state.py tests/test_feed_state.py
git commit -F - <<'EOF'
feat: feed state - per-market revisions, versioned books, doubts settled by REST prices
EOF
```

---

### Task 4: The recordings

**Files:**
- Create: `src/sigbot/feed/store.py`
- Test: `tests/test_feed_store.py`

**Interfaces:**
- Consumes: `Held`, `Top`, `Trade`, `CheckResult` (Task 3).
- Produces (all in `sigbot.feed.store`):
  - `MIN_FREE_BYTES = 2 * 1024 ** 3`.
  - `Minute(start, up_s, messages, bytes, max_bytes, batches, books, trades, gaps, too_large, duplicates)`, a mutable dataclass with numeric defaults 0.
  - `FeedStore(path, free_bytes: Optional[Callable[[], int]] = None)`.
  - `FeedStore` attributes: `.db` (sqlite3 connection), `.recording: bool`.
  - `FeedStore` methods:
    - `record(now, tops: Iterable[Tuple[str, Held]], trades: Iterable[Trade]) -> int` (rows written; a top is written only when it changed);
    - `event(ts, kind, detail="")`;
    - `minute(m: Minute)`;
    - `check(ts, c: CheckResult)`;
    - `prune(before) -> int`;
    - `check_disk() -> bool`.
  - Tables:
    - `feed_tops(recv, exchange_id, bid, bid_qty, ask, ask_qty, seq, engine_at, source)`;
    - `feed_trades(recv, trade_id, seq, exchange_id, market_id, price, qty, executed_at)`;
    - `feed_events(ts, kind, detail)`;
    - `feed_minutes(minute, up_s, messages, bytes, max_bytes, batches, books, trades, gaps, too_large, duplicates)`;
    - `feed_checks(ts, asked, compared, agreed, applied, missing)`.

- [ ] **Step 1: Write the failing tests**

Create `tests/test_feed_store.py`:

```python
from dataclasses import replace

from sigbot.feed.state import CheckResult, Held, Trade
from sigbot.feed.store import MIN_FREE_BYTES, FeedStore, Minute

T0 = 1_792_000_000.0
DAY = 86400.0
H = Held((0.41, 100.0, 0.44, 200.0), (500, T0), T0, "push")
TR = Trade("t1", 9, "11", "1", 0.44, 10.0, T0 - 1)


def store(tmp_path, free=10 ** 12):
    return FeedStore(tmp_path / "feed.db", free_bytes=lambda: free)


def test_tops_are_recorded_only_when_they_change(tmp_path):
    st = store(tmp_path)
    assert st.record(T0, [("11", H)], []) == 1
    assert st.record(T0 + 1, [("11", replace(H, version=(501, T0 + 1), received=T0 + 1))], []) == 0  # same top
    assert st.record(T0 + 2, [("11", replace(H, top=(0.42, 100.0, 0.44, 200.0), received=T0 + 2))], []) == 1
    assert st.record(T0 + 3, [("12", Held((0.55, None, 0.60, None), None, T0 + 3, "rest"))], []) == 1
    rows = st.db.execute("SELECT recv, exchange_id, bid, bid_qty, seq, engine_at, source FROM feed_tops").fetchall()
    assert rows == [(T0, "11", 0.41, 100.0, 500, T0, "push"), (T0 + 2, "11", 0.42, 100.0, 500, T0, "push"),
                    (T0 + 3, "12", 0.55, None, None, None, "rest")]


def test_trades_events_minutes_and_checks(tmp_path):
    st = store(tmp_path)
    assert st.record(T0, [], [TR]) == 1
    st.event(T0, "gap", "market 1")
    st.minute(Minute(T0, up_s=60.0, messages=3, bytes=900, max_bytes=500))
    st.check(T0, CheckResult(asked=2, compared=1, agreed=1, applied=["12"], missing=0))
    assert st.db.execute("SELECT recv, trade_id, seq, exchange_id, market_id, price, qty, executed_at "
                         "FROM feed_trades").fetchall() == [(T0, "t1", 9, "11", "1", 0.44, 10.0, T0 - 1)]
    assert st.db.execute("SELECT * FROM feed_events").fetchall() == [(T0, "gap", "market 1")]
    assert st.db.execute("SELECT minute, up_s, messages, max_bytes FROM feed_minutes").fetchall() == [
        (T0, 60.0, 3, 500)]
    assert st.db.execute("SELECT * FROM feed_checks").fetchall() == [(T0, 2, 1, 1, 1, 0)]


def test_old_rows_are_pruned(tmp_path):
    st = store(tmp_path)
    old = T0 - 15 * DAY
    for ts in (old, T0):
        st.record(ts, [(f"x{ts}", replace(H, received=ts))], [TR])
        st.event(ts, "subscribed")
        st.minute(Minute(ts, messages=1))
        st.check(ts, CheckResult(asked=1))
    assert st.prune(T0 - 14 * DAY) == 5
    for table in ("feed_tops", "feed_trades", "feed_events", "feed_minutes", "feed_checks"):
        assert st.db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 1


def test_recording_pauses_when_the_disk_is_nearly_full(tmp_path):
    free = [10 ** 12]
    st = FeedStore(tmp_path / "feed.db", free_bytes=lambda: free[0])
    free[0] = MIN_FREE_BYTES - 1
    assert st.check_disk() is False and st.record(T0, [("11", H)], [TR]) == 0
    st.event(T0, "disconnect", "x")  # events and counters go on
    assert st.db.execute("SELECT COUNT(*) FROM feed_events").fetchone()[0] == 1
    free[0] = 10 ** 12
    assert st.check_disk() is True and st.record(T0, [("11", H)], [TR]) == 2
```

- [ ] **Step 2: Run them to make sure they fail**

Run: `.venv/Scripts/python -m pytest -q tests/test_feed_store.py`
Expected: collection error, `ModuleNotFoundError: No module named 'sigbot.feed.store'`.

- [ ] **Step 3: Implement**

Create `src/sigbot/feed/store.py`:

```python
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
```

- [ ] **Step 4: Run the tests**

Run: `.venv/Scripts/python -m pytest -q tests/test_feed_store.py`
Expected: 4 passed.

Run: `.venv/Scripts/python -m pytest -q`
Expected: all pass.

- [ ] **Step 5: Commit**

```bash
git add src/sigbot/feed/store.py tests/test_feed_store.py
git commit -F - <<'EOF'
feat: feed recordings - top-of-book changes, trades, events, per-minute traffic, REST checks
EOF
```

---

### Task 5: Feed settings and the session client

**Files:**
- Modify: `src/sigbot/config.py` (feed settings and the shared-budget check)
- Create: `src/sigbot/feed/client.py`
- Test: `tests/test_config.py`, `tests/test_feed_client.py`

**Interfaces:**
- Consumes:
  - `SigApi.realtime_token`, `SigApi.tournament_id`, `SigApi.markets`, `SigApi.quotes`, `KEY_PROBLEMS` (Task 1);
  - the `protocol` module (Task 2);
  - `FeedState` (Task 3);
  - `FeedStore`, `Minute` (Task 4).
- Produces:
  - New `Settings` fields:
    - `feed_read_budget: int = 10`, `feed_write_budget: int = 2`;
    - `feed_db_path: Path = Path("data/feed.db")`, `feed_log_path: Path = Path("data/feed.log")`;
    - `feed_check_s: float = 120.0`, `feed_keep_days: float = 14.0`.

    Validation: all four numbers > 0, `read_budget + feed_read_budget <= 90`, and `write_budget + feed_write_budget <= 28`.
  - In `sigbot.feed.client`:
    - `class Worker` with `busy: Set[str]`, `submit(kind, job)` and `results() -> List[Tuple[str, Any, Optional[BaseException]]]`;
    - `class Disconnected(Exception)`, `class Refused(Exception)`;
    - `FeedClient(cfg, api, state, store, connect=protocol.connect, clock=time.time, worker=None, wait=...)`;
    - `FeedClient.run(stop: threading.Event) -> None`, which raises only a `SigError` whose code is in `KEY_PROBLEMS`.

- [ ] **Step 1: Write the failing tests**

Append to `tests/test_config.py`:

```python
def test_feed_settings_and_the_shared_budget():
    s = load_settings(BASE)
    assert (s.feed_read_budget, s.feed_write_budget, s.feed_check_s, s.feed_keep_days) == (10, 2, 120.0, 14.0)
    assert s.feed_db_path == Path("data/feed.db") and s.feed_log_path == Path("data/feed.log")
    with pytest.raises(ConfigError, match="FEED_READ_BUDGET"):
        load_settings({**BASE, "FEED_READ_BUDGET": "20"})  # 80 + 20 > 90
    with pytest.raises(ConfigError, match="FEED_WRITE_BUDGET"):
        load_settings({**BASE, "FEED_WRITE_BUDGET": "5"})  # 25 + 5 > 28
    assert load_settings({**BASE, "READ_BUDGET": "60", "FEED_READ_BUDGET": "30"}).feed_read_budget == 30
    for name in ("FEED_CHECK_S", "FEED_KEEP_DAYS", "FEED_READ_BUDGET"):
        with pytest.raises(ConfigError, match=name):
            load_settings({**BASE, name: "0"})
```

Create `tests/test_feed_client.py`:

```python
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
                "status": s.join_status, "response": {} if ok else {"reason": "Unauthorized: not a member"}}}))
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
```

- [ ] **Step 2: Run them to make sure they fail**

Run: `.venv/Scripts/python -m pytest -q tests/test_config.py tests/test_feed_client.py`
Expected: `test_feed_settings_and_the_shared_budget` fails with `AttributeError: 'Settings' object has no attribute 'feed_read_budget'`; `tests/test_feed_client.py` fails to collect with `ModuleNotFoundError: No module named 'sigbot.feed.client'`.

- [ ] **Step 3: Implement the settings**

In `src/sigbot/config.py`, replace:

```python
    read_budget: int = 80
    write_budget: int = 25
```

with:

```python
    read_budget: int = 80
    write_budget: int = 25
    # the realtime feed recorder (`sigbot feed`, its own service): its share of the account's budget, its files
    feed_read_budget: int = 10
    feed_write_budget: int = 2
    feed_db_path: Path = Path("data/feed.db")
    feed_log_path: Path = Path("data/feed.log")
    feed_check_s: float = 120.0  # compare the feed's books with the REST prices this often
    feed_keep_days: float = 14.0  # recordings older than this are deleted
```

Replace:

```python
                "live_order_expiry_s", "max_orders_per_tick", "arb_repair_s", "reconcile_s", "conv_stop_confirm_s")
```

with:

```python
                "live_order_expiry_s", "max_orders_per_tick", "arb_repair_s", "reconcile_s", "conv_stop_confirm_s",
                "feed_read_budget", "feed_write_budget", "feed_check_s", "feed_keep_days")
```

At the end of `_validate`, after the `READ_BUDGET must be <= 100` check, add:

```python
    if s.read_budget + s.feed_read_budget > 90 or s.write_budget + s.feed_write_budget > 28:
        raise ConfigError(f"READ_BUDGET + FEED_READ_BUDGET ({s.read_budget} + {s.feed_read_budget}) must stay within "
                          f"90 and WRITE_BUDGET + FEED_WRITE_BUDGET ({s.write_budget} + {s.feed_write_budget}) within "
                          "28: the bot and the feed share the account's 100 reads and 30 writes a minute with your "
                          "commands")
```

- [ ] **Step 4: Implement the client**

Create `src/sigbot/feed/client.py`:

```python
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
                        raise Refused(reason or f"join answered {status}")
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
```

- [ ] **Step 5: Run the tests**

Run: `.venv/Scripts/python -m pytest -q tests/test_config.py tests/test_feed_client.py`
Expected: all pass (14 in `test_feed_client.py`).

Run: `.venv/Scripts/python -m pytest -q`
Expected: all pass.

- [ ] **Step 6: Commit**

```bash
git add src/sigbot/config.py src/sigbot/feed/client.py tests/test_config.py tests/test_feed_client.py
git commit -F - <<'EOF'
feat: feed client - private markets subscription, heartbeats, token refresh, backoff, REST checks on a worker
EOF
```

---

### Task 6: `sigbot feed` and `sigbot feed-report`

**Files:**
- Create: `src/sigbot/feed/report.py`
- Modify: `src/sigbot/cli.py` (docstring, imports, `cmd_feed`, `cmd_feed_report`, `COMMANDS`)
- Test: `tests/test_feed_report.py`, `tests/test_cli.py`

**Interfaces:**
- Consumes: `FeedStore` and its tables (Task 4); `FeedClient`, `FeedState` and the feed settings (Tasks 3 and 5); `KEY_PROBLEMS` (Task 1).
- Produces:
  - `sigbot.feed.report.latency(store, since) -> Optional[Tuple[int, float, float, float]]`, returning (count, median, p95, max).
  - `sigbot.feed.report.text(store, now, size_bytes=0) -> str`, whose last line is `Ready for election night: YES` or `Ready for election night: NOT YET - <reasons>`.
  - Thresholds `READY_DAYS = 1.0`, `READY_UP = 0.99`, `READY_P95_S = 3.0`, `READY_AGREE = 0.98`.
  - `cli.cmd_feed(cfg) -> int`: 0 when stopped; 2 on a key problem.
  - `cli.cmd_feed_report(cfg) -> int`.

- [ ] **Step 1: Write the failing tests**

Create `tests/test_feed_report.py`:

```python
import pytest

from sigbot.feed import report
from sigbot.feed.store import FeedStore

T0 = 1_792_000_000.0


def seed(st, days=2.0, up=1.0, agree=(990, 1000), lat=(0.4, 0.6, 2.5)):
    """`days` of minutes (10 messages, 3 books, 1 trade each), three pushed book changes received `lat` seconds
    after their engine version, one REST check (agreed, compared), and two subscriptions with one drop between."""
    n = int(days * 1440)
    st.db.executemany("INSERT INTO feed_minutes VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                      [(T0 + i * 60, 60.0 * up, 10, 5000, 9000, 4, 3, 1, 0, 0, 0) for i in range(n)])
    end = T0 + n * 60
    tops = [(end - 100 + i, "11", 0.4, 1, 0.45, 1, i, end - 100 + i - x, "push") for i, x in enumerate(lat)]
    st.db.executemany("INSERT INTO feed_tops VALUES (?,?,?,?,?,?,?,?,?)", tops)
    st.db.execute("INSERT INTO feed_checks VALUES (?,?,?,?,?,?)", (end, 240, agree[1], agree[0], 3, 0))
    st.event(T0, "subscribed")
    st.event(T0 + 3600, "disconnect", "heartbeat not answered")
    st.event(T0 + 3601, "subscribed")
    return end


def test_nothing_recorded_yet(tmp_path):
    assert report.text(FeedStore(tmp_path / "feed.db"), T0).startswith("No feed recorded yet")


def test_a_healthy_feed_is_ready(tmp_path):
    st = FeedStore(tmp_path / "feed.db")
    end = seed(st)
    out = report.text(st, end + 30, 12_300_000)
    assert "(2.0 days)" in out and "Subscribed 100.0% of that time: 2 subscriptions, 1 dropped" in out
    assert "10.0 messages a minute (busiest minute 10, largest message 9 KB); 3.0 books and 1.0 trades" in out
    assert "median 0.60 s, 95% 2.50 s, max 2.50 s over 3 book changes" in out
    assert "99.0% of 1,000 comparisons" in out and "feed.db 12.3 MB" in out
    assert out.splitlines()[-1] == "Ready for election night: YES"


def test_a_weak_feed_is_not_ready_and_says_why(tmp_path):
    st = FeedStore(tmp_path / "feed.db")
    end = seed(st, days=0.5, up=0.9, agree=(900, 1000), lat=(1.0, 4.0, 5.0))
    last = report.text(st, end + 30).splitlines()[-1]
    assert last.startswith("Ready for election night: NOT YET - 0.5 days recorded (need 1)")
    assert "subscribed 90.0% of the time (need 99%)" in last and "95% latency 5.00 s (need <= 3 s)" in last
    assert "agreement 90.0% (need 98%)" in last


def test_clock_skew_can_make_latency_negative(tmp_path):
    st = FeedStore(tmp_path / "feed.db")
    end = seed(st, lat=(-0.5, -0.2, 0.1))
    n, median, p95, top = report.latency(st, end - 3600)
    assert n == 3 and median == pytest.approx(-0.2) and p95 == pytest.approx(0.1) == top
    assert "median -0.20 s, 95% 0.10 s" in report.text(st, end)
```

Append to `tests/test_cli.py`, adding `SigError` to its existing `from sigbot.sig.client import SigClient` line (`from sigbot.sig.client import SigClient, SigError`) and adding `from sigbot.feed.store import FeedStore` to the imports:

```python
def test_feed_report_without_recordings(tmp_path, capsys):
    c = cfg(tmp_path, feed_db_path=tmp_path / "feed.db")
    assert cli.cmd_feed_report(c) == 0 and "No feed recorded yet" in capsys.readouterr().out
    assert not (tmp_path / "feed.db").exists()  # the report never creates the database


def test_feed_report_reads_the_recordings(tmp_path, capsys):
    c = cfg(tmp_path, feed_db_path=tmp_path / "feed.db")
    st = FeedStore(c.feed_db_path)
    st.db.execute("INSERT INTO feed_minutes VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                  (1.8e9, 60.0, 5, 10, 10, 1, 1, 0, 0, 0, 0))
    st.db.commit()
    assert cli.cmd_feed_report(c) == 0
    assert "Ready for election night: NOT YET" in capsys.readouterr().out


def test_feed_runs_on_its_own_budget_and_stops_for_a_key_problem(tmp_path, monkeypatch, capsys):
    seen = {}

    class FakeFeed:
        def __init__(self, cfg, api, state, store, **kw):
            seen["api"] = api

        def run(self, stop):
            raise SigError(401, "API_KEY_REVOKED", "revoked")

    monkeypatch.setattr(cli, "FeedClient", FakeFeed)
    monkeypatch.setattr(cli, "setup_logging", lambda path: None)
    c = cfg(tmp_path, feed_db_path=tmp_path / "feed.db")
    assert cli.cmd_feed(c) == 2  # the owner must act: systemd does not restart it
    assert "API_KEY_REVOKED" in capsys.readouterr().out
    client = seen["api"].client
    assert round(client.reads.rate * 60) == c.feed_read_budget == 10 and round(client.writes.rate * 60) == 2
```

- [ ] **Step 2: Run them to make sure they fail**

Run: `.venv/Scripts/python -m pytest -q tests/test_feed_report.py tests/test_cli.py`
Expected: `ModuleNotFoundError: No module named 'sigbot.feed.report'`; the cli tests fail with `AttributeError: module 'sigbot.cli' has no attribute 'cmd_feed_report'`.

- [ ] **Step 3: Implement the report**

Create `src/sigbot/feed/report.py`:

```python
"""`sigbot feed-report`: what the realtime feed recorder has seen (data/feed.db) and whether it is ready to carry
election night (Plan 3). It reads only the recordings: no API call."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import List, Optional, Tuple

from .store import FeedStore

DAY = 86400.0
READY_DAYS = 1.0
READY_UP = 0.99
READY_P95_S = 3.0
READY_AGREE = 0.98
PUSHED = "FROM feed_tops WHERE source = 'push' AND engine_at IS NOT NULL AND recv >= ?"


def _utc(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


def latency(store: FeedStore, since: float) -> Optional[Tuple[int, float, float, float]]:
    """(book changes, median, 95th percentile, max) of receipt time minus the engine's book version time since
    `since`. Our clock and the engine's can differ a little, so a value can even be negative."""
    n = store.db.execute(f"SELECT COUNT(*) {PUSHED}", (since,)).fetchone()[0]
    if not n:
        return None

    def at(q: float) -> float:
        return store.db.execute(f"SELECT recv - engine_at AS l {PUSHED} ORDER BY l LIMIT 1 OFFSET ?",
                                (since, min(n - 1, int(q * n)))).fetchone()[0]

    return n, at(0.5), at(0.95), at(1.0)


def text(store: FeedStore, now: float, size_bytes: int = 0) -> str:
    db = store.db
    first, last, up, msgs, peak, biggest, books, trades, gaps, too_large = db.execute(
        "SELECT MIN(minute), MAX(minute), SUM(up_s), SUM(messages), MAX(messages), MAX(max_bytes), SUM(books), "
        "SUM(trades), SUM(gaps), SUM(too_large) FROM feed_minutes").fetchone()
    if first is None:
        return "No feed recorded yet: is the sigbot-feed service running? (systemctl status sigbot-feed)"
    span = last + 60 - first
    minutes, days, uptime = span / 60, span / DAY, (up or 0.0) / span
    kinds = dict(db.execute("SELECT kind, COUNT(*) FROM feed_events GROUP BY kind").fetchall())
    refreshed = db.execute("SELECT COUNT(*) FROM feed_events WHERE kind = 'token' AND detail = 'refreshed'"
                           ).fetchone()[0]
    compared, agreed = db.execute("SELECT COALESCE(SUM(compared), 0), COALESCE(SUM(agreed), 0) FROM feed_checks"
                                  ).fetchone()
    tops = db.execute("SELECT COUNT(*) FROM feed_tops").fetchone()[0]
    n_trades = db.execute("SELECT COUNT(*) FROM feed_trades").fetchone()[0]
    lat = latency(store, now - DAY)
    lines = [
        f"Feed recorded from {_utc(first)} to {_utc(last + 60)} ({days:.1f} days)",
        f"Subscribed {uptime:.1%} of that time: {kinds.get('subscribed', 0)} subscriptions, "
        f"{kinds.get('disconnect', 0) + kinds.get('error', 0)} dropped, {kinds.get('refused', 0)} refused joins, "
        f"{refreshed} token refreshes",
        f"Traffic: {msgs / minutes:.1f} messages a minute (busiest minute {peak}, largest message "
        f"{biggest / 1024:.0f} KB); {books / minutes:.1f} books and {trades / minutes:.1f} trades a minute",
        f"Revision gaps: {gaps}; batches too large to carry everything: {too_large}; trades without a sequence: "
        f"{kinds.get('no-sequence', 0)}; unexpected messages: {kinds.get('unknown', 0) + kinds.get('bad-message', 0)}",
        "Latency, book version to receipt (last 24 h): " + (
            "no pushed book changes" if lat is None else
            f"median {lat[1]:.2f} s, 95% {lat[2]:.2f} s, max {lat[3]:.2f} s over {lat[0]:,} book changes"),
        "Agreement with the REST prices (books the feed held as current for 5 s or more): " + (
            "no comparisons yet" if not compared else f"{agreed / compared:.1%} of {compared:,} comparisons"),
        f"Recorded: {tops:,} top-of-book changes, {n_trades:,} trades; feed.db {size_bytes / 1e6:.1f} MB",
    ]
    fails: List[str] = []
    if days < READY_DAYS:
        fails.append(f"{days:.1f} days recorded (need {READY_DAYS:.0f})")
    if uptime < READY_UP:
        fails.append(f"subscribed {uptime:.1%} of the time (need {READY_UP:.0%})")
    if lat is None or lat[2] > READY_P95_S:
        fails.append("95% latency " + ("unknown" if lat is None else f"{lat[2]:.2f} s")
                     + f" (need <= {READY_P95_S:.0f} s)")
    if not compared or agreed / compared < READY_AGREE:
        fails.append("agreement " + ("unknown" if not compared else f"{agreed / compared:.1%}")
                     + f" (need {READY_AGREE:.0%})")
    lines.append("Ready for election night: " + ("YES" if not fails else "NOT YET - " + "; ".join(fails)))
    return "\n".join(lines)
```

- [ ] **Step 4: Implement the commands**

In `src/sigbot/cli.py`, add to the module docstring after the `sigbot history` line:

```
  sigbot feed         the realtime feed recorder (Plan 2b; its own service on the server): records the books and
                      trades the feed pushes, checked against the REST prices, in data/feed.db. It never trades
  sigbot feed-report  what the feed has recorded, and whether it is ready for election night
```

Add to the imports (after `from .engine import Engine`):

```python
from .feed import report as feed_report
from .feed.client import FeedClient
from .feed.state import FeedState
from .feed.store import FeedStore
```

Before `COMMANDS`, add:

```python
def cmd_feed(cfg: Settings) -> int:
    """The realtime feed recorder: its own process, budget, database and log; it never trades."""
    setup_logging(cfg.feed_log_path)
    logging.getLogger("websockets").setLevel(logging.WARNING)
    api = SigApi(SigClient(cfg.sig_api_key, cfg.sig_base_url, cfg.feed_read_budget, cfg.feed_write_budget),
                 cfg.tournament_slug)
    feed = FeedClient(cfg, api, FeedState(), FeedStore(cfg.feed_db_path))
    stop = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    try:
        feed.run(stop)
    except KeyboardInterrupt:
        stop.set()
    except SigError as e:
        if e.code not in KEY_PROBLEMS:
            raise
        print(f"sigbot feed stopped: {e.code}: {e.message}. It needs a valid API key (the read scope is enough): fix "
              ".env, then systemctl restart sigbot sigbot-feed.")
        return 2
    return 0


def cmd_feed_report(cfg: Settings) -> int:
    path = cfg.feed_db_path
    if not path.exists():
        print("No feed recorded yet: the sigbot-feed service writes data/feed.db once it runs "
              "(systemctl status sigbot-feed).")
        return 0
    size = sum(p.stat().st_size for p in (path, Path(f"{path}-wal")) if p.exists())
    print(feed_report.text(FeedStore(path), time.time(), size))
    return 0
```

Replace:

```python
COMMANDS = {"check": cmd_check, "map": cmd_map, "verify-map": cmd_verify, "run": cmd_run, "gate": cmd_gate,
            "report": cmd_report, "analyze": cmd_analyze, "history": cmd_history}
```

with:

```python
COMMANDS = {"check": cmd_check, "map": cmd_map, "verify-map": cmd_verify, "run": cmd_run, "gate": cmd_gate,
            "report": cmd_report, "analyze": cmd_analyze, "history": cmd_history, "feed": cmd_feed,
            "feed-report": cmd_feed_report}
```

- [ ] **Step 5: Run the tests**

Run: `.venv/Scripts/python -m pytest -q tests/test_feed_report.py tests/test_cli.py`
Expected: all pass.

Run: `.venv/Scripts/python -m pytest -q`
Expected: all pass.

Run: `.venv/Scripts/sigbot --help`
Expected: the usage line lists `feed` and `feed-report` among the commands, and the description shows both.

- [ ] **Step 6: Commit**

```bash
git add src/sigbot/feed/report.py src/sigbot/cli.py tests/test_feed_report.py tests/test_cli.py
git commit -F - <<'EOF'
feat: sigbot feed (the recorder) and sigbot feed-report (evidence and readiness for election night)
EOF
```

---

### Task 7: The feed service, the install, and the docs

**Files:**
- Create: `deploy/sigbot-feed.service`
- Modify: `deploy/install.sh` (both services)
- Modify: `README.md`, `.env.example`, `docs/superpowers/specs/2026-10-09-sigbot-design.md`
- Test: `tests/test_deploy.py`

**Interfaces:**
- Consumes: `sigbot feed` and `sigbot feed-report` (Task 6); the feed settings (Task 5).
- Produces: the `sigbot-feed` systemd unit; an install that stops, updates and restarts both services, each keeping its disabled state.

- [ ] **Step 1: Write the failing test**

Create `tests/test_deploy.py`:

```python
from pathlib import Path

DEPLOY = Path(__file__).resolve().parents[1] / "deploy"


def test_the_feed_service_is_hardened_like_the_bot():
    bot = (DEPLOY / "sigbot.service").read_text()
    feed = (DEPLOY / "sigbot-feed.service").read_text()
    for line in ("User=sigbot", "WorkingDirectory=/opt/sigbot", "Restart=always", "RestartPreventExitStatus=2",
                 "NoNewPrivileges=true", "ProtectSystem=strict", "ProtectHome=true",
                 "ReadWritePaths=/opt/sigbot/data", "UMask=0077"):
        assert line in bot and line in feed
    assert "ExecStart=/opt/sigbot/.venv/bin/sigbot feed\n" in feed and "MemoryMax=300M" in feed


def test_the_install_handles_both_services():
    script = (DEPLOY / "install.sh").read_text()
    assert 'UNITS="sigbot sigbot-feed"' in script and "deploy/sigbot-feed.service" in script
```

- [ ] **Step 2: Run it to make sure it fails**

Run: `.venv/Scripts/python -m pytest -q tests/test_deploy.py`
Expected: FAIL: `FileNotFoundError` for `sigbot-feed.service`, and the install assertion.

- [ ] **Step 3: Write the unit and the install**

Create `deploy/sigbot-feed.service`:

```ini
[Unit]
Description=sigbot feed - realtime feed recorder (never trades)
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=sigbot
WorkingDirectory=/opt/sigbot
ExecStart=/opt/sigbot/.venv/bin/sigbot feed
Restart=always
RestartSec=30
# Exit code 2 is a key problem or a configuration error: restarting cannot fix it, so stay stopped
RestartPreventExitStatus=2
Environment=PYTHONUNBUFFERED=1
# A recorder must never starve the trader on a small server
MemoryMax=300M
# The process holds an API key: no new privileges, read-only system, writes only under data/, private files
NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=strict
ProtectHome=true
ReadWritePaths=/opt/sigbot/data
UMask=0077

[Install]
WantedBy=multi-user.target
```

Replace the whole of `deploy/install.sh` with:

```bash
#!/usr/bin/env bash
# Install or update sigbot on a fresh Ubuntu 24.04 server. Run as root from the unpacked folder:
#   tar xzf sigbot.tgz -C /root/sigbot-src && cd /root/sigbot-src && bash deploy/install.sh
# Two services: sigbot (the trader) and sigbot-feed (the realtime feed recorder; it never trades).
set -euo pipefail
umask 022

# This copies the current folder to /opt/sigbot as root: make sure it is the unpacked project.
cd "$(dirname "$0")/.."
if [ ! -f pyproject.toml ] || [ ! -f deploy/sigbot.service ] || [ ! -f deploy/sigbot-feed.service ]; then
  echo "Run this from the unpacked sigbot folder: bash deploy/install.sh" >&2
  exit 1
fi

export DEBIAN_FRONTEND=noninteractive  # a fresh VM may still be running its first updates: wait for the lock
apt-get -o DPkg::Lock::Timeout=300 update -q
apt-get -o DPkg::Lock::Timeout=300 install -y -q python3-venv rsync
timedatectl set-timezone UTC

# An update must not start a service its owner disabled: remember each one's state before touching anything.
UNITS="sigbot sigbot-feed"
declare -A installed enabled
for unit in $UNITS; do
  installed[$unit]=0
  [ -f "/etc/systemd/system/$unit.service" ] && installed[$unit]=1
  enabled[$unit]=0
  systemctl is-enabled --quiet "$unit" 2>/dev/null && enabled[$unit]=1
  systemctl stop "$unit" 2>/dev/null || true  # never replace the code under a running process
done

id sigbot >/dev/null 2>&1 || useradd --system --home-dir /opt/sigbot --shell /usr/sbin/nologin sigbot
mkdir -p /opt/sigbot/data
# Copy the code; never overwrite the server's .env or data/ (databases, mapping, KILL file).
rsync -a --delete --exclude .env --exclude data --exclude .venv --exclude .git ./ /opt/sigbot/
python3 -m venv /opt/sigbot/.venv
/opt/sigbot/.venv/bin/pip install -q --upgrade pip
/opt/sigbot/.venv/bin/pip install -q /opt/sigbot
# The code and the venv stay root's and read-only to others; the bot account owns only its data and settings.
chown -R root:root /opt/sigbot
find /opt/sigbot \( -path /opt/sigbot/data -o -path /opt/sigbot/.env \) -prune -o -exec chmod go-w,a+rX {} +
chown -R sigbot:sigbot /opt/sigbot/data
chmod 700 /opt/sigbot/data
if [ -f /opt/sigbot/.env ]; then chown sigbot:sigbot /opt/sigbot/.env && chmod 600 /opt/sigbot/.env; fi

cp deploy/sigbot.service deploy/sigbot-feed.service /etc/systemd/system/
systemctl daemon-reload
for unit in $UNITS; do
  if [ "${installed[$unit]}" = 1 ] && [ "${enabled[$unit]}" = 0 ]; then
    echo "$unit is disabled: code updated, left stopped. Start it with: systemctl enable --now $unit"
    continue
  fi
  systemctl enable "$unit"
  needs="/opt/sigbot/.env"
  [ "$unit" = sigbot ] && needs="$needs /opt/sigbot/data/mapping.csv"
  ready=1
  for f in $needs; do [ -f "$f" ] || ready=0; done
  if [ "$ready" = 1 ]; then
    systemctl restart "$unit"
    echo "$unit (re)started. Logs: journalctl -u $unit -f"
  else
    echo "$unit installed, not started yet: it needs $needs"
  fi
done
if [ ! -f /opt/sigbot/.env ] || [ ! -f /opt/sigbot/data/mapping.csv ]; then
  echo "Next: create /opt/sigbot/.env, run 'sudo -u sigbot /opt/sigbot/.venv/bin/sigbot map'"
  echo "from /opt/sigbot, then: systemctl start sigbot sigbot-feed"
fi
```

- [ ] **Step 4: Run the tests and check the script's syntax**

Run: `.venv/Scripts/python -m pytest -q tests/test_deploy.py`
Expected: 2 passed.

Run: `bash -n deploy/install.sh`
Expected: no output, exit code 0.

- [ ] **Step 5: Update the docs**

In `README.md`, make these changes.

1. In the command list, after the `history` line, add:

```
.venv/Scripts/sigbot feed         # the realtime feed recorder (Ctrl+C to stop; on a server it is its own service)
.venv/Scripts/sigbot feed-report  # what the feed has recorded, and whether it is ready for election night
```

2. In step 6 of "Run it 24/7 on a server", replace:

```
   systemctl start sigbot && journalctl -u sigbot -f
```

with:

```
   systemctl start sigbot sigbot-feed && journalctl -u sigbot -f
```

3. In step 7, replace:

```
7. Updating later: repeat steps 2–3. The install stops the bot, replaces the code and starts it again; a bot you
   disabled (`systemctl disable sigbot`) stays stopped. Your `.env` and `data/` (database, mapping, KILL file) are
   never overwritten. If the install stops with an error, the bot stays stopped: fix the cause and run it again
   (or `systemctl start sigbot`).
```

with:

```
7. Updating later: repeat steps 2–3. The install stops both services (the bot and the feed recorder, see
   [Realtime feed](#realtime-feed-recording-only)), replaces the code and starts them again; a service you disabled
   (`systemctl disable sigbot`) stays stopped. Your `.env` and `data/` (databases, mapping, KILL file) are never
   overwritten. If the install stops with an error, both stay stopped: fix the cause and run it again (or
   `systemctl start sigbot sigbot-feed`).
```

4. In "Day to day on the server", after the `gate` line of the code block, add:

```
systemctl status sigbot-feed --no-pager    # the feed recorder running?
cd /opt/sigbot && sudo -u sigbot .venv/bin/sigbot feed-report
```

5. In "Go live" step 2, replace:

```
   `/opt/sigbot/.env` replace `SIG_API_KEY` with it and set `STAGE=live10`, then `systemctl restart sigbot`.
```

with:

```
   `/opt/sigbot/.env` replace `SIG_API_KEY` with it and set `STAGE=live10`, then
   `systemctl restart sigbot sigbot-feed` (both read the key).
```

6. Before `## Telegram (alerts + remote control)`, add:

```markdown
## Realtime feed (recording only)

A second service, `sigbot-feed`, keeps the tournament's realtime feed open. The feed carries every market's book,
pushed within about a second of each change. The service checks it against the REST prices every 2 minutes and
records what it sees in `data/feed.db`. It never trades, and the bot does not use it yet: it is the groundwork for
election night, when polling every 15 seconds is too slow. `sigbot feed-report` shows how reliable and fast the
feed has been, and whether it is ready for election night.

- It has its own share of the account's API budget: 10 reads and 2 writes a minute (`FEED_READ_BUDGET`,
  `FEED_WRITE_BUDGET`). With the bot's they may not exceed 90 and 28. Its token costs one write every ~3 hours.
- Both services read the same `.env`. After changing it (a new key), restart both:
  `systemctl restart sigbot sigbot-feed`. A key the feed cannot use stops it (exit code 2) until then.
- Recordings older than 14 days are deleted (`FEED_KEEP_DAYS`). With less than 2 GB free on the disk it stops
  recording books and trades.
- To do without it: `systemctl disable --now sigbot-feed`. The bot runs the same without it.
```

In `.env.example`, after the `# CONV_STOP_CONFIRM_S=120 ...` line, add:

```
# Realtime feed recorder (the sigbot-feed service):
# FEED_READ_BUDGET=10        # its reads a minute (with READ_BUDGET at most 90)
# FEED_WRITE_BUDGET=2        # its writes a minute (with WRITE_BUDGET at most 28): a token every ~3 hours
# FEED_CHECK_S=120           # compare the feed's books with the REST prices this often
# FEED_KEEP_DAYS=14          # delete recordings older than this
```

In `docs/superpowers/specs/2026-10-09-sigbot-design.md`, replace:

```
- Realtime: `POST /realtime/token` opens Supabase private channels; `tournament:{id}:markets` pushes every changed
  book in one-second batches, and open connections do not count against the read budget. The feed has no replay:
  REST reconciliation is required after every gap or reconnect.
```

with:

```
- Realtime: `POST /realtime/token` (one write) returns a 3-hour token plus the server URL and anon key for Supabase
  private channels; `tournament:{id}:markets` pushes, in one-second batches, the full versioned book (`asOf`) of
  every exchange that changed, and open connections do not count against the read budget. The feed has no replay:
  per-market revisions reveal gaps, and REST reconciliation is required after every gap or reconnect and
  periodically. Plan 2b records it (`sigbot feed`, `data/feed.db`).
```

and replace:

```
| 3. Election night | §3.3 on the realtime feed; rehearsal on recorded data | Oct 19–28 |
```

with:

```
| 2b. Realtime feed | `sigbot feed` as its own service: the private markets topic, revision gaps, versioned books, REST checks, recordings and `feed-report` (recording only; the bot does not use it yet) | Oct 13–18, beside live10 |
| 3. Election night | §3.3 on the realtime feed (2b's client inside the bot); rehearsal on 2b's recordings | Oct 19–28 |
```

- [ ] **Step 6: Run the whole suite**

Run: `.venv/Scripts/python -m pytest -q`
Expected: all pass.

- [ ] **Step 7: Commit**

```bash
git add deploy/sigbot-feed.service deploy/install.sh tests/test_deploy.py README.md .env.example docs/superpowers/specs/2026-10-09-sigbot-design.md
git commit -F - <<'EOF'
feat: sigbot-feed service; the install updates both services; docs for the feed recorder
EOF
```

---

## After the merge (owner, with step-by-step help)

1. Pack, copy and install as for any update (README step 7). The install's output ends with `sigbot (re)started` and `sigbot-feed (re)started`.
2. On the server, `journalctl -u sigbot-feed -n 30 --no-pager` should show `feed subscribed` within a few seconds. Paste it if it shows `refused`, `disconnect` or `unexpected` lines instead. That would mean the server differs from the docs (Ruling 2), and the fix is small.
3. After an hour, and daily after that, run `cd /opt/sigbot && sudo -u sigbot .venv/bin/sigbot feed-report`. By Oct 19 it should say `Ready for election night: YES`, or show what Plan 3 must handle.

## Notes for Plan 3 (election night)

- **Run `FeedClient` inside the bot.**
  - Run it on its own thread, sharing the bot's `SigClient`, or with its own client within the 90/28 limits.
  - The engine reads `FeedState.books` and `FeedState.fresh(exchange_id)` under a lock or from a snapshot. Only the feed thread writes them.
  - A stale or REST-filled book (no depth) means the engine reads the order book before it trades, as now.
- **What to look at in `feed-report`:** the readiness verdict, gaps a day, and the busiest minute's message count and size. That last one is a test of election-night load (768 KiB is the message cap).
- **Rehearsal.** `feed_tops` and `feed_trades` replay the tournament's books and tape in receive order (`recv`). Rows with `source = 'rest'` mark where the feed was corrected.
- **Not done here:**
  - the `user:{profile_id}` channel (own fills) (Ruling 5);
  - backfilling trades lost in a gap (Ruling 6);
  - Kalshi's realtime feed;
  - the ET schedule, flattening by 16:00 ET Nov 3, sniping, `/called`, recycling, and the 11:55 ET Nov 4 shutdown (spec §3.3).
