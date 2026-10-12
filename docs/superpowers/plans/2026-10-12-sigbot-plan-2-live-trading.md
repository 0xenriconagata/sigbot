# sigbot Plan 2: Live Trading Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The practice bot places real orders. Approved intents become expiring limit orders on the tournament's book; every fill is booked, at placement and after expiry; the books are reconciled with the exchange every minute; uneven baskets are repaired; and each live stage (live10 → live40 → live80) starts only through a gate that reads the recorded evidence.

**Architecture:** Plan 1's engine already hands approved intents to an executor (`execute(intents, books) -> fills`). Plan 2 adds:
- order endpoints on the API wrapper (`sig/api.py`);
- `live.py`, the live executor: every order on record before it is sent, late fills collected after expiry;
- `reconcile.py`: positions and balance from the exchange, the owner's own positions kept apart;
- basket repair in `strategies/arb.py`;
- live steps in `engine.py`: start-up cancel, busy races, reconciliation, repairs, events;
- `report.py` + `gate.py` (stage gates over the recorded evidence) and `history.py` (the gap study on hourly history since Oct 1).

The strategies are unchanged except for the price-stop confirmation.

**Tech Stack:** Python ≥ 3.11, httpx, python-dotenv, sqlite3 (stdlib). Tests: pytest, respx. No new dependencies.

**Spec:** `docs/superpowers/specs/2026-10-09-sigbot-design.md` (§3.1 live baskets, §4 risk and ramp, §7 restarts, §9 Plan 2). Plan 1's decision record: `docs/superpowers/plans/2026-10-09-sigbot-plan-1-practice-mode-ledger.md`; every "Plan 2" note in it is handled here (see Rulings).

## Global Constraints

- Python ≥ 3.11. Runtime dependencies stay `httpx>=0.27` and `python-dotenv>=1.0`; dev `pytest>=8` and `respx>=0.21`. Plan 2 adds none.
- Every Super Market API call goes through `SigClient`, with `READ_BUDGET=80` and `WRITE_BUDGET=25` per minute (the account limit is 100 + 30).
- Every order carries a fresh idempotency key and the tournament id. Limit prices sit on the 0.005 tick within [0.005, 0.995]; quantities are whole shares ≥ 1.
- Orders only take liquidity already on the book and expire `LIVE_ORDER_EXPIRY_S` (15 s) after placement: no resting quotes.
- Never sell more than is held: the exchange turns the excess into a buy of the other side.
- Exits are never blocked: not by the risk layer, the book budget, or the order cap (exits go first).
- A live stage starts only through its gate; `FORCE_STAGE=1` is the owner's override.
- Secrets live only in `.env`, never printed, logged or committed. Tests never contact the network (respx or fakes only).
- `print` output stays ASCII-safe for Windows consoles; commands are written for Windows (`.venv/Scripts/python`; on Linux `.venv/bin/python`).
- LF line endings (the repo has `.gitattributes`); new lines ≤ 120 characters; short docstrings that say why.
- Commits are authored by Enrico.

## Review Focus

Five inputs the spec implies but no requirement spells out, most likely to bite first, each pinned by a test in the task that owns the code:

1. **Position reports out of step with the fills for a moment.** Expected: nothing is corrected unless the same difference is seen twice, a minute apart. Pinned by Task 4 `test_a_difference_seen_only_once_is_left_alone`.
2. **A held market that settles and whose position disappears instead of showing `settled`.** Expected: the market list is re-read first, the payout is booked, and nothing pauses. Pinned by Task 4 `test_a_vanished_position_is_first_taken_for_a_settled_market` and Task 6 `test_a_held_market_that_settled_out_of_sight_is_paid_out_not_taken_for_a_mismatch`.
3. **The process dying between sending an order and reading the reply.** Expected: the order is already on record as uncertain, and the next reconciliation resolves it. Pinned by Task 3 `test_an_order_is_on_record_before_it_is_sent`.
4. **The owner trading by hand while the bot is live.** Expected: those positions are the owner's, their races get no new entries, and nothing pauses. Pinned by Task 4 `test_a_hand_trade_where_the_bot_holds_nothing_becomes_the_owners_after_two_sightings` and Task 6 `test_races_where_the_owner_holds_a_position_get_no_new_entries`.
5. **An order problem repeating every cycle** (for example, insufficient funds). Expected: at most one message per 5 minutes, with every occurrence recorded. Pinned by Task 6 `test_a_problem_repeating_every_cycle_is_messaged_once_per_five_minutes`.

---

## Before you start

- Every code block in this plan was run against its tests before the plan was written: 357 tests pass on Python 3.14 / Windows (259 at the start of the plan). The whole suite is green at the end of every task: 279, 288, 311, 324, 332, 343, 353, 357, 357.
- New files are given in full. Changed files are given as **Find** / **Replace with** pairs, applied in order; each Find block occurs exactly once in the file at that point (checked when the plan was generated). Copy them exactly. If a test fails, the copy differs from the plan.
- Tasks are in dependency order and each ends with a commit. The owner's steps (a trade-scope key, moving to a live stage) come after the plan, in "Owner steps".
- Run tests with `.venv/Scripts/python -m pytest -q`.

## File map

| File | Responsibility |
|---|---|
| `src/sigbot/sig/models.py`, `sig/api.py`, `sig/client.py` | Order results, fills and candles; order endpoints; a retry-safe cancel-all |
| `src/sigbot/ledger_types.py`, `store.py`, `ledger.py`, `notify.py` | `LiveOrder` records; events and equity queries; cash sync, half-taken marking, net per exchange; saved `/pause` `/stop` |
| `src/sigbot/live.py` *(new)* | The live executor |
| `src/sigbot/reconcile.py` *(new)* | Positions and balance from the exchange; the owner's positions kept apart |
| `src/sigbot/strategies/arb.py` | Uneven basket repair |
| `src/sigbot/strategies/convergence.py` | Price-stop level; a bid held under the stop confirms it |
| `src/sigbot/engine.py` | Live start-up, late fills, busy races, reconciliation, repairs, owner's races, events |
| `src/sigbot/report.py`, `gate.py` *(new)*, `analyze.py`, `cli.py` | Practice and live results; stage gates; `run` through the gate; `gate` and `history` commands |
| `src/sigbot/history.py` *(new)*, `refs/kalshi.py` | The gap study on hourly history; Kalshi hourly candles |
| `src/sigbot/config.py`, `.env.example` | New settings |
| `README.md`, `docs/superpowers/specs/2026-10-09-sigbot-design.md` | Go-live runbook; spec amendments |

---

### Task 1: Order endpoints

Plan 1's API wrapper only reads. Live trading needs to place a single order, place a basket as one multi-leg order (all legs placed or none), cancel everything resting, read an order's lifetime fills, read the balance, and read hourly price history. Every order carries a fresh idempotency key, so the client's retries can never place it twice, and the tournament id. A price off the 0.005 tick, a quantity that is not a whole share, or a YES/NO mix-up raises before anything is sent. `POST /orders/cancel-all` has no idempotency key but is safe to repeat (each retry cancels whatever is still open), so the client gets a `retry_safe` flag for it. `TICK` moves into `sig/models.py`; `strategies/book.py` re-exports it.

**Files:**
- Modify: `src/sigbot/sig/api.py`
- Modify: `src/sigbot/sig/client.py`
- Modify: `src/sigbot/sig/models.py`
- Modify: `src/sigbot/strategies/book.py`
- Create: `tests/test_orders_api.py`

**Interfaces:**
- Consumes (Plan 1): `SigClient.get/post`, `sig.models.check_side`, `_f`, `SigApi.tournament_id`.
- Produces:
  - `sig.models.TICK = 0.005`; `OrderResult(order_id: Optional[str], exchange_id, open: bool, quantity_traded: float, total_cost: float, action=None, side=None, remaining=None, terminal_reason=None)` with `.avg_price -> Optional[float]` and `.from_json(d)`;
  - `OrderFills(order_id, filled: float, avg_price: Optional[float])`; `Candle(ts: float, close: Optional[float])`;
  - `sig.api.iso(ts) -> str`, `on_tick(price) -> float`, `OrderLeg(exchange_id, side, action, qty: int, price: float)`;
  - `SigApi.place_order(leg, key, expires_at=None) -> OrderResult`, `place_multi_leg(legs, key, expires_at=None) -> List[OrderResult]` (leg order), `cancel_all() -> int`, `order_fills(order_id) -> OrderFills`, `balance() -> float`, `price_history(exchange_id, start, resolution='1h', limit=1000) -> List[Candle]`;
  - `SigClient.post(path, body, retry_safe=False)`.

- [ ] **Step 1: Write the failing tests**

Create `tests/test_orders_api.py`:

```python
import json

import httpx
import pytest
import respx

from sigbot.sig.api import OrderLeg, SigApi, iso, on_tick
from sigbot.sig.client import SigClient, SigError

BASE = "https://api.test/api/v1"
TOURNAMENT = {"id": "t-1", "slug": "midterms", "name": "Midterms", "status": "active", "endDate": None,
              "marketCount": 2, "myBalance": 99500.5}


def api() -> SigApi:
    client = SigClient("k", BASE, http=httpx.Client(base_url=BASE), sleep=lambda s: None)
    a = SigApi(client, "midterms")
    a._tournament_id = "t-1"
    return a


PLACED = {"orderId": 7, "exchangeId": "840", "open": True, "remainingQuantity": 40, "action": "buy", "side": "no",
          "price": 0.12, "quantity": 100, "terminalReasonCode": None, "quantityTraded": 60, "totalCost": 7.2,
          "fillPrice": 0.12, "all": None}


@respx.mock
def test_place_order_sends_the_documented_body_and_reads_the_canonical_reply():
    route = respx.post(f"{BASE}/orders").mock(return_value=httpx.Response(200, json=PLACED))
    r = api().place_order(OrderLeg("840", "no", "buy", 100, 0.12), "key-1", expires_at=1_791_835_215.0)
    body = json.loads(route.calls[0].request.content)
    assert body == {"idempotencyKey": "key-1", "exchangeId": "840", "side": "no", "action": "buy", "quantity": 100,
                    "price": 0.12, "tournamentId": "t-1", "expirationDate": "2026-10-12T20:00:15.000Z"}
    assert (r.order_id, r.open, r.quantity_traded, r.remaining, r.action, r.side) == ("7", True, 60, 40, "buy", "no")
    assert r.avg_price == pytest.approx(0.12)


@respx.mock
def test_a_no_op_buy_has_no_order_id_and_no_price():
    respx.post(f"{BASE}/orders").mock(return_value=httpx.Response(200, json={
        "orderId": None, "exchangeId": "840", "open": False, "quantityTraded": 0, "totalCost": 0, "fillPrice": None,
        "all": None}))
    r = api().place_order(OrderLeg("840", "yes", "buy", 30, 0.5), "key-2")
    assert r.order_id is None and r.quantity_traded == 0 and r.avg_price is None and r.action is None


@pytest.mark.parametrize("price", [0.123, 0.0, 1.0, 0.9975, -0.005])
def test_an_off_tick_or_out_of_range_price_is_refused_before_sending(price):
    with pytest.raises(ValueError):
        on_tick(price)


def test_on_tick_rounds_float_noise():
    assert on_tick(0.58 + 1e-12) == 0.58 and on_tick(0.005) == 0.005 and on_tick(0.995) == 0.995


@pytest.mark.parametrize("leg", [OrderLeg("1", "YES", "buy", 10, 0.5), OrderLeg("1", "yes", "hold", 10, 0.5),
                                 OrderLeg("1", "yes", "buy", 0, 0.5), OrderLeg("1", "yes", "buy", 2.5, 0.5)])
def test_a_malformed_leg_is_refused_before_sending(leg):
    with respx.mock(assert_all_called=False) as mock:
        route = mock.post(f"{BASE}/orders")
        with pytest.raises(ValueError):
            api().place_order(leg, "k")
        assert not route.called


@respx.mock
def test_multi_leg_orders_results_by_index():
    leg = lambda ex, qty: {"orderId": int(ex), "exchangeId": ex, "open": False, "quantityTraded": qty,
                           "totalCost": qty * 0.5, "fillPrice": 0.5, "action": "buy", "side": "no", "all": None}
    route = respx.post(f"{BASE}/orders/multi-leg").mock(return_value=httpx.Response(200, json={"results": [
        {"index": 1, "data": leg("11", 30)}, {"index": 0, "data": leg("10", 50)}]}))
    out = api().place_multi_leg([OrderLeg("10", "no", "buy", 50, 0.5), OrderLeg("11", "no", "buy", 50, 0.5)],
                                "key-3", expires_at=1_791_835_215.0)
    body = json.loads(route.calls[0].request.content)
    assert body["idempotencyKey"] == "key-3" and [l["exchangeId"] for l in body["legs"]] == ["10", "11"]
    assert all(l["expirationDate"] == "2026-10-12T20:00:15.000Z" and l["tournamentId"] == "t-1"
               for l in body["legs"])
    assert [(r.exchange_id, r.quantity_traded) for r in out] == [("10", 50), ("11", 30)]


@respx.mock
def test_multi_leg_reply_missing_a_leg_is_an_error():
    respx.post(f"{BASE}/orders/multi-leg").mock(return_value=httpx.Response(200, json={"results": [
        {"index": 0, "data": {"orderId": 1, "exchangeId": "10", "open": False, "quantityTraded": 5, "totalCost": 2}}]}))
    with pytest.raises(SigError) as e:
        api().place_multi_leg([OrderLeg("10", "no", "buy", 5, 0.4), OrderLeg("11", "no", "buy", 5, 0.4)], "k")
    assert e.value.code == "BAD_JSON"


def test_multi_leg_takes_one_to_ten_legs():
    with pytest.raises(ValueError):
        api().place_multi_leg([OrderLeg(str(i), "no", "buy", 5, 0.4) for i in range(11)], "k")


@respx.mock
def test_cancel_all_is_scoped_to_the_tournament_and_retried_after_a_503():
    route = respx.post(f"{BASE}/orders/cancel-all").mock(side_effect=[
        httpx.Response(503, json={"error": {"code": "SERVICE_UNAVAILABLE", "message": "paused",
                                            "details": {"cancelled": 2}}}),
        httpx.Response(200, json={"cancelled": 1})])
    assert api().cancel_all() == 1
    assert route.call_count == 2 and json.loads(route.calls[0].request.content) == {"tournamentId": "t-1"}


@respx.mock
def test_order_fills_reads_the_lifetime_totals():
    respx.get(f"{BASE}/orders/7/fills").mock(return_value=httpx.Response(200, json={
        "orderId": 7, "exchangeId": "840", "tournamentId": "t-1", "data": [],
        "pagination": {"limit": 1, "hasMore": False, "nextCursor": None},
        "totalQuantityFilled": -100, "avgFillPrice": 0.125}))
    f = api().order_fills("7")
    assert (f.order_id, f.filled, f.avg_price) == ("7", 100, 0.125)  # a NO order reports a negative quantity


@respx.mock
def test_balance_reads_the_tournament():
    respx.get(f"{BASE}/tournaments/midterms").mock(return_value=httpx.Response(200, json=TOURNAMENT))
    assert api().balance() == 99500.5


@respx.mock
def test_price_history_reads_hourly_closes():
    route = respx.get(f"{BASE}/exchanges/840/price-history").mock(return_value=httpx.Response(200, json={
        "exchangeId": "840", "marketId": "1", "resolution": "1h", "from": "2026-10-01T00:00:00.000Z",
        "to": "2026-10-01T02:00:00.000Z", "coverage": {"complete": True, "projectedThroughSequence": 1},
        "candles": [{"time": "2026-10-01T00:00:00.000Z", "open": 0.5, "high": 0.5, "low": 0.5, "close": 0.5,
                     "vwap": 0.5, "volume": 10, "tradeCount": 1},
                    {"time": "2026-10-01T01:00:00.000Z", "open": None, "high": None, "low": None, "close": None,
                     "vwap": None, "volume": 0, "tradeCount": 0}]}))
    out = api().price_history("840", 1_790_812_800.0)
    params = route.calls[0].request.url.params
    assert (params["from"], params["resolution"], params["tournamentId"]) == ("2026-10-01T00:00:00.000Z", "1h", "t-1")
    assert [(c.ts, c.close) for c in out] == [(1_790_812_800.0, 0.5), (1_790_816_400.0, None)]


def test_iso_is_utc_with_milliseconds():
    assert iso(0.0) == "1970-01-01T00:00:00.000Z"
```

- [ ] **Step 2: Run them to see them fail**

Run: `.venv/Scripts/python -m pytest -q tests/test_orders_api.py`
Expected: FAIL: collection error, `ImportError: cannot import name 'OrderLeg' from 'sigbot.sig.api'`

- [ ] **Step 3: Implement**

In `src/sigbot/sig/api.py`, apply these replacements in order (each **Find** block occurs exactly once):

1. Find:

```python
"""Read endpoints of the tournament the bot trades. Order placement arrives with live trading."""
from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional, Sequence

from .client import SigClient, SigError
from .models import Book, HeldPosition, MarketInfo, Quote, Tournament, _f

PRICES_CHUNK = 100  # GET /exchanges/prices takes at most 100 ids
log = logging.getLogger(__name__)


```

   Replace with:

```python
"""The tournament the bot trades: reads, and (live trading) orders.

Every order carries a client idempotency key, so the client's retries can never place it twice, and the
tournament id, so it trades this tournament's book and balance. Prices are side-relative limits on the 0.005 tick.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Sequence

from .client import SigClient, SigError
from .models import (TICK, Book, Candle, HeldPosition, MarketInfo, OrderFills, OrderResult, Quote, Tournament, _f,
                     check_side)

PRICES_CHUNK = 100  # GET /exchanges/prices takes at most 100 ids
MAX_LEGS = 10  # POST /orders/multi-leg
log = logging.getLogger(__name__)


def iso(ts: float) -> str:
    """Epoch seconds as the API's ISO-8601 UTC form, e.g. 2026-10-12T20:00:15.000Z."""
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def on_tick(price: float) -> float:
    """The price itself, cleaned of float noise. Anything off the tick or outside [TICK, 1 - TICK] is a bug upstream
    (the API would answer 400), so it raises before anything is sent."""
    r = round(round(price / TICK) * TICK, 3)
    if abs(r - price) > 1e-6 or not TICK - 1e-9 <= r <= 1 - TICK + 1e-9:
        raise ValueError(f"limit price {price!r} is not on the {TICK} tick within [{TICK}, {1 - TICK}]")
    return r


@dataclass(frozen=True)
class OrderLeg:
    exchange_id: str
    side: str
    action: str
    qty: int
    price: float  # side-relative limit


```

2. Find:

```python
        d = self.client.get(f"/tournaments/{self.slug}/portfolio/positions")
        return [HeldPosition.from_json(p) for p in d.get("positions") or []]
```

   Replace with:

```python
        d = self.client.get(f"/tournaments/{self.slug}/portfolio/positions")
        return [HeldPosition.from_json(p) for p in d.get("positions") or []]

    def balance(self) -> float:
        return self.tournament().my_balance

    # ---- orders (they need the key's `trade` scope) ----

    def _leg(self, leg: OrderLeg, expires_at: Optional[float]) -> Dict[str, Any]:
        check_side(leg.side, leg.action)
        if isinstance(leg.qty, bool) or not isinstance(leg.qty, int) or leg.qty < 1:
            raise ValueError(f"quantity must be a whole number of shares >= 1, not {leg.qty!r}")
        d: Dict[str, Any] = {"exchangeId": leg.exchange_id, "side": leg.side, "action": leg.action,
                             "quantity": leg.qty, "price": on_tick(leg.price), "tournamentId": self.tournament_id}
        if expires_at is not None:
            d["expirationDate"] = iso(expires_at)
        return d

    def place_order(self, leg: OrderLeg, key: str, expires_at: Optional[float] = None) -> OrderResult:
        return OrderResult.from_json(self.client.post("/orders", {"idempotencyKey": key, **self._leg(leg, expires_at)}))

    def place_multi_leg(self, legs: Sequence[OrderLeg], key: str,
                        expires_at: Optional[float] = None) -> List[OrderResult]:
        """All legs are placed or none is; each leg then fills on its own. Results come back in leg order."""
        if not 1 <= len(legs) <= MAX_LEGS:
            raise ValueError(f"a multi-leg order takes 1 to {MAX_LEGS} legs, not {len(legs)}")
        body = {"idempotencyKey": key, "legs": [self._leg(l, expires_at) for l in legs]}
        d = self.client.post("/orders/multi-leg", body)
        results = d.get("results") if isinstance(d, dict) else None
        if (not isinstance(results, list) or not all(isinstance(r, dict) for r in results)
                or sorted(r.get("index", -1) for r in results) != list(range(len(legs)))):
            raise SigError(0, "BAD_JSON", f"multi-leg reply does not have one result per leg: {str(d)[:120]!r}")
        return [OrderResult.from_json(r["data"]) for r in sorted(results, key=lambda r: r["index"])]

    def cancel_all(self) -> int:
        """Every resting order of this tournament. Safe to repeat until it answers 200."""
        d = self.client.post("/orders/cancel-all", {"tournamentId": self.tournament_id}, retry_safe=True)
        return int((d or {}).get("cancelled") or 0)

    def order_fills(self, order_id: str) -> OrderFills:
        """Lifetime totals of one order (one read: the totals cover every page)."""
        return OrderFills.from_json(self.client.get(f"/orders/{order_id}/fills", limit=1))

    def price_history(self, exchange_id: str, start: float, resolution: str = "1h", limit: int = 1000) -> List[Candle]:
        d = self.client.get(f"/exchanges/{exchange_id}/price-history", tournamentId=self.tournament_id,
                            resolution=resolution, limit=limit, **{"from": iso(start)})
        return [Candle.from_json(c) for c in d.get("candles") or []]
```

In `src/sigbot/sig/client.py`, apply these replacements in order (each **Find** block occurs exactly once):

1. Find:

```python
ORDER_STATUS_UNKNOWN is retried with the same body (same idempotency key, so never placed
twice). Every other 4xx is raised at once: a retry would not fix it. A POST without an
idempotencyKey is retried only after a 429, because any other failure may have been processed.
"""
from __future__ import annotations
```

   Replace with:

```python
ORDER_STATUS_UNKNOWN is retried with the same body (same idempotency key, so never placed
twice). Every other 4xx is raised at once: a retry would not fix it. A POST without an
idempotencyKey is retried only after a 429, because any other failure may have been processed,
unless the caller marks it safe to repeat (cancel-all: each retry cancels whatever is still open).
"""
from __future__ import annotations
```

2. Find:

```python
        return self._request("GET", path, params={k: v for k, v in params.items() if v is not None})

    def post(self, path: str, body: Dict[str, Any]) -> Any:
        return self._request("POST", path, json=body)

    def delete(self, path: str) -> Any:
```

   Replace with:

```python
        return self._request("GET", path, params={k: v for k, v in params.items() if v is not None})

    def post(self, path: str, body: Dict[str, Any], retry_safe: bool = False) -> Any:
        return self._request("POST", path, json=body, retry_safe=retry_safe)

    def delete(self, path: str) -> Any:
```

3. Find:

```python

    def _request(self, method: str, path: str, params: Optional[Dict[str, Any]] = None,
                 json: Optional[Dict[str, Any]] = None) -> Any:
        bucket = self.reads if method == "GET" else self.writes
        unkeyed_post = method == "POST" and not (json or {}).get("idempotencyKey")
        for attempt in range(1, self.max_attempts + 1):
            bucket.acquire()
```

   Replace with:

```python

    def _request(self, method: str, path: str, params: Optional[Dict[str, Any]] = None,
                 json: Optional[Dict[str, Any]] = None, retry_safe: bool = False) -> Any:
        bucket = self.reads if method == "GET" else self.writes
        unkeyed_post = method == "POST" and not retry_safe and not (json or {}).get("idempotencyKey")
        for attempt in range(1, self.max_attempts + 1):
            bucket.acquire()
```

In `src/sigbot/sig/models.py`, apply these replacements in order (each **Find** block occurs exactly once):

1. Find:

```python
import math
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple


```

   Replace with:

```python
import math
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

TICK = 0.005  # every limit price sits on this tick, between TICK and 1 - TICK


```

2. Find:

```python
                   float(d["quantity"]), float(d.get("avgCost") or 0.0), _f(d.get("currentPrice")),
                   bool(d.get("settled")))
```

   Replace with:

```python
                   float(d["quantity"]), float(d.get("avgCost") or 0.0), _f(d.get("currentPrice")),
                   bool(d.get("settled")))


@dataclass(frozen=True)
class OrderResult:
    """One placed order, or one leg of a multi-leg order, as the engine reports it. `action`/`side` are canonical
    (absent on non-engine routes): a sell beyond the holding comes back as its complement buy. `order_id` is None
    for a buy the engine accepted as a no-op (resting buys there already commit the balance)."""
    order_id: Optional[str]
    exchange_id: str
    open: bool
    quantity_traded: float
    total_cost: float  # side-relative notional of what traded at placement
    action: Optional[str] = None
    side: Optional[str] = None
    remaining: Optional[float] = None
    terminal_reason: Optional[str] = None

    @classmethod
    def from_json(cls, d: Dict[str, Any]) -> "OrderResult":
        oid = d.get("orderId")
        return cls(None if oid is None else str(oid), str(d["exchangeId"]), bool(d.get("open")),
                   _f(d.get("quantityTraded")) or 0.0, _f(d.get("totalCost")) or 0.0, d.get("action"),
                   d.get("side"), _f(d.get("remainingQuantity")), d.get("terminalReasonCode"))

    @property
    def avg_price(self) -> Optional[float]:
        return self.total_cost / self.quantity_traded if self.quantity_traded > 0 else None


@dataclass(frozen=True)
class OrderFills:
    """Lifetime totals of one order: what it filled at placement and while it rested."""
    order_id: str
    filled: float  # shares (the API signs NO quantities negative; this is the size)
    avg_price: Optional[float]  # side-relative, None before the first fill

    @classmethod
    def from_json(cls, d: Dict[str, Any]) -> "OrderFills":
        return cls(str(d["orderId"]), abs(_f(d.get("totalQuantityFilled")) or 0.0), _f(d.get("avgFillPrice")))


@dataclass(frozen=True)
class Candle:
    """One price-history bucket from the tournament's trades: `close` is None for an hour without trades."""
    ts: float  # bucket start, epoch seconds
    close: Optional[float]

    @classmethod
    def from_json(cls, d: Dict[str, Any]) -> "Candle":
        return cls(datetime.fromisoformat(str(d["time"]).replace("Z", "+00:00")).timestamp(), _f(d.get("close")))
```

In `src/sigbot/strategies/book.py`, apply these replacements in order (each **Find** block occurs exactly once):

1. Find:

```python
from typing import Callable, List, Optional, Sequence, Tuple

from ..sig.models import Level

TICK = 0.005


```

   Replace with:

```python
from typing import Callable, List, Optional, Sequence, Tuple

from ..sig.models import TICK, Level  # noqa: F401  (TICK is re-exported for the strategies)


```

- [ ] **Step 4: Run the tests**

Run: `.venv/Scripts/python -m pytest -q tests/test_orders_api.py`
Expected: 20 passed. Then the whole suite: `.venv/Scripts/python -m pytest -q`
Expected: 279 passed.

- [ ] **Step 5: Commit**

```bash
git add src/sigbot/sig/api.py src/sigbot/sig/client.py src/sigbot/sig/models.py src/sigbot/strategies/book.py tests/test_orders_api.py
git commit -F - <<'EOF'
feat: order endpoints - place, multi-leg, cancel-all, order fills, balance, price history
EOF
```

### Task 2: Live records: orders to account for, events, cash sync, saved controls

What live trading must keep across restarts. `live_orders` holds every order still to account for (resting, or with an unknown outcome). The stage gates read `events` (Plan 1 created the table but nothing queried it) and the equity at a stage's start. The ledger takes the exchange's balance as its cash, can mark a half-exit that filled in pieces, and reports its net position per exchange as the exchange counts it (YES +, NO -). `/pause` and `/stop` are saved in the store: in Plan 1 they lasted only until a restart, so a crash during live trading would have resumed it.

**Files:**
- Modify: `src/sigbot/ledger.py`
- Modify: `src/sigbot/ledger_types.py`
- Modify: `src/sigbot/notify.py`
- Modify: `src/sigbot/store.py`
- Create: `tests/test_live_records.py`

**Interfaces:**
- Consumes (Plan 1): `Intent`, `Store._write`, `Store.get_kv/set_kv`, `Ledger`, `Control`.
- Produces:
  - `ledger_types.LiveOrder(key, order_id, strategy, race, exchange_id, side, action, qty, limit, reason, placed_at, expires_at, fair=None, booked_qty=0.0, booked_notional=0.0, state='open')` and `LiveOrder.of(intent, key, order_id, placed_at, expires_at, state='open')`; states `open | uncertain | done`;
  - `Store.save_order(o)`, `pending_orders() -> List[LiveOrder]` (not done, oldest first), `events_since(since, level=None) -> [(ts, level, kind, message)]`, `first_equity(mode)`, `equity_since(mode, since) -> Optional[(ts, cash, equity)]`;
  - `Ledger.sync_cash(amount) -> drift`, `mark_half_taken(key)`, `net_by_exchange() -> Dict[str, float]`;
  - `Control(store=None)` with saved `paused` / `stopped` properties (kv `control:paused`, `control:stopped`).

- [ ] **Step 1: Write the failing tests**

Create `tests/test_live_records.py`:

```python
import pytest

from sigbot.ledger import Ledger
from sigbot.ledger_types import Fill, Intent, LiveOrder
from sigbot.notify import Control, handle_command
from sigbot.store import Store


def buy(qty, price, side="yes", ex="1", strategy="conv", race="S-TX", mode="live"):
    return Fill(1.0, mode, strategy, race, ex, side, "buy", qty, price, "test")


def test_a_pending_order_survives_a_restart_until_it_is_done(tmp_path):
    store = Store(tmp_path / "db.sqlite")
    i = Intent("arb", "S-OH", "10", "no", "buy", 50, 0.48, "arb-entry", group="arb:S-OH")
    o = LiveOrder.of(i, "key-1", "7", placed_at=100.0, expires_at=115.0)
    o.booked_qty, o.booked_notional = 20, 9.6
    store.save_order(o)
    store.save_order(LiveOrder.of(i, "key-2", None, 100.0, 115.0, state="uncertain"))
    again = {o.key: o for o in Store(tmp_path / "db.sqlite").pending_orders()}
    assert again["key-1"] == o and again["key-2"].order_id is None and again["key-2"].state == "uncertain"
    o.state = "done"
    store.save_order(o)
    assert [o.key for o in store.pending_orders()] == ["key-2"]


def test_live_order_keeps_what_the_intent_asked_for():
    i = Intent("conv", "S-TX", "1", "yes", "buy", 300, 0.585, "conv-entry", fair=0.625)
    o = LiveOrder.of(i, "k", "9", 10.0, 25.0)
    assert (o.strategy, o.race, o.exchange_id, o.side, o.action, o.qty, o.limit, o.reason, o.fair) == \
           ("conv", "S-TX", "1", "yes", "buy", 300, 0.585, "conv-entry", 0.625)
    assert o.state == "open" and o.booked_qty == 0


def test_events_since_filters_by_time_and_level():
    store = Store(":memory:")
    store.record_event(10.0, "error", "crash", "boom")
    store.record_event(20.0, "warning", "cycle-error", "blip")
    store.record_event(30.0, "error", "unhedged-basket", "S-OH")
    assert [e[2] for e in store.events_since(15.0, "error")] == ["unhedged-basket"]
    assert [e[2] for e in store.events_since(0.0)] == ["crash", "cycle-error", "unhedged-basket"]


def test_equity_rows_bracket_a_stage():
    store = Store(":memory:")
    for ts, eq in ((100.0, 99_000.0), (400.0, 99_500.0), (700.0, 100_200.0)):
        store.record_equity(ts, "live", eq, 0.0)
    store.record_equity(50.0, "paper", 1.0, 0.0)
    assert store.first_equity("live")[2] == 99_000.0
    assert store.equity_since("live", 300.0)[2] == 99_500.0
    assert store.equity_since("live", 800.0) is None and store.first_equity("none") is None


def test_sync_cash_takes_the_exchange_balance_and_reports_the_drift(tmp_path):
    store = Store(tmp_path / "db.sqlite")
    led = Ledger(store, "live", 99_500.0)
    led.apply(buy(100, 0.40))
    assert led.sync_cash(99_455.5) == pytest.approx(-4.5)
    assert led.cash == 99_455.5 and Ledger(Store(tmp_path / "db.sqlite"), "live", 0.0).cash == 99_455.5


def test_mark_half_taken_persists(tmp_path):
    store = Store(tmp_path / "db.sqlite")
    led = Ledger(store, "live", 1000.0)
    led.apply(buy(100, 0.40))
    key = ("conv", "S-TX", "1", "yes")
    led.mark_half_taken(key)
    led.mark_half_taken(("conv", "S-TX", "9", "yes"))  # nothing held there: no-op
    assert Ledger(Store(tmp_path / "db.sqlite"), "live", 0.0).holdings[key].half_taken is True


def test_net_per_exchange_is_yes_minus_no():
    led = Ledger(Store(":memory:"), "live", 10_000.0)
    led.apply(buy(100, 0.40, side="yes", ex="1"))
    led.apply(buy(30, 0.50, side="no", ex="2", strategy="arb", race="S-OH"))
    led.apply(buy(30, 0.45, side="no", ex="3", strategy="arb", race="S-OH"))
    assert led.net_by_exchange() == {"1": 100, "2": -30, "3": -30}


def test_pause_and_stop_survive_a_restart_until_resumed(tmp_path):
    store = Store(tmp_path / "db.sqlite")
    c = Control(store)
    assert not c.paused and not c.stopped
    handle_command("/stop", c, str)
    again = Control(Store(tmp_path / "db.sqlite"))
    assert again.paused and again.stopped
    assert again.take_cancel() is False  # a cancel request is for the process that got it
    handle_command("/resume", again, str)
    assert not Control(Store(tmp_path / "db.sqlite")).paused


def test_control_without_a_store_still_works():
    c = Control()
    c.paused = True
    assert c.paused and not c.stopped
```

- [ ] **Step 2: Run them to see them fail**

Run: `.venv/Scripts/python -m pytest -q tests/test_live_records.py`
Expected: FAIL: collection error, `ImportError: cannot import name 'LiveOrder' from 'sigbot.ledger_types'`

- [ ] **Step 3: Implement**

In `src/sigbot/ledger.py`, apply these replacements in order (each **Find** block occurs exactly once):

1. Find:

```python
        self.cash = cash

    def snapshot(self) -> List[Holding]:
        return list(self.holdings.values())  # one atomic copy of the dict view
```

   Replace with:

```python
        self.cash = cash

    def sync_cash(self, amount: float) -> float:
        """Live trading: the exchange's balance is the truth (settlement payouts, fees, anything missed). Returns the
        drift corrected."""
        drift = amount - self.cash
        self.store.set_cash(self.mode, amount)
        self.cash = amount
        return drift

    def mark_half_taken(self, key: tuple) -> None:
        """A live half-exit can fill in pieces (at placement, then while resting): the executor marks the half
        taken once the whole order has filled."""
        h = self.holdings.get(key)
        if h is None or h.half_taken:
            return
        h = replace(h, half_taken=True)
        self.store.save_holding(self.mode, h)
        self.holdings[key] = h

    def net_by_exchange(self) -> Dict[str, float]:
        """Shares per exchange as the exchange counts them: YES positive, NO negative."""
        out: Dict[str, float] = {}
        for h in self.snapshot():
            out[h.exchange_id] = out.get(h.exchange_id, 0.0) + (h.qty if h.side == "yes" else -h.qty)
        return out

    def snapshot(self) -> List[Holding]:
        return list(self.holdings.values())  # one atomic copy of the dict view
```

In `src/sigbot/ledger_types.py`, apply these replacements in order (each **Find** block occurs exactly once):

1. Find:

```python


def direction(party: Optional[str], side: str) -> int:
    """+1 if the position wins when Democrats win, −1 for Republicans, 0 otherwise."""
```

   Replace with:

```python


@dataclass
class LiveOrder:
    """A live order the bot still has to account for, kept in the store so a restart still does.
    `open`: it rested after placement, so what it fills before it expires is collected afterwards.
    `uncertain`: the placement failed in a way that may still have traded (no order id): the next
    reconciliation decides. `done`: accounted for."""
    key: str  # the idempotency key it was placed with
    order_id: Optional[str]
    strategy: str
    race: str
    exchange_id: str
    side: str
    action: str
    qty: int
    limit: float
    reason: str
    placed_at: float
    expires_at: float
    fair: Optional[float] = None
    booked_qty: float = 0.0  # shares already booked in the ledger
    booked_notional: float = 0.0
    state: str = "open"  # open | uncertain | done

    @classmethod
    def of(cls, i: Intent, key: str, order_id: Optional[str], placed_at: float, expires_at: float,
           state: str = "open") -> "LiveOrder":
        return cls(key, order_id, i.strategy, i.race, i.exchange_id, i.side, i.action, i.qty, i.limit, i.reason,
                   placed_at, expires_at, i.fair, state=state)


def direction(party: Optional[str], side: str) -> int:
    """+1 if the position wins when Democrats win, −1 for Republicans, 0 otherwise."""
```

In `src/sigbot/notify.py`, apply these replacements in order (each **Find** block occurs exactly once):

1. Find:

```python
Only messages from TELEGRAM_CHAT_ID are obeyed. Without a token the bot just logs.
Commands: /status  /pause (no new entries; exits go on)  /resume  /stop (pause + pull resting orders)
"""
from __future__ import annotations
```

   Replace with:

```python
Only messages from TELEGRAM_CHAT_ID are obeyed. Without a token the bot just logs.
Commands: /status  /pause (no new entries; exits go on)  /resume  /stop (pause + pull resting orders)
/pause and /stop are saved in the store, so a restart (a crash, a reboot, an update) keeps them until /resume.
"""
from __future__ import annotations
```

2. Find:

```python

class Control:
    """Flags set from Telegram (another thread) and read by the engine."""

    def __init__(self) -> None:
        self.paused = False
        self.stopped = False
        self._cancel_requested = False
        self._lock = threading.Lock()

    def request_cancel(self) -> None:
```

   Replace with:

```python

class Control:
    """Flags set from Telegram (another thread) and read by the engine. With a store, `paused` and `stopped`
    survive a restart; a cancel request is for the running process only (live start-up cancels everything anyway)."""

    def __init__(self, store=None) -> None:
        self._store = store
        self._paused = store is not None and store.get_kv("control:paused") == "1"
        self._stopped = store is not None and store.get_kv("control:stopped") == "1"
        self._cancel_requested = False
        self._lock = threading.Lock()

    def _save(self, name: str, value: bool) -> None:
        if self._store is not None:
            self._store.set_kv(f"control:{name}", "1" if value else "0")

    @property
    def paused(self) -> bool:
        return self._paused

    @paused.setter
    def paused(self, value: bool) -> None:
        self._paused = bool(value)
        self._save("paused", self._paused)

    @property
    def stopped(self) -> bool:
        return self._stopped

    @stopped.setter
    def stopped(self, value: bool) -> None:
        self._stopped = bool(value)
        self._save("stopped", self._stopped)

    def request_cancel(self) -> None:
```

In `src/sigbot/store.py`, apply these replacements in order (each **Find** block occurs exactly once):

1. Find:

```python
from typing import Dict, Iterable, List, Optional, Set, Tuple

from .ledger_types import Fill, Holding

SCHEMA = """
```

   Replace with:

```python
from typing import Dict, Iterable, List, Optional, Set, Tuple

from .ledger_types import Fill, Holding, LiveOrder

SCHEMA = """
```

2. Find:

```python
CREATE TABLE IF NOT EXISTS events (ts REAL, level TEXT, kind TEXT, message TEXT);
CREATE TABLE IF NOT EXISTS kv (key TEXT PRIMARY KEY, value TEXT);
"""

```

   Replace with:

```python
CREATE TABLE IF NOT EXISTS events (ts REAL, level TEXT, kind TEXT, message TEXT);
CREATE TABLE IF NOT EXISTS kv (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS live_orders (key TEXT PRIMARY KEY, order_id TEXT, strategy TEXT, race TEXT,
                                        exchange_id TEXT, side TEXT, action TEXT, qty INTEGER, limit_px REAL,
                                        reason TEXT, placed_at REAL, expires_at REAL, fair REAL, booked_qty REAL,
                                        booked_notional REAL, state TEXT);
"""

```

3. Find:

```python
    def record_event(self, ts: float, level: str, kind: str, message: str) -> None:
        self._write("INSERT INTO events VALUES (?,?,?,?)", [(ts, level, kind, message)])

    # ---- ledger ----
```

   Replace with:

```python
    def record_event(self, ts: float, level: str, kind: str, message: str) -> None:
        self._write("INSERT INTO events VALUES (?,?,?,?)", [(ts, level, kind, message)])

    def events_since(self, since: float, level: Optional[str] = None) -> List[Tuple[float, str, str, str]]:
        """(ts, level, kind, message) in time order; `level` keeps only that level."""
        with self._lock:
            return self.db.execute("SELECT ts, level, kind, message FROM events WHERE ts>=? AND (? IS NULL OR level=?) "
                                   "ORDER BY ts, rowid", (since, level, level)).fetchall()

    # ---- ledger ----
```

4. Find:

```python
        return max((float(t) for t in stamps if t is not None), default=None)

    def latest_equity(self, mode: str) -> Optional[Tuple[float, float, float]]:
        with self._lock:
```

   Replace with:

```python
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

    def pending_orders(self) -> List[LiveOrder]:
        """Orders not yet accounted for (open or uncertain), oldest first."""
        with self._lock:
            rows = self.db.execute("SELECT key, order_id, strategy, race, exchange_id, side, action, qty, limit_px, "
                                   "reason, placed_at, expires_at, fair, booked_qty, booked_notional, state "
                                   "FROM live_orders WHERE state!='done' ORDER BY placed_at, rowid").fetchall()
        return [LiveOrder(k, oid, s, r, e, sd, a, int(q), lp, rs, pa, ea, fr, bq, bn, st)
                for k, oid, s, r, e, sd, a, q, lp, rs, pa, ea, fr, bq, bn, st in rows]

    def latest_equity(self, mode: str) -> Optional[Tuple[float, float, float]]:
        with self._lock:
```

- [ ] **Step 4: Run the tests**

Run: `.venv/Scripts/python -m pytest -q tests/test_live_records.py`
Expected: 9 passed. Then the whole suite: `.venv/Scripts/python -m pytest -q`
Expected: 288 passed.

- [ ] **Step 5: Commit**

```bash
git add src/sigbot/ledger.py src/sigbot/ledger_types.py src/sigbot/notify.py src/sigbot/store.py tests/test_live_records.py
git commit -F - <<'EOF'
feat: live-order records, event and equity queries, cash sync, saved /pause and /stop
EOF
```

### Task 3: Live executor

`LiveExecutor` has the practice executor's interface, `execute(intents, books) -> fills`. Each intent group becomes one request: a single order, or one multi-leg order for a basket's legs. Orders expire LIVE_ORDER_EXPIRY_S (15 s) after placement. What filled at placement is booked from the reply. An order still resting is kept, and its later fills are read once the exchange's expiry sweep has closed it (`collect`); until then its race is busy and the engine sends nothing else there. Every order is written down as `uncertain` before it is sent and updated from the reply, so neither an ambiguous failure (network, 5xx, unknown status) nor a process dying mid-request can leave shares nobody accounts for: the reconciliation (Task 4) resolves those. Sells are capped at what is held (the exchange would turn the rest into a buy of the other side). Limits move to the tick in the safe direction. At most MAX_ORDERS_PER_TICK requests go out per cycle; the engine lists exits first.

**Files:**
- Modify: `src/sigbot/config.py`
- Create: `src/sigbot/live.py`
- Create: `tests/test_live.py`

**Interfaces:**
- Consumes: Task 1 (`OrderLeg`, `SigApi.place_order/place_multi_leg/cancel_all/order_fills`, `OrderResult`, `OrderFills`, `TICK`), Task 2 (`LiveOrder`, `Store.save_order/pending_orders`, `Ledger.mark_half_taken`), Plan 1 (`Ledger.apply`, `tick_down/tick_up`, `new_idempotency_key`).
- Produces: `sigbot.live`: `COLLECT_GRACE_S = 10.0`, `placed_nothing(e: SigError) -> bool`, `LiveExecutor(api, ledger, cfg, clock=time.time, new_key=new_idempotency_key)` with `.mode = 'live'`, `.orders: Dict[str, LiveOrder]`, `.problems: List[str]`, `busy_exchanges()`, `busy_races()`, `uncertain()`, `start() -> List[Fill]`, `cancel_all()`, `execute(intents, books)`, `collect(now) -> List[Fill]`, `resolve(o, qty, now) -> Optional[Fill]`, `drop(o)`. Settings `live_order_expiry_s = 15.0`, `max_orders_per_tick = 5` (validated against WRITE_BUDGET).

- [ ] **Step 1: Write the failing tests**

Create `tests/test_live.py`:

```python
import math

import pytest

from sigbot.config import ConfigError, load_settings
from sigbot.ledger import Ledger
from sigbot.ledger_types import Fill, Intent, LiveOrder
from sigbot.live import LiveExecutor, placed_nothing
from sigbot.sig.client import SigError
from sigbot.sig.models import OrderFills, OrderResult
from sigbot.store import Store

CFG = load_settings({"SIG_API_KEY": "k", "TOURNAMENT_SLUG": "t", "STAGE": "live10"})


class FakeOrderApi:
    """Fills every order completely at its limit unless told otherwise; records what was sent."""

    def __init__(self):
        self.sent = []  # (kind, [legs], key, expires_at)
        self.policy = lambda leg, n: OrderResult(f"o{n}", leg.exchange_id, False, leg.qty, leg.qty * leg.price,
                                                 leg.action, leg.side)
        self.error = None
        self.fills = {}
        self.cancels = 0
        self.fill_reads = 0

    def _reply(self, legs):
        if self.error:
            raise self.error
        return [self.policy(leg, (len(self.sent) - 1) * 10 + j) for j, leg in enumerate(legs)]

    def place_order(self, leg, key, expires_at=None):
        self.sent.append(("single", [leg], key, expires_at))
        return self._reply([leg])[0]

    def place_multi_leg(self, legs, key, expires_at=None):
        self.sent.append(("multi", list(legs), key, expires_at))
        return self._reply(legs)

    def cancel_all(self):
        self.cancels += 1
        return 0

    def order_fills(self, order_id):
        self.fill_reads += 1
        return self.fills[order_id]


@pytest.fixture
def live():
    now = [1_000.0]
    api = FakeOrderApi()
    ledger = Ledger(Store(":memory:"), "live", 99_500.0)
    keys = iter(f"key-{n}" for n in range(1000))
    ex = LiveExecutor(api, ledger, CFG, clock=lambda: now[0], new_key=lambda: next(keys))
    return ex, api, ledger, now


def entry(ex="d", qty=300, limit=0.585, race="S-TX", side="yes"):
    return Intent("conv", race, ex, side, "buy", qty, limit, "conv-entry", fair=0.625)


def basket(qty=100):
    return [Intent("arb", "S-OH", "od", "no", "buy", qty, 0.48, "arb-entry", group="arb:S-OH"),
            Intent("arb", "S-OH", "or", "no", "buy", qty, 0.50, "arb-entry", group="arb:S-OH")]


def test_an_entry_becomes_one_expiring_limit_order_booked_from_the_reply(live):
    ex, api, ledger, now = live
    fills = ex.execute([entry()], {})
    kind, legs, key, expires = api.sent[0]
    assert kind == "single" and key == "key-0" and expires == now[0] + CFG.live_order_expiry_s
    assert (legs[0].exchange_id, legs[0].side, legs[0].action, legs[0].qty, legs[0].price) == \
           ("d", "yes", "buy", 300, 0.585)
    assert [(f.mode, f.reason, f.qty, f.price, f.order_id, f.fair) for f in fills] == \
           [("live", "conv-entry", 300, 0.585, "o0", 0.625)]
    assert ledger.of("conv")[0].qty == 300 and ex.busy_races() == set()


def test_a_partly_filled_order_is_kept_busy_and_its_later_fills_are_collected_after_expiry(live):
    ex, api, ledger, now = live
    api.policy = lambda leg, n: OrderResult("o1", leg.exchange_id, True, 100, 58.0, leg.action, leg.side, 200)
    fills = ex.execute([entry()], {})
    assert [f.qty for f in fills] == [100] and ex.busy_races() == {"S-TX"} and ex.busy_exchanges() == {"d"}
    assert [o.order_id for o in ex.store.pending_orders()] == ["o1"]  # a restart would still collect it
    api.fills["o1"] = OrderFills("o1", 250, 0.582)  # 150 more filled while it rested
    now[0] += CFG.live_order_expiry_s
    assert ex.collect(now[0]) == [] and api.fill_reads == 0  # not before the expiry sweep has run
    now[0] += 30
    late = ex.collect(now[0])
    assert [(f.qty, f.order_id, f.reason) for f in late] == [(150, "o1", "conv-entry")]
    assert late[0].price == pytest.approx((250 * 0.582 - 58.0) / 150)
    assert ledger.of("conv")[0].qty == 250 and ex.busy_races() == set() and ex.store.pending_orders() == []


def test_an_order_that_filled_nothing_more_is_simply_closed(live):
    ex, api, ledger, now = live
    api.policy = lambda leg, n: OrderResult("o1", leg.exchange_id, True, 100, 58.0, leg.action, leg.side, 200)
    ex.execute([entry()], {})
    api.fills["o1"] = OrderFills("o1", 100, 0.58)
    assert ex.collect(now[0] + 100) == [] and ex.busy_races() == set()


def test_a_basket_goes_out_as_one_multi_leg_order_and_each_leg_is_booked_as_it_filled(live):
    ex, api, ledger, now = live
    api.policy = lambda leg, n: OrderResult(f"o{n}", leg.exchange_id, leg.exchange_id == "or",
                                            100 if leg.exchange_id == "od" else 60,
                                            (100 if leg.exchange_id == "od" else 60) * leg.price, leg.action, leg.side)
    fills = ex.execute(basket(), {})
    assert [s[0] for s in api.sent] == ["multi"] and len(api.sent[0][1]) == 2
    assert sorted((f.exchange_id, f.qty) for f in fills) == [("od", 100), ("or", 60)]
    assert ex.busy_races() == {"S-OH"}  # the "or" leg may still fill: the engine leaves the race alone


def test_a_sell_is_capped_at_what_is_held_and_nothing_held_sends_nothing(live):
    ex, api, ledger, now = live
    ledger.apply(Fill(1.0, "live", "conv", "S-TX", "d", "yes", "buy", 100, 0.58, "conv-entry"))
    ex.execute([Intent("conv", "S-TX", "d", "yes", "sell", 150, 0.62, "conv-exit"),
                Intent("conv", "S-GA", "g", "yes", "sell", 50, 0.62, "conv-exit")], {})
    assert [(s[1][0].exchange_id, s[1][0].qty) for s in api.sent] == [("d", 100)]
    assert ledger.holdings == {}


def test_limits_are_put_on_the_tick_and_inside_the_price_range(live):
    ex, api, ledger, now = live
    ledger.apply(Fill(1.0, "live", "conv", "S-TX", "d", "yes", "buy", 100, 0.10, "conv-entry"))
    ex.execute([Intent("conv", "S-TX", "d", "yes", "sell", 100, 0.0, "conv-stop"),
                entry(ex="g", race="S-GA", limit=0.5850000001)], {})
    assert [s[1][0].price for s in api.sent] == [0.005, 0.585]


def test_at_most_max_orders_per_tick_requests_go_out_in_intent_order(live):
    ex, api, ledger, now = live
    intents = [entry(ex=f"e{n}", race=f"S-{n}") for n in range(CFG.max_orders_per_tick + 1)] + basket()
    ex.execute(intents, {})
    assert [s[1][0].exchange_id for s in api.sent] == [f"e{n}" for n in range(CFG.max_orders_per_tick)]


def test_a_sell_the_engine_turned_into_a_buy_is_not_booked_and_waits_for_reconciliation(live):
    ex, api, ledger, now = live
    ledger.apply(Fill(1.0, "live", "conv", "S-TX", "d", "yes", "buy", 100, 0.58, "conv-entry"))
    api.policy = lambda leg, n: OrderResult("o1", leg.exchange_id, False, 100, 38.0, "buy", "no")
    assert ex.execute([Intent("conv", "S-TX", "d", "yes", "sell", 100, 0.62, "conv-exit")], {}) == []
    assert ledger.of("conv")[0].qty == 100 and "turned into" in ex.problems[0]
    assert ex.busy_exchanges() == {"d"} and [o.state for o in ex.uncertain()] == ["uncertain"]


@pytest.mark.parametrize("error,placed", [(SigError(400, "VALIDATION_ERROR", "insufficient funds"), False),
                                          (SigError(403, "TERMS_NOT_ACKNOWLEDGED", "accept"), False),
                                          (SigError(429, "RATE_LIMITED", "slow"), False),
                                          (SigError(502, "ORDER_STATUS_UNKNOWN", "?"), True),
                                          (SigError(409, "REQUEST_IN_FLIGHT", "busy"), True),
                                          (SigError(0, "NETWORK", "reset"), True),
                                          (SigError(503, "SERVICE_UNAVAILABLE", "x"), True)])
def test_a_failed_placement_is_either_dropped_or_kept_uncertain(live, error, placed):
    ex, api, ledger, now = live
    api.error = error
    assert ex.execute(basket(), {}) == [] and ex.problems
    assert placed_nothing(error) is not placed
    assert ex.busy_exchanges() == ({"od", "or"} if placed else set())
    assert len(ex.uncertain()) == (2 if placed else 0)


def test_an_uncertain_order_is_resolved_by_what_the_reconciliation_found(live):
    ex, api, ledger, now = live
    api.error = SigError(502, "ORDER_STATUS_UNKNOWN", "?")
    ex.execute([entry(qty=300, limit=0.585)], {})
    o = ex.uncertain()[0]
    f = ex.resolve(o, 120, now[0] + 60)
    assert (f.qty, f.price, f.reason, f.mode) == (120, 0.585, "conv-entry", "live")  # its limit: the worst case
    assert ledger.of("conv")[0].qty == 120 and ex.busy_exchanges() == set() and ex.store.pending_orders() == []
    api.error = SigError(0, "NETWORK", "reset")
    ex.execute([entry(ex="g", race="S-GA")], {})
    assert ex.resolve(ex.uncertain()[0], 0, now[0]) is None and ex.uncertain() == []


def test_a_no_op_buy_books_nothing(live):
    ex, api, ledger, now = live
    api.policy = lambda leg, n: OrderResult(None, leg.exchange_id, False, 0, 0.0)
    assert ex.execute([entry()], {}) == [] and ledger.holdings == {} and ex.busy_races() == set()


def test_a_half_exit_that_fills_in_pieces_still_counts_as_the_half(live):
    ex, api, ledger, now = live
    ledger.apply(Fill(1.0, "live", "conv", "S-TX", "d", "yes", "buy", 100, 0.58, "conv-entry"))
    api.policy = lambda leg, n: OrderResult("o1", leg.exchange_id, True, 30, 18.3, leg.action, leg.side, 20)
    ex.execute([Intent("conv", "S-TX", "d", "yes", "sell", 50, 0.61, "conv-half")], {})
    assert ledger.of("conv")[0].half_taken is False
    api.fills["o1"] = OrderFills("o1", 50, 0.61)
    ex.collect(now[0] + 100)
    h = ledger.of("conv")[0]
    assert h.qty == 50 and h.half_taken is True


def test_start_cancels_everything_and_collects_what_the_last_run_left_open(tmp_path):
    store = Store(tmp_path / "db.sqlite")
    ledger = Ledger(store, "live", 99_500.0)
    i = entry()
    o = LiveOrder.of(i, "old-key", "o9", placed_at=10.0, expires_at=25.0)
    o.booked_qty, o.booked_notional = 100, 58.0
    ledger.apply(Fill(10.0, "live", "conv", "S-TX", "d", "yes", "buy", 100, 0.58, "conv-entry", "o9", 0.625))
    store.save_order(o)
    api = FakeOrderApi()
    api.fills["o9"] = OrderFills("o9", 160, 0.581)
    ex = LiveExecutor(api, ledger, CFG, clock=lambda: 30.0)
    assert ex.busy_races() == {"S-TX"}  # known at once, before start() runs
    late = ex.start()
    assert api.cancels == 1 and [f.qty for f in late] == [60] and ledger.of("conv")[0].qty == 160
    assert ex.busy_races() == set()


def test_a_failed_late_fill_read_is_retried_next_cycle(live):
    ex, api, ledger, now = live
    api.policy = lambda leg, n: OrderResult("o1", leg.exchange_id, True, 100, 58.0, leg.action, leg.side, 200)
    ex.execute([entry()], {})

    def down(order_id):
        raise SigError(503, "SERVICE_UNAVAILABLE", "reporting")
    api.order_fills = down
    assert ex.collect(now[0] + 100) == [] and ex.busy_races() == {"S-TX"}
    api.order_fills = lambda order_id: OrderFills("o1", 120, 0.58)
    assert [f.qty for f in ex.collect(now[0] + 120)] == [20]


def test_collect_with_infinite_time_takes_every_open_order(live):
    ex, api, ledger, now = live
    api.policy = lambda leg, n: OrderResult("o1", leg.exchange_id, True, 100, 58.0, leg.action, leg.side, 200)
    ex.execute([entry()], {})
    api.fills["o1"] = OrderFills("o1", 100, 0.58)
    ex.collect(math.inf)
    assert ex.busy_races() == set()


def test_the_order_cap_must_fit_the_write_budget():
    with pytest.raises(ConfigError):  # 8 orders every 15 s is 32 a minute: over WRITE_BUDGET=25
        load_settings({"SIG_API_KEY": "k", "TOURNAMENT_SLUG": "t", "MAX_ORDERS_PER_TICK": "8"})


def test_an_order_is_on_record_before_it_is_sent(live):
    ex, api, ledger, now = live
    seen = []
    send = api.place_order

    def spy(leg, key, expires_at=None):
        seen.append([(o.state, o.exchange_id) for o in ex.store.pending_orders()])
        return send(leg, key, expires_at)
    api.place_order = spy
    ex.execute([entry()], {})
    assert seen == [[("uncertain", "d")]]  # had the process died here, the reconciliation would still know
    assert ex.store.pending_orders() == [] and ex.busy_exchanges() == set()
```

- [ ] **Step 2: Run them to see them fail**

Run: `.venv/Scripts/python -m pytest -q tests/test_live.py`
Expected: FAIL: collection error, `ModuleNotFoundError: No module named 'sigbot.live'`

- [ ] **Step 3: Implement**

In `src/sigbot/config.py`, apply these replacements in order (each **Find** block occurs exactly once):

1. Find:

```python
    min_order_qty: int = 25
    paper_start_cash: float = 100_000.0
    # arbitrage (NO baskets)
    arb_min_profit: float = 0.005
```

   Replace with:

```python
    min_order_qty: int = 25
    paper_start_cash: float = 100_000.0
    # live trading: orders take what the book shows; a remainder rests LIVE_ORDER_EXPIRY_S, then expires
    live_order_expiry_s: float = 15.0
    max_orders_per_tick: int = 5  # order requests per cycle (the account allows 30 writes a minute)
    # arbitrage (NO baskets)
    arb_min_profit: float = 0.005
```

2. Find:

```python
    positive = ("read_budget", "write_budget", "sig_poll_s", "ref_poll_s", "ref_max_age_s", "min_order_qty",
                "paper_start_cash", "arb_max_sets", "kalshi_min_oi", "poly_min_depth", "catalog_refresh_s",
                "fair_outage_alert_s", "conv_max_hold_h", "arb_min_profit", "conv_min_edge", "conv_stop")
    non_negative = ("conv_exit_band", "conv_unc_mult", "cash_floor", "max_books_per_tick", "conv_stop_cooldown_h")
    fractions = ("race_cap_frac", "arb_cap_frac", "net_cap_frac", "daily_loss_frac", "arb_depth_frac",
```

   Replace with:

```python
    positive = ("read_budget", "write_budget", "sig_poll_s", "ref_poll_s", "ref_max_age_s", "min_order_qty",
                "paper_start_cash", "arb_max_sets", "kalshi_min_oi", "poly_min_depth", "catalog_refresh_s",
                "fair_outage_alert_s", "conv_max_hold_h", "arb_min_profit", "conv_min_edge", "conv_stop",
                "live_order_expiry_s", "max_orders_per_tick")
    non_negative = ("conv_exit_band", "conv_unc_mult", "cash_floor", "max_books_per_tick", "conv_stop_cooldown_h")
    fractions = ("race_cap_frac", "arb_cap_frac", "net_cap_frac", "daily_loss_frac", "arb_depth_frac",
```

3. Find:

```python

    # Budget ceiling checks (account per-minute limits)
    if s.read_budget > 100 or s.write_budget > 30:
        raise ConfigError(f"READ_BUDGET must be <= 100 and WRITE_BUDGET <= 30 (the account's per-minute limits), not {s.read_budget}/{s.write_budget}")
```

   Replace with:

```python

    # Budget ceiling checks (account per-minute limits)
    if s.max_orders_per_tick * 60 / s.sig_poll_s > s.write_budget:
        raise ConfigError(f"MAX_ORDERS_PER_TICK={s.max_orders_per_tick} every {s.sig_poll_s:g} s exceeds "
                          f"WRITE_BUDGET={s.write_budget} a minute")
    if s.read_budget > 100 or s.write_budget > 30:
        raise ConfigError(f"READ_BUDGET must be <= 100 and WRITE_BUDGET <= 30 (the account's per-minute limits), not {s.read_budget}/{s.write_budget}")
```

Create `src/sigbot/live.py`:

```python
"""Live trading: approved intents become real limit orders on the tournament's book.

Orders take what the book shows, like practice mode, and expire LIVE_ORDER_EXPIRY_S after placement, so
nothing rests for long. What an order fills at placement is booked at once from the reply. An order still
resting is kept (in the store, so a restart keeps it too) and its later fills are read once the exchange's
expiry sweep has closed it (`collect`). Until then its race is busy: the engine sends nothing else there, so an
exit can never oversell a position that a resting order is still changing.
A basket's legs go out as one multi-leg order (all placed or none). Each leg then fills on its own, so a basket
can come out uneven; the engine repairs that.
Every order is on record as `uncertain` before it is sent, and updated from the reply: a placement that failed in
a way that may still have traded (network, 5xx, unknown status after the client's retries), or a process that died
mid-request, leaves it `uncertain`, and its exchange stays busy until the reconciliation reads the position.
At most MAX_ORDERS_PER_TICK requests go out per cycle (the account allows 30 writes a minute). The engine lists
exits first, so they go first.
"""
from __future__ import annotations

import logging
import math
import time
from dataclasses import replace
from typing import Callable, Dict, List, Mapping, Optional, Set

from .config import Settings
from .ledger import Ledger
from .ledger_types import Fill, Intent, LiveOrder
from .sig.api import OrderLeg
from .sig.client import SigError, new_idempotency_key
from .sig.models import TICK, Book, OrderResult, check_side
from .strategies.book import tick_down, tick_up

log = logging.getLogger(__name__)
COLLECT_GRACE_S = 10.0  # the exchange closes expired orders in a sweep that runs every few seconds


def placed_nothing(e: SigError) -> bool:
    """True when the API's answer says the order was not placed: a 429 (throttled before placing) or another 4xx
    (rejected). A 5xx, a lost connection or a request still in flight may have traded."""
    if e.code == "REQUEST_IN_FLIGHT":
        return False
    return e.status == 429 or 400 <= e.status < 500


class LiveExecutor:
    mode = "live"

    def __init__(self, api, ledger: Ledger, cfg: Settings, clock: Callable[[], float] = time.time,
                 new_key: Callable[[], str] = new_idempotency_key):
        self.api, self.ledger, self.cfg, self.clock, self.new_key = api, ledger, cfg, clock, new_key
        self.store = ledger.store
        self.orders: Dict[str, LiveOrder] = {o.key: o for o in self.store.pending_orders()}
        self.problems: List[str] = []  # for the engine to report

    # ---- what the engine must leave alone ----

    def busy_exchanges(self) -> Set[str]:
        return {o.exchange_id for o in self.orders.values()}

    def busy_races(self) -> Set[str]:
        return {o.race for o in self.orders.values()}

    def uncertain(self) -> List[LiveOrder]:
        return [o for o in self.orders.values() if o.state == "uncertain"]

    # ---- start-up and /stop ----

    def start(self) -> List[Fill]:
        """Pull everything resting (a crash may have left orders), then book what the last run's orders filled."""
        self.api.cancel_all()
        return self.collect(math.inf)

    def cancel_all(self) -> None:
        self.api.cancel_all()

    # ---- placing ----

    def _leg(self, i: Intent) -> Optional[OrderLeg]:
        """The order to send, or None when there is nothing sensible to send. Limits move to the tick in the safe
        direction (a buy never pays more, a sell never takes less than the intent allows)."""
        check_side(i.side, i.action)
        qty = int(i.qty)
        if i.action == "sell":  # never more than held: the exchange would turn the rest into a buy of the other side
            held = self.ledger.holdings.get((i.strategy, i.race, i.exchange_id, i.side))
            qty = min(qty, int(held.qty) if held else 0)
            limit = max(TICK, tick_up(i.limit))
            if limit > 1 - TICK + 1e-9:
                return None
        else:
            limit = min(1 - TICK, tick_down(i.limit))
            if limit < TICK - 1e-9:
                return None
        return OrderLeg(i.exchange_id, i.side, i.action, qty, round(limit, 3)) if qty >= 1 else None

    def execute(self, intents: List[Intent], books: Mapping[str, Book]) -> List[Fill]:
        """`books` is not needed: the exchange fills each order against its own book."""
        groups: Dict[str, List[Intent]] = {}
        for n, i in enumerate(intents):
            groups.setdefault(i.group or f"single:{n}", []).append(i)
        fills: List[Fill] = []
        sent = 0
        for group in groups.values():
            if sent >= self.cfg.max_orders_per_tick:
                log.info("order cap reached: %d intent groups wait for the next cycle", len(groups) - sent)
                break
            legs = [self._leg(i) for i in group]
            if any(leg is None for leg in legs):
                continue
            sent += 1
            fills += self._place(group, legs)  # type: ignore[arg-type]
        return fills

    def _place(self, group: List[Intent], legs: List[OrderLeg]) -> List[Fill]:
        now = self.clock()
        key = self.new_key()
        expires = now + self.cfg.live_order_expiry_s
        sized = [replace(i, qty=leg.qty, limit=leg.price) for i, leg in zip(group, legs)]
        records = [LiveOrder.of(i, f"{key}#{n}", None, now, expires, state="uncertain") for n, i in enumerate(sized)]
        for o in records:  # on record before it is sent: a process that dies mid-request still leaves a trace
            self._keep(o)
        try:
            if len(legs) == 1:
                results = [self.api.place_order(legs[0], key, expires)]
            else:
                results = self.api.place_multi_leg(legs, key, expires)
        except ValueError as e:  # refused before sending: a bug to report, not a reason to stop trading
            for o in records:
                self._done(o)
            self._problem(f"{group[0].race} {group[0].reason} not sent: {e}")
            return []
        except SigError as e:
            if placed_nothing(e):
                for o in records:
                    self._done(o)
                self._problem(f"{group[0].race} {group[0].reason} rejected: {e.code} {e.message}")
            else:
                self._problem(f"{group[0].race} {group[0].reason}: placement outcome unknown ({e.code}); "
                              "the next reconciliation decides")
            return []
        fills: List[Fill] = []
        for o, i, r in zip(records, sized, results):
            fills += self._book(o, i, r, now)
        return fills

    def _book(self, o: LiveOrder, i: Intent, r: OrderResult, now: float) -> List[Fill]:
        """Book what the reply says traded, then settle the order's record: open (collect its later fills),
        uncertain (leave it to the reconciliation), or done."""
        o.order_id = r.order_id
        if (r.action or i.action) != i.action or (r.side or i.side) != i.side:
            # A sell the exchange canonicalized into the complement buy: it held less than the ledger says. The
            # reconciliation reads the position and fixes the books; until then the exchange is left alone.
            self._keep(o)
            self._problem(f"{i.race}: {i.action} {i.side.upper()} x{i.qty} turned into {r.action} "
                          f"{str(r.side).upper()} by the exchange; the books are fixed at the next reconciliation")
            return []
        fills: List[Fill] = []
        price = r.avg_price
        if r.quantity_traded > 0 and price is not None:
            f = Fill(now, self.mode, i.strategy, i.race, i.exchange_id, i.side, i.action, r.quantity_traded,
                     round(min(1.0, max(0.0, price)), 6), i.reason, r.order_id, i.fair)
            try:
                self.ledger.apply(f)
            except ValueError as e:  # the books disagree with the exchange: leave it to the reconciliation
                self._keep(o)
                self._problem(f"{i.race}: fill of order {r.order_id} not booked ({e})")
                return []
            fills.append(f)
        if r.open and r.order_id is not None:
            o.state, o.booked_qty, o.booked_notional = "open", r.quantity_traded, r.total_cost
            self._keep(o)
            return fills
        if i.reason == "conv-half" and r.quantity_traded >= i.qty - 1e-9:
            self.ledger.mark_half_taken((i.strategy, i.race, i.exchange_id, i.side))
        self._done(o)
        return fills

    # ---- after placement ----

    def collect(self, now: float) -> List[Fill]:
        """Book what resting orders filled after placement, once the expiry sweep has closed them. A failed read is
        retried next cycle; the race stays busy meanwhile."""
        fills: List[Fill] = []
        for o in sorted(self.orders.values(), key=lambda o: o.placed_at):
            if o.state != "open" or now < o.expires_at + COLLECT_GRACE_S:
                continue
            try:
                of = self.api.order_fills(o.order_id)
            except SigError as e:
                log.warning("fills of order %s not read yet: %s", o.order_id, e)
                continue
            extra = of.filled - o.booked_qty
            if extra > 1e-9 and of.avg_price is not None:
                price = (of.filled * of.avg_price - o.booked_notional) / extra
                f = Fill(self.clock(), self.mode, o.strategy, o.race, o.exchange_id, o.side, o.action, extra,
                         round(min(1.0, max(0.0, price)), 6), o.reason, o.order_id, o.fair)
                try:
                    self.ledger.apply(f)
                except ValueError as e:  # e.g. the holding settled meanwhile: the reconciliation sorts it out
                    self._problem(f"{o.race}: late fill of order {o.order_id} not booked ({e})")
                else:
                    fills.append(f)
            if o.reason == "conv-half" and of.filled >= o.qty - 1e-9:
                self.ledger.mark_half_taken((o.strategy, o.race, o.exchange_id, o.side))
            o.booked_qty, o.booked_notional = of.filled, of.filled * (of.avg_price or 0.0)
            self._done(o)
        return fills

    def resolve(self, o: LiveOrder, qty: float, now: float) -> Optional[Fill]:
        """The reconciliation found what an uncertain placement did: `qty` shares traded (0 when it never went
        through). They are booked at its limit, the worst price it could have had."""
        f = None
        if qty >= 1:
            f = Fill(now, self.mode, o.strategy, o.race, o.exchange_id, o.side, o.action, qty, o.limit, o.reason,
                     o.order_id, o.fair)
            self.ledger.apply(f)
        self._done(o)
        return f

    def drop(self, o: LiveOrder) -> None:
        """The reconciliation fixed the books another way: nothing more to account for."""
        self._done(o)

    def _keep(self, o: LiveOrder) -> None:
        self.orders[o.key] = o
        self.store.save_order(o)

    def _done(self, o: LiveOrder) -> None:
        o.state = "done"
        self.store.save_order(o)
        self.orders.pop(o.key, None)

    def _problem(self, text: str) -> None:
        log.warning("live: %s", text)
        self.problems.append(text)
```

- [ ] **Step 4: Run the tests**

Run: `.venv/Scripts/python -m pytest -q tests/test_live.py`
Expected: 23 passed. Then the whole suite: `.venv/Scripts/python -m pytest -q`
Expected: 311 passed.

- [ ] **Step 5: Commit**

```bash
git add src/sigbot/config.py src/sigbot/live.py tests/test_live.py
git commit -F - <<'EOF'
feat: live executor - expiring limit orders, multi-leg baskets, late fills, uncertain placements
EOF
```

### Task 4: Reconciliation

Every RECONCILE_S (Task 6 wires it) the exchange's positions and balance are compared with the books. The owner's own positions (`external`, saved) are kept apart: the first look takes every position the bot does not hold as the owner's (the account already holds about 500 SUSQies bought by hand), and a later change on an exchange the bot holds nothing on is the owner trading by hand. Position reports can lag fills, so a difference must be seen twice in a row, unchanged, before anything is done. A bot position that vanished entirely is first taken for a market that settled (the engine re-reads the market list). Any other difference corrects the bot's books to the exchange and is reported as a mismatch (the engine pauses entries). Cash becomes the exchange's balance.

**Files:**
- Create: `src/sigbot/reconcile.py`
- Create: `tests/test_reconcile.py`

**Interfaces:**
- Consumes: Task 2 (`Ledger.net_by_exchange`, `sync_cash`), Task 3 (`LiveExecutor.orders`, `uncertain()`, `resolve()`, `COLLECT_GRACE_S`), Plan 1 (`SigApi.positions() -> List[HeldPosition]`, `Ledger.apply`).
- Produces: `sigbot.reconcile`: `EXTERNAL_KEY = 'live:external'`, `ReconcileResult(mismatches, notes, cash_drift, refresh_catalog)`, `Reconciler(api, ledger, executor)` with `.external: Optional[Dict[str, float]]`, `blocked_exchanges() -> Set[str]`, `run(now, closed=frozenset()) -> ReconcileResult` (raises SigError when the positions cannot be read).

- [ ] **Step 1: Write the failing tests**

Create `tests/test_reconcile.py`:

```python
import pytest

from sigbot.config import load_settings
from sigbot.ledger import Ledger
from sigbot.ledger_types import Fill, Intent
from sigbot.live import LiveExecutor
from sigbot.reconcile import Reconciler
from sigbot.sig.client import SigError
from sigbot.sig.models import HeldPosition, OrderResult
from sigbot.store import Store

CFG = load_settings({"SIG_API_KEY": "k", "TOURNAMENT_SLUG": "t", "STAGE": "live10"})


class FakeApi:
    def __init__(self):
        self.pos = {}  # exchange → signed quantity
        self.settled = set()
        self.cash = 99_500.0
        self.error = None
        self.policy = None

    def positions(self):
        return [HeldPosition(ex, "m", "t", q, 0.40, 0.5, ex in self.settled) for ex, q in self.pos.items()]

    def balance(self):
        return self.cash

    def place_order(self, leg, key, expires_at=None):
        if self.error:
            raise self.error
        return self.policy(leg)

    def cancel_all(self):
        return 0


@pytest.fixture
def world():
    api = FakeApi()
    store = Store(":memory:")
    ledger = Ledger(store, "live", 99_500.0)
    ex = LiveExecutor(api, ledger, CFG, clock=lambda: 1_000.0)
    return Reconciler(api, ledger, ex), api, ledger, ex


def hold(ledger, qty, ex="d", side="yes", strategy="conv", race="S-TX", price=0.58):
    ledger.apply(Fill(1.0, "live", strategy, race, ex, side, "buy", qty, price, "conv-entry"))


def test_the_first_run_takes_every_position_as_the_owners_and_syncs_cash(world):
    rec, api, ledger, _ = world
    api.pos = {"x": 850, "y": -120}
    api.cash = 99_480.25
    r = rec.run(100.0)
    assert rec.external == {"x": 850, "y": -120} and r.mismatches == [] and ledger.cash == 99_480.25
    assert Reconciler(api, ledger, world[3]).external == {"x": 850, "y": -120}  # saved in the store


def test_matching_books_change_nothing(world):
    rec, api, ledger, _ = world
    rec.run(100.0)
    hold(ledger, 300)
    api.pos = {"d": 300}
    for t in (160.0, 220.0):
        r = rec.run(t)
        assert r.mismatches == [] and r.notes == [] and ledger.of("conv")[0].qty == 300


def test_a_hand_trade_where_the_bot_holds_nothing_becomes_the_owners_after_two_sightings(world):
    rec, api, ledger, _ = world
    rec.run(100.0)
    api.pos = {"g": 400}
    assert rec.run(160.0).notes == [] and rec.external == {}  # once could be a lagging report
    r = rec.run(220.0)
    assert rec.external == {"g": 400} and "by hand" in r.notes[0] and r.mismatches == []


def test_missing_bot_shares_are_booked_and_pause_entries(world):
    rec, api, ledger, _ = world
    rec.run(100.0)
    hold(ledger, 300)
    api.pos = {"d": 450}
    assert rec.run(160.0).mismatches == []
    r = rec.run(220.0)
    assert ledger.of("conv")[0].qty == 450 and "S-TX" in r.mismatches[0]
    assert ledger.store.fills("live")[-1].reason == "reconcile"


def test_bot_shares_the_exchange_does_not_have_are_removed(world):
    rec, api, ledger, _ = world
    rec.run(100.0)
    hold(ledger, 300)
    api.pos = {"d": 100}
    rec.run(160.0)
    r = rec.run(220.0)
    assert ledger.of("conv")[0].qty == 100 and r.mismatches


def test_an_opposite_position_left_over_goes_to_the_owner(world):
    rec, api, ledger, _ = world
    rec.run(100.0)
    hold(ledger, 300)
    api.pos = {"d": -40}  # the exchange turned an oversized sell into a NO buy
    rec.run(160.0)
    r = rec.run(220.0)
    assert ledger.holdings == {} and rec.external == {"d": -40} and r.mismatches


def test_an_exchange_with_a_resting_order_is_left_alone(world):
    rec, api, ledger, ex = world
    rec.run(100.0)
    api.policy = lambda leg: OrderResult("o1", leg.exchange_id, True, 100, 58.0, leg.action, leg.side, 200)
    ex.execute([Intent("conv", "S-TX", "d", "yes", "buy", 300, 0.585, "conv-entry")], {})
    api.pos = {"d": 180}  # more filled while it rests: collect() books it after expiry
    for t in (1_005.0, 1_065.0):
        assert rec.run(t).mismatches == []
    assert ledger.of("conv")[0].qty == 100


def test_an_uncertain_order_is_resolved_from_the_position(world):
    rec, api, ledger, ex = world
    rec.run(100.0)
    api.error = SigError(502, "ORDER_STATUS_UNKNOWN", "?")
    ex.execute([Intent("conv", "S-TX", "d", "yes", "buy", 300, 0.585, "conv-entry")], {})
    api.pos = {"d": 300}
    assert rec.run(1_005.0).notes == []  # not ripe: the order might still be resting
    rec.run(1_030.0)
    r = rec.run(1_090.0)
    assert ledger.of("conv")[0].qty == 300 and ledger.of("conv")[0].avg == 0.585
    assert r.mismatches == [] and ex.uncertain() == [] and "went through" in r.notes[0]


def test_an_uncertain_order_that_never_traded_is_dropped(world):
    rec, api, ledger, ex = world
    rec.run(100.0)
    api.error = SigError(0, "NETWORK", "reset")
    ex.execute([Intent("conv", "S-TX", "d", "yes", "buy", 300, 0.585, "conv-entry")], {})
    rec.run(1_030.0)
    rec.run(1_090.0)
    assert ex.uncertain() == [] and ledger.holdings == {} and ex.busy_exchanges() == set()


def test_settled_and_closed_markets_are_left_to_the_settlement(world):
    rec, api, ledger, _ = world
    api.pos = {"x": 850}
    rec.run(100.0)
    hold(ledger, 300)
    hold(ledger, 200, ex="c", race="S-GA")
    api.pos = {"x": 850, "d": 0, "c": 0}
    api.settled = {"x", "d"}
    for t in (160.0, 220.0):
        assert rec.run(t, closed={"c"}).mismatches == []
    assert rec.external == {} and len(ledger.of("conv")) == 2  # x settled: no longer the owner's


def test_unreadable_positions_raise_for_the_engine_to_report(world):
    rec, api, ledger, _ = world

    def conflict():
        raise SigError(409, "CONFLICT", "no valuation yet")
    api.positions = conflict
    with pytest.raises(SigError):
        rec.run(100.0)


def test_a_difference_seen_only_once_is_left_alone(world):
    rec, api, ledger, _ = world
    rec.run(100.0)
    hold(ledger, 300)
    api.pos = {"d": 450}  # a report briefly out of step with the fills
    rec.run(160.0)
    api.pos = {"d": 300}
    assert rec.run(220.0).mismatches == [] and ledger.of("conv")[0].qty == 300


def test_a_vanished_position_is_first_taken_for_a_settled_market(world):
    rec, api, ledger, _ = world
    rec.run(100.0)
    hold(ledger, 300)
    api.pos = {}  # the row is gone, not flagged settled
    rec.run(160.0)
    r = rec.run(220.0)
    assert r.refresh_catalog and r.mismatches == [] and ledger.of("conv")[0].qty == 300
    rec.run(280.0)
    r = rec.run(340.0)  # the market list did not settle it: now it is a mismatch
    assert r.mismatches and ledger.holdings == {}
```

- [ ] **Step 2: Run them to see them fail**

Run: `.venv/Scripts/python -m pytest -q tests/test_reconcile.py`
Expected: FAIL: collection error, `ModuleNotFoundError: No module named 'sigbot.reconcile'`

- [ ] **Step 3: Implement**

Create `src/sigbot/reconcile.py`:

```python
"""Live trading: every RECONCILE_S the exchange's positions and balance are compared with the bot's books.

Per exchange, the exchange's signed position (YES +, NO -) should equal the bot's own net position plus the
owner's (`external`, saved in the store). Exchanges with a resting order, or an uncertain one not yet past its
expiry, are skipped until the executor has accounted for them; settled or closed markets are left to the
market-list refresh, which books the payout. Position reports can lag the fills for a moment, so a difference must
be seen twice in a row, unchanged, before anything is done about it:
  - an uncertain placement (live.py) whose exchange moved its way is resolved: up to its size is booked at its
    limit; one that left no trace is dropped;
  - a difference on an exchange where the bot held nothing is the owner trading by hand: it joins `external`,
    and the engine keeps out of that race from then on;
  - a bot position that vanished entirely most likely settled before the market list showed it: the engine
    re-reads the list (which books the payout), and only a later sighting counts as a mismatch;
  - any other difference is a real mismatch: the bot's books are set to what the exchange holds (a position on
    the opposite side goes to the owner's), new entries pause, and the owner is asked to look and /resume.
The first reconciliation of a live ledger takes every position the bot does not hold as the owner's.
Cash is then set to the exchange's balance.
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set

from .ledger import Ledger
from .ledger_types import Fill
from .live import COLLECT_GRACE_S, LiveExecutor

log = logging.getLogger(__name__)
EXTERNAL_KEY = "live:external"


@dataclass
class ReconcileResult:
    mismatches: List[str] = field(default_factory=list)  # pause entries and alert
    notes: List[str] = field(default_factory=list)  # worth a message, nothing to fix
    cash_drift: float = 0.0
    refresh_catalog: bool = False  # a held position vanished: re-read the market list before believing it


class Reconciler:
    def __init__(self, api, ledger: Ledger, executor: LiveExecutor):
        self.api, self.ledger, self.executor = api, ledger, executor
        self.store = ledger.store
        saved = self.store.get_kv(EXTERNAL_KEY)
        self.external: Optional[Dict[str, float]] = None if saved is None else json.loads(saved)
        self._vanished: Set[str] = set()  # exchanges whose position vanished once already (settled?)
        self._seen: Dict[str, float] = {}  # exchange → the difference found last time

    def blocked_exchanges(self) -> Set[str]:
        """Exchanges where the owner holds a position: the engine keeps out of their races."""
        return {ex for ex, q in (self.external or {}).items() if abs(q) >= 0.5}

    def run(self, now: float, closed: Set[str] = frozenset()) -> ReconcileResult:
        """`closed`: exchanges whose market is no longer open in the bot's market list. Raises SigError when the
        positions cannot be read (the API answers 409 while a holding has no valuation): retried next time."""
        positions = self.api.positions()
        actual = {p.exchange_id: p.quantity for p in positions if not p.settled}
        skip = {p.exchange_id for p in positions if p.settled} | set(closed)
        avg_cost = {p.exchange_id: p.avg_cost for p in positions}
        bot = self.ledger.net_by_exchange()
        result = ReconcileResult()
        if self.external is None:  # the live ledger's first look: whatever the bot does not hold is the owner's
            self.external = {ex: q for ex, q in actual.items() if abs(q) >= 0.5 and abs(bot.get(ex, 0.0)) < 0.5}
            if self.external:
                result.notes.append(f"Your own positions on {len(self.external)} exchanges are left alone: "
                                    "the bot stays out of those races.")
        external = self.external
        for ex in [ex for ex in external if ex in skip]:  # settled: the position is gone
            del external[ex]
        busy = {o.exchange_id for o in self.executor.orders.values() if o.state == "open"}
        busy |= {o.exchange_id for o in self.executor.uncertain() if now < o.expires_at + COLLECT_GRACE_S}
        uncertain = {o.exchange_id for o in self.executor.uncertain()}
        for ex in sorted(set(actual) | set(bot) | set(external) | uncertain):
            if ex in skip or ex in busy:
                self._seen.pop(ex, None)
                continue
            diff = round(actual.get(ex, 0.0) - external.get(ex, 0.0) - bot.get(ex, 0.0), 6)
            pending = [o for o in self.executor.uncertain() if o.exchange_id == ex]
            if abs(diff) < 0.5 and not pending:
                self._seen.pop(ex, None)
                self._vanished.discard(ex)
                continue
            if self._seen.get(ex) != diff:  # first sighting: the reports may still be catching up
                self._seen[ex] = diff
                continue
            del self._seen[ex]
            self._settle(ex, diff, pending, actual.get(ex, 0.0), avg_cost.get(ex), bot, result, now)
        for ex in [ex for ex in self._seen
                   if ex not in actual and ex not in bot and ex not in external and ex not in uncertain]:
            del self._seen[ex]
        self.store.set_kv(EXTERNAL_KEY, json.dumps(external, sort_keys=True))
        result.cash_drift = self.ledger.sync_cash(self.api.balance())
        if abs(result.cash_drift) >= 1:
            log.info("cash synced to the exchange balance (%+.2f)", result.cash_drift)
        return result

    def _settle(self, ex: str, diff: float, pending, actual: float, avg_cost: Optional[float],
                bot: Dict[str, float], result: ReconcileResult, now: float) -> None:
        held = [h for h in self.ledger.snapshot() if h.exchange_id == ex]
        source = held[0] if held else pending[0] if pending else None
        owner = (source.strategy, source.race) if source else None
        for o in pending:  # an uncertain placement explains a move its way, up to its size
            sign = (1 if o.side == "yes" else -1) * (1 if o.action == "buy" else -1)
            qty = min(o.qty, int(diff * sign)) if diff * sign >= 1 else 0
            if qty and o.action == "sell":
                h = self.ledger.holdings.get((o.strategy, o.race, o.exchange_id, o.side))
                qty = min(qty, int(h.qty) if h else 0)
            self.executor.resolve(o, qty, now)
            diff = round(diff - sign * qty, 6)
            if qty:
                result.notes.append(f"{o.race}: an order whose outcome was unknown went through ({o.action} "
                                    f"{qty} {o.side.upper()} on {ex}); booked at its limit {o.limit:.3f}")
        if abs(diff) < 0.5:
            return
        if abs(bot.get(ex, 0.0)) < 0.5 and not pending:  # the bot held nothing here: the owner traded by hand
            self.external[ex] = round(self.external.get(ex, 0.0) + diff, 6)  # type: ignore[index]
            result.notes.append(f"Exchange {ex}: you traded {diff:+.0f} by hand; the bot stays out of that race.")
            return
        if abs(actual) < 0.5 and not pending and ex not in self._vanished:
            self._vanished.add(ex)  # gone entirely: most likely settled; the market list decides first
            result.refresh_catalog = True
            return
        self._vanished.discard(ex)
        expected = round(actual - diff, 6)
        external = self.external if self.external is not None else {}
        self._correct(ex, round(actual - external.get(ex, 0.0), 6), avg_cost, now)
        result.mismatches.append(f"{owner[1] if owner else ex}: the exchange holds {actual:+.0f} on {ex}, the books "
                                 f"said {expected:+.0f}. Books corrected; new entries paused. Check, then /resume.")

    def _correct(self, ex: str, target: float, avg_cost: Optional[float], now: float) -> None:
        """Set the bot's position on `ex` to `target` (signed). Shares on the opposite side go to the owner's."""
        side = "yes" if target > 0 else "no"
        want = abs(target)
        price = avg_cost if avg_cost is not None and 0 < avg_cost < 1 else 0.5
        kept = False
        for h in [h for h in self.ledger.snapshot() if h.exchange_id == ex]:
            if h.side == side and not kept:
                kept = True
                if want > h.qty + 1e-9:
                    self._fill(h.strategy, h.race, ex, side, "buy", want - h.qty, price, now)
                elif want < h.qty - 1e-9:
                    self._fill(h.strategy, h.race, ex, side, "sell", h.qty - want, h.avg, now)
            else:
                self._fill(h.strategy, h.race, ex, h.side, "sell", h.qty, h.avg, now)
        if not kept and want >= 0.5:  # what is left is on a side the bot never chose: the owner's to decide
            self.external[ex] = round(self.external.get(ex, 0.0) + target, 6)  # type: ignore[index]

    def _fill(self, strategy: str, race: str, ex: str, side: str, action: str, qty: float, price: float,
              now: float) -> None:
        self.ledger.apply(Fill(now, self.ledger.mode, strategy, race, ex, side, action, qty, round(price, 6),
                               "reconcile"))
```

- [ ] **Step 4: Run the tests**

Run: `.venv/Scripts/python -m pytest -q tests/test_reconcile.py`
Expected: 13 passed. Then the whole suite: `.venv/Scripts/python -m pytest -q`
Expected: 324 passed.

- [ ] **Step 5: Commit**

```bash
git add src/sigbot/reconcile.py tests/test_reconcile.py
git commit -F - <<'EOF'
feat: reconciliation - positions and balance from the exchange, owner's positions kept apart
EOF
```

### Task 5: Uneven basket repair

Live, each leg of a basket's multi-leg order fills on its own, so a basket can come out uneven (spec §3.1). Until ARB_REPAIR_S (2 minutes): buy every short leg up to the longest, all at once and only if the completed sets cost at most break-even + ARB_REPAIR_SLACK (0.02) each at what the books offer now. After: sell each leg's excess over the shortest into what its book bids. A repair buy completes a basket already held, so it is not an entry: the risk limits pass it even when paused.

**Files:**
- Modify: `src/sigbot/config.py`
- Modify: `src/sigbot/ledger_types.py`
- Modify: `src/sigbot/strategies/arb.py`
- Create: `tests/test_arb_repair.py`

**Interfaces:**
- Consumes (Plan 1): `Race`, `Holding`, `Intent`, `Book.ladder`, `RiskManager.approve`.
- Produces: `strategies.arb.REPAIR = 'arb-repair'`, `UNWIND = 'arb-unwind'`, `uneven(race, holdings) -> bool`, `repair_intents(race, holdings, books, cfg, give_up: bool) -> List[Intent]` (groups `repair:<race>` / `unwind:<race>`); `Intent.is_entry` is False for `arb-repair`. Settings `arb_repair_s = 120.0`, `arb_repair_slack = 0.02`.

- [ ] **Step 1: Write the failing tests**

Create `tests/test_arb_repair.py`:

```python
import pytest

from sigbot.catalog import Leg, Race
from sigbot.config import load_settings
from sigbot.ledger import Ledger
from sigbot.ledger_types import Holding, Intent
from sigbot.risk import RiskManager, RiskState
from sigbot.sig.models import Book, Level
from sigbot.store import Store
from sigbot.strategies import arb

CFG = load_settings({"SIG_API_KEY": "k", "TOURNAMENT_SLUG": "t", "STAGE": "live10"})
RACE = Race("S-OH", (Leg("S-OH", "D", "m1", "od", "D"), Leg("S-OH", "R", "m2", "or", "R")))
THREE = Race("S-NE", (Leg("S-NE", "D", "m1", "a", "D"), Leg("S-NE", "R", "m2", "b", "R"),
                      Leg("S-NE", "I", "m3", "c", "I")))


def no_leg(ex, qty, avg, race="S-OH"):
    return Holding("arb", race, ex, "no", qty, qty * avg)


def book(ex, yes_bid, bid_qty=1000, yes_ask=None, ask_qty=1000):
    """NO is bought from the YES bids and sold into the YES asks."""
    return Book(ex, (Level(yes_bid, bid_qty),), (Level(yes_ask, ask_qty),) if yes_ask else ())


def test_uneven_is_any_difference_between_the_legs_including_a_missing_one():
    assert not arb.uneven(RACE, [no_leg("od", 100, 0.48), no_leg("or", 100, 0.50)])
    assert arb.uneven(RACE, [no_leg("od", 100, 0.48), no_leg("or", 60, 0.50)])
    assert arb.uneven(RACE, [no_leg("od", 100, 0.48)])
    assert not arb.uneven(RACE, [])
    assert not arb.uneven(RACE, [Holding("conv", "S-OH", "od", "yes", 100, 50.0)])


def test_the_short_leg_is_bought_when_the_completed_sets_stay_within_break_even_plus_slack():
    held = [no_leg("od", 100, 0.48), no_leg("or", 60, 0.50)]
    # budget: 100 sets x (1 + 0.02) - (48 + 30) = 24 for 40 NO on "or"; its NO costs 1 - 0.50 = 0.50: 20
    out = arb.repair_intents(RACE, held, {"od": book("od", 0.52), "or": book("or", 0.50)}, CFG, give_up=False)
    assert [(i.exchange_id, i.side, i.action, i.qty, i.limit, i.reason, i.group) for i in out] == \
           [("or", "no", "buy", 40, 0.5, "arb-repair", "repair:S-OH")]


def test_a_repair_too_dear_or_too_thin_waits():
    held = [no_leg("od", 100, 0.48), no_leg("or", 60, 0.50)]
    dear = {"od": book("od", 0.52), "or": book("or", 0.39)}  # NO at 0.61: 24.4 for 40 > 24
    thin = {"od": book("od", 0.52), "or": book("or", 0.50, bid_qty=30)}
    assert arb.repair_intents(RACE, held, dear, CFG, give_up=False) == []
    assert arb.repair_intents(RACE, held, thin, CFG, give_up=False) == []


def test_a_missing_leg_of_a_three_way_race_is_bought():
    held = [no_leg("a", 50, 0.60, "S-NE"), no_leg("b", 50, 0.55, "S-NE")]
    books = {"a": book("a", 0.40), "b": book("b", 0.45), "c": book("c", 0.15)}  # NO on "c" at 0.85
    out = arb.repair_intents(THREE, held, books, CFG, give_up=False)  # budget 50 x 2.02 - 57.5 = 43.5 >= 42.5
    assert [(i.exchange_id, i.qty, i.limit) for i in out] == [("c", 50, 0.85)]


def test_after_the_deadline_the_excess_is_sold_into_the_book():
    held = [no_leg("od", 100, 0.48), no_leg("or", 60, 0.50)]
    books = {"od": book("od", 0.52, yes_ask=0.55, ask_qty=30), "or": book("or", 0.50, yes_ask=0.53)}
    out = arb.repair_intents(RACE, held, books, CFG, give_up=True)
    # 40 excess NO on "od"; its NO bid is 1 - 0.55 = 0.45, but only 30 there: sell what the book takes now
    assert [(i.exchange_id, i.action, i.qty, i.limit, i.reason) for i in out] == \
           [("od", "sell", 30, 0.45, "arb-unwind")]


def test_repairs_pass_risk_even_when_paused_but_unwinds_are_ordinary_exits():
    repair = Intent("arb", "S-OH", "or", "no", "buy", 40, 0.5, "arb-repair", group="repair:S-OH")
    assert repair.is_entry is False
    risk = RiskManager(CFG, Ledger(Store(":memory:"), "live", 99_500.0), {})
    approved, notes = risk.approve([repair], RiskState(99_500.0, 99_500.0, 99_500.0, paused=True))
    assert approved == [repair]


@pytest.mark.parametrize("give_up", [False, True])
def test_no_book_no_repair(give_up):
    held = [no_leg("od", 100, 0.48), no_leg("or", 60, 0.50)]
    assert arb.repair_intents(RACE, held, {"od": book("od", 0.52)}, CFG, give_up) == []
```

- [ ] **Step 2: Run them to see them fail**

Run: `.venv/Scripts/python -m pytest -q tests/test_arb_repair.py`
Expected: FAIL: 8 failed, `AttributeError: module 'sigbot.strategies.arb' has no attribute 'uneven'`

- [ ] **Step 3: Implement**

In `src/sigbot/config.py`, apply these replacements in order (each **Find** block occurs exactly once):

1. Find:

```python
    arb_capital_bound_frac: float = 0.8
    arb_early_share: float = 0.5
    # convergence (fair-value trades, short holds)
    conv_min_edge: float = 0.02
```

   Replace with:

```python
    arb_capital_bound_frac: float = 0.8
    arb_early_share: float = 0.5
    # live: a basket whose legs filled unevenly is completed within ARB_REPAIR_S if the completed sets cost at
    # most break-even + ARB_REPAIR_SLACK each; otherwise the excess is sold
    arb_repair_s: float = 120.0
    arb_repair_slack: float = 0.02
    # convergence (fair-value trades, short holds)
    conv_min_edge: float = 0.02
```

2. Find:

```python
                "paper_start_cash", "arb_max_sets", "kalshi_min_oi", "poly_min_depth", "catalog_refresh_s",
                "fair_outage_alert_s", "conv_max_hold_h", "arb_min_profit", "conv_min_edge", "conv_stop",
                "live_order_expiry_s", "max_orders_per_tick")
    non_negative = ("conv_exit_band", "conv_unc_mult", "cash_floor", "max_books_per_tick", "conv_stop_cooldown_h")
    fractions = ("race_cap_frac", "arb_cap_frac", "net_cap_frac", "daily_loss_frac", "arb_depth_frac",
                 "arb_capital_bound_frac", "arb_early_share", "conv_kelly", "conv_take_half_at", "conv_depth_frac",
                 "conv_price_stop", "ref_max_spread", "ref_max_other", "ref_max_disagree")

    for name in positive:
```

   Replace with:

```python
                "paper_start_cash", "arb_max_sets", "kalshi_min_oi", "poly_min_depth", "catalog_refresh_s",
                "fair_outage_alert_s", "conv_max_hold_h", "arb_min_profit", "conv_min_edge", "conv_stop",
                "live_order_expiry_s", "max_orders_per_tick", "arb_repair_s")
    non_negative = ("conv_exit_band", "conv_unc_mult", "cash_floor", "max_books_per_tick", "conv_stop_cooldown_h")
    fractions = ("race_cap_frac", "arb_cap_frac", "net_cap_frac", "daily_loss_frac", "arb_depth_frac",
                 "arb_capital_bound_frac", "arb_early_share", "conv_kelly", "conv_take_half_at", "conv_depth_frac",
                 "conv_price_stop", "ref_max_spread", "ref_max_other", "ref_max_disagree", "arb_repair_slack")

    for name in positive:
```

In `src/sigbot/ledger_types.py`, apply these replacements in order (each **Find** block occurs exactly once):

1. Find:

```python
    qty: int
    limit: float
    reason: str  # arb-entry | arb-exit | conv-entry | conv-half | conv-exit | conv-stop | conv-time
    group: str = ""  # legs of one basket share a group: filled together or not at all
    fair: Optional[float] = None  # fair value of the side bought (conv entries)
```

   Replace with:

```python
    qty: int
    limit: float
    # arb-entry | arb-exit | arb-repair | arb-unwind | conv-entry | conv-half | conv-exit | conv-stop | conv-time
    reason: str
    group: str = ""  # legs of one basket share a group: filled together or not at all
    fair: Optional[float] = None  # fair value of the side bought (conv entries)
```

2. Find:

```python
    @property
    def is_entry(self) -> bool:
        return self.action == "buy"

    @property
```

   Replace with:

```python
    @property
    def is_entry(self) -> bool:
        """New risk. A repair buy completes a basket that is already held (it removes risk), so it is not one."""
        return self.action == "buy" and self.reason != "arb-repair"

    @property
```

In `src/sigbot/strategies/arb.py`, apply these replacements in order (each **Find** block occurs exactly once):

1. Find:

```python
hurts ROI. The one exception (the engine decides): when baskets are using most of their cap and a
sale returns at least ARB_EARLY_SHARE of the locked profit, free the capital for a better basket.
"""
from __future__ import annotations
```

   Replace with:

```python
hurts ROI. The one exception (the engine decides): when baskets are using most of their cap and a
sale returns at least ARB_EARLY_SHARE of the locked profit, free the capital for a better basket.
Live, each leg of a basket order fills on its own, so a basket can come out uneven: the engine repairs it.
"""
from __future__ import annotations
```

2. Find:

```python
from ..config import Settings
from ..ledger_types import Holding, Intent
from ..sig.models import Book, Quote
from .book import walk_sets


```

   Replace with:

```python
from ..config import Settings
from ..ledger_types import Holding, Intent
from ..sig.models import Book, Level, Quote
from .book import walk_sets

REPAIR = "arb-repair"
UNWIND = "arb-unwind"


```

3. Find:

```python


def exit_bar(race: Race, cost_per_set: float, cfg: Settings, allow_early: bool = False) -> float:
    """Proceeds per set a sale must reach: beat holding to settlement by ARB_MIN_PROFIT, or, when the
```

   Replace with:

```python


def _no_legs(race: Race, holdings: List[Holding]) -> Dict[str, Holding]:
    return {h.exchange_id: h for h in holdings if h.strategy == "arb" and h.race == race.key and h.side == "no"}


def uneven(race: Race, holdings: List[Holding]) -> bool:
    """The arb strategy holds NO on the race, but not the same number of shares on every leg."""
    by_ex = _no_legs(race, holdings)
    if not by_ex:
        return False
    qty = [by_ex[l.exchange_id].qty if l.exchange_id in by_ex else 0.0 for l in race.legs]
    return max(qty) - min(qty) >= 1


def _take(ladder: List[Level], qty: int) -> Tuple[int, float, float]:
    """(shares, notional, worst price) taking up to `qty` from the top of `ladder`."""
    got, notional, worst = 0, 0.0, 0.0
    for lv in ladder:
        if got >= qty:
            break
        n = int(min(lv.quantity, qty - got))
        if n <= 0:
            continue
        got, notional, worst = got + n, notional + n * lv.price, lv.price
    return got, notional, worst


def repair_intents(race: Race, holdings: List[Holding], books: Mapping[str, Book], cfg: Settings,
                   give_up: bool) -> List[Intent]:
    """Even out an uneven basket. Before `give_up`: buy every short leg up to the longest, all at once and only
    if the completed sets cost at most break-even (k - 1 each) + ARB_REPAIR_SLACK at what the books offer now;
    otherwise wait for a better book. After: sell each leg's excess over the shortest into what its book bids."""
    by_ex = _no_legs(race, holdings)
    qty = {l.exchange_id: int(by_ex[l.exchange_id].qty) if l.exchange_id in by_ex else 0 for l in race.legs}
    top, low = max(qty.values()), min(qty.values())
    if top - low < 1 or any(l.exchange_id not in books for l in race.legs):
        return []
    out: List[Intent] = []
    if not give_up:
        budget = top * (len(race.legs) - 1 + cfg.arb_repair_slack) - sum(h.cost for h in by_ex.values())
        spend = 0.0
        for l in race.legs:
            need = top - qty[l.exchange_id]
            if need < 1:
                continue
            got, notional, worst = _take(books[l.exchange_id].ladder("no", "buy"), need)
            if got < need:  # the book cannot complete it now
                return []
            spend += notional
            out.append(Intent("arb", race.key, l.exchange_id, "no", "buy", need, worst, REPAIR,
                              group=f"repair:{race.key}"))
        return out if spend <= budget + 1e-9 else []
    for l in race.legs:
        excess = qty[l.exchange_id] - low
        if excess < 1:
            continue
        got, _, worst = _take(books[l.exchange_id].ladder("no", "sell"), excess)
        if got >= 1:
            out.append(Intent("arb", race.key, l.exchange_id, "no", "sell", got, worst, UNWIND,
                              group=f"unwind:{race.key}"))
    return out


def exit_bar(race: Race, cost_per_set: float, cfg: Settings, allow_early: bool = False) -> float:
    """Proceeds per set a sale must reach: beat holding to settlement by ARB_MIN_PROFIT, or, when the
```

- [ ] **Step 4: Run the tests**

Run: `.venv/Scripts/python -m pytest -q tests/test_arb_repair.py`
Expected: 8 passed. Then the whole suite: `.venv/Scripts/python -m pytest -q`
Expected: 332 passed.

- [ ] **Step 5: Commit**

```bash
git add src/sigbot/config.py src/sigbot/ledger_types.py src/sigbot/strategies/arb.py tests/test_arb_repair.py
git commit -F - <<'EOF'
feat: uneven basket repair - complete within break-even + slack, else sell the excess
EOF
```

### Task 6: The engine runs live

The cycle gains the live steps. At start-up (`run`): cancel every resting order, book what the last run's orders filled, reconcile. Each cycle: book late fills, reconcile when due (a mismatch pauses entries and is recorded; a vanished position forces a market-list refresh), leave busy races alone, repair uneven baskets (an unhedged one past the deadline is recorded), keep new entries out of races where the owner holds a position, and value the owner's positions in equity (the cash paid for them). Order problems are recorded and messaged at most every 5 minutes. Three Plan 1 notes close here: a failed `/stop` cancel is retried, crashes and cycle failures are recorded as events, and a price stop the last trade does not confirm (Quote.last carries no time) fires once the bid has stayed under it CONV_STOP_CONFIRM_S (2 minutes); that also changes practice mode.

**Files:**
- Modify: `src/sigbot/config.py`
- Modify: `src/sigbot/engine.py`
- Modify: `src/sigbot/ledger.py`
- Modify: `src/sigbot/reconcile.py`
- Modify: `src/sigbot/strategies/convergence.py`
- Create: `tests/test_engine_live.py`

**Interfaces:**
- Consumes: Tasks 2–5, Plan 1's `Engine`.
- Produces: `Engine(..., clock=time.time, reconciler=None)` (live passes a `Reconciler`); `tick()` returns late fills + new fills; `ledger.value_of(holdings, quotes, mark='exit')` (Ledger.value uses it); `Reconciler.external_holdings() -> List[Holding]`; `convergence.price_stop_level(h, cfg)`; `convergence.exit_intent(h, fair, unc, quote, cfg, now=None, below_since=None)`. Settings `reconcile_s = 60.0`, `conv_stop_confirm_s = 120.0`.

- [ ] **Step 1: Write the failing tests**

Create `tests/test_engine_live.py`:

```python
import threading

import pytest

from sigbot.catalog import Catalog
from sigbot.config import load_settings
from sigbot.engine import Engine
from sigbot.ledger import Ledger
from sigbot.ledger_types import Fill
from sigbot.live import COLLECT_GRACE_S, LiveExecutor
from sigbot.notify import Control, Telegram
from sigbot.paper import PaperExecutor
from sigbot.reconcile import Reconciler
from sigbot.refs.mapping import MapRow
from sigbot.refs.models import RefQuote
from sigbot.sig.client import SigError
from sigbot.sig.models import Book, HeldPosition, Level, MarketInfo, OrderFills, OrderResult, Quote
from sigbot.store import Store

CFG = load_settings({"SIG_API_KEY": "k", "TOURNAMENT_SLUG": "t", "STAGE": "live10", "KILL_FILE": "no.KILL"})
MARKETS = [
    MarketInfo("m1", "Will the Democratic Party win the Texas Senate?", "open", ("d",), None),
    MarketInfo("m2", "Will the Republican Party win the Texas Senate?", "open", ("r",), None),
    MarketInfo("m3", "Will the Democratic Party win the Ohio Senate?", "open", ("od",), None),
    MarketInfo("m4", "Will the Republican Party win the Ohio Senate?", "open", ("or",), None),
]
CATALOG = Catalog.build(MARKETS)
MAPPING = {"S-TX": [MapRow("S-TX", "D", "KD", "PD"), MapRow("S-TX", "R", "KR", "PR")]}


class Exchange:
    """Quotes, books, orders and positions of a fake tournament. Orders fill completely at their limit unless a
    policy says otherwise; positions follow the fills."""

    def __init__(self):
        self.q, self.b = {}, {}
        self.pos = {}
        self.cash = 99_500.0
        self.sent = []
        self.cancels = 0
        self.fills = {}
        self.position_reads = 0
        self.market_list = list(MARKETS)
        self.policy = lambda leg: (leg.qty, False)  # (shares traded at the limit, still resting)

    def quotes(self, ids):
        return {i: self.q[i] for i in ids if i in self.q}

    def book(self, ex):
        return self.b[ex]

    def markets(self, status="open"):
        return list(self.market_list)

    def smart_score(self):
        return []

    def positions(self):
        self.position_reads += 1
        return [HeldPosition(ex, "m", "t", q, 0.5, 0.5, False) for ex, q in self.pos.items()]

    def balance(self):
        return self.cash

    def _fill(self, leg):
        traded, resting = self.policy(leg)
        sign = (1 if leg.side == "yes" else -1) * (1 if leg.action == "buy" else -1)
        self.pos[leg.exchange_id] = self.pos.get(leg.exchange_id, 0) + sign * traded
        self.cash -= (1 if leg.action == "buy" else -1) * traded * leg.price
        oid = f"o{len(self.sent)}"
        return OrderResult(oid, leg.exchange_id, resting, traded, traded * leg.price, leg.action, leg.side)

    def place_order(self, leg, key, expires_at=None):
        self.sent.append(leg)
        return self._fill(leg)

    def place_multi_leg(self, legs, key, expires_at=None):
        out = []
        for leg in legs:
            self.sent.append(leg)
            out.append(self._fill(leg))
        return out

    def cancel_all(self):
        self.cancels += 1
        return 0

    def order_fills(self, order_id):
        return self.fills[order_id]


class Refs:
    def __init__(self, quotes):
        self.q = quotes

    def quotes(self, keys):
        return {k: self.q[k] for k in keys if k in self.q}


def set_market(x, ex, bid, ask, last=None):
    x.q[ex] = Quote(ex, "m", bid, ask, last)
    x.b[ex] = Book(ex, (Level(bid, 1000),), (Level(ask, 1000),))


@pytest.fixture
def world():
    now = [1_000_000.0]
    clock = lambda: now[0]
    x = Exchange()
    set_market(x, "d", 0.58, 0.585)  # fair 0.625: a fair-value buy
    set_market(x, "r", 0.42, 0.44)
    set_market(x, "od", 0.50, 0.52)
    set_market(x, "or", 0.47, 0.49)
    refs = Refs({"KD": RefQuote("kalshi", "KD", 0.62, 0.63, 1e6, now[0]),
                 "KR": RefQuote("kalshi", "KR", 0.37, 0.38, 1e6, now[0])})
    store = Store(":memory:")
    ledger = Ledger(store, "live", x.cash)
    ex = LiveExecutor(x, ledger, CFG, clock=clock)
    sent = []
    tg = Telegram("", "")
    tg.send = sent.append
    engine = Engine(CFG, x, CATALOG, MAPPING, refs, Refs({}), store, ledger, ex, tg, Control(store), clock=clock,
                    reconciler=Reconciler(x, ledger, ex))
    return engine, x, ledger, now, sent


def run_once(engine):
    stop = threading.Event()
    engine.run(stop, sleep=lambda s: stop.set())


def test_live_start_up_cancels_resting_orders_and_reads_the_positions_first(world):
    engine, x, ledger, now, sent = world
    x.pos = {"zz": 500}  # the owner's own position, bought by hand
    run_once(engine)
    assert x.cancels == 1 and engine.reconciler.external == {"zz": 500}
    started = [m for m in sent if m.startswith("sigbot started")]
    assert len(started) == 1 and "your positions 1" in started[0] and sent[-1] == "sigbot stopped"


def test_a_resting_order_keeps_its_race_out_of_later_cycles_until_its_fills_are_booked(world):
    engine, x, ledger, now, sent = world
    x.policy = lambda leg: (100, True)
    fills = engine.tick()
    assert [(f.reason, f.qty) for f in fills] == [("conv-entry", 100)]
    set_market(x, "d", 0.63, 0.635)  # take-profit territory, but the entry is still resting
    now[0] += 10
    assert engine.tick() == [] and len(x.sent) == 1
    x.fills["o1"] = OrderFills("o1", 180, 0.585)
    x.policy = lambda leg: (leg.qty, False)
    now[0] += CFG.live_order_expiry_s + COLLECT_GRACE_S
    fills = engine.tick()
    assert [(f.reason, f.qty) for f in fills] == [("conv-entry", 80), ("conv-exit", 180)]
    assert "LIVE fills" in sent[-1]


def test_reconciliation_runs_every_minute_and_a_mismatch_pauses_entries(world):
    engine, x, ledger, now, sent = world
    engine.tick()
    assert x.position_reads == 1
    now[0] += 30
    engine.tick()
    assert x.position_reads == 1  # not due yet
    x.pos["d"] += 50  # shares the books do not know about
    for _ in range(2):
        now[0] += CFG.reconcile_s
        engine.tick()
    assert engine.control.paused and any("did not match" in m for m in sent)
    assert [e[2] for e in engine.store.events_since(0, "error")] == ["reconcile-mismatch"]


def test_races_where_the_owner_holds_a_position_get_no_new_entries(world):
    engine, x, ledger, now, sent = world
    x.pos = {"r": 40}  # the owner holds Texas R YES
    engine._start_live()
    assert engine.tick() == [] and x.sent == []  # the Texas D buy is not taken
    assert engine.equity("mid") == pytest.approx(x.cash + 40 * 0.43)  # the owner's shares count, at the mid


def test_an_uneven_basket_is_completed_or_after_the_deadline_unwound(world):
    engine, x, ledger, now, sent = world
    set_market(x, "od", 0.53, 0.55)
    set_market(x, "or", 0.50, 0.52)  # YES bids sum 1.03: buy NO on both
    x.policy = lambda leg: (leg.qty if leg.exchange_id == "od" else leg.qty - 200, False)
    engine.tick()
    sets = {h.exchange_id: h.qty for h in ledger.of("arb")}
    assert sets["od"] - sets["or"] == 200
    x.policy = lambda leg: (leg.qty, False)
    now[0] += 10
    fills = engine.tick()  # NO on "or" at 0.50: the completed sets stay within break-even + 0.02
    assert [(f.reason, f.exchange_id, f.qty) for f in fills] == [("arb-repair", "or", 200)]
    assert len({h.qty for h in ledger.of("arb")}) == 1
    # again uneven, and this time completing it would cost too much: wait, then sell the excess
    ledger.apply(Fill(now[0], "live", "arb", "S-OH", "od", "no", "buy", 100, 0.47, "arb-entry"))
    x.pos["od"] -= 100
    set_market(x, "or", 0.19, 0.52)  # NO on "or" now 0.81: 100 of them cost 81, the budget is 80
    now[0] += 10
    assert engine.tick() == []
    now[0] += CFG.arb_repair_s
    fills = engine.tick()
    assert [(f.reason, f.exchange_id, f.qty, f.action) for f in fills] == [("arb-unwind", "od", 100, "sell")]
    assert any("still uneven" in m for m in sent)
    assert "unhedged-basket" in [e[2] for e in engine.store.events_since(0, "error")]


def test_a_failed_cancel_is_retried_next_cycle(world):
    engine, x, ledger, now, sent = world
    calls = []

    def flaky():
        calls.append(1)
        if len(calls) == 1:
            raise SigError(503, "SERVICE_UNAVAILABLE", "paused")
        return 0
    x.cancel_all = flaky
    engine.control.request_cancel()
    engine.tick()
    now[0] += 10
    engine.tick()
    now[0] += 10
    engine.tick()
    assert len(calls) == 2


def test_order_problems_are_reported_and_recorded(world):
    engine, x, ledger, now, sent = world

    def rejected(leg, key, expires_at=None):
        raise SigError(400, "VALIDATION_ERROR", "insufficient funds")
    x.place_order = rejected
    engine.tick()
    assert any(m.startswith("Order problems") and "insufficient funds" in m for m in sent)
    assert [e[2] for e in engine.store.events_since(0, "warning")] == ["order-problem"]


def test_a_crash_is_recorded_as_an_event(world):
    engine, x, ledger, now, sent = world

    def broken(ids):
        raise RuntimeError("bug")
    x.quotes = broken
    with pytest.raises(RuntimeError):
        run_once(engine)
    assert [e[2] for e in engine.store.events_since(0, "error")] == ["crash"]


def test_a_price_stop_with_an_old_last_trade_fires_once_the_bid_stays_down():
    now = [1_000_000.0]
    x = Exchange()
    set_market(x, "d", 0.58, 0.585, last=0.60)
    set_market(x, "r", 0.42, 0.44)
    ledger = Ledger(Store(":memory:"), "paper", 100_000.0)
    refs = Refs({"KD": RefQuote("kalshi", "KD", 0.62, 0.63, 1e6, now[0]),
                 "KR": RefQuote("kalshi", "KR", 0.37, 0.38, 1e6, now[0])})
    engine = Engine(CFG, x, CATALOG, MAPPING, refs, Refs({}), ledger.store, ledger,
                    PaperExecutor(ledger, lambda: now[0]), Telegram("", ""), Control(), clock=lambda: now[0])
    engine.tick()  # buys D YES, price stop at ~0.575
    refs.q = {}  # no fair value from now on: only the price stop can act
    set_market(x, "d", 0.55, 0.56, last=0.60)  # the bid fell; the last trade is old and still above the stop
    for step in (200, 60):
        now[0] += step
        assert engine.tick() == []
    now[0] += CFG.conv_stop_confirm_s
    assert [f.reason for f in engine.tick()] == ["conv-stop"]


def test_a_held_market_that_settled_out_of_sight_is_paid_out_not_taken_for_a_mismatch(world):
    engine, x, ledger, now, sent = world
    engine.tick()  # buys Texas D YES
    x.pos.pop("d")  # its position is gone: the market settled
    x.market_list[0] = MarketInfo("m1", "Will the Democratic Party win the Texas Senate?", "settled", ("d",), "YES")
    for _ in range(2):
        now[0] += CFG.reconcile_s
        engine.tick()
    assert ledger.of("conv") == [] and not engine.control.paused
    assert any(m.startswith("Settled YES") for m in sent) and engine.store.events_since(0, "error") == []


def test_a_problem_repeating_every_cycle_is_messaged_once_per_five_minutes(world):
    engine, x, ledger, now, sent = world

    def rejected(leg, key, expires_at=None):
        raise SigError(400, "VALIDATION_ERROR", "insufficient funds")
    x.place_order = rejected
    for _ in range(3):
        engine.tick()
        now[0] += CFG.sig_poll_s
    assert sum(m.startswith("Order problems") for m in sent) == 1
    assert len(engine.store.events_since(0, "warning")) == 3  # every one is still recorded
```

- [ ] **Step 2: Run them to see them fail**

Run: `.venv/Scripts/python -m pytest -q tests/test_engine_live.py`
Expected: FAIL: 1 failed, 10 errors, `AttributeError: 'Settings' object has no attribute 'conv_stop_confirm_s'`

- [ ] **Step 3: Implement**

In `src/sigbot/config.py`, apply these replacements in order (each **Find** block occurs exactly once):

1. Find:

```python
    live_order_expiry_s: float = 15.0
    max_orders_per_tick: int = 5  # order requests per cycle (the account allows 30 writes a minute)
    # arbitrage (NO baskets)
    arb_min_profit: float = 0.005
```

   Replace with:

```python
    live_order_expiry_s: float = 15.0
    max_orders_per_tick: int = 5  # order requests per cycle (the account allows 30 writes a minute)
    reconcile_s: float = 60.0  # live: compare the exchange's positions and balance with the books this often
    # arbitrage (NO baskets)
    arb_min_profit: float = 0.005
```

2. Find:

```python
    conv_max_hold_h: float = 72.0  # time stop: after this, exit at the bid once it is within the uncertainty
    conv_stop_cooldown_h: float = 12.0  # no new entry in a race this long after a stop there (0 = no cooldown)
    conv_depth_frac: float = 0.5
    # reference prices (Kalshi, Polymarket)
```

   Replace with:

```python
    conv_max_hold_h: float = 72.0  # time stop: after this, exit at the bid once it is within the uncertainty
    conv_stop_cooldown_h: float = 12.0  # no new entry in a race this long after a stop there (0 = no cooldown)
    conv_stop_confirm_s: float = 120.0  # a price stop the last trade does not confirm: the bid must stay down this long
    conv_depth_frac: float = 0.5
    # reference prices (Kalshi, Polymarket)
```

3. Find:

```python
                "paper_start_cash", "arb_max_sets", "kalshi_min_oi", "poly_min_depth", "catalog_refresh_s",
                "fair_outage_alert_s", "conv_max_hold_h", "arb_min_profit", "conv_min_edge", "conv_stop",
                "live_order_expiry_s", "max_orders_per_tick", "arb_repair_s")
    non_negative = ("conv_exit_band", "conv_unc_mult", "cash_floor", "max_books_per_tick", "conv_stop_cooldown_h")
    fractions = ("race_cap_frac", "arb_cap_frac", "net_cap_frac", "daily_loss_frac", "arb_depth_frac",
```

   Replace with:

```python
                "paper_start_cash", "arb_max_sets", "kalshi_min_oi", "poly_min_depth", "catalog_refresh_s",
                "fair_outage_alert_s", "conv_max_hold_h", "arb_min_profit", "conv_min_edge", "conv_stop",
                "live_order_expiry_s", "max_orders_per_tick", "arb_repair_s", "reconcile_s", "conv_stop_confirm_s")
    non_negative = ("conv_exit_band", "conv_unc_mult", "cash_floor", "max_books_per_tick", "conv_stop_cooldown_h")
    fractions = ("race_cap_frac", "arb_cap_frac", "net_cap_frac", "daily_loss_frac", "arb_depth_frac",
```

In `src/sigbot/engine.py`, apply these replacements in order (each **Find** block occurs exactly once):

1. Find:

```python
saved in the store so a restart cannot reset it. The daily summary also records the platform's
own Smart Score for this account.
"""
from __future__ import annotations
```

   Replace with:

```python
saved in the store so a restart cannot reset it. The daily summary also records the platform's
own Smart Score for this account.

Live trading adds: at start-up, every resting order is cancelled and what the last run's orders filled
is booked; each cycle, late fills of expired orders are booked and races with an order still resting are
left alone; every RECONCILE_S the exchange's positions and balance are compared with the books (a
mismatch pauses entries); races where the owner holds a position by hand get no new entries; a basket
whose legs filled unevenly is repaired. Crashes, cycle failures, mismatches and unhedged baskets are
recorded as events: the stage gates read them.
"""
from __future__ import annotations
```

2. Find:

```python
import time
from datetime import datetime, timezone
from typing import Callable, Dict, List, Mapping, Optional, Sequence

import httpx
```

   Replace with:

```python
import time
from datetime import datetime, timezone
from typing import Callable, Dict, List, Mapping, Optional, Sequence, Set

import httpx
```

3. Find:

```python
from .config import Settings
from .fair import FairValue, fair_value
from .ledger import Ledger
from .ledger_types import Fill, Intent
from .notify import Control, Telegram
from .refs.mapping import MapRow
```

   Replace with:

```python
from .config import Settings
from .fair import FairValue, fair_value
from .ledger import Ledger, value_of
from .ledger_types import Fill, Holding, Intent
from .notify import Control, Telegram
from .refs.mapping import MapRow
```

4. Find:

```python
    def __init__(self, cfg: Settings, api, catalog: Catalog, mapping: Mapping[str, Sequence[MapRow]], kalshi, poly,
                 store: Store, ledger: Ledger, executor, telegram: Telegram, control: Control,
                 clock: Callable[[], float] = time.time):
        self.cfg, self.api = cfg, api
        self.all_mapping = {race: list(rows) for race, rows in mapping.items()}
        self.kalshi, self.poly = kalshi, poly
```

   Replace with:

```python
    def __init__(self, cfg: Settings, api, catalog: Catalog, mapping: Mapping[str, Sequence[MapRow]], kalshi, poly,
                 store: Store, ledger: Ledger, executor, telegram: Telegram, control: Control,
                 clock: Callable[[], float] = time.time, reconciler=None):
        self.cfg, self.api = cfg, api
        self.reconciler = reconciler  # live only
        self.all_mapping = {race: list(rows) for race, rows in mapping.items()}
        self.kalshi, self.poly = kalshi, poly
```

5. Find:

```python
        self.last_tick: Optional[float] = None
        self.loss_stopped = False  # as of the last cycle, for /status

    def _use_catalog(self, catalog: Catalog) -> None:
```

   Replace with:

```python
        self.last_tick: Optional[float] = None
        self.loss_stopped = False  # as of the last cycle, for /status
        self._next_reconcile = -math.inf
        self._uneven_since: Dict[str, float] = {}  # basket race → when its legs were first seen uneven
        self._unhedged_reported: Set[str] = set()
        self._stop_watch: Dict[tuple, float] = {}  # conv holding → since when its exit price is under the stop
        self._blocked: Set[str] = set()  # races where the owner holds a position: no new entries

    def _use_catalog(self, catalog: Catalog) -> None:
```

6. Find:

```python
    # ---- intents ----

    def _exits(self, now: float, claimed: set) -> List[Intent]:
        out: List[Intent] = []
        for h in self.ledger.of("conv"):
            fv = self.fair.get(h.race)
            leg = self.catalog.by_exchange.get(h.exchange_id)
```

   Replace with:

```python
    # ---- intents ----

    def _below_stop_since(self, h: Holding, q: Optional[Quote], now: float) -> Optional[float]:
        x = q.exit_price(h.side) if q else None
        if x is None or x >= conv.price_stop_level(h, self.cfg):
            self._stop_watch.pop(h.key, None)
            return None
        return self._stop_watch.setdefault(h.key, now)

    def _exits(self, now: float, claimed: set) -> List[Intent]:
        """`claimed` comes in holding the races with an order still resting: nothing more is sent there."""
        out: List[Intent] = []
        convs = self.ledger.of("conv")
        for key in [k for k in self._stop_watch if k not in {h.key for h in convs}]:
            del self._stop_watch[key]
        for h in convs:
            if h.race in claimed:
                continue
            fv = self.fair.get(h.race)
            leg = self.catalog.by_exchange.get(h.exchange_id)
```

7. Find:

```python
            fair_side = None if p is None else (p if h.side == "yes" else 1 - p)
            unc = fv.uncertainty if fv else 0.0
            i = conv.exit_intent(h, fair_side, unc, self.quotes.get(h.exchange_id), self.cfg, now)
            if i and self._book(h.exchange_id, force=True):
                out.append(i)
```

   Replace with:

```python
            fair_side = None if p is None else (p if h.side == "yes" else 1 - p)
            unc = fv.uncertainty if fv else 0.0
            q = self.quotes.get(h.exchange_id)
            i = conv.exit_intent(h, fair_side, unc, q, self.cfg, now, self._below_stop_since(h, q, now))
            if i and self._book(h.exchange_id, force=True):
                out.append(i)
```

8. Find:

```python
        capital_bound = self.ledger.cost(strategy="arb") >= self.cfg.arb_capital_bound_frac * cap
        for race_key in sorted({h.race for h in self.ledger.of("arb")}):
            race = self.catalog.races.get(race_key)
            held = arb.held_sets(race, self.ledger.of("arb", race_key)) if race else None
```

   Replace with:

```python
        capital_bound = self.ledger.cost(strategy="arb") >= self.cfg.arb_capital_bound_frac * cap
        for race_key in sorted({h.race for h in self.ledger.of("arb")}):
            if race_key in claimed:
                continue
            race = self.catalog.races.get(race_key)
            held = arb.held_sets(race, self.ledger.of("arb", race_key)) if race else None
```

9. Find:

```python
        return out

    def _arb_entries(self, claimed: set) -> List[Intent]:
        out: List[Intent] = []
        candidates = []
        for race in self.catalog.races.values():
            if race.key not in claimed and self.ledger.owner(race.key) in (None, "arb"):
                edge = arb.screen_entry(race, self.quotes, self.cfg)
                if edge is not None:
```

   Replace with:

```python
        return out

    def _repairs(self, now: float, claimed: set) -> List[Intent]:
        """Live baskets whose legs filled unevenly: completed within ARB_REPAIR_S if that stays near break-even,
        otherwise the excess is sold (and reported: an unhedged basket counts against the stage gates)."""
        out: List[Intent] = []
        for race_key in sorted({h.race for h in self.ledger.of("arb")}):
            race = self.catalog.races.get(race_key)
            holdings = self.ledger.of("arb", race_key)
            if race is None or not arb.uneven(race, holdings):
                self._uneven_since.pop(race_key, None)
                self._unhedged_reported.discard(race_key)
                continue
            if race_key in claimed:  # an order there is still resting: judge the legs once it is accounted for
                continue
            give_up = now - self._uneven_since.setdefault(race_key, now) >= self.cfg.arb_repair_s
            if give_up and race_key not in self._unhedged_reported:
                self._unhedged_reported.add(race_key)
                legs = ", ".join(f"{h.exchange_id} x{h.qty:.0f}" for h in holdings)
                text = f"{race_key}: basket legs still uneven after {self.cfg.arb_repair_s:.0f} s ({legs}): " \
                       "selling the excess."
                self.store.record_event(now, "error", "unhedged-basket", text)
                self.telegram.send(text)
            books = self._books_for([l.exchange_id for l in race.legs], force=True)
            intents = arb.repair_intents(race, holdings, books, self.cfg, give_up) if books else []
            claimed.add(race_key)
            out += intents
        return out

    def _arb_entries(self, claimed: set) -> List[Intent]:
        out: List[Intent] = []
        candidates = []
        for race in self.catalog.races.values():
            if (race.key not in claimed and race.key not in self._blocked
                    and self.ledger.owner(race.key) in (None, "arb")):
                edge = arb.screen_entry(race, self.quotes, self.cfg)
                if edge is not None:
```

10. Find:

```python
        best = []
        for race_key, fv in self.fair.items():
            if race_key in claimed or race_key in stopped or self.ledger.owner(race_key) is not None:
                continue
            opps = conv.opportunities(self.catalog.races[race_key], fv, self.quotes, self.cfg)
```

   Replace with:

```python
        best = []
        for race_key, fv in self.fair.items():
            if (race_key in claimed or race_key in stopped or race_key in self._blocked
                    or self.ledger.owner(race_key) is not None):
                continue
            opps = conv.opportunities(self.catalog.races[race_key], fv, self.quotes, self.cfg)
```

11. Find:

```python
    # ---- the cycle ----

    def equity(self, mark: str = "exit") -> float:
        return self.ledger.cash + self.ledger.value(self.quotes, mark)

    def tick(self) -> List[Fill]:
        now = self.clock()
        if self.control.take_cancel():
            getattr(self.executor, "cancel_all", lambda: None)()
        if self._next_catalog is None:
            self._next_catalog = now + self.cfg.catalog_refresh_s
```

   Replace with:

```python
    # ---- the cycle ----

    def _owner_exchanges(self) -> Set[str]:
        return self.reconciler.blocked_exchanges() if self.reconciler else set()

    def equity(self, mark: str = "exit") -> float:
        """Cash plus the bot's holdings, plus (live) the owner's own positions: the cash paid for them too."""
        owner = self.reconciler.external_holdings() if self.reconciler else []
        return self.ledger.cash + self.ledger.value(self.quotes, mark) + value_of(owner, self.quotes, mark)

    def _take_cancel(self) -> None:
        """/stop pulls resting orders. A cancel that fails keeps the request, so the next cycle tries again."""
        if not self.control.take_cancel():
            return
        cancel = getattr(self.executor, "cancel_all", None)
        if cancel is None:
            return
        try:
            cancel()
        except Exception as e:
            self.control.request_cancel()
            log.warning("cancel-all failed: %s: %s", type(e).__name__, e)
            self.telegram.alert("cancel-error", f"Pulling resting orders failed (will retry): {type(e).__name__}")

    def _reconcile(self, now: float, force: bool = False) -> None:
        if self.reconciler is None or (now < self._next_reconcile and not force):
            return
        self._next_reconcile = now + self.cfg.reconcile_s
        closed = {ex for ex, m in self.catalog.market_of_exchange.items() if m.status.lower() not in ("open", "")}
        try:
            r = self.reconciler.run(now, closed)
        except (SigError, httpx.HTTPError) as e:  # e.g. 409 while a holding has no valuation: next time
            log.warning("reconciliation failed: %s", e)
            self.telegram.alert("reconcile-error", f"Positions could not be read (will retry): {e}", every=1800)
            return
        for note in r.notes:
            self.telegram.send(note)
        if r.refresh_catalog:  # a held position vanished: if its market settled, the refresh pays it out
            self._refresh_catalog(now)
            self._next_catalog = now + self.cfg.catalog_refresh_s
        if r.mismatches:
            self.control.paused = True
            text = "\n".join(r.mismatches)
            self.store.record_event(now, "error", "reconcile-mismatch", text)
            self.telegram.send(f"Positions did not match the books:\n{text}")

    def _problems(self, now: float) -> None:
        problems = getattr(self.executor, "problems", None)
        if problems:
            text = "\n".join(problems)
            problems.clear()
            self.store.record_event(now, "warning", "order-problem", text)
            self.telegram.alert("order-problem", f"Order problems:\n{text}", every=300)  # each is in the log

    def tick(self) -> List[Fill]:
        now = self.clock()
        self._take_cancel()
        if self._next_catalog is None:
            self._next_catalog = now + self.cfg.catalog_refresh_s
```

12. Find:

```python
                                                 "Tournament over, or an API change? Run `sigbot check`.",
                                every=6 * 3600)
        held = {h.exchange_id for h in self.ledger.snapshot()}  # quoted even if their market left the list
        self.quotes = self.api.quotes(sorted(set(self.catalog.exchange_ids()) | held))
        self.store.record_sig_quotes(now, self.quotes.values())
```

   Replace with:

```python
                                                 "Tournament over, or an API change? Run `sigbot check`.",
                                every=6 * 3600)
        # held markets are quoted even if they left the list; the owner's too (they count in equity)
        held = {h.exchange_id for h in self.ledger.snapshot()} | self._owner_exchanges()
        self.quotes = self.api.quotes(sorted(set(self.catalog.exchange_ids()) | held))
        self.store.record_sig_quotes(now, self.quotes.values())
```

13. Find:

```python
        if check:
            check(self.quotes, now)
        self._refresh_refs(now)  # each source when it is due
        self.fair = self._fair_values(now)
        self.books, self._book_budget = {}, self.cfg.max_books_per_tick
        claimed: set = set()
        intents = self._exits(now, claimed) + self._arb_entries(claimed) + self._conv_entries(claimed, now)
        risk_equity = self.equity("mid")
        self._roll_day(now, risk_equity)
```

   Replace with:

```python
        if check:
            check(self.quotes, now)
        collect = getattr(self.executor, "collect", None)
        late = collect(now) if collect else []
        self._reconcile(now)
        self._blocked = {self.catalog.by_exchange[ex].race for ex in self._owner_exchanges()
                         if ex in self.catalog.by_exchange}
        self._refresh_refs(now)  # each source when it is due
        self.fair = self._fair_values(now)
        self.books, self._book_budget = {}, self.cfg.max_books_per_tick
        claimed: set = set(getattr(self.executor, "busy_races", set)())
        intents = (self._exits(now, claimed) + self._repairs(now, claimed) + self._arb_entries(claimed)
                   + self._conv_entries(claimed, now))
        risk_equity = self.equity("mid")
        self._roll_day(now, risk_equity)
```

14. Find:

```python
        approved, notes = self.risk.approve(intents, state)
        fills = self.executor.execute(approved, self.books)
        self._report(now, fills, notes, risk_equity)
        self.last_tick = now
        return fills

    def _roll_day(self, now: float, equity: float) -> None:
```

   Replace with:

```python
        approved, notes = self.risk.approve(intents, state)
        fills = self.executor.execute(approved, self.books)
        self._problems(now)
        self._report(now, late + fills, notes, risk_equity)
        self.last_tick = now
        return late + fills

    def _roll_day(self, now: float, equity: float) -> None:
```

15. Find:

```python
        flags = " | STOPPED" if self.control.stopped else " | PAUSED" if self.control.paused else ""
        flags += (" | KILL" if self.cfg.kill_file.exists() else "") + (" | LOSS-STOPPED" if self.loss_stopped else "")
        return (f"{self.executor.mode.upper()} stage={self.cfg.stage}{flags}\n"
                f"equity {self.equity():,.0f} | cash {self.ledger.cash:,.0f} | at work {self.ledger.cost():,.0f}\n"
```

   Replace with:

```python
        flags = " | STOPPED" if self.control.stopped else " | PAUSED" if self.control.paused else ""
        flags += (" | KILL" if self.cfg.kill_file.exists() else "") + (" | LOSS-STOPPED" if self.loss_stopped else "")
        if self.reconciler is not None:
            flags += f" | resting orders {len(getattr(self.executor, 'orders', {}))}"
            flags += f" | your positions {len(self._owner_exchanges())}"
        return (f"{self.executor.mode.upper()} stage={self.cfg.stage}{flags}\n"
                f"equity {self.equity():,.0f} | cash {self.ledger.cash:,.0f} | at work {self.ledger.cost():,.0f}\n"
```

16. Find:

```python
                f"last cycle {age}")

    def run(self, stop: threading.Event, sleep: Callable[[float], None] = time.sleep) -> None:
        self.telegram.send(f"sigbot started\n{self.status_text()}")
        while not stop.is_set():
```

   Replace with:

```python
                f"last cycle {age}")

    def _start_live(self) -> None:
        """Live start-up: pull every resting order, book what the last run's orders filled, read the positions."""
        start = getattr(self.executor, "start", None)
        if start is None:
            return
        late = start()
        now = self.clock()
        if late:
            self._report(now, late, [], self.equity("mid"))
        self._reconcile(now, force=True)

    def _crash(self, e: Exception) -> None:
        log.exception("unexpected error")
        self.store.record_event(self.clock(), "error", "crash", f"{type(e).__name__}: {e}")
        self.telegram.send(f"sigbot crashed: {type(e).__name__}: {e}. systemd will restart it.")

    def run(self, stop: threading.Event, sleep: Callable[[float], None] = time.sleep) -> None:
        try:
            self._start_live()
        except Exception as e:  # never die silently: report, then let systemd restart us
            self._crash(e)
            raise
        self.telegram.send(f"sigbot started\n{self.status_text()}")
        while not stop.is_set():
```

17. Find:

```python
            except (SigError, httpx.HTTPError) as e:
                log.warning("cycle failed: %s", e)
                self.telegram.alert("cycle-error", f"Cycle failed (will retry): {e}")
            except Exception as e:  # never die silently: report, then let systemd restart us
                log.exception("unexpected error")
                self.telegram.send(f"sigbot crashed: {type(e).__name__}: {e}. systemd will restart it.")
                raise
            sleep(max(0.0, self.cfg.sig_poll_s - (time.monotonic() - started)))
```

   Replace with:

```python
            except (SigError, httpx.HTTPError) as e:
                log.warning("cycle failed: %s", e)
                self.store.record_event(self.clock(), "warning", "cycle-error", str(e))
                self.telegram.alert("cycle-error", f"Cycle failed (will retry): {e}")
            except Exception as e:
                self._crash(e)
                raise
            sleep(max(0.0, self.cfg.sig_poll_s - (time.monotonic() - started)))
```

In `src/sigbot/ledger.py`, apply these replacements in order (each **Find** block occurs exactly once):

1. Find:

```python

from dataclasses import replace
from typing import Dict, List, Mapping, Optional

from .ledger_types import Fill, Holding, direction
```

   Replace with:

```python

from dataclasses import replace
from typing import Dict, Iterable, List, Mapping, Optional

from .ledger_types import Fill, Holding, direction
```

2. Find:

```python

WIDE_SPREAD = 0.10  # a book this wide says nothing about value: mark such a holding at cost


```

   Replace with:

```python

WIDE_SPREAD = 0.10  # a book this wide says nothing about value: mark such a holding at cost


def value_of(holdings: Iterable[Holding], quotes: Mapping[str, Quote], mark: str = "exit") -> float:
    """What holdings are worth now: at the best sell price (`mark="exit"`, conservative, for reporting) or at
    the mid (`mark="mid"`, for the daily loss stop, so the spread alone cannot trip it). A holding with no
    price, or a book wider than WIDE_SPREAD, counts at cost."""
    if mark not in ("exit", "mid"):
        raise ValueError(f"mark must be 'exit' or 'mid', not {mark!r}")
    total = 0.0
    for h in holdings:
        q = quotes.get(h.exchange_id)
        px = None
        if q:
            px = q.exit_price(h.side)
            entry = q.entry_price(h.side)
            if mark == "mid":
                if px is None or entry is None or round(entry - px, 9) > WIDE_SPREAD:
                    px = None
                else:
                    px = (px + entry) / 2
        total += h.qty * px if px is not None else h.cost
    return total


```

3. Find:

```python

    def value(self, quotes: Mapping[str, Quote], mark: str = "exit") -> float:
        """What the holdings are worth now: at the best sell price (`mark="exit"`, conservative, for
        reporting) or at the mid (`mark="mid"`, for the daily loss stop, so the spread alone cannot
        trip it). A holding with no price, or a book wider than WIDE_SPREAD, counts at cost."""
        if mark not in ("exit", "mid"):
            raise ValueError(f"mark must be 'exit' or 'mid', not {mark!r}")
        total = 0.0
        for h in self.snapshot():
            q = quotes.get(h.exchange_id)
            px = None
            if q:
                px = q.exit_price(h.side)
                entry = q.entry_price(h.side)
                if mark == "mid":
                    if px is None or entry is None or round(entry - px, 9) > WIDE_SPREAD:
                        px = None
                    else:
                        px = (px + entry) / 2
            total += h.qty * px if px is not None else h.cost
        return total
```

   Replace with:

```python

    def value(self, quotes: Mapping[str, Quote], mark: str = "exit") -> float:
        """The bot's holdings at `mark` (see value_of)."""
        return value_of(self.snapshot(), quotes, mark)
```

In `src/sigbot/reconcile.py`, apply these replacements in order (each **Find** block occurs exactly once):

1. Find:

```python

from .ledger import Ledger
from .ledger_types import Fill
from .live import COLLECT_GRACE_S, LiveExecutor

```

   Replace with:

```python

from .ledger import Ledger
from .ledger_types import Fill, Holding
from .live import COLLECT_GRACE_S, LiveExecutor

```

2. Find:

```python
        self._vanished: Set[str] = set()  # exchanges whose position vanished once already (settled?)
        self._seen: Dict[str, float] = {}  # exchange → the difference found last time

    def blocked_exchanges(self) -> Set[str]:
        """Exchanges where the owner holds a position: the engine keeps out of their races."""
        return {ex for ex, q in (self.external or {}).items() if abs(q) >= 0.5}

    def run(self, now: float, closed: Set[str] = frozenset()) -> ReconcileResult:
```

   Replace with:

```python
        self._vanished: Set[str] = set()  # exchanges whose position vanished once already (settled?)
        self._seen: Dict[str, float] = {}  # exchange → the difference found last time
        self._avg: Dict[str, float] = {}  # exchange → average cost, from the last positions read

    def blocked_exchanges(self) -> Set[str]:
        """Exchanges where the owner holds a position: the engine keeps out of their races."""
        return {ex for ex, q in (self.external or {}).items() if abs(q) >= 0.5}

    def external_holdings(self) -> List[Holding]:
        """The owner's positions, to value the whole account (cash includes what they cost)."""
        return [Holding("owner", "", ex, "yes" if q > 0 else "no", abs(q), abs(q) * self._avg.get(ex, 0.0))
                for ex, q in (self.external or {}).items() if abs(q) >= 0.5]

    def run(self, now: float, closed: Set[str] = frozenset()) -> ReconcileResult:
```

3. Find:

```python
        skip = {p.exchange_id for p in positions if p.settled} | set(closed)
        avg_cost = {p.exchange_id: p.avg_cost for p in positions}
        bot = self.ledger.net_by_exchange()
        result = ReconcileResult()
```

   Replace with:

```python
        skip = {p.exchange_id for p in positions if p.settled} | set(closed)
        avg_cost = {p.exchange_id: p.avg_cost for p in positions}
        self._avg = {ex: a for ex, a in avg_cost.items() if 0 < a < 1}
        bot = self.ledger.net_by_exchange()
        result = ReconcileResult()
```

In `src/sigbot/strategies/convergence.py`, apply these replacements in order (each **Find** block occurs exactly once):

1. Find:

```python
Exits, checked every tick. Stops are anchored to the fair value at entry (`Holding.fair_entry`),
so a position opened 3 points under fair does not need a 6-point move to stop out:
  - price stop (needs no fair value): the tournament's own bid, confirmed by the last trade, is
    CONV_PRICE_STOP below the anchor → sell everything;
  - fair stop: the fair value fell CONV_STOP below the anchor → sell everything;
  - take profit: sell everything once the bid is within CONV_EXIT_BAND of fair, at a profit;
```

   Replace with:

```python
Exits, checked every tick. Stops are anchored to the fair value at entry (`Holding.fair_entry`),
so a position opened 3 points under fair does not need a 6-point move to stop out:
  - price stop (needs no fair value): the tournament's own bid is CONV_PRICE_STOP below the anchor,
    confirmed by the last trade, or (the last trade carries no time and may be old news) by the bid staying
    there CONV_STOP_CONFIRM_S → sell everything;
  - fair stop: the fair value fell CONV_STOP below the anchor → sell everything;
  - take profit: sell everything once the bid is within CONV_EXIT_BAND of fair, at a profit;
```

2. Find:

```python


def _sell(h: Holding, qty: int, limit: float, reason: str) -> Intent:
    return Intent("conv", h.race, h.exchange_id, h.side, "sell", qty, max(TICK, limit), reason)
```

   Replace with:

```python


def price_stop_level(h: Holding, cfg: Settings) -> float:
    """The exit price under which the price stop fires: CONV_PRICE_STOP below the fair value at entry."""
    anchor = h.fair_entry if h.fair_entry is not None else h.avg
    return anchor - cfg.conv_price_stop


def _sell(h: Holding, qty: int, limit: float, reason: str) -> Intent:
    return Intent("conv", h.race, h.exchange_id, h.side, "sell", qty, max(TICK, limit), reason)
```

3. Find:

```python

def exit_intent(h: Holding, fair: Optional[float], unc: float, quote: Optional[Quote], cfg: Settings,
                now: Optional[float] = None) -> Optional[Intent]:
    """`fair` is the fair value of the held side (None when no fresh one exists)."""
    if quote is None:
        return None
```

   Replace with:

```python

def exit_intent(h: Holding, fair: Optional[float], unc: float, quote: Optional[Quote], cfg: Settings,
                now: Optional[float] = None, below_since: Optional[float] = None) -> Optional[Intent]:
    """`fair` is the fair value of the held side (None when no fresh one exists). `below_since`: when the exit
    price went under the price stop, if it has stayed there since (the engine keeps track)."""
    if quote is None:
        return None
```

4. Find:

```python
    anchor = h.fair_entry if h.fair_entry is not None else entry
    last = quote.last if h.side == "yes" or quote.last is None else flip(quote.last)
    stop_level = anchor - cfg.conv_price_stop
    if x < stop_level and (last is None or last < stop_level):  # the bid alone could be a thin book
        return _sell(h, qty, tick_down(x - 0.01), "conv-stop")
    if fair is None:
```

   Replace with:

```python
    anchor = h.fair_entry if h.fair_entry is not None else entry
    last = quote.last if h.side == "yes" or quote.last is None else flip(quote.last)
    stop_level = price_stop_level(h, cfg)
    held_there = below_since is not None and now is not None and now - below_since >= cfg.conv_stop_confirm_s
    if x < stop_level and (last is None or last < stop_level or held_there):  # one thin bid alone is not enough
        return _sell(h, qty, tick_down(x - 0.01), "conv-stop")
    if fair is None:
```

- [ ] **Step 4: Run the tests**

Run: `.venv/Scripts/python -m pytest -q tests/test_engine_live.py`
Expected: 11 passed. Then the whole suite: `.venv/Scripts/python -m pytest -q`
Expected: 343 passed.

- [ ] **Step 5: Commit**

```bash
git add src/sigbot/config.py src/sigbot/engine.py src/sigbot/ledger.py src/sigbot/reconcile.py src/sigbot/strategies/convergence.py tests/test_engine_live.py
git commit -F - <<'EOF'
feat: engine runs live - start-up cancel, late fills, busy races, reconciliation, repairs, owner's races

Also: a price stop the last trade does not confirm fires once the bid stays down CONV_STOP_CONFIRM_S, a failed
/stop cancel is retried, and crashes, cycle failures and mismatches are recorded as events.
EOF
```

### Task 7: Stage gates, live `run`, `sigbot gate`, live report

`sigbot run` starts a live stage only through its gate (spec §4), checked once, the first time the stage starts; `FORCE_STAGE=1` is the owner's override. live10: 2 days of practice, uncontested simulated P&L above 0, no error events. live40: 3 days in live10, no error events, live P&L >= 0, and the gap study showing the tournament's price doing at least half of the closing. live80: 3 days in live40, no error events, P&L >= 0, from LIVE80_FROM (Nov 1). A closed gate exits with code 2 (systemd does not restart it) before any network call. Live `run` first calls cancel-all, which also proves the key has the trade scope (a read-only key exits with code 2, not a restart loop). The report's practice computation moves to `report.py` so the gate reads the same number; `sigbot report` adds live results; `sigbot gate` shows the next stage's evidence. `tests/test_cli.py::test_run_refuses_live` encoded Plan 1's rule (no live trading at all): it is deleted, and `test_gate.py::test_run_refuses_a_live_stage_whose_gate_is_closed_before_any_network_call` replaces it.

**Files:**
- Modify: `src/sigbot/analyze.py`
- Modify: `src/sigbot/cli.py`
- Modify: `src/sigbot/config.py`
- Create: `src/sigbot/gate.py`
- Create: `src/sigbot/report.py`
- Modify: `tests/test_cli.py`
- Create: `tests/test_gate.py`

**Interfaces:**
- Consumes: Tasks 2–4 and 6, Plan 1's `analyze.episodes`, `Store.paper_checks/contested_fills`.
- Produces: `sigbot.report`: `PracticeResults` (`.uncontested_pnl`), `practice_results(store, cfg)`, `LiveResults` (`.active`), `live_results(store)`; `sigbot.gate`: `Gate(stage, checks)` (`.ok`, `.text()`), `check(stage, store, cfg, now, tournament_share=lambda: None)`, `entered(store, stage)`, `enter(store, stage, now)`, `NEXT`, `PREVIOUS`; `analyze.collect(...) -> List[Episode]`, `analyze.share_by_tournament(eps)`; `cli.open_stage(cfg, store, mapping, api) -> bool`, `cli.cmd_gate`, `cli._legs(catalog)`. Settings `force_stage = 0`, `live80_from = '2026-11-01'`.

- [ ] **Step 1: Write the failing tests**

In `tests/test_cli.py`, apply these replacements in order (each **Find** block occurs exactly once):

1. Find:

```python
    return replace(load_settings({"SIG_API_KEY": "k", "TOURNAMENT_SLUG": "midterms"}),
                   db_path=tmp_path / "db.sqlite", mapping_path=tmp_path / "mapping.csv", **kw)


def test_run_refuses_live(tmp_path, capsys):
    assert cli.cmd_run(cfg(tmp_path, stage="live10")) == 2
    assert "not built yet" in capsys.readouterr().out


```

   Replace with:

```python
    return replace(load_settings({"SIG_API_KEY": "k", "TOURNAMENT_SLUG": "midterms"}),
                   db_path=tmp_path / "db.sqlite", mapping_path=tmp_path / "mapping.csv", **kw)


```

Create `tests/test_gate.py`:

```python
from dataclasses import replace
from datetime import datetime, timezone

import pytest

from sigbot import cli, gate
from sigbot.config import ConfigError, load_settings
from sigbot.ledger import Ledger
from sigbot.ledger_types import Fill
from sigbot.store import Store

DAY = 86_400.0
T0 = datetime(2026, 10, 12, tzinfo=timezone.utc).timestamp()


def cfg(tmp_path, **kw):
    return replace(load_settings({"SIG_API_KEY": "k", "TOURNAMENT_SLUG": "midterms"}),
                   db_path=tmp_path / "db.sqlite", mapping_path=tmp_path / "mapping.csv", **kw)


def practise(store, days, profit=True):
    """Practice heartbeats over `days`, and one round trip that made (or lost) money."""
    store.record_equity(T0, "paper", 100_000.0, 0.0)
    store.record_equity(T0 + days * DAY, "paper", 100_000.0, 0.0)
    led = Ledger(store, "paper", 100_000.0)
    led.apply(Fill(T0 + 60, "paper", "conv", "S-TX", "d", "yes", "buy", 1000, 0.58, "conv-entry"))
    led.apply(Fill(T0 + 120, "paper", "conv", "S-TX", "d", "yes", "sell", 1000, 0.62 if profit else 0.55,
                   "conv-exit"))


def live(store, stage, began, days, start_equity, end_equity):
    store.set_kv(f"stage:entered:{stage}", repr(began))
    store.record_equity(began + 300, "live", start_equity, 0.0)
    store.record_equity(began + days * DAY, "live", end_equity, 0.0)


def test_live10_opens_after_two_days_of_profitable_clean_practice(tmp_path):
    c, store = cfg(tmp_path), Store(tmp_path / "db.sqlite")
    practise(store, 1.5)
    g = gate.check("live10", store, c, T0 + 1.5 * DAY)
    assert not g.ok and "1.5 days of practice" in g.text()
    g = gate.check("live10", store, c, T0 + 2.1 * DAY)
    assert g.ok and "uncontested simulated P&L +40" in g.text()


def test_live10_stays_closed_after_a_practice_loss_or_an_error(tmp_path):
    c, store = cfg(tmp_path), Store(tmp_path / "db.sqlite")
    practise(store, 3, profit=False)
    assert not gate.check("live10", store, c, T0 + 3 * DAY).ok
    c2, store2 = cfg(tmp_path / "b"), Store(tmp_path / "b" / "db.sqlite")
    practise(store2, 3)
    store2.record_event(T0 + DAY, "warning", "cycle-error", "503")  # warnings do not close a gate
    assert gate.check("live10", store2, c2, T0 + 3 * DAY).ok
    store2.record_event(T0 + DAY, "error", "crash", "RuntimeError: bug")
    g = gate.check("live10", store2, c2, T0 + 3 * DAY)
    assert [ok for ok, _ in g.checks] == [True, True, False] and "1: crash" in g.text()


def test_live40_needs_three_clean_profitable_live10_days_and_the_gap_study(tmp_path):
    c, store = cfg(tmp_path), Store(tmp_path / "db.sqlite")
    assert "live10 has never run" in gate.check("live40", store, c, T0).text()
    live(store, "live10", T0, 3.2, 99_500.0, 99_800.0)
    now = T0 + 3.2 * DAY
    assert not gate.check("live40", store, c, now).ok  # no closed gap episodes: the study says nothing yet
    assert not gate.check("live40", store, c, now, lambda: 0.3).ok
    g = gate.check("live40", store, c, now, lambda: 0.65)
    assert g.ok and "+300" in g.text() and "65%" in g.text()
    store.record_event(T0 + DAY, "error", "unhedged-basket", "S-OH")
    assert not gate.check("live40", store, c, now, lambda: 0.65).ok


def test_live40_stays_closed_while_live_pnl_is_negative(tmp_path):
    c, store = cfg(tmp_path), Store(tmp_path / "db.sqlite")
    live(store, "live10", T0, 4, 99_500.0, 99_400.0)
    assert not gate.check("live40", store, c, T0 + 4 * DAY, lambda: 0.9).ok


def test_live80_waits_for_election_week(tmp_path):
    c, store = cfg(tmp_path), Store(tmp_path / "db.sqlite")
    live(store, "live40", T0 + 6 * DAY, 3.5, 99_800.0, 100_900.0)
    assert not gate.check("live80", store, c, T0 + 9.5 * DAY).ok  # Oct 21: not yet
    assert gate.check("live80", store, c, datetime(2026, 11, 1, 1, tzinfo=timezone.utc).timestamp()).ok


def test_run_refuses_a_live_stage_whose_gate_is_closed_before_any_network_call(tmp_path, capsys):
    assert cli.cmd_run(cfg(tmp_path, stage="live10")) == 2
    out = capsys.readouterr().out
    assert "Gate for live10: CLOSED" in out and "FORCE_STAGE=1" in out


def test_a_stage_is_entered_once_and_force_stage_overrides_a_closed_gate(tmp_path, capsys):
    store = Store(tmp_path / "db.sqlite")
    assert cli.open_stage(cfg(tmp_path, stage="live10", force_stage=1), store, {}, None) is True
    assert gate.entered(store, "live10") is not None
    capsys.readouterr()
    assert cli.open_stage(cfg(tmp_path, stage="live10"), store, {}, None) is True  # entered: never asked again
    assert capsys.readouterr().out == ""


def test_paper_needs_no_gate(tmp_path):
    assert cli.open_stage(cfg(tmp_path), Store(tmp_path / "db.sqlite"), {}, None) is True


def test_gate_command_shows_the_next_stage(tmp_path, capsys):
    c = cfg(tmp_path)
    practise(Store(c.db_path), 2.5)
    assert cli.cmd_gate(c) == 0
    assert "Gate for live10" in capsys.readouterr().out
    assert cli.cmd_gate(cfg(tmp_path, stage="live80")) == 0
    assert "Gate for live80" in capsys.readouterr().out
    Store(c.db_path).set_kv("stage:entered:live80", "1")
    assert cli.cmd_gate(cfg(tmp_path, stage="live80")) == 0
    assert "last stage" in capsys.readouterr().out


def test_report_adds_live_results(tmp_path, capsys):
    c = cfg(tmp_path)
    store = Store(c.db_path)
    store.record_equity(T0, "live", 99_500.0, 0.0)
    store.record_equity(T0 + DAY, "live", 99_400.0, 250.0)
    led = Ledger(store, "live", 99_500.0)
    led.apply(Fill(T0 + 60, "live", "conv", "S-TX", "d", "yes", "buy", 500, 0.58, "conv-entry", "o1", 0.625))
    led.apply(Fill(T0 + 99, "live", "conv", "S-TX", "d", "yes", "sell", 100, 0.60, "conv-half", "o2"))
    assert cli.cmd_report(c) == 0
    out = capsys.readouterr().out
    assert "Live trading since 2026-10-12 00:00 UTC" in out and "Live equity 99,650 (began at 99,500: +150)" in out
    assert "conv +2" in out and "conv-entry 1" in out and "Error events since live trading began: 0" in out


def test_live80_from_must_be_a_date():
    with pytest.raises(ConfigError):
        load_settings({"SIG_API_KEY": "k", "TOURNAMENT_SLUG": "t", "LIVE80_FROM": "election week"})
```

- [ ] **Step 2: Run them to see them fail**

Run: `.venv/Scripts/python -m pytest -q tests/test_cli.py tests/test_gate.py`
Expected: FAIL: collection error, `ImportError: cannot import name 'gate' from 'sigbot'`

- [ ] **Step 3: Implement**

In `src/sigbot/analyze.py`, apply these replacements in order (each **Find** block occurs exactly once):

1. Find:

```python


def run(store, mapping: Dict[str, list], catalog_legs: Dict[str, Dict[str, str]], cfg: Settings) -> str:
    """mapping: race → [MapRow]; catalog_legs: race → {party: exchange_id}. One series in memory at a time."""
    end_ts = store.last_ts()  # the bot was running at least until its last recorded quote or equity heartbeat
```

   Replace with:

```python


def share_by_tournament(eps: List[Episode]) -> Optional[float]:
    """Of the gaps that closed, the average share the tournament's price did (None: none closed yet)."""
    via = [e.by_sig for e in eps if e.closed_after_h is not None and e.by_sig is not None]
    return statistics.mean(via) if via else None


def run(store, mapping: Dict[str, list], catalog_legs: Dict[str, Dict[str, str]], cfg: Settings) -> str:
    return summary(collect(store, mapping, catalog_legs, cfg))


def collect(store, mapping: Dict[str, list], catalog_legs: Dict[str, Dict[str, str]], cfg: Settings) -> List[Episode]:
    """mapping: race → [MapRow]; catalog_legs: race → {party: exchange_id}. One series in memory at a time."""
    end_ts = store.last_ts()  # the bot was running at least until its last recorded quote or equity heartbeat
```

2. Find:

```python
            if sig and ref:
                eps += episodes(f"{race}/{row.party}", sig, ref, end_ts, cfg.ref_max_spread)
    return summary(eps)
```

   Replace with:

```python
            if sig and ref:
                eps += episodes(f"{race}/{row.party}", sig, ref, end_ts, cfg.ref_max_spread)
    return eps
```

In `src/sigbot/cli.py`, apply these replacements in order (each **Find** block occurs exactly once):

1. Find:

```python
  sigbot map          find each race on Kalshi + Polymarket, save data/mapping.csv; show where they disagree
  sigbot verify-map   compare our Senate fair values with DeFi Rate's table
  sigbot run          the 24/7 loop (practice mode until live trading is added)
  sigbot report       practice results: cash, positions, contested fills, uncontested simulated P&L
  sigbot analyze      from the recorded quotes: how often and how fast tournament prices close gaps to real money

```

   Replace with:

```python
  sigbot map          find each race on Kalshi + Polymarket, save data/mapping.csv; show where they disagree
  sigbot verify-map   compare our Senate fair values with DeFi Rate's table
  sigbot run          the 24/7 loop: practice (STAGE=paper) or live (live10 / live40 / live80, each through its gate)
  sigbot gate         is the next stage open? (the evidence the gate reads, check by check)
  sigbot report       practice results (contested fills, uncontested simulated P&L), then live results
  sigbot analyze      from the recorded quotes: how often and how fast tournament prices close gaps to real money

```

2. Find:

```python
import threading
import time
from collections import Counter, defaultdict
from logging.handlers import RotatingFileHandler
from pathlib import Path
```

   Replace with:

```python
import threading
import time
from collections import Counter
from datetime import datetime, timezone
from logging.handlers import RotatingFileHandler
from pathlib import Path
```

3. Find:

```python
import httpx

from . import analyze
from .catalog import Catalog, office
from .config import ConfigError, Settings, load_settings
```

   Replace with:

```python
import httpx

from . import analyze, gate
from .catalog import Catalog, office
from .config import ConfigError, Settings, load_settings
```

4. Find:

```python
from .fair import fair_value, source_probs
from .ledger import Ledger
from .notify import CommandListener, Control, Telegram
from .paper import PaperExecutor
from .refs.defirate import senate_dem_chances
from .refs.kalshi import KalshiClient
from .refs.mapping import by_race, discover_kalshi, discover_poly, load_mapping, merge, save_mapping
from .refs.polymarket import PolyClient
from .sig.api import SigApi
from .sig.client import SigClient, SigError
```

   Replace with:

```python
from .fair import fair_value, source_probs
from .ledger import Ledger
from .live import LiveExecutor
from .notify import CommandListener, Control, Telegram
from .paper import PaperExecutor
from .reconcile import Reconciler
from .refs.defirate import senate_dem_chances
from .refs.kalshi import KalshiClient
from .refs.mapping import by_race, discover_kalshi, discover_poly, load_mapping, merge, save_mapping
from .refs.polymarket import PolyClient
from .report import live_results, practice_results
from .sig.api import SigApi
from .sig.client import SigClient, SigError
```

5. Find:

```python


def cmd_run(cfg: Settings) -> int:
    if cfg.live:
        print("Live trading is not built yet: set STAGE=paper.")
        return 2
    mapping = by_race(_mapping(cfg))  # a bad mapping.csv fails before any network call
    setup_logging(cfg.log_path)
    api = make_api(cfg)
    catalog = Catalog.build(api.markets())
    store = Store(cfg.db_path)
    ledger = Ledger(store, "paper", cfg.paper_start_cash)
    telegram, control = Telegram(cfg.telegram_token, cfg.telegram_chat_id), Control()
    engine = Engine(cfg, api, catalog, mapping, KalshiClient(), PolyClient(),
                    store, ledger, PaperExecutor(ledger), telegram, control)
    CommandListener(telegram, control, engine.status_text).start()
    stop = threading.Event()
```

   Replace with:

```python


def _legs(catalog: Catalog) -> Dict[str, Dict[str, str]]:
    return {race: {l.party: l.exchange_id for l in r.legs} for race, r in catalog.races.items()}


def _gate(stage: str, cfg: Settings, store: Store, mapping, api: SigApi) -> gate.Gate:
    share = lambda: analyze.share_by_tournament(  # noqa: E731  (read only by the live40 gate: costs reads)
        analyze.collect(store, mapping, _legs(Catalog.build(api.markets())), cfg))
    return gate.check(stage, store, cfg, time.time(), share)


def open_stage(cfg: Settings, store: Store, mapping, api: SigApi) -> bool:
    """A live stage starts through its gate, checked the first time only (FORCE_STAGE=1 overrides a closed one)."""
    if not cfg.live or gate.entered(store, cfg.stage) is not None:
        return True
    g = _gate(cfg.stage, cfg, store, mapping, api)
    print(g.text())
    if not g.ok and not cfg.force_stage:
        print(f"{cfg.stage} is not open yet: keep STAGE at the stage you are in, or set FORCE_STAGE=1 to start it "
              "anyway.")
        return False
    gate.enter(store, cfg.stage, time.time())
    return True


def cmd_run(cfg: Settings) -> int:
    mapping = by_race(_mapping(cfg))  # a bad mapping.csv fails before any network call
    store = Store(cfg.db_path)
    api = make_api(cfg)
    if not open_stage(cfg, store, mapping, api):
        return 2  # a configuration matter: systemd does not restart it
    setup_logging(cfg.log_path)
    catalog = Catalog.build(api.markets())
    telegram, control = Telegram(cfg.telegram_token, cfg.telegram_chat_id), Control(store)
    reconciler = None
    if cfg.live:
        try:
            api.cancel_all()  # also proves the key may trade: a read-only key stops here, not in a restart loop
        except SigError as e:
            if e.status in (401, 403):
                print(f"Live trading needs an API key with the trade scope: {e}")
                return 2
            raise
        ledger = Ledger(store, "live", api.balance())
        executor = LiveExecutor(api, ledger, cfg)
        reconciler = Reconciler(api, ledger, executor)
    else:
        ledger = Ledger(store, "paper", cfg.paper_start_cash)
        executor = PaperExecutor(ledger)
    engine = Engine(cfg, api, catalog, mapping, KalshiClient(), PolyClient(),
                    store, ledger, executor, telegram, control, reconciler=reconciler)
    CommandListener(telegram, control, engine.status_text).start()
    stop = threading.Event()
```

6. Find:

```python


def cmd_report(cfg: Settings) -> int:
    """Practice results. Only uncontested profit counts towards going live (spec §4): a realized sale is contested
    when it, or any buy since its holding was last opened, was checked contested; a held basket is contested when
    any of its legs' buys since then was."""
    store = Store(cfg.db_path)  # read only: no Ledger here, its constructor would seed the cash row
    cash = store.get_cash("paper")
    holdings = store.load_holdings("paper")
    replay = Ledger(Store(":memory:"), "paper", cfg.paper_start_cash)
    checked_contested = store.contested_fills()
    realized, counts = defaultdict(float), Counter()
    trips = {False: 0.0, True: 0.0}  # realized round trips: uncontested, contested
    tainted: Dict[tuple, bool] = {}  # holding → a buy since it was last opened was checked contested
    for f in store.fills("paper"):
        key = (f.strategy, f.race, f.exchange_id, f.side)
        hit = (f.ts, f.exchange_id, f.side, f.action) in checked_contested
        if f.action == "buy":
            tainted[key] = (key in replay.holdings and tainted.get(key, False)) or hit
        profit = replay.apply(f)
        realized[f.strategy] += profit
        if f.action == "sell":
            trips[tainted.get(key, False) or hit] += profit
        counts[f.reason] += 1
    baskets: Dict[str, list] = defaultdict(list)
    for h in replay.snapshot():
        if h.strategy == "arb":
            baskets[h.race].append(h)
    locked = {False: 0.0, True: 0.0}
    basket_lines = []
    for race, legs in sorted(baskets.items()):
        sets = min(h.qty for h in legs)
        profit = sets * (len(legs) - 1) - sum(h.cost for h in legs)  # NO on every leg pays legs − 1 per set
        bad = any(tainted.get(h.key, False) for h in legs)
        locked[bad] += profit
        basket_lines.append(f"  {race}: {sets:.0f} sets, {profit:+,.0f} locked{' (contested)' if bad else ''}")
    eq = store.latest_equity("paper")
    print(f"Practice cash {cfg.paper_start_cash if cash is None else cash:,.0f} | at work "
          f"{sum(h.cost for h in holdings):,.0f}" + (f" | last equity {eq[2]:,.0f}" if eq else ""))
    print("Realized profit: " + (", ".join(f"{s} {v:+,.0f}" for s, v in sorted(realized.items())) or "none yet"))
    print(f"Realized round trips: uncontested {trips[False]:+,.0f}, contested {trips[True]:+,.0f}")
    if basket_lines:
        print(f"Locked basket profit: uncontested {locked[False]:+,.0f}, contested {locked[True]:+,.0f}")
        print("\n".join(basket_lines))
    else:
        print("Locked basket profit: no baskets held")
    print("Fills: " + (", ".join(f"{r} {n}" for r, n in sorted(counts.items())) or "none yet"))
    contested, checked = store.paper_checks()
    if checked:
        print(f"Contested fills: {contested} of {checked} ({contested / checked:.0%}): a fill is contested when its "
              f"average price is no longer at the top of the book one cycle later; practice profit on those is "
              f"optimistic")
    else:
        print("Contested fills: none checked yet")
    for h in sorted(holdings, key=lambda h: h.key):
        print(f"  {h.strategy:4} {h.race:10} ex {h.exchange_id:>6} {h.side.upper():3} {h.qty:>8.0f} @ {h.avg:.3f}"
              f"{' (half taken)' if h.half_taken else ''}")
    print(f"Uncontested simulated P&L: {trips[False] + locked[False]:+,.0f}")
    return 0

```

   Replace with:

```python


def _holding_lines(holdings) -> List[str]:
    return [f"  {h.strategy:4} {h.race:10} ex {h.exchange_id:>6} {h.side.upper():3} {h.qty:>8.0f} @ {h.avg:.3f}"
            f"{' (half taken)' if h.half_taken else ''}" for h in sorted(holdings, key=lambda h: h.key)]


def cmd_report(cfg: Settings) -> int:
    """Practice results, then live results once live trading has begun (see report.py)."""
    store = Store(cfg.db_path)  # read only: no Ledger here, its constructor would seed the cash row
    r = practice_results(store, cfg)
    print(f"Practice cash {r.cash:,.0f} | at work {sum(h.cost for h in r.holdings):,.0f}"
          + (f" | last equity {r.last_equity:,.0f}" if r.last_equity is not None else ""))
    print("Realized profit: " + (", ".join(f"{s} {v:+,.0f}" for s, v in sorted(r.realized.items())) or "none yet"))
    print(f"Realized round trips: uncontested {r.trips[False]:+,.0f}, contested {r.trips[True]:+,.0f}")
    if r.basket_lines:
        print(f"Locked basket profit: uncontested {r.locked[False]:+,.0f}, contested {r.locked[True]:+,.0f}")
        print("\n".join(r.basket_lines))
    else:
        print("Locked basket profit: no baskets held")
    print("Fills: " + (", ".join(f"{k} {n}" for k, n in sorted(r.counts.items())) or "none yet"))
    if r.checked:
        print(f"Contested fills: {r.contested} of {r.checked} ({r.contested / r.checked:.0%}): a fill is contested "
              f"when its average price is no longer at the top of the book one cycle later; practice profit on those "
              f"is optimistic")
    else:
        print("Contested fills: none checked yet")
    for line in _holding_lines(r.holdings):
        print(line)
    print(f"Uncontested simulated P&L: {r.uncontested_pnl:+,.0f}")
    lv = live_results(store)
    if lv.active:
        since = datetime.fromtimestamp(lv.started, timezone.utc).strftime("%Y-%m-%d %H:%M UTC") if lv.started else "?"
        print(f"\nLive trading since {since}")
        if lv.first_equity is not None and lv.last_equity is not None:
            print(f"Live equity {lv.last_equity:,.0f} (began at {lv.first_equity:,.0f}: "
                  f"{lv.last_equity - lv.first_equity:+,.0f}) | cash {lv.cash or 0:,.0f} | at work "
                  f"{sum(h.cost for h in lv.holdings):,.0f}")
        print("Live realized profit: " + (", ".join(f"{s} {v:+,.0f}" for s, v in sorted(lv.realized.items()))
                                          or "none yet"))
        print("Live fills: " + (", ".join(f"{k} {n}" for k, n in sorted(lv.counts.items())) or "none yet"))
        print(f"Error events since live trading began: {lv.errors}")
        for line in _holding_lines(lv.holdings):
            print(line)
    return 0


def cmd_gate(cfg: Settings) -> int:
    """The gate of the stage that comes next: STAGE itself until it has run, then the one after it."""
    store = Store(cfg.db_path)
    stage = cfg.stage if cfg.live and gate.entered(store, cfg.stage) is None else gate.NEXT.get(cfg.stage)
    if stage is None:
        print("live80 is the last stage.")
        return 0
    print(_gate(stage, cfg, store, by_race(_mapping(cfg)), make_api(cfg)).text())
    return 0

```

7. Find:

```python
    store = Store(cfg.db_path)
    mapping = by_race(_mapping(cfg))
    catalog = Catalog.build(make_api(cfg).markets())
    legs = {race: {l.party: l.exchange_id for l in r.legs} for race, r in catalog.races.items()}
    print(analyze.run(store, mapping, legs, cfg))
    return 0


COMMANDS = {"check": cmd_check, "map": cmd_map, "verify-map": cmd_verify, "run": cmd_run, "report": cmd_report,
            "analyze": cmd_analyze}


```

   Replace with:

```python
    store = Store(cfg.db_path)
    mapping = by_race(_mapping(cfg))
    print(analyze.run(store, mapping, _legs(Catalog.build(make_api(cfg).markets())), cfg))
    return 0


COMMANDS = {"check": cmd_check, "map": cmd_map, "verify-map": cmd_verify, "run": cmd_run, "gate": cmd_gate,
            "report": cmd_report, "analyze": cmd_analyze}


```

In `src/sigbot/config.py`, apply these replacements in order (each **Find** block occurs exactly once):

1. Find:

```python
import os
from dataclasses import MISSING, dataclass, field, fields
from pathlib import Path
from typing import Mapping, Optional
```

   Replace with:

```python
import os
from dataclasses import MISSING, dataclass, field, fields
from datetime import date
from pathlib import Path
from typing import Mapping, Optional
```

2. Find:

```python
    sig_base_url: str = "https://www.thesuper.market/api/v1"
    stage: str = "paper"
    # API budget per minute (the account limit is 100 reads + 30 writes, shared by all keys)
    read_budget: int = 80
```

   Replace with:

```python
    sig_base_url: str = "https://www.thesuper.market/api/v1"
    stage: str = "paper"
    force_stage: int = 0  # 1 starts a live stage whose gate is closed (see gate.py): the owner's call
    live80_from: str = "2026-11-01"  # live80 is for election week
    # API budget per minute (the account limit is 100 reads + 30 writes, shared by all keys)
    read_budget: int = 80
```

3. Find:

```python
                "fair_outage_alert_s", "conv_max_hold_h", "arb_min_profit", "conv_min_edge", "conv_stop",
                "live_order_expiry_s", "max_orders_per_tick", "arb_repair_s", "reconcile_s", "conv_stop_confirm_s")
    non_negative = ("conv_exit_band", "conv_unc_mult", "cash_floor", "max_books_per_tick", "conv_stop_cooldown_h")
    fractions = ("race_cap_frac", "arb_cap_frac", "net_cap_frac", "daily_loss_frac", "arb_depth_frac",
                 "arb_capital_bound_frac", "arb_early_share", "conv_kelly", "conv_take_half_at", "conv_depth_frac",
```

   Replace with:

```python
                "fair_outage_alert_s", "conv_max_hold_h", "arb_min_profit", "conv_min_edge", "conv_stop",
                "live_order_expiry_s", "max_orders_per_tick", "arb_repair_s", "reconcile_s", "conv_stop_confirm_s")
    non_negative = ("conv_exit_band", "conv_unc_mult", "cash_floor", "max_books_per_tick", "conv_stop_cooldown_h",
                    "force_stage")
    fractions = ("race_cap_frac", "arb_cap_frac", "net_cap_frac", "daily_loss_frac", "arb_depth_frac",
                 "arb_capital_bound_frac", "arb_early_share", "conv_kelly", "conv_take_half_at", "conv_depth_frac",
```

4. Find:

```python

    # Budget ceiling checks (account per-minute limits)
    if s.max_orders_per_tick * 60 / s.sig_poll_s > s.write_budget:
        raise ConfigError(f"MAX_ORDERS_PER_TICK={s.max_orders_per_tick} every {s.sig_poll_s:g} s exceeds "
```

   Replace with:

```python

    # Budget ceiling checks (account per-minute limits)
    try:
        date.fromisoformat(s.live80_from)
    except ValueError as e:
        raise ConfigError(f"LIVE80_FROM must be a date like 2026-11-01, not {s.live80_from!r}") from e
    if s.max_orders_per_tick * 60 / s.sig_poll_s > s.write_budget:
        raise ConfigError(f"MAX_ORDERS_PER_TICK={s.max_orders_per_tick} every {s.sig_poll_s:g} s exceeds "
```

Create `src/sigbot/gate.py`:

```python
"""Stage gates (spec §4): when the bot may put more to work.

  live10  at least 2 days of practice, uncontested simulated P&L above 0, and no error events while practising;
  live40  at least 3 days in live10 with no error events (crashes, position mismatches, unhedged baskets), live
          P&L >= 0 since live10 began, and the gap study showing the tournament's price doing at least half of
          the closing (what pays a fair-value trade);
  live80  at least 3 days in live40 with no error events, P&L >= 0 since live40 began, and not before
          LIVE80_FROM (election week).
A gate is checked once, the first time `sigbot run` starts in that stage; after that a restart (a crash, a
reboot, an update) does not ask again. FORCE_STAGE=1 starts a stage whose gate is closed: the owner's call.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from typing import Callable, List, Optional, Tuple

from .config import Settings
from .report import practice_results
from .store import Store

DAY = 86_400.0
NEXT = {"paper": "live10", "live10": "live40", "live40": "live80"}
PREVIOUS = {"live10": "paper", "live40": "live10", "live80": "live40"}
TOURNAMENT_SHARE = 0.5  # live40: the tournament's price must do at least half of the closing


@dataclass
class Gate:
    stage: str
    checks: List[Tuple[bool, str]] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return all(ok for ok, _ in self.checks)

    def text(self) -> str:
        lines = [f"Gate for {self.stage}: {'OPEN' if self.ok else 'CLOSED'}"]
        lines += [f"  {'ok  ' if ok else 'FAIL'} {why}" for ok, why in self.checks]
        return "\n".join(lines)


def entered(store: Store, stage: str) -> Optional[float]:
    """When `sigbot run` first started in `stage` (None: never)."""
    v = store.get_kv(f"stage:entered:{stage}")
    return float(v) if v else None


def enter(store: Store, stage: str, now: float) -> None:
    if entered(store, stage) is None:
        store.set_kv(f"stage:entered:{stage}", repr(now))


def _clean(store: Store, since: float, what: str) -> Tuple[bool, str]:
    errors = store.events_since(since, "error")
    kinds = sorted({e[2] for e in errors})
    return not errors, f"no error events {what}" + (f" ({len(errors)}: {', '.join(kinds)})" if errors else "")


def check(stage: str, store: Store, cfg: Settings, now: float,
          tournament_share: Callable[[], Optional[float]] = lambda: None) -> Gate:
    """`tournament_share` (read only for live40): the average share of gap closing done by the tournament's price."""
    g = Gate(stage)
    if stage == "paper":
        return g
    if stage == "live10":
        first = store.first_equity("paper")
        start = first[0] if first else now
        days = (now - start) / DAY
        pnl = practice_results(store, cfg).uncontested_pnl
        g.checks += [(days >= 2, f"{days:.1f} days of practice (need 2)"),
                     (pnl > 0, f"uncontested simulated P&L {pnl:+,.0f} (need above 0)"),
                     _clean(store, start, "while practising")]
        return g
    prev = PREVIOUS[stage]
    since = entered(store, prev)
    if since is None:
        g.checks.append((False, f"{prev} has never run"))
        return g
    days = (now - since) / DAY
    g.checks.append((days >= 3, f"{days:.1f} days in {prev} (need 3)"))
    g.checks.append(_clean(store, since, f"since {prev} began"))
    start, last = store.equity_since("live", since), store.latest_equity("live")
    pnl = last[2] - start[2] if start and last else None
    g.checks.append((pnl is not None and pnl >= 0,
                     "live P&L " + ("unknown (no equity recorded yet)" if pnl is None else f"{pnl:+,.0f}")
                     + f" since {prev} began (need >= 0)"))
    if stage == "live40":
        share = tournament_share()
        g.checks.append((share is not None and share >= TOURNAMENT_SHARE,
                         "gap study: " + ("no closed gaps yet" if share is None else
                                          f"the tournament's price did {share:.0%} of the closing")
                         + f" (need {TOURNAMENT_SHARE:.0%})"))
    else:
        today = datetime.fromtimestamp(now, timezone.utc).date()
        opens = date.fromisoformat(cfg.live80_from)
        g.checks.append((today >= opens, f"today {today} (opens {opens}, election week)"))
    return g
```

Create `src/sigbot/report.py`:

```python
"""What `sigbot report` prints, computed from the store (read only), and what the stage gates read.

Practice: only uncontested profit counts towards going live (spec §4). A realized sale is contested when it, or
any buy since its holding was last opened, was checked contested; a held basket is contested when any of its
legs' buys since then was. Live: realized profit per strategy and the equity since live trading began.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, field
from typing import Dict, List, Optional

from .config import Settings
from .ledger import Ledger
from .ledger_types import Holding
from .store import Store


@dataclass
class PracticeResults:
    cash: float
    holdings: List[Holding]
    last_equity: Optional[float]
    realized: Dict[str, float]
    trips: Dict[bool, float]  # realized round trips: uncontested (False), contested (True)
    locked: Dict[bool, float]  # profit locked in held baskets, split the same way
    basket_lines: List[str]
    counts: Counter
    contested: int
    checked: int

    @property
    def uncontested_pnl(self) -> float:
        return self.trips[False] + self.locked[False]


def practice_results(store: Store, cfg: Settings) -> PracticeResults:
    cash = store.get_cash("paper")
    replay = Ledger(Store(":memory:"), "paper", cfg.paper_start_cash)  # no Ledger on `store`: it would seed cash
    checked_contested = store.contested_fills()
    realized: Dict[str, float] = defaultdict(float)
    counts: Counter = Counter()
    trips = {False: 0.0, True: 0.0}
    tainted: Dict[tuple, bool] = {}  # holding → a buy since it was last opened was checked contested
    for f in store.fills("paper"):
        key = (f.strategy, f.race, f.exchange_id, f.side)
        hit = (f.ts, f.exchange_id, f.side, f.action) in checked_contested
        if f.action == "buy":
            tainted[key] = (key in replay.holdings and tainted.get(key, False)) or hit
        profit = replay.apply(f)
        realized[f.strategy] += profit
        if f.action == "sell":
            trips[tainted.get(key, False) or hit] += profit
        counts[f.reason] += 1
    baskets: Dict[str, list] = defaultdict(list)
    for h in replay.snapshot():
        if h.strategy == "arb":
            baskets[h.race].append(h)
    locked = {False: 0.0, True: 0.0}
    lines = []
    for race, legs in sorted(baskets.items()):
        sets = min(h.qty for h in legs)
        profit = sets * (len(legs) - 1) - sum(h.cost for h in legs)  # NO on every leg pays legs − 1 per set
        bad = any(tainted.get(h.key, False) for h in legs)
        locked[bad] += profit
        lines.append(f"  {race}: {sets:.0f} sets, {profit:+,.0f} locked{' (contested)' if bad else ''}")
    eq = store.latest_equity("paper")
    contested, checked = store.paper_checks()
    return PracticeResults(cfg.paper_start_cash if cash is None else cash, store.load_holdings("paper"),
                           eq[2] if eq else None, dict(realized), trips, locked, lines, counts, contested, checked)


@dataclass
class LiveResults:
    started: Optional[float]  # first live heartbeat
    first_equity: Optional[float]
    last_equity: Optional[float]
    cash: Optional[float]
    holdings: List[Holding]
    realized: Dict[str, float] = field(default_factory=dict)
    counts: Counter = field(default_factory=Counter)
    errors: int = 0

    @property
    def active(self) -> bool:
        return self.started is not None or bool(self.counts) or bool(self.holdings)


def live_results(store: Store) -> LiveResults:
    first, last = store.first_equity("live"), store.latest_equity("live")
    replay = Ledger(Store(":memory:"), "live", 0.0)
    realized: Dict[str, float] = defaultdict(float)
    counts: Counter = Counter()
    for f in store.fills("live"):
        realized[f.strategy] += replay.apply(f)
        counts[f.reason] += 1
    return LiveResults(first[0] if first else None, first[2] if first else None, last[2] if last else None,
                       store.get_cash("live"), store.load_holdings("live"), dict(realized), counts,
                       len(store.events_since(first[0], "error")) if first else 0)
```

- [ ] **Step 4: Run the tests**

Run: `.venv/Scripts/python -m pytest -q tests/test_cli.py tests/test_gate.py`
Expected: 23 passed. Then the whole suite: `.venv/Scripts/python -m pytest -q`
Expected: 353 passed.

- [ ] **Step 5: Commit**

```bash
git add src/sigbot/analyze.py src/sigbot/cli.py src/sigbot/config.py src/sigbot/gate.py src/sigbot/report.py tests/test_cli.py tests/test_gate.py
git commit -F - <<'EOF'
feat: stage gates - run starts a live stage only through its gate; gate command; live report
EOF
```

### Task 8: History go/no-go: `sigbot history`

`sigbot analyze` needs days of recorded quotes. `sigbot history` runs the same episode study on what already happened: the tournament's hourly trade candles against Kalshi's hourly bid/ask candles since Oct 1, for every mapped party with a Kalshi ticker (spec §8, §9). It paces itself to 20 reads a minute so a running bot keeps its share of the budget. Kalshi's reader was checked once against the live public API: 284 hourly candles since Oct 1 in one request.

**Files:**
- Modify: `src/sigbot/cli.py`
- Create: `src/sigbot/history.py`
- Modify: `src/sigbot/refs/kalshi.py`
- Create: `tests/test_history.py`

**Interfaces:**
- Consumes: Task 1 (`SigApi.price_history`, `Candle`), Task 7 (`cli._legs`), Plan 1's `analyze.episodes/summary`, `KalshiClient._get`.
- Produces: `KalshiClient.candles(ticker, start, end, period=60) -> List[(end_ts, bid, ask)]`; `sigbot.history`: `sig_points(candles)`, `run(api, kalshi, mapping, catalog_legs, cfg, start, now) -> str`; `cli.cmd_history`, `HISTORY_FROM`, `HISTORY_READS_PER_MIN = 20`.

- [ ] **Step 1: Write the failing tests**

Create `tests/test_history.py`:

```python
import httpx
import respx

from sigbot import history
from sigbot.config import load_settings
from sigbot.refs.kalshi import BASE as KBASE, KalshiClient
from sigbot.refs.mapping import MapRow
from sigbot.sig.client import SigError
from sigbot.sig.models import Candle

CFG = load_settings({"SIG_API_KEY": "k", "TOURNAMENT_SLUG": "t"})
H = 3600.0


def kalshi_candle(end, bid, ask):
    return {"end_period_ts": end, "yes_bid": {"close_dollars": bid}, "yes_ask": {"close_dollars": ask},
            "price": {"close_dollars": None}, "volume_fp": "0"}


@respx.mock
def test_kalshi_candles_are_hourly_bid_ask_closes_with_empty_sides_as_none():
    route = respx.get(f"{KBASE}/series/SENATETX/markets/SENATETX-26-D/candlesticks").mock(
        return_value=httpx.Response(200, json={"ticker": "SENATETX-26-D", "candlesticks": [
            kalshi_candle(7200, "0.6300", "0.6400"), kalshi_candle(10800, "0.0000", "1.0000")]}))
    k = KalshiClient(http=httpx.Client(base_url=KBASE), sleep=lambda s: None)
    pts = k.candles("SENATETX-26-D", 0.0, 20_000.0)
    params = route.calls[0].request.url.params
    assert (params["start_ts"], params["end_ts"], params["period_interval"]) == ("0", "20000", "60")
    assert pts == [(7200.0, 0.63, 0.64), (10800.0, None, None)]


def test_tournament_candles_become_end_of_hour_trade_prices():
    candles = [Candle(0.0, 0.50), Candle(H, None), Candle(2 * H, 0.55)]
    assert history.sig_points(candles) == [(H, 0.50, 0.50), (3 * H, 0.55, 0.55)]


class FakeSig:
    def __init__(self, candles, fail=()):
        self.candles, self.fail = candles, set(fail)
        self.reads = []

    def price_history(self, exchange_id, start, resolution="1h", limit=1000):
        self.reads.append(exchange_id)
        if exchange_id in self.fail:
            raise SigError(404, "NOT_FOUND", "no such exchange")
        return self.candles.get(exchange_id, [])


class FakeKalshi:
    def __init__(self, points):
        self.points = points

    def candles(self, ticker, start, end, period=60):
        return self.points.get(ticker, [])


def test_a_gap_closed_by_the_tournament_moving_shows_in_the_summary():
    # Kalshi steady at 0.63; the tournament trades at 0.55, then catches up to 0.625
    sig = FakeSig({"d": [Candle(0.0, 0.55), Candle(H, 0.56), Candle(2 * H, 0.625)], "r": []})
    kal = FakeKalshi({"KD": [(H, 0.62, 0.64), (2 * H, 0.62, 0.64), (3 * H, 0.62, 0.64)]})
    mapping = {"S-TX": [MapRow("S-TX", "D", "KD", "PD"), MapRow("S-TX", "R", "KR", "PR")]}
    out = history.run(sig, kal, mapping, {"S-TX": {"D": "d", "R": "r"}}, CFG, start=0.0, now=10 * H)
    assert "1 gap episodes" in out and "did 100% of the closing" in out
    assert sig.reads == ["d", "r"]


def test_a_party_whose_history_cannot_be_read_is_skipped_and_counted():
    sig = FakeSig({}, fail={"d"})
    mapping = {"S-TX": [MapRow("S-TX", "D", "KD", "PD"), MapRow("S-TX", "R", "", "PR"),
                        MapRow("S-TX", "I", "KI", "PI", status="off")]}
    out = history.run(sig, FakeKalshi({}), mapping, {"S-TX": {"D": "d", "R": "r", "I": "i"}}, CFG, start=0.0,
                      now=H)
    assert "1 parties could not be read" in out and sig.reads == ["d"]  # R has no Kalshi ticker, I is off
```

- [ ] **Step 2: Run them to see them fail**

Run: `.venv/Scripts/python -m pytest -q tests/test_history.py`
Expected: FAIL: collection error, `ImportError: cannot import name 'history' from 'sigbot'`

- [ ] **Step 3: Implement**

In `src/sigbot/cli.py`, apply these replacements in order (each **Find** block occurs exactly once):

1. Find:

```python
  sigbot report       practice results (contested fills, uncontested simulated P&L), then live results
  sigbot analyze      from the recorded quotes: how often and how fast tournament prices close gaps to real money

`check`, `map`, `report` and `analyze` share the account's read budget with a running `sigbot run`
```

   Replace with:

```python
  sigbot report       practice results (contested fills, uncontested simulated P&L), then live results
  sigbot analyze      from the recorded quotes: how often and how fast tournament prices close gaps to real money
  sigbot history      the same study on hourly history since Oct 1 (tournament trades against Kalshi), ~10 minutes

`check`, `map`, `report` and `analyze` share the account's read budget with a running `sigbot run`
```

2. Find:

```python
import httpx

from . import analyze, gate
from .catalog import Catalog, office
from .config import ConfigError, Settings, load_settings
```

   Replace with:

```python
import httpx

from . import analyze, gate, history
from .catalog import Catalog, office
from .config import ConfigError, Settings, load_settings
```

3. Find:

```python
from .sig.client import SigClient, SigError
from .store import Store


```

   Replace with:

```python
from .sig.client import SigClient, SigError
from .store import Store


HISTORY_FROM = datetime(2026, 10, 1, tzinfo=timezone.utc).timestamp()  # the tournament began
HISTORY_READS_PER_MIN = 20  # a running bot needs about 40 of the account's 100 reads a minute


```

4. Find:

```python


COMMANDS = {"check": cmd_check, "map": cmd_map, "verify-map": cmd_verify, "run": cmd_run, "gate": cmd_gate,
            "report": cmd_report, "analyze": cmd_analyze}


```

   Replace with:

```python


def cmd_history(cfg: Settings) -> int:
    mapping = by_race(_mapping(cfg))
    client = SigClient(cfg.sig_api_key, cfg.sig_base_url, HISTORY_READS_PER_MIN, cfg.write_budget)
    api = SigApi(client, cfg.tournament_slug)
    legs = _legs(Catalog.build(api.markets()))
    n = sum(1 for race, rows in mapping.items() for r in rows
            if r.kalshi and r.status != "off" and legs.get(race, {}).get(r.party))
    print(f"Reading the history of {n} parties (about {n / HISTORY_READS_PER_MIN:.0f} minutes at "
          f"{HISTORY_READS_PER_MIN} reads a minute, so a running bot keeps its budget)...")
    print(history.run(api, KalshiClient(), mapping, legs, cfg, HISTORY_FROM, time.time()))
    return 0


COMMANDS = {"check": cmd_check, "map": cmd_map, "verify-map": cmd_verify, "run": cmd_run, "gate": cmd_gate,
            "report": cmd_report, "analyze": cmd_analyze, "history": cmd_history}


```

Create `src/sigbot/history.py`:

```python
"""`sigbot history`: the gap study run on what already happened (the spec's go/no-go check).

`sigbot analyze` needs days of recorded quotes; this reads the tournament's hourly trade candles
(GET /exchanges/{id}/price-history) and Kalshi's hourly candles since the tournament began, for every mapped
party with a Kalshi ticker, and runs the same episode study. The tournament side is the last trade of each hour
(there is no bid/ask history), carried forward through hours without trades; Kalshi's side is the mid of its
closing bid and ask, skipped while wider than REF_MAX_SPREAD. Both are stamped at the end of their hour.
Reads: one per party on the tournament API, paced by the caller's client (a running bot keeps its budget), and
one per party on Kalshi's public API.
"""
from __future__ import annotations

import logging
from typing import Dict, List, Sequence

from . import analyze
from .config import Settings
from .sig.models import Candle

log = logging.getLogger(__name__)
HOUR = 3600.0


def sig_points(candles: Sequence[Candle]) -> List[analyze.Point]:
    """End-of-hour trade prices; an hour without trades adds nothing (the last price carries forward)."""
    return [(c.ts + HOUR, c.close, c.close) for c in candles if c.close is not None]


def run(api, kalshi, mapping: Dict[str, list], catalog_legs: Dict[str, Dict[str, str]], cfg: Settings,
        start: float, now: float) -> str:
    eps: List[analyze.Episode] = []
    failed = parties = 0
    for race, rows in sorted(mapping.items()):
        for row in rows:
            ex = catalog_legs.get(race, {}).get(row.party)
            if not ex or not row.kalshi or row.status == "off":
                continue
            parties += 1
            try:
                sig = sig_points(api.price_history(ex, start))
                ref = kalshi.candles(row.kalshi, start, now)
            except Exception as e:  # one unreadable party must not cost the whole study
                failed += 1
                log.warning("history of %s/%s not read: %s: %s", race, row.party, type(e).__name__, e)
                continue
            if sig and ref:
                eps += analyze.episodes(f"{race}/{row.party}", sig, ref, now, cfg.ref_max_spread)
    head = f"History since the tournament began: {parties} parties with a Kalshi market"
    if failed:
        head += f" ({failed} parties could not be read)"
    return head + "\n" + analyze.summary(eps)
```

In `src/sigbot/refs/kalshi.py`, apply these replacements in order (each **Find** block occurs exactly once):

1. Find:

```python
import logging
import time
from typing import Any, Callable, Dict, Iterable, List, Optional

import httpx
```

   Replace with:

```python
import logging
import time
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

import httpx
```

2. Find:

```python
        return out

    def series_tickers(self) -> List[str]:
        d = self._get("/series", category="Elections")
```

   Replace with:

```python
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
```

- [ ] **Step 4: Run the tests**

Run: `.venv/Scripts/python -m pytest -q tests/test_history.py`
Expected: 4 passed. Then the whole suite: `.venv/Scripts/python -m pytest -q`
Expected: 357 passed.

- [ ] **Step 5: Commit**

```bash
git add src/sigbot/cli.py src/sigbot/history.py src/sigbot/refs/kalshi.py tests/test_history.py
git commit -F - <<'EOF'
feat: history - the gap study on hourly tournament trades against Kalshi since Oct 1
EOF
```

### Task 9: Runbook, settings and spec amendments

The owner's go-live steps (README "Go live"), what changes once live, `/pause` and `/stop` now saved, the new settings in `.env.example`, and the spec amendments for this plan's rulings (§3.1 repair as an exit, §3.2 price-stop confirmation, §4 gates and saved controls, §7 reconciliation, §9 the realtime prototype moved to its own plan).

**Files:**
- Modify: `.env.example`
- Modify: `README.md`
- Modify: `docs/superpowers/specs/2026-10-09-sigbot-design.md`

**Interfaces:**
- Consumes: Tasks 1–8. Produces: documentation only.

- [ ] **Step 1: Write the changes**

In `.env.example`, apply these replacements in order (each **Find** block occurs exactly once):

1. Find:

```text
# Tournament slug: shown by the site URL; `sigbot check` confirms it works.
TOURNAMENT_SLUG=
# paper = practice mode (no orders). live10 / live40 / live80 arrive with live trading.
STAGE=paper

```

   Replace with:

```text
# Tournament slug: shown by the site URL; `sigbot check` confirms it works.
TOURNAMENT_SLUG=
# paper = practice mode (no orders). live10 / live40 / live80 trade for real (the key needs the "trade" scope);
# each opens through its gate the first time it starts: `sigbot gate` shows the evidence.
STAGE=paper

```

2. Find:

```text
# CONV_STOP_COOLDOWN_H=12
# ARB_MIN_PROFIT=0.005
```

   Replace with:

```text
# CONV_STOP_COOLDOWN_H=12
# ARB_MIN_PROFIT=0.005
# Live trading:
# FORCE_STAGE=0              # 1 starts a live stage whose gate is closed (your call)
# LIVE80_FROM=2026-11-01     # live80 is for election week
# LIVE_ORDER_EXPIRY_S=15     # an order's unfilled rest expires this many seconds after placement
# MAX_ORDERS_PER_TICK=5      # order requests per 15-s cycle (the account allows 30 writes a minute)
# RECONCILE_S=60             # compare positions and balance with the exchange this often
# ARB_REPAIR_S=120           # complete an uneven basket within this, else sell the extra shares
# ARB_REPAIR_SLACK=0.02      # a completed set may cost up to break-even + this
# CONV_STOP_CONFIRM_S=120    # a price stop the last trade does not confirm: the bid must stay down this long
```

In `README.md`, apply these replacements in order (each **Find** block occurs exactly once):

1. Find:

```markdown
  if the fair value moves against the position.

This version runs in **practice mode** (`STAGE=paper`): it reads real prices and books, fills its own orders on paper
against the real order book, and reports, but never sends an order. Live trading comes next.

## Run it on your PC (to try it)
```

   Replace with:

```markdown
  if the fair value moves against the position.

It starts in **practice mode** (`STAGE=paper`): it reads real prices and books, fills its own orders on paper against
the real order book, and reports, but never sends an order. **Live trading** (`STAGE=live10`, then `live40` and
`live80`) sends real orders; each stage opens only when its gate's evidence is in (see [Go live](#go-live)).

## Run it on your PC (to try it)
```

2. Find:

````markdown
.venv/Scripts/sigbot verify-map   # cross-check Senate fair values against DeFi Rate
.venv/Scripts/sigbot run          # practice loop (Ctrl+C to stop)
.venv/Scripts/sigbot report       # practice results, incl. the share of fills that were "contested"
.venv/Scripts/sigbot analyze      # how often/fast tournament prices closed gaps to real money
.venv/Scripts/python -m pytest    # tests
```

`check`, `map`, `report` and `analyze` share the account's API budget (100 reads a minute across all keys)
with a running bot: a 429 costs the bot a full minute, so run them sparingly while it is live.

The API returns 403 until the account has a confirmed email, has accepted the current Terms, and has a
````

   Replace with:

````markdown
.venv/Scripts/sigbot verify-map   # cross-check Senate fair values against DeFi Rate
.venv/Scripts/sigbot run          # practice loop (Ctrl+C to stop)
.venv/Scripts/sigbot report       # practice results, incl. the share of fills that were "contested"; live results
.venv/Scripts/sigbot analyze      # how often/fast tournament prices closed gaps to real money
.venv/Scripts/sigbot gate         # is the next stage open? the evidence, check by check
.venv/Scripts/sigbot history      # the gap study on hourly history since Oct 1 (about 10 minutes)
.venv/Scripts/python -m pytest    # tests
```

`check`, `map`, `gate`, `report` and `analyze` share the account's API budget (100 reads a minute across all keys)
with a running bot: a 429 costs the bot a full minute, so run them sparingly while it is live (`history` paces
itself to leave the bot its share).

The API returns 403 until the account has a confirmed email, has accepted the current Terms, and has a
````

3. Find:

````markdown
cd /opt/sigbot && sudo -u sigbot .venv/bin/sigbot report
cd /opt/sigbot && sudo -u sigbot .venv/bin/sigbot analyze
du -sh /opt/sigbot/data; df -h /           # disk used by the database and logs; space left on the disk
```
````

   Replace with:

````markdown
cd /opt/sigbot && sudo -u sigbot .venv/bin/sigbot report
cd /opt/sigbot && sudo -u sigbot .venv/bin/sigbot analyze
cd /opt/sigbot && sudo -u sigbot .venv/bin/sigbot gate
du -sh /opt/sigbot/data; df -h /           # disk used by the database and logs; space left on the disk
```
````

4. Find:

```markdown
If the service stops with exit code 2, it found a configuration problem (a bad `.env` or `mapping.csv`) and will
not restart by itself: the log says what is wrong. Fix it, then `systemctl start sigbot`.

## Telegram (alerts + remote control)
```

   Replace with:

````markdown
If the service stops with exit code 2, it found a configuration problem (a bad `.env` or `mapping.csv`) and will
not restart by itself: the log says what is wrong. Fix it, then `systemctl start sigbot`.

## Go live

Live trading sends real orders with your tournament balance, from the server only (never from two machines).

1. After 2 days of practice on the server, look at the evidence:
   ```bash
   cd /opt/sigbot && sudo -u sigbot .venv/bin/sigbot gate
   cd /opt/sigbot && sudo -u sigbot .venv/bin/sigbot history
   ```
   `gate` must say `Gate for live10: OPEN`. `history` shows whether the tournament's prices have been moving
   towards real money since Oct 1, which is what the fair-value trades need.
2. On the tournament site create a new API key with the **read and trade** scopes (My Profile -> API Keys). In
   `/opt/sigbot/.env` replace `SIG_API_KEY` with it and set `STAGE=live10`, then `systemctl restart sigbot`.
   Telegram's start message now says `LIVE stage=live10`. Then revoke the old read-only key on the site.
3. Moving up: when `sigbot gate` shows the next gate OPEN (live40: 3 clean days in live10, live P&L >= 0 and the
   gap study; live80: the same in live40, from Nov 1), set `STAGE` to it and restart. A gate is checked once, when
   its stage first starts. `FORCE_STAGE=1` in `.env` starts a stage whose gate is closed: your call.

What changes once it is live:
- Every order is a limit order that takes what the book shows and expires after 15 s. When the bot starts, and
  on `/stop`, it cancels **every** resting order in the tournament, including any you placed by hand.
- Every minute it compares the exchange's positions and balance with its books. Positions you hold yourself are
  left alone and the bot stays out of those races. If its own positions differ from the exchange, it corrects its
  books, pauses new entries and tells you: look at `sigbot report`, then send `/resume`.
- Do not trade by hand in a race the bot holds: that looks like a mismatch and pauses it.
- A basket whose legs filled unevenly is completed within 2 minutes if that stays near break-even; otherwise the
  extra shares are sold and you get a message.
- Do not switch back to `STAGE=paper` while live positions are open: practice mode does not manage them. To stop
  trading, send `/stop` (exits go on) and let the positions close.

## Telegram (alerts + remote control)
````

5. Find:

```markdown
## Emergency stop

- Telegram `/stop` or `/pause`: immediate, but they last only until the bot restarts (a crash, a reboot or an
  update).
- A stop that survives restarts: `touch /opt/sigbot/data/KILL` on the server (no new entries while the file exists;
  exits go on). `/resume` does not remove it; `rm /opt/sigbot/data/KILL` does.
```

   Replace with:

```markdown
## Emergency stop

- Telegram `/stop` or `/pause`: immediate, and saved: they last through restarts (a crash, a reboot, an update)
  until `/resume`. `/stop` also pulls every resting order.
- A stop that survives restarts: `touch /opt/sigbot/data/KILL` on the server (no new entries while the file exists;
  exits go on). `/resume` does not remove it; `rm /opt/sigbot/data/KILL` does.
```

In `docs/superpowers/specs/2026-10-09-sigbot-design.md`, apply these replacements in order (each **Find** block occurs exactly once):

1. Find:

```markdown
  the spread.
- **Live only (Plan 2):** one multi-leg order with a 15-second expiry; uneven fills are repaired within 2 minutes at
  up to break-even + 0.02, otherwise the excess is sold and an alert sent.

### 3.2 Fair value (short holds)
```

   Replace with:

```markdown
  the spread.
- **Live only (Plan 2):** one multi-leg order with a 15-second expiry; uneven fills are repaired within 2 minutes at
  up to break-even + 0.02, otherwise the excess is sold and an alert sent. A repair buy completes a basket already
  held, so the risk limits treat it as an exit.

### 3.2 Fair value (short holds)
```

2. Find:

```markdown
  a 6-point move to stop out):
  - Price stop, needs no reference data: the tournament's own bid, confirmed by the last trade, is 0.05 below the
    anchor → sell everything.
  - Fair stop: the fair value fell 0.03 below the anchor → sell everything.
  - Take profit: sell everything once the bid is within 0.005 of fair, at a profit.
```

   Replace with:

```markdown
  a 6-point move to stop out):
  - Price stop, needs no reference data: the tournament's own bid, confirmed by the last trade, is 0.05 below the
    anchor → sell everything. The last trade carries no time, so an old one cannot veto the stop: a bid that stays
    below for `CONV_STOP_CONFIRM_S` (2 minutes) confirms it on its own.
  - Fair stop: the fair value fell 0.03 below the anchor → sell everything.
  - Take profit: sell everything once the bid is within 0.005 of fair, at a profit.
```

3. Find:

```markdown
| `live80` | 80,000 | election week, if still clean |

Limits are always enforced in code (`risk.py`) and override the strategies:
- Cash ≥ 20,000.
```

   Replace with:

```markdown
| `live80` | 80,000 | election week, if still clean |

Gates are checked by `sigbot run` the first time a stage starts (`sigbot gate` shows the evidence); `FORCE_STAGE=1`
is the owner's override. "No errors" means no error events: crashes, position mismatches, unhedged baskets. The gap
condition for `live40`: of the gaps that closed, the tournament's price did at least half of the closing on average.
`live80` opens from `LIVE80_FROM` (Nov 1).

Limits are always enforced in code (`risk.py`) and override the strategies:
- Cash ≥ 20,000.
```

4. Find:

```markdown
  cannot trip it) against a baseline taken at 00:00 UTC and saved in the store, so a restart cannot reset it.
  Entries pause until the next day; exits continue.
- Telegram `/pause` and `/stop`, plus a `data/KILL` file.
- Exits are never blocked and always get their order-book read.

```

   Replace with:

```markdown
  cannot trip it) against a baseline taken at 00:00 UTC and saved in the store, so a restart cannot reset it.
  Entries pause until the next day; exits continue.
- Telegram `/pause` and `/stop` (saved: they last through restarts until `/resume`), plus a `data/KILL` file.
- Exits are never blocked and always get their order-book read.

```

5. Find:

```markdown
  recorded outcome (YES/NO/REFUND) and new markets are picked up. Exchanges missing from a price read are logged.
- **Restarts:** the ledger and the daily loss baseline live in SQLite, so the bot resumes where it was. In live mode
  it also cancels all resting orders at start-up and reconciles with exchange positions (Plan 2).

## 8. Testing
```

   Replace with:

```markdown
  recorded outcome (YES/NO/REFUND) and new markets are picked up. Exchanges missing from a price read are logged.
- **Restarts:** the ledger and the daily loss baseline live in SQLite, so the bot resumes where it was. In live mode
  it also cancels all resting orders at start-up, books what the last run's orders filled, and reconciles with the
  exchange's positions.
- **Reconciliation (live, every 60 s):** positions and balance are read from the exchange. The owner's own positions
  are kept apart and the bot stays out of their races. A difference in the bot's own positions, seen twice in a row
  (reports can lag fills), corrects its books to the exchange, pauses new entries and alerts. Cash is the exchange's
  balance.

## 8. Testing
```

6. Find:

```markdown
|---|---|---|
| 1. Practice mode | Everything in §5 + deploy + Telegram; runs 24/7 in practice | Oct 10–12 |
| 2. Live trading | Live executor (multi-leg baskets, repairs, expiries, canonical-response handling), reconciliation every 60 s, cash sync, start-up cancel-all, stage gating, history-based go/no-go, realtime-client prototype | Oct 13–18 |
| 3. Election night | §3.3 on the realtime feed; rehearsal on recorded data | Oct 19–28 |
| Freeze | Rehearsal only; fixes but no features | Oct 29 – Nov 2 |
```

   Replace with:

```markdown
|---|---|---|
| 1. Practice mode | Everything in §5 + deploy + Telegram; runs 24/7 in practice | Oct 10–12 |
| 2. Live trading | Live executor (multi-leg baskets, repairs, expiries, canonical-response handling), reconciliation every 60 s, cash sync, start-up cancel-all, stage gating, history-based go/no-go (the realtime-client prototype moved to its own plan, 2b, so live trading is not held up by it) | Oct 13–18 |
| 3. Election night | §3.3 on the realtime feed; rehearsal on recorded data | Oct 19–28 |
| Freeze | Rehearsal only; fixes but no features | Oct 29 – Nov 2 |
```

- [ ] **Step 2: Run the whole suite**

Run: `.venv/Scripts/python -m pytest -q`
Expected: 357 passed.

- [ ] **Step 3: Commit**

```bash
git add .env.example README.md docs/superpowers/specs/2026-10-09-sigbot-design.md
git commit -F - <<'EOF'
docs: go-live runbook, live settings, spec amendments for Plan 2's rulings
EOF
```

---

## Rulings made while writing this plan

Each says what was decided, why, and what it costs if wrong.

1. **The realtime-client prototype moved out of Plan 2 into its own plan (2b).** Live trading does not need it, and it brings a new dependency (a websocket library). *Cost: Plan 3's riskiest piece starts a few days later; 2b can run while live10 does.*
2. **Single orders expire after 15 s too** (the spec names 15 s for baskets only). A resting remainder's fills are collected after expiry, and its race is busy until then. *Cost: a race can't be traded again for about 25 s after an order rests.*
3. **Every order is on record (uncertain) before it is sent.** *Cost: two store writes per order.*
4. **The owner's positions are kept apart.** That includes the ~500 SUSQies already held, and any later hand trade on an exchange the bot holds nothing on. The bot never trades those races. A hand trade in a race the bot holds looks like a mismatch and pauses it. *Cost: the bot skips races you trade by hand.*
5. **A mismatch corrects the bot's books to the exchange, then pauses entries** (the spec says pause and alert). The correction keeps exits from overselling. *Cost: the correction is booked at the position's average cost, so realized P&L for that race is approximate (cash stays exact).*
6. **A difference must be seen twice, 60 s apart, before anything is done, and a vanished position first triggers a market-list refresh.** *Cost: a real mismatch is acted on 1–3 minutes late.*
7. **An uncertain order is resolved from the position and booked at its limit,** the worst price it could have had. *Cost: P&L for that fill is pessimistic by at most the spread.*
8. **Repair buys pass the risk limits** (they complete a hedge). *Cost: a repair can take cash slightly under CASH_FLOOR.*
9. **Price stop: a bid that stays under the stop for 2 minutes confirms it when the last trade doesn't** (spec §3.2 amended). This also applies in practice mode. *Cost: a thin bid lasting 2 minutes can stop out a position that a real but untimestamped last trade would have kept.*
10. **`/pause` and `/stop` are saved across restarts** (spec §4 amended). *Cost: none.*
11. **Gates are enforced in code and checked once per stage, with FORCE_STAGE as the override.** live80 opens from LIVE80_FROM (Nov 1). live40's gap condition: the tournament's price did at least 50% of the closing. *Cost: if a gate misjudges, you need FORCE_STAGE.*
12. **"No errors" means no error-level events:** crashes, mismatches, unhedged baskets. Cycle failures and order problems are warnings. *Cost: a run of rejected orders does not close a gate on its own.*
13. **At most 5 order requests per cycle** (20 a minute against the budget of 25), exits first. *Cost: a burst of opportunities takes a few cycles.*
14. **Cancel-all at start-up and on `/stop` also cancels resting orders you placed by hand** (the README says so). *Cost: you can't keep resting orders by hand while the bot is live.*
15. **Equity for the daily loss stop includes your own positions, valued like the bot's.** *Cost: their moves count toward the 3% daily stop.*
16. **Live cash is the exchange balance, synced every minute.** *Cost: between a settlement and the next market-list refresh, a payout can be counted twice for up to a minute.*
17. **`sigbot history` paces itself at 20 reads a minute.** *Cost: about 10 minutes per run.*
18. **A half-exit that fills in pieces counts as the half once the whole order has filled.** If it expires partly filled, the next cycle halves the remainder. *Cost: up to about 75% can be sold before the flag sets.*
19. **Order problems are messaged at most every 5 minutes; every one is recorded as an event.** *Cost: a second, different problem within 5 minutes shows only in the log and `events`.*
20. **Not done, because nothing needs it:** a `mode` column for practice checks (live fills are real, so they are never "contested"). The Plan 3 notes stay for Plan 3: net cap 0 from 16:00 ET Nov 3, and NO/REFUND settlement tests.

## Owner steps (after this plan is implemented, reviewed and merged)

1. **Update the server** with the new code: on your PC repeat README steps 2–3 (pack, upload, install). The practice bot keeps running in `STAGE=paper`, with nothing else changed.
2. **Wait for 2 days of practice on the server** (from Oct 12, 20:39 UTC), then on the server run `sigbot gate` and `sigbot history`. `gate` must say `Gate for live10: OPEN`.
3. **Create a new API key** with the **read and trade** scopes. Put it in `/opt/sigbot/.env` as `SIG_API_KEY`, set `STAGE=live10`, then run `systemctl restart sigbot`. Telegram should say `LIVE stage=live10`. Then revoke the old read-only key.
4. **For the first hour, watch Telegram and run `sigbot report`.** Every fill shows up as `LIVE fills`. A "Positions did not match" message means the bot paused itself: look at the report, then send `/resume`.
5. **Later stages:** when `sigbot gate` shows the next gate OPEN, set `STAGE` to it and restart.

## What comes next

- **Plan 2b, realtime prototype:** `POST /realtime/token`, Supabase private channel `tournament:{id}:markets`, revision-gap handling, recorded to the store, tested against the live feed during live10.
- **Plan 3, election night** (spec §3.3): the realtime feed for books and trades, the ET schedule, flattening by 16:00 ET Nov 3 (net cap 0 from then), sniping, `/called`, recycling, shutdown at 11:55 ET Nov 4, and a rehearsal on recorded data.
