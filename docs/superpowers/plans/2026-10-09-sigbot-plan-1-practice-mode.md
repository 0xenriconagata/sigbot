# sigbot Plan 1: Practice Mode Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A bot that runs 24/7 on a Linux server in practice mode. It reads the tournament's prices and order books, computes fair values from Kalshi and Polymarket, and simulates basket and fair-value trades against the real books under hard risk limits. It records everything and reports through Telegram, without ever sending an order.

**Architecture:** A single Python process runs one cycle every 15 s (`engine.py`):
- bulk tournament prices, plus Kalshi/Polymarket every 15 s;
- fair values;
- pure strategy functions turning prices into `Intent`s;
- `risk.py` approves or shrinks them;
- an executor fills them; in this plan `paper.py` walks the real order books;
- a SQLite ledger and store;
- Telegram for alerts and commands on its own thread.

The executor interface (`execute(intents, books) -> fills`) is where Plan 2 plugs in live orders.

**Tech Stack:** Python ≥ 3.11, httpx, python-dotenv, sqlite3 (stdlib). Tests: pytest, respx. Server: Ubuntu 24.04 with systemd.

**Spec:** `docs/superpowers/specs/2026-10-09-sigbot-design.md`

## Global Constraints

- Python ≥ 3.11. Runtime dependencies are only `httpx>=0.27` and `python-dotenv>=1.0`; dev only `pytest>=8` and `respx>=0.21`.
- No order-placing code in this plan. `sigbot run` refuses any `STAGE` other than `paper`.
- Every Super Market API call goes through `SigClient`, with budgets `READ_BUDGET=80` and `WRITE_BUDGET=25` per minute (the account limit is 100 + 30).
- Prices: books are YES-normalized; limit prices sit on the 0.005 tick between 0.005 and 0.995.
- Secrets live only in `.env`, which is gitignored and never printed, logged or committed.
- `print` output must be ASCII-safe for Windows consoles (the CLI reconfigures stdout with `errors="replace"`).
- Commands are written for Windows (`.venv/Scripts/python`); on Linux use `.venv/bin/python`.
- The repo root is the `sigbot/` folder that already holds `docs/`, with git already initialized.

## Before you start

- Every code block in this plan was run against its tests before the plan was written: 154 tests pass on Python 3.14 / Windows. Copy the code exactly. If a test fails, the copy differs from the plan.
- Tasks are in dependency order and each ends with a commit. Task 15 needs the owner for steps involving their API key, Telegram and server. Those steps are marked **Owner**.

## File map

| File | Responsibility |
|---|---|
| `src/sigbot/config.py` | Settings from `.env`; stage caps |
| `src/sigbot/sig/ratelimit.py`, `sig/client.py` | Per-minute token buckets; HTTP with the documented retry policy |
| `src/sigbot/sig/models.py`, `sig/api.py` | Typed JSON views; tournament read endpoints |
| `src/sigbot/catalog.py` | Market titles → races (`S-TX`, `H-PA-07`, `CH-HOUSE`, …) and party legs |
| `src/sigbot/refs/models.py`, `kalshi.py`, `polymarket.py`, `defirate.py` | Real-money quotes and discovery; DeFi Rate cross-check |
| `src/sigbot/refs/mapping.py` | `data/mapping.csv`: race/party → Kalshi ticker, Polymarket token |
| `src/sigbot/fair.py` | Fair value and uncertainty per race |
| `src/sigbot/ledger_types.py`, `store.py`, `ledger.py` | Holding/Fill/Intent records; SQLite history; holdings and cash |
| `src/sigbot/strategies/book.py`, `arb.py`, `convergence.py` | Book walking; NO baskets; fair-value trades (pure functions) |
| `src/sigbot/risk.py`, `paper.py` | Hard limits; practice-mode fills against real books |
| `src/sigbot/notify.py` | Telegram alerts and `/status /pause /resume /stop` |
| `src/sigbot/engine.py` | The trading cycle: catalog refresh and settlement, exits first, persisted loss baseline |
| `src/sigbot/analyze.py`, `cli.py` | Gap-closing study from the recorded quotes; `sigbot` commands |
| `deploy/sigbot.service`, `deploy/install.sh`, `README.md` | Server install and runbook |

---

### Task 1: Project scaffold and settings

**Files:**
- Create: `pyproject.toml`
- Create: `.gitignore`
- Create: `.env.example`
- Create: `src/sigbot/__init__.py`
- Create: `src/sigbot/config.py`
- Test: `tests/test_config.py`

**Interfaces:**
- Consumes: nothing
- Produces: `sigbot.config`:
    - `STAGE_CAPS: dict[str, float]` = paper 40,000 / live10 10,000 / live40 40,000 / live80 80,000
    - `Settings` (frozen dataclass; every field is read from the env var of the same name in upper case, e.g.
      `cash_floor` ← `CASH_FLOOR`), properties `deploy_cap -> float`, `live -> bool`
    - `load_settings(env: Mapping[str, str] | None = None, env_file: str = ".env") -> Settings`
    - `ConfigError(ValueError)`

- [ ] **Step 1: Create `pyproject.toml`**

```toml
[build-system]
requires = ["setuptools>=68"]
build-backend = "setuptools.build_meta"

[project]
name = "sigbot"
version = "0.1.0"
description = "Automated trader for the Susquehanna Predictions Cup (practice mode first)"
requires-python = ">=3.11"
dependencies = ["httpx>=0.27", "python-dotenv>=1.0"]

[project.optional-dependencies]
dev = ["pytest>=8", "respx>=0.21"]

[project.scripts]
sigbot = "sigbot.cli:main"

[tool.setuptools.packages.find]
where = ["src"]

[tool.pytest.ini_options]
testpaths = ["tests"]
pythonpath = ["src"]
```

- [ ] **Step 2: Create `.gitignore`**

```text
.env
.venv/
data/
__pycache__/
*.egg-info/
.pytest_cache/
```

- [ ] **Step 3: Create `.env.example`**

```bash
# Copy to .env and fill in. Never commit or share .env.
# Super Market API key: My Profile -> API Keys -> Create Key. Practice mode needs only the "read" scope.
# The API answers 403 until your email is confirmed, the Terms are accepted and the Cup registration is complete.
SIG_API_KEY=
# Tournament slug: shown by the site URL; `sigbot check` confirms it works.
TOURNAMENT_SLUG=
# paper = practice mode (no orders). live10 / live40 / live80 arrive with live trading.
STAGE=paper

# Telegram alerts + commands (/status /pause /resume /stop). Leave blank to disable.
# Token from @BotFather; chat id from https://api.telegram.org/bot<TOKEN>/getUpdates after messaging your bot.
TELEGRAM_TOKEN=
TELEGRAM_CHAT_ID=

# Everything below has sensible defaults (see src/sigbot/config.py); uncomment to change.
# READ_BUDGET=80
# WRITE_BUDGET=25
# SIG_POLL_S=15
# REF_POLL_S=15
# CASH_FLOOR=20000
# RACE_CAP_FRAC=0.08
# NET_CAP_FRAC=0.25
# DAILY_LOSS_FRAC=0.03
# CONV_MIN_EDGE=0.02
# ARB_MIN_PROFIT=0.005
```

- [ ] **Step 4: Create `src/sigbot/__init__.py`**

(empty file)

- [ ] **Step 5: Create the virtual environment and install**

```bash
python -m venv .venv
.venv/Scripts/python -m pip install -e ".[dev]"
```
Expected: ends with `Successfully installed ... sigbot-0.1.0 ...`.

- [ ] **Step 6: Write the failing test `tests/test_config.py`**

```python
from pathlib import Path

import pytest

from sigbot.config import ConfigError, load_settings

BASE = {"SIG_API_KEY": "k", "TOURNAMENT_SLUG": "midterms"}


def test_defaults():
    s = load_settings(BASE)
    assert s.stage == "paper"
    assert s.deploy_cap == 40_000.0
    assert s.live is False
    assert s.read_budget == 80
    assert s.sig_poll_s == 15.0 and s.kill_file == Path("data/KILL")
    assert s.db_path == Path("data/sigbot.db")


def test_overrides_are_typed():
    s = load_settings({**BASE, "STAGE": "live10", "READ_BUDGET": "60", "CASH_FLOOR": "15000",
                       "DB_PATH": "x.db", "TELEGRAM_CHAT_ID": "42"})
    assert s.stage == "live10" and s.deploy_cap == 10_000.0 and s.live
    assert s.read_budget == 60 and isinstance(s.read_budget, int)
    assert s.cash_floor == 15_000.0
    assert s.db_path == Path("x.db")
    assert s.telegram_chat_id == "42"


def test_missing_key():
    with pytest.raises(ConfigError, match="SIG_API_KEY"):
        load_settings({"TOURNAMENT_SLUG": "m"})


def test_bad_stage():
    with pytest.raises(ConfigError, match="STAGE"):
        load_settings({**BASE, "STAGE": "yolo"})


def test_bad_number():
    with pytest.raises(ConfigError, match="READ_BUDGET"):
        load_settings({**BASE, "READ_BUDGET": "lots"})


@pytest.mark.parametrize("name,value", [("SIG_POLL_S", "0"), ("SIG_POLL_S", "nan"), ("RACE_CAP_FRAC", "1.5"),
                                        ("CONV_KELLY", "-0.1"), ("MAX_BOOKS_PER_TICK", "-1")])
def test_out_of_range_values_rejected(name, value):
    with pytest.raises(ConfigError, match=name):
        load_settings({**BASE, name: value})
```

- [ ] **Step 7: Run it and see it fail**

```bash
.venv/Scripts/python -m pytest tests/test_config.py -v
```
Expected: FAIL at collection with `ModuleNotFoundError: No module named 'sigbot.config'`.

- [ ] **Step 8: Write `src/sigbot/config.py`**

```python
"""Settings from the environment (.env). One frozen object is passed everywhere."""
from __future__ import annotations

import os
from dataclasses import MISSING, dataclass, fields
from pathlib import Path
from typing import Mapping, Optional

from dotenv import dotenv_values

# Most SUSQies the bot may have at work (open cost basis) in each stage.
STAGE_CAPS = {"paper": 40_000.0, "live10": 10_000.0, "live40": 40_000.0, "live80": 80_000.0}


class ConfigError(ValueError):
    pass


@dataclass(frozen=True)
class Settings:
    sig_api_key: str
    tournament_slug: str
    sig_base_url: str = "https://www.thesuper.market/api/v1"
    stage: str = "paper"
    # API budget per minute (the account limit is 100 reads + 30 writes, shared by all keys)
    read_budget: int = 80
    write_budget: int = 25
    db_path: Path = Path("data/sigbot.db")
    mapping_path: Path = Path("data/mapping.csv")
    log_path: Path = Path("data/sigbot.log")
    kill_file: Path = Path("data/KILL")
    telegram_token: str = ""
    telegram_chat_id: str = ""
    # polling
    sig_poll_s: float = 15.0
    ref_poll_s: float = 15.0
    ref_max_age_s: float = 120.0
    max_books_per_tick: int = 6
    catalog_refresh_s: float = 900.0
    fair_outage_alert_s: float = 1800.0
    # risk
    cash_floor: float = 20_000.0
    race_cap_frac: float = 0.08
    arb_cap_frac: float = 0.30
    net_cap_frac: float = 0.25
    daily_loss_frac: float = 0.03
    min_order_qty: int = 25
    paper_start_cash: float = 100_000.0
    # arbitrage (NO baskets)
    arb_min_profit: float = 0.005
    arb_max_sets: int = 2000
    arb_depth_frac: float = 0.5
    # early exit (before settlement) only when baskets use this share of their cap, and only for this
    # share of the locked-in profit; otherwise baskets are held to settlement
    arb_capital_bound_frac: float = 0.8
    arb_early_share: float = 0.5
    # convergence (fair-value trades, short holds)
    conv_min_edge: float = 0.02
    conv_unc_mult: float = 1.0
    conv_kelly: float = 0.25
    conv_take_half_at: float = 0.5
    conv_exit_band: float = 0.005
    conv_stop: float = 0.03  # fair value falls this far below the fair value at entry
    conv_price_stop: float = 0.05  # the tournament's own bid falls this far below the fair value at entry
    conv_max_hold_h: float = 72.0  # time stop: after this, exit at the bid once it is within the uncertainty
    conv_depth_frac: float = 0.5
    # reference prices (Kalshi, Polymarket)
    ref_max_spread: float = 0.04
    ref_max_other: float = 0.05
    ref_max_disagree: float = 0.08
    kalshi_min_oi: float = 2_000.0
    poly_min_depth: float = 500.0

    @property
    def deploy_cap(self) -> float:
        return STAGE_CAPS[self.stage]

    @property
    def live(self) -> bool:
        return self.stage != "paper"


def load_settings(env: Optional[Mapping[str, str]] = None, env_file: str = ".env") -> Settings:
    """Read every Settings field from NAME_IN_UPPER_CASE. `env` replaces the environment (tests)."""
    values = {**dotenv_values(env_file), **os.environ} if env is None else dict(env)
    kwargs = {}
    for f in fields(Settings):
        raw = values.get(f.name.upper())
        if raw is None or raw == "":
            continue
        default = f.default
        try:
            if default is MISSING or isinstance(default, str):
                kwargs[f.name] = raw
            elif isinstance(default, Path):
                kwargs[f.name] = Path(raw)
            elif isinstance(default, int):
                kwargs[f.name] = int(raw)
            else:
                kwargs[f.name] = float(raw)
        except ValueError as e:
            raise ConfigError(f"{f.name.upper()}={raw!r} is not a valid value: {e}") from e
    for required in ("sig_api_key", "tournament_slug"):
        if not kwargs.get(required):
            raise ConfigError(f"{required.upper()} is missing: set it in .env")
    settings = Settings(**kwargs)
    if settings.stage not in STAGE_CAPS:
        raise ConfigError(f"STAGE must be one of {sorted(STAGE_CAPS)}, not {settings.stage!r}")
    _validate(settings)
    return settings


def _validate(s: Settings) -> None:
    positive = ("read_budget", "write_budget", "sig_poll_s", "ref_poll_s", "ref_max_age_s", "min_order_qty",
                "paper_start_cash", "arb_max_sets", "kalshi_min_oi", "poly_min_depth", "catalog_refresh_s",
                "fair_outage_alert_s", "conv_max_hold_h")
    fractions = ("race_cap_frac", "arb_cap_frac", "net_cap_frac", "daily_loss_frac", "arb_depth_frac",
                 "arb_capital_bound_frac", "arb_early_share", "conv_kelly", "conv_take_half_at", "conv_depth_frac",
                 "conv_price_stop", "ref_max_spread", "ref_max_other", "ref_max_disagree")
    for name in positive:
        v = getattr(s, name)
        if not v > 0:  # also rejects NaN
            raise ConfigError(f"{name.upper()} must be greater than 0, not {v!r}")
    for name in fractions:
        v = getattr(s, name)
        if not 0 <= v <= 1:
            raise ConfigError(f"{name.upper()} must be between 0 and 1, not {v!r}")
    if s.max_books_per_tick < 0 or s.cash_floor < 0:
        raise ConfigError("MAX_BOOKS_PER_TICK and CASH_FLOOR cannot be negative")
```

- [ ] **Step 9: Run the tests and see them pass**

```bash
.venv/Scripts/python -m pytest tests/test_config.py -v
.venv/Scripts/python -m pytest -q
```
Expected: 10 passed in the task's file(s); the whole suite passes.

- [ ] **Step 10: Commit**

```bash
git add pyproject.toml .gitignore .env.example src/sigbot/__init__.py src/sigbot/config.py tests/test_config.py
git commit -m "feat: project scaffold and settings from .env"
```

### Task 2: Rate-limited API client with the documented retry policy

**Files:**
- Create: `src/sigbot/sig/__init__.py`
- Create: `src/sigbot/sig/ratelimit.py`
- Create: `src/sigbot/sig/client.py`
- Test: `tests/test_client.py`

**Interfaces:**
- Consumes: nothing
- Produces: `sigbot.sig.ratelimit.TokenBucket(per_minute: int, clock=time.monotonic, sleep=time.sleep)`:
    `.acquire() -> None` (blocks), `.drain(seconds: float) -> None`, `.available() -> float`
  `sigbot.sig.client`:
    - `SigClient(api_key, base_url, read_budget=80, write_budget=25, http=None, sleep=time.sleep,
      clock=time.monotonic, jitter=random.random, max_attempts=4)` with `.get(path, **params) -> Any`
      (None params dropped), `.post(path, body: dict) -> Any`, `.delete(path) -> Any`
    - `SigError(status: int, code: str, message: str, retry_after: float | None)`; codes the client retries:
      RATE_LIMITED, TX_CONFLICT, SERVICE_UNAVAILABLE, REQUEST_IN_FLIGHT, ORDER_STATUS_UNKNOWN, NETWORK, BAD_JSON
    - `new_idempotency_key() -> str`

- [ ] **Step 1: Create `src/sigbot/sig/__init__.py`** (empty file)

- [ ] **Step 2: Write the failing test `tests/test_client.py`**

```python
import httpx
import pytest
import respx

from sigbot.sig.client import SigClient, SigError
from sigbot.sig.ratelimit import TokenBucket

BASE = "https://api.test/api/v1"


class FakeTime:
    def __init__(self):
        self.now = 0.0
        self.slept = []

    def clock(self):
        return self.now

    def sleep(self, s):
        self.slept.append(s)
        self.now += s


def make_client(t: FakeTime, **kw) -> SigClient:
    return SigClient("secret", BASE, http=httpx.Client(base_url=BASE), sleep=t.sleep, clock=t.clock,
                     jitter=lambda: 0.0, **kw)


def test_bucket_burst_then_waits():
    t = FakeTime()
    b = TokenBucket(60, clock=t.clock, sleep=t.sleep)  # 1 token/s, burst 12
    for _ in range(12):
        b.acquire()
    assert t.slept == []
    b.acquire()
    assert t.slept == [pytest.approx(1.0)]


def test_bucket_drain():
    t = FakeTime()
    b = TokenBucket(60, clock=t.clock, sleep=t.sleep)
    b.drain(30)
    b.acquire()
    assert sum(t.slept) == pytest.approx(31.0)


@respx.mock
def test_get_sends_key_and_drops_none_params():
    route = respx.get(f"{BASE}/markets").mock(return_value=httpx.Response(200, json={"data": []}))
    c = make_client(FakeTime())
    assert c.get("/markets", limit=5, cursor=None) == {"data": []}
    req = route.calls.last.request
    assert req.headers["Authorization"] == "Bearer secret"
    assert req.url.params.get("limit") == "5" and "cursor" not in req.url.params


@respx.mock
def test_retries_service_unavailable_then_succeeds():
    respx.get(f"{BASE}/x").mock(side_effect=[
        httpx.Response(503, json={"error": {"code": "SERVICE_UNAVAILABLE", "message": "busy"}},
                       headers={"Retry-After": "2"}),
        httpx.Response(200, json={"ok": True})])
    t = FakeTime()
    assert make_client(t).get("/x") == {"ok": True}
    assert t.slept == [2.0]


@respx.mock
def test_rate_limited_drains_bucket():
    respx.get(f"{BASE}/x").mock(side_effect=[
        httpx.Response(429, json={"error": {"code": "RATE_LIMITED", "message": "slow"}},
                       headers={"Retry-After": "60"}),
        httpx.Response(200, json={"ok": True})])
    t = FakeTime()
    assert make_client(t).get("/x") == {"ok": True}
    assert sum(t.slept) >= 60.0


@respx.mock
def test_client_error_raised_without_retry():
    route = respx.post(f"{BASE}/orders").mock(return_value=httpx.Response(
        400, json={"error": {"code": "VALIDATION_ERROR", "message": "off tick"}}))
    with pytest.raises(SigError) as e:
        make_client(FakeTime()).post("/orders", {"price": 0.333})
    assert e.value.code == "VALIDATION_ERROR" and e.value.status == 400
    assert route.call_count == 1


@respx.mock
def test_gives_up_after_max_attempts():
    route = respx.get(f"{BASE}/x").mock(return_value=httpx.Response(502, text="bad gateway"))
    with pytest.raises(SigError) as e:
        make_client(FakeTime(), max_attempts=3).get("/x")
    assert e.value.code == "SERVICE_UNAVAILABLE"
    assert route.call_count == 3


@respx.mock
def test_in_flight_waits_90s_then_retries_same_body():
    route = respx.post(f"{BASE}/orders").mock(side_effect=[
        httpx.Response(409, json={"error": {"code": "REQUEST_IN_FLIGHT", "message": "busy"}}),
        httpx.Response(200, json={"orderId": 1})])
    t = FakeTime()
    assert make_client(t).post("/orders", {"idempotencyKey": "k"}) == {"orderId": 1}
    assert t.slept == [90.0]
    assert route.calls[0].request.content == route.calls[1].request.content


@respx.mock
def test_transport_error_is_retried():
    respx.get(f"{BASE}/x").mock(side_effect=[httpx.ConnectError("boom"), httpx.Response(200, json={"ok": 1})])
    assert make_client(FakeTime()).get("/x") == {"ok": 1}


@respx.mock
def test_rate_limited_without_retry_after_waits_a_minute():
    respx.get(f"{BASE}/x").mock(side_effect=[
        httpx.Response(429, json={"error": {"code": "RATE_LIMITED", "message": "slow"}}),
        httpx.Response(200, json={"ok": 1})])
    t = FakeTime()
    make_client(t).get("/x")
    assert sum(t.slept) >= 60.0


@respx.mock
def test_redirect_is_an_error_not_a_success():
    route = respx.get(f"{BASE}/x").mock(return_value=httpx.Response(302, headers={"Location": "https://elsewhere"}))
    with pytest.raises(SigError) as e:
        make_client(FakeTime()).get("/x")
    assert e.value.code == "HTTP_302" and route.call_count == 1


@respx.mock
def test_non_json_success_body_is_retried():
    respx.get(f"{BASE}/x").mock(side_effect=[httpx.Response(200, text="<html>maintenance</html>"),
                                             httpx.Response(200, json={"ok": 1})])
    assert make_client(FakeTime()).get("/x") == {"ok": 1}
```

- [ ] **Step 3: Run it and see it fail**

```bash
.venv/Scripts/python -m pytest tests/test_client.py -v
```
Expected: FAIL at collection with `ModuleNotFoundError: No module named 'sigbot.sig.client'`.

- [ ] **Step 4: Write `src/sigbot/sig/ratelimit.py`**

```python
"""Client-side rate limit, so the bot never trips the account's per-minute budget."""
from __future__ import annotations

import threading
import time
from typing import Callable


class TokenBucket:
    """`per_minute` tokens a minute, refilled continuously, with a small burst.

    The burst is a fifth of the budget, so any 60-second window holds at most
    per_minute + burst requests: 80 reads → ≤ 96 (limit 100), 25 writes → ≤ 30 (limit 30).
    """

    def __init__(self, per_minute: int, clock: Callable[[], float] = time.monotonic,
                 sleep: Callable[[float], None] = time.sleep):
        self.rate = per_minute / 60.0
        self.capacity = max(1, per_minute // 5)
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
        """After a 429: spend nothing for `seconds`."""
        with self._lock:
            self._refill()
            self.tokens = -self.rate * seconds
```

- [ ] **Step 5: Write `src/sigbot/sig/client.py`**

```python
"""HTTP client for the Super Market API (/api/v1): auth, rate limit, retries.

Retry policy (from the API docs): 429 waits Retry-After (default 60 s); 503 TX_CONFLICT /
SERVICE_UNAVAILABLE back off with jitter; 409 REQUEST_IN_FLIGHT waits 90 s; 502
ORDER_STATUS_UNKNOWN is retried with the same body (same idempotency key, so never placed
twice). Every other 4xx is raised at once: a retry would not fix it.
"""
from __future__ import annotations

import random
import time
import uuid
from typing import Any, Callable, Dict, Optional

import httpx

from .ratelimit import TokenBucket

RETRYABLE = {"RATE_LIMITED", "TX_CONFLICT", "SERVICE_UNAVAILABLE", "REQUEST_IN_FLIGHT",
             "ORDER_STATUS_UNKNOWN", "NETWORK", "BAD_JSON"}


class SigError(Exception):
    def __init__(self, status: int, code: str, message: str, retry_after: Optional[float] = None):
        super().__init__(f"{status} {code}: {message}")
        self.status = status
        self.code = code
        self.message = message
        self.retry_after = retry_after


def new_idempotency_key() -> str:
    return str(uuid.uuid4())


def _parse_error(r: httpx.Response) -> SigError:
    retry_after = None
    if r.headers.get("Retry-After"):
        try:
            retry_after = float(r.headers["Retry-After"])
        except ValueError:
            retry_after = None
    try:
        e = r.json()["error"]
        code, message = str(e.get("code", "")), str(e.get("message", ""))
    except (ValueError, KeyError, TypeError):
        code, message = "", r.text[:200]
    if not code:
        code = "SERVICE_UNAVAILABLE" if r.status_code >= 500 else f"HTTP_{r.status_code}"
    return SigError(r.status_code, code, message, retry_after)


class SigClient:
    def __init__(self, api_key: str, base_url: str, read_budget: int = 80, write_budget: int = 25,
                 http: Optional[httpx.Client] = None, sleep: Callable[[float], None] = time.sleep,
                 clock: Callable[[], float] = time.monotonic, jitter: Callable[[], float] = random.random,
                 max_attempts: int = 4):
        self.http = http or httpx.Client(base_url=base_url, timeout=20.0)
        self.headers = {"Authorization": f"Bearer {api_key}", "Accept": "application/json"}
        self.reads = TokenBucket(read_budget, clock=clock, sleep=sleep)
        self.writes = TokenBucket(write_budget, clock=clock, sleep=sleep)
        self.sleep = sleep
        self.jitter = jitter
        self.max_attempts = max_attempts

    def get(self, path: str, **params: Any) -> Any:
        return self._request("GET", path, params={k: v for k, v in params.items() if v is not None})

    def post(self, path: str, body: Dict[str, Any]) -> Any:
        return self._request("POST", path, json=body)

    def delete(self, path: str) -> Any:
        return self._request("DELETE", path)

    def _request(self, method: str, path: str, params: Optional[Dict[str, Any]] = None,
                 json: Optional[Dict[str, Any]] = None) -> Any:
        bucket = self.reads if method == "GET" else self.writes
        for attempt in range(1, self.max_attempts + 1):
            bucket.acquire()
            try:
                r = self.http.request(method, path, params=params, json=json, headers=self.headers)
            except httpx.TransportError as e:
                err = SigError(0, "NETWORK", str(e))
            else:
                if r.status_code < 300:
                    try:
                        return r.json() if r.content else None
                    except ValueError:
                        err = SigError(r.status_code, "BAD_JSON", f"response was not JSON: {r.text[:80]!r}")
                else:
                    err = _parse_error(r)
            if err.code not in RETRYABLE or attempt == self.max_attempts:
                raise err
            if err.code == "RATE_LIMITED":
                bucket.drain(err.retry_after or 60.0)  # the next acquire() waits it out
                continue
            if err.code == "REQUEST_IN_FLIGHT":
                wait = 90.0
            elif err.retry_after is not None:
                wait = err.retry_after
            else:
                wait = min(2.0 ** attempt, 30.0)
            self.sleep(wait + self.jitter() * 0.5)
        raise AssertionError("unreachable")
```

- [ ] **Step 6: Run the tests and see them pass**

```bash
.venv/Scripts/python -m pytest tests/test_client.py -v
.venv/Scripts/python -m pytest -q
```
Expected: 12 passed in the task's file(s); the whole suite passes.

- [ ] **Step 7: Commit**

```bash
git add src/sigbot/sig/__init__.py src/sigbot/sig/ratelimit.py src/sigbot/sig/client.py tests/test_client.py
git commit -m "feat: rate-limited Super Market API client with retries"
```

### Task 3: Typed models and read endpoints

**Files:**
- Create: `src/sigbot/sig/models.py`
- Create: `src/sigbot/sig/api.py`
- Test: `tests/test_api.py`

**Interfaces:**
- Consumes: `SigClient` (Task 2)
- Produces: `sigbot.sig.models`:
    - `flip(p: float) -> float` (YES price ↔ NO price)
    - `Level(price: float, quantity: float)`
    - `Book(exchange_id: str, bids: tuple[Level, ...], asks: tuple[Level, ...])`, YES prices, best first:
      `Book.from_json(d)`, `.ladder(side: "yes"|"no", action: "buy"|"sell") -> list[Level]` in that side's prices
    - `Quote(exchange_id, market_id, bid, ask, last)` with `.entry_price(side) -> float | None` and
      `.exit_price(side) -> float | None`
    - `MarketInfo(id, title, status, exchange_ids: tuple[str, ...], settled_with)`, `Tournament(id, slug, name,
      status, end_date, my_balance, market_count)`, `HeldPosition(exchange_id, market_id, title, quantity, avg_cost,
      current_price, settled)`, each with `.from_json(d)`
  `sigbot.sig.api.SigApi(client: SigClient, slug: str)`: `.tournament() -> Tournament`, `.tournament_id -> str`,
    `.markets(status="open") -> list[MarketInfo]`, `.quotes(exchange_ids) -> dict[str, Quote]`,
    `.book(exchange_id, depth=50) -> Book`, `.positions() -> list[HeldPosition]`, `.smart_score() -> list[dict]`

- [ ] **Step 1: Write the failing test `tests/test_api.py`**

```python
import httpx
import respx

from sigbot.sig.api import SigApi
from sigbot.sig.client import SigClient
from sigbot.sig.models import Book, Level, Quote

BASE = "https://api.test/api/v1"
TOURNAMENT = {"id": "t-1", "slug": "midterms", "name": "Midterms", "status": "active", "endDate": None,
              "initialBalance": 100000, "currencyName": "SUSQies", "memberCount": 5, "marketCount": 2,
              "myBalance": 99500.5, "isPendingEnrolment": False}


def api() -> SigApi:
    client = SigClient("k", BASE, http=httpx.Client(base_url=BASE), sleep=lambda s: None)
    return SigApi(client, "midterms")


@respx.mock
def test_tournament():
    respx.get(f"{BASE}/tournaments/midterms").mock(return_value=httpx.Response(200, json=TOURNAMENT))
    a = api()
    t = a.tournament()
    assert t.id == "t-1" and t.my_balance == 99500.5 and t.market_count == 2
    assert a.tournament_id == "t-1"


@respx.mock
def test_markets_paginates():
    m = lambda i: {"id": str(i), "title": f"T{i}", "status": "open", "settledWith": None,
                   "exchanges": [{"id": str(100 + i), "option": "YES"}]}
    respx.get(f"{BASE}/tournaments/midterms/markets", params={"cursor": "c2"}).mock(
        return_value=httpx.Response(200, json={"data": [m(2)], "pagination": {"hasMore": False, "nextCursor": None}}))
    respx.get(f"{BASE}/tournaments/midterms/markets").mock(
        return_value=httpx.Response(200, json={"data": [m(1)], "pagination": {"hasMore": True, "nextCursor": "c2"}}))
    out = api().markets()
    assert [x.id for x in out] == ["1", "2"]
    assert out[0].exchange_ids == ("101",)


@respx.mock
def test_quotes_chunks_and_parses():
    respx.get(f"{BASE}/tournaments/midterms").mock(return_value=httpx.Response(200, json=TOURNAMENT))
    route = respx.get(f"{BASE}/exchanges/prices").mock(side_effect=lambda req: httpx.Response(200, json={
        "data": [{"exchangeId": i, "marketId": "m" + i, "option": "YES", "latestPrice": 0.5, "bestBid": 0.49,
                  "bestAsk": None, "spread": None} for i in req.url.params["ids"].split(",")],
        "missingIds": []}))
    q = api().quotes([str(i) for i in range(150)])
    assert route.call_count == 2
    assert route.calls[0].request.url.params["tournamentId"] == "t-1"
    assert q["149"].bid == 0.49 and q["149"].ask is None


def test_book_ladders():
    b = Book.from_json({"exchangeId": "7", "bids": [{"price": 0.40, "quantity": 10}, {"price": 0.42, "quantity": 5}],
                        "asks": [{"price": 0.47, "quantity": 3}, {"price": 0.45, "quantity": 8}]})
    assert b.bids[0] == Level(0.42, 5) and b.asks[0] == Level(0.45, 8)
    assert b.ladder("yes", "buy")[0] == Level(0.45, 8)
    assert b.ladder("yes", "sell")[0] == Level(0.42, 5)
    assert b.ladder("no", "buy")[0] == Level(0.58, 5)    # hit the best YES bid
    assert b.ladder("no", "sell")[0] == Level(0.55, 8)   # lift the best YES ask


def test_quote_prices():
    q = Quote("7", "m", 0.40, 0.45, 0.42)
    assert q.entry_price("yes") == 0.45 and q.exit_price("yes") == 0.40
    assert q.entry_price("no") == 0.6 and q.exit_price("no") == 0.55
    assert Quote("7", "m", None, None, None).entry_price("no") is None
```

- [ ] **Step 2: Run it and see it fail**

```bash
.venv/Scripts/python -m pytest tests/test_api.py -v
```
Expected: FAIL at collection with `ModuleNotFoundError: No module named 'sigbot.sig.api'`.

- [ ] **Step 3: Write `src/sigbot/sig/models.py`**

```python
"""Typed views of the API's JSON. Prices are YES prices unless a name says otherwise.

Order books are YES-normalized: `bids` are YES buy orders, `asks` YES sell orders. Buying NO at
q is the same trade as selling YES at 1 − q, so NO prices are read off the opposite YES side.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple


def _f(x: Any) -> Optional[float]:
    return None if x is None else float(x)


def flip(p: float) -> float:
    """YES price ↔ NO price."""
    return round(1.0 - p, 6)


@dataclass(frozen=True)
class Level:
    price: float
    quantity: float


@dataclass(frozen=True)
class Book:
    exchange_id: str
    bids: Tuple[Level, ...]  # YES bids, best (highest) first
    asks: Tuple[Level, ...]  # YES asks, best (lowest) first

    @classmethod
    def from_json(cls, d: Dict[str, Any]) -> "Book":
        bids = sorted((Level(float(l["price"]), float(l["quantity"])) for l in d.get("bids") or []),
                      key=lambda l: -l.price)
        asks = sorted((Level(float(l["price"]), float(l["quantity"])) for l in d.get("asks") or []),
                      key=lambda l: l.price)
        return cls(str(d["exchangeId"]), tuple(bids), tuple(asks))

    def ladder(self, side: str, action: str) -> List[Level]:
        """Levels a `side`/`action` order trades against, in that side's prices, best first."""
        if side == "yes":
            return list(self.asks if action == "buy" else self.bids)
        if action == "buy":  # buy NO = sell YES into the bids
            return [Level(flip(l.price), l.quantity) for l in self.bids]
        return [Level(flip(l.price), l.quantity) for l in self.asks]  # sell NO = buy YES from the asks


@dataclass(frozen=True)
class Quote:
    """Top of book from the bulk price endpoint."""
    exchange_id: str
    market_id: str
    bid: Optional[float]
    ask: Optional[float]
    last: Optional[float]

    def entry_price(self, side: str) -> Optional[float]:
        """Best price to buy `side` now."""
        if side == "yes":
            return self.ask
        return None if self.bid is None else flip(self.bid)

    def exit_price(self, side: str) -> Optional[float]:
        """Best price to sell `side` now."""
        if side == "yes":
            return self.bid
        return None if self.ask is None else flip(self.ask)


@dataclass(frozen=True)
class MarketInfo:
    id: str
    title: str
    status: str
    exchange_ids: Tuple[str, ...]
    settled_with: Optional[str]

    @classmethod
    def from_json(cls, d: Dict[str, Any]) -> "MarketInfo":
        return cls(str(d["id"]), str(d["title"]), str(d.get("status", "")),
                   tuple(str(e["id"]) for e in d.get("exchanges") or []), d.get("settledWith"))


@dataclass(frozen=True)
class Tournament:
    id: str
    slug: str
    name: str
    status: str
    end_date: Optional[str]
    my_balance: float
    market_count: int

    @classmethod
    def from_json(cls, d: Dict[str, Any]) -> "Tournament":
        return cls(str(d["id"]), str(d["slug"]), str(d["name"]), str(d.get("status", "")),
                   d.get("endDate"), float(d.get("myBalance") or 0.0), int(d.get("marketCount") or 0))


@dataclass(frozen=True)
class HeldPosition:
    exchange_id: str
    market_id: str
    title: str
    quantity: float  # + YES shares, − NO shares
    avg_cost: float
    current_price: Optional[float]
    settled: bool

    @classmethod
    def from_json(cls, d: Dict[str, Any]) -> "HeldPosition":
        return cls(str(d["exchangeId"]), str(d["marketId"]), str(d.get("marketTitle", "")),
                   float(d["quantity"]), float(d.get("avgCost") or 0.0), _f(d.get("currentPrice")),
                   bool(d.get("settled")))
```

- [ ] **Step 4: Write `src/sigbot/sig/api.py`**

```python
"""Read endpoints of the tournament the bot trades. Order placement arrives with live trading."""
from __future__ import annotations

import logging
from typing import Dict, List, Optional, Sequence

from .client import SigClient
from .models import Book, HeldPosition, MarketInfo, Quote, Tournament, _f

PRICES_CHUNK = 100  # GET /exchanges/prices takes at most 100 ids
log = logging.getLogger(__name__)


class SigApi:
    def __init__(self, client: SigClient, slug: str):
        self.client = client
        self.slug = slug
        self._tournament_id: Optional[str] = None

    def tournament(self) -> Tournament:
        t = Tournament.from_json(self.client.get(f"/tournaments/{self.slug}"))
        self._tournament_id = t.id
        return t

    @property
    def tournament_id(self) -> str:
        if self._tournament_id is None:
            self.tournament()
        return self._tournament_id  # type: ignore[return-value]

    def markets(self, status: str = "open") -> List[MarketInfo]:
        out: List[MarketInfo] = []
        cursor = None
        while True:
            page = self.client.get(f"/tournaments/{self.slug}/markets", limit=100, status=status, cursor=cursor)
            out += [MarketInfo.from_json(m) for m in page.get("data") or []]
            pg = page.get("pagination") or {}
            if not pg.get("hasMore") or not pg.get("nextCursor"):
                return out
            cursor = pg["nextCursor"]

    def quotes(self, exchange_ids: Sequence[str]) -> Dict[str, Quote]:
        out: Dict[str, Quote] = {}
        ids = list(dict.fromkeys(exchange_ids))
        for i in range(0, len(ids), PRICES_CHUNK):
            chunk = ids[i:i + PRICES_CHUNK]
            d = self.client.get("/exchanges/prices", ids=",".join(chunk), tournamentId=self.tournament_id)
            if d.get("missingIds"):
                log.info("exchanges without a quote (closed or settled?): %s", ",".join(map(str, d["missingIds"])))
            for r in d.get("data") or []:
                q = Quote(str(r["exchangeId"]), str(r["marketId"]), _f(r.get("bestBid")), _f(r.get("bestAsk")),
                          _f(r.get("latestPrice")))
                out[q.exchange_id] = q
        return out

    def book(self, exchange_id: str, depth: int = 50) -> Book:
        d = self.client.get(f"/exchanges/{exchange_id}/orderbook", depth=depth, tournamentId=self.tournament_id)
        return Book.from_json(d)

    def smart_score(self) -> List[Dict]:
        """The platform's own trader score for this account (empty until the first snapshot)."""
        return list(self.client.get(f"/tournaments/{self.slug}/me/smart-score") or [])

    def positions(self) -> List[HeldPosition]:
        d = self.client.get(f"/tournaments/{self.slug}/portfolio/positions")
        return [HeldPosition.from_json(p) for p in d.get("positions") or []]
```

- [ ] **Step 5: Run the tests and see them pass**

```bash
.venv/Scripts/python -m pytest tests/test_api.py -v
.venv/Scripts/python -m pytest -q
```
Expected: 5 passed in the task's file(s); the whole suite passes.

- [ ] **Step 6: Commit**

```bash
git add src/sigbot/sig/models.py src/sigbot/sig/api.py tests/test_api.py
git commit -m "feat: typed models and tournament read endpoints"
```

### Task 4: Race catalog from market titles

**Files:**
- Create: `src/sigbot/catalog.py`
- Test: `tests/test_catalog.py`

**Interfaces:**
- Consumes: `MarketInfo` (Task 3)
- Produces: `sigbot.catalog`:
    - `STATES: dict[str, str]` (state name → code), `CHAMBERS`, `PARTIES`
    - `parse_title(title: str) -> tuple[str, str] | None`: `(race key, party code)`; keys `S-TX`, `G-PA`,
      `H-PA-07`, `H-AK-AL`, `CH-HOUSE`, `CH-SENATE`; parties `D R I L G`
    - `office(race_key) -> "senate" | "governor" | "house" | "chamber"`
    - `Leg(race, party, market_id, exchange_id, title)`, `Race(key, legs: tuple[Leg, ...])` with `.leg(party)`
    - `Catalog.build(markets) -> Catalog` (races from markets with status "open"; every market kept for lookup) with
      `.races: dict[str, Race]`, `.unparsed: list[str]`, `.by_exchange: dict[str, Leg]`,
      `.market_of_exchange: dict[str, MarketInfo]`, `.exchange_ids() -> list[str]`, `.party_of_exchange() -> dict[str, str]`

- [ ] **Step 1: Write the failing test `tests/test_catalog.py`**

```python
import pytest

from sigbot.catalog import Catalog, office, parse_title
from sigbot.sig.models import MarketInfo


@pytest.mark.parametrize("title,expected", [
    ("Will the Democratic Party win the PA-07 House race?", ("H-PA-07", "D")),
    ("Will the Republican Party win the AK-AL House race?", ("H-AK-AL", "R")),
    ("Will the Democratic Party win the Texas Senate?", ("S-TX", "D")),
    ("Will the Independent Party win the Nebraska Senate race?", ("S-NE", "I")),
    ("Will the Republican Party win the Ohio Senate special?", ("S-OH", "R")),
    ("Will the Democratic Party win the New Hampshire Governor?", ("G-NH", "D")),
    ("Will the Republican Party win the U.S. Senate?", ("CH-SENATE", "R")),
    ("will the democratic party win the U.S. House", ("CH-HOUSE", "D")),
    ("Will the Democratic Party win the Texas U.S. Senate race?", ("S-TX", "D")),
    ("Will the Republican Party win the Texas Senate seat?", ("S-TX", "R")),
    ("Will the Democratic Party win the Texas Senate race in 2026?", ("S-TX", "D")),
    ("Will the Democratic Party win the 2026 Texas Senate race?", ("S-TX", "D")),
    ("Will the Republican Party win the Texas gubernatorial race?", ("G-TX", "R")),
    ("Will the Republican Party win the Texas Governor's race?", ("G-TX", "R")),
    ("Will the Democratic Party win control of the U.S. House?", ("CH-HOUSE", "D")),
    ("Will the Democratic Party win the U.S. House of Representatives?", ("CH-HOUSE", "D")),
    ("Will the Democratic Party win the PA-07 House seat?", ("H-PA-07", "D")),
    ("Will the Democratic Party win Pennsylvania's 7th congressional district?", ("H-PA-07", "D")),
    ("Will the Republican Party win Alaska's at-large House seat?", ("H-AK-AL", "R")),
    ("Will the Democratic Party win the Georgia Senate runoff?", ("S-GA", "D")),
    ("Will a Democrat win the Texas Senate race?", ("S-TX", "D")),
    ("Will the Democrats win the Texas Senate race?", ("S-TX", "D")),
    ("Will the Democratic candidate win the Texas Senate election?", ("S-TX", "D")),
    ("Will an Independent win the Nebraska Senate race?", ("S-NE", "I")),
])
def test_parse_title(title, expected):
    assert parse_title(title) == expected


@pytest.mark.parametrize("title", ["Will turnout exceed 50%?", "Will the Democratic Party win Atlantis Senate?",
                                   "Will the Democratic Party win the Texas Senate by 5+ points?",
                                   "Will the Republican Party win 220+ House seats?"])
def test_parse_title_rejects(title):
    assert parse_title(title) is None


def test_office():
    assert office("H-PA-07") == "house" and office("CH-SENATE") == "chamber" and office("G-PA") == "governor"


def mi(i, title, exchanges=None):
    return MarketInfo(str(i), title, "open", tuple(exchanges if exchanges is not None else [str(100 + i)]), None)


def test_catalog_groups_legs_and_reports_unparsed():
    cat = Catalog.build([
        mi(1, "Will the Republican Party win the Texas Senate?"),
        mi(2, "Will the Democratic Party win the Texas Senate?"),
        mi(3, "Will turnout exceed 50%?"),
        mi(4, "Will the Democratic Party win the Texas Senate race?"),  # duplicate D leg
        mi(5, "Will the Democratic Party win the Ohio Senate?", exchanges=["a", "b"]),  # not binary
    ])
    race = cat.races["S-TX"]
    assert [l.party for l in race.legs] == ["D", "R"]
    assert race.leg("D").exchange_id == "102"
    assert set(cat.unparsed) == {"Will turnout exceed 50%?", "Will the Democratic Party win the Texas Senate race?",
                                 "Will the Democratic Party win the Ohio Senate?"}
    assert cat.by_exchange["101"].party == "R"
    assert cat.party_of_exchange() == {"101": "R", "102": "D"}


def test_catalog_keeps_settled_markets_for_lookup_but_not_as_races():
    settled = MarketInfo("9", "Will the Democratic Party win the Ohio Senate?", "settled", ("901",), "YES")
    cat = Catalog.build([mi(1, "Will the Republican Party win the Texas Senate?"), settled])
    assert "S-OH" not in cat.races and settled.title not in cat.unparsed
    assert cat.market_of_exchange["901"] is settled
```

- [ ] **Step 2: Run it and see it fail**

```bash
.venv/Scripts/python -m pytest tests/test_catalog.py -v
```
Expected: FAIL at collection with `ModuleNotFoundError: No module named 'sigbot.catalog'`.

- [ ] **Step 3: Write `src/sigbot/catalog.py`**

```python
"""Turn the tournament's market titles into races.

Each race is listed as one binary market per party, e.g.
"Will the Democratic Party win the PA-07 House race?" → race "H-PA-07", party "D".
Race keys: S-TX (Senate), G-PA (Governor), H-PA-07 (House seat), CH-HOUSE / CH-SENATE (chambers).
The patterns accept the usual variants ("Democrats", "a Democrat", "U.S. Senate race", "Senate seat",
"gubernatorial race", "control of the U.S. House", "Pennsylvania's 7th congressional district",
"in 2026", "special", "runoff"). `sigbot check` lists any title that still does not parse.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Dict, Iterable, List, Optional, Tuple

from .sig.models import MarketInfo

STATES = {
    "Alabama": "AL", "Alaska": "AK", "Arizona": "AZ", "Arkansas": "AR", "California": "CA", "Colorado": "CO",
    "Connecticut": "CT", "Delaware": "DE", "Florida": "FL", "Georgia": "GA", "Hawaii": "HI", "Idaho": "ID",
    "Illinois": "IL", "Indiana": "IN", "Iowa": "IA", "Kansas": "KS", "Kentucky": "KY", "Louisiana": "LA",
    "Maine": "ME", "Maryland": "MD", "Massachusetts": "MA", "Michigan": "MI", "Minnesota": "MN",
    "Mississippi": "MS", "Missouri": "MO", "Montana": "MT", "Nebraska": "NE", "Nevada": "NV",
    "New Hampshire": "NH", "New Jersey": "NJ", "New Mexico": "NM", "New York": "NY", "North Carolina": "NC",
    "North Dakota": "ND", "Ohio": "OH", "Oklahoma": "OK", "Oregon": "OR", "Pennsylvania": "PA",
    "Rhode Island": "RI", "South Carolina": "SC", "South Dakota": "SD", "Tennessee": "TN", "Texas": "TX",
    "Utah": "UT", "Vermont": "VT", "Virginia": "VA", "Washington": "WA", "West Virginia": "WV",
    "Wisconsin": "WI", "Wyoming": "WY",
}
CHAMBERS = {"U.S. House": "CH-HOUSE", "U.S. Senate": "CH-SENATE"}
PARTIES = {"democrat": "D", "republican": "R", "independent": "I", "libertarian": "L", "green": "G"}
_STATES_LOWER = {name.lower(): code for name, code in STATES.items()}
_TITLE = re.compile(
    r"^Will (?:the |an? )?(Democrat|Republican|Independent|Libertarian|Green)(?:ic)?(?:s| Party| candidate| nominee)?"
    r" win (?:control of )?(?:the )?(?:2026 )?(.+?)(?: in 2026)?\??\s*$", re.IGNORECASE)
_SUFFIX = r"(?: seat| race| election| contest| runoff| district)?(?: in 2026)?"
_HOUSE = re.compile(r"([A-Z]{2})-(\d{1,2}|AL)(?: House)?(?: seat| race| district| election)?", re.IGNORECASE)
_DISTRICT = re.compile(r"(.+?)'s (\d{1,2})(?:st|nd|rd|th) (?:congressional )?district", re.IGNORECASE)
_AT_LARGE = re.compile(r"(.+?)(?:'s)? at-large (?:House |congressional )?(?:seat|district|race)", re.IGNORECASE)
_STATEWIDE = re.compile(r"(.+?) (?:U\.S\. )?(Senate|Governor(?:'s)?|gubernatorial)(?: special)?" + _SUFFIX,
                        re.IGNORECASE)


def _state(name: str) -> Optional[str]:
    return _STATES_LOWER.get(name.strip().lower())


def parse_title(title: str) -> Optional[Tuple[str, str]]:
    """Title → (race key, party code), or None if the title is not a race market."""
    m = _TITLE.match(title.strip())
    if not m:
        return None
    party, target = PARTIES[m.group(1).lower()], m.group(2).strip()
    chamber = re.sub(r"^U\.S\. ", "", target, flags=re.IGNORECASE)
    chamber = re.sub(r" of Representatives$", "", chamber, flags=re.IGNORECASE)
    if chamber.lower() in ("house", "senate"):
        return f"CH-{chamber.upper()}", party
    h = _HOUSE.fullmatch(target)
    if h:
        district = h.group(2).upper()
        return f"H-{h.group(1).upper()}-{district.zfill(2) if district.isdigit() else district}", party
    d = _DISTRICT.fullmatch(target)
    if d and _state(d.group(1)):
        return f"H-{_state(d.group(1))}-{d.group(2).zfill(2)}", party
    a = _AT_LARGE.fullmatch(target)
    if a and _state(a.group(1)):
        return f"H-{_state(a.group(1))}-AL", party
    s = _STATEWIDE.fullmatch(target)
    if s and _state(s.group(1)):
        return f"{s.group(2)[0].upper()}-{_state(s.group(1))}", party
    return None


def office(race_key: str) -> str:
    return {"S": "senate", "G": "governor", "H": "house", "CH": "chamber"}[race_key.split("-")[0]]


@dataclass(frozen=True)
class Leg:
    race: str
    party: str
    market_id: str
    exchange_id: str
    title: str


@dataclass(frozen=True)
class Race:
    key: str
    legs: Tuple[Leg, ...]

    def leg(self, party: str) -> Optional[Leg]:
        return next((l for l in self.legs if l.party == party), None)


class Catalog:
    def __init__(self, races: Dict[str, Race], unparsed: List[str], markets: Iterable[MarketInfo] = ()):
        self.races = races
        self.unparsed = unparsed
        self.by_exchange: Dict[str, Leg] = {l.exchange_id: l for r in races.values() for l in r.legs}
        self.market_of_exchange: Dict[str, MarketInfo] = {ex: m for m in markets for ex in m.exchange_ids}

    @classmethod
    def build(cls, markets: Iterable[MarketInfo]) -> "Catalog":
        """Races from the markets that are open for trading; every market (any status) is kept in
        `market_of_exchange`, so a settled market's outcome can be looked up for the holdings."""
        markets = list(markets)
        legs: Dict[str, Dict[str, Leg]] = {}
        unparsed: List[str] = []
        for m in markets:
            if m.status not in ("open", ""):
                continue
            parsed = parse_title(m.title)
            if parsed is None or len(m.exchange_ids) != 1:
                unparsed.append(m.title)
                continue
            key, party = parsed
            if party in legs.setdefault(key, {}):
                unparsed.append(m.title)  # a second market for the same party: ambiguous, skip it
                continue
            legs[key][party] = Leg(key, party, m.id, m.exchange_ids[0], m.title)
        races = {k: Race(k, tuple(sorted(v.values(), key=lambda l: l.party))) for k, v in sorted(legs.items())}
        return cls(races, unparsed, markets)

    def exchange_ids(self) -> List[str]:
        return list(self.by_exchange)

    def party_of_exchange(self) -> Dict[str, str]:
        return {ex: leg.party for ex, leg in self.by_exchange.items()}
```

- [ ] **Step 4: Run the tests and see them pass**

```bash
.venv/Scripts/python -m pytest tests/test_catalog.py -v
.venv/Scripts/python -m pytest -q
```
Expected: 31 passed in the task's file(s); the whole suite passes.

- [ ] **Step 5: Commit**

```bash
git add src/sigbot/catalog.py tests/test_catalog.py
git commit -m "feat: parse market titles into races and party legs"
```

### Task 5: Reference price clients (Kalshi, Polymarket, DeFi Rate)

**Files:**
- Create: `src/sigbot/refs/__init__.py`
- Create: `src/sigbot/refs/models.py`
- Create: `src/sigbot/refs/kalshi.py`
- Create: `src/sigbot/refs/polymarket.py`
- Create: `src/sigbot/refs/defirate.py`
- Test: `tests/test_refs_clients.py`

**Interfaces:**
- Consumes: `STATES` (Task 4)
- Produces: `sigbot.refs.models.RefQuote(source: "kalshi"|"poly", key, bid, ask, depth, fetched_at)` with `.mid`,
    `.spread` (None when a side is missing)
  `sigbot.refs.kalshi.KalshiClient(http=None, clock=time.time, sleep=time.sleep)`: `.quotes(tickers) -> dict[str,
    RefQuote]` (batches of 50), `.series_tickers() -> list[str]`, `.open_events(series_ticker) -> list[dict]`
  `sigbot.refs.polymarket.PolyClient(gamma=None, clob=None, clock=time.time)`: `.quotes(token_ids) -> dict[str,
    RefQuote]` (CLOB POST /books), `.midterm_events() -> list[dict]`
  `sigbot.refs.defirate.senate_dem_chances(http=None) -> dict[str, float]` (race key → P(Democrat))

- [ ] **Step 1: Create `src/sigbot/refs/__init__.py`** (empty file)

- [ ] **Step 2: Write the failing test `tests/test_refs_clients.py`**

```python
import httpx
import pytest
import respx

from sigbot.refs.defirate import SENATE_CSV, senate_dem_chances
from sigbot.refs.kalshi import BASE as KBASE, KalshiClient
from sigbot.refs.polymarket import CLOB, GAMMA, PolyClient


@respx.mock
def test_kalshi_quotes_parse_dollar_strings():
    respx.get(f"{KBASE}/markets").mock(return_value=httpx.Response(200, json={"markets": [
        {"ticker": "SENATETX-26-D", "yes_bid_dollars": "0.6200", "yes_ask_dollars": "0.6300",
         "open_interest_fp": "6107922.10"},
        {"ticker": "HOUSEXX1-26-R", "yes_bid_dollars": "0.0000", "yes_ask_dollars": "1.0000", "open_interest_fp": None},
    ]}))
    k = KalshiClient(http=httpx.Client(base_url=KBASE), clock=lambda: 1000.0, sleep=lambda s: None)
    q = k.quotes(["SENATETX-26-D", "HOUSEXX1-26-R"])
    assert q["SENATETX-26-D"].bid == 0.62 and q["SENATETX-26-D"].ask == 0.63
    assert q["SENATETX-26-D"].mid == pytest.approx(0.625) and q["SENATETX-26-D"].depth > 6e6
    assert q["HOUSEXX1-26-R"].bid is None and q["HOUSEXX1-26-R"].ask is None and q["HOUSEXX1-26-R"].depth == 0


@respx.mock
def test_poly_quotes_take_best_levels():
    respx.post(f"{CLOB}/books").mock(return_value=httpx.Response(200, json=[{
        "asset_id": "tok1", "bids": [{"price": "0.61", "size": "100"}, {"price": "0.62", "size": "50"}],
        "asks": [{"price": "0.64", "size": "10"}, {"price": "0.63", "size": "70"}]}]))
    p = PolyClient(gamma=httpx.Client(base_url=GAMMA), clob=httpx.Client(base_url=CLOB), clock=lambda: 5.0)
    q = p.quotes(["tok1"])["tok1"]
    assert (q.bid, q.ask, q.depth, q.fetched_at) == (0.62, 0.63, 120.0, 5.0)


@respx.mock
def test_defirate_senate():
    respx.get(SENATE_CSV).mock(return_value=httpx.Response(200, text=(
        "state,matchup,contract_question,no_side_means,dem_chance_midpoint,dem_bid,dem_ask\n"
        "Texas,,Will a Democrat win?,Republican wins,0.625,0.62,0.63\n"
        "Atlantis,,x,y,0.5,0.4,0.6\n")))
    assert senate_dem_chances(httpx.Client()) == {"S-TX": 0.625}
```

- [ ] **Step 3: Run it and see it fail**

```bash
.venv/Scripts/python -m pytest tests/test_refs_clients.py -v
```
Expected: FAIL at collection with `ModuleNotFoundError: No module named 'sigbot.refs.defirate'`.

- [ ] **Step 4: Write `src/sigbot/refs/models.py`**

```python
"""A quote from a real-money market (Kalshi or Polymarket) for one party's YES contract."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional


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
```

- [ ] **Step 5: Write `src/sigbot/refs/kalshi.py`**

```python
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
```

- [ ] **Step 6: Write `src/sigbot/refs/polymarket.py`**

```python
"""Polymarket public data (no account).

Discovery: Gamma API events tagged "midterms" (each party is one Yes/No market; its first CLOB
token is YES). Prices: CLOB POST /books, a batch of full books per token.
"""
from __future__ import annotations

import time
from typing import Any, Callable, Dict, Iterable, List, Optional

import httpx

from .models import RefQuote

GAMMA = "https://gamma-api.polymarket.com"
CLOB = "https://clob.polymarket.com"
CHUNK = 50
PAGE = 100


class PolyClient:
    def __init__(self, gamma: Optional[httpx.Client] = None, clob: Optional[httpx.Client] = None,
                 clock: Callable[[], float] = time.time):
        self.gamma = gamma or httpx.Client(base_url=GAMMA, timeout=15.0)
        self.clob = clob or httpx.Client(base_url=CLOB, timeout=15.0)
        self.clock = clock

    def quotes(self, token_ids: Iterable[str]) -> Dict[str, RefQuote]:
        ids = list(dict.fromkeys(t for t in token_ids if t))
        out: Dict[str, RefQuote] = {}
        now = self.clock()
        for i in range(0, len(ids), CHUNK):
            r = self.clob.post("/books", json=[{"token_id": t} for t in ids[i:i + CHUNK]])
            r.raise_for_status()
            for b in r.json() or []:
                bids = [(float(l["price"]), float(l["size"])) for l in b.get("bids") or []]
                asks = [(float(l["price"]), float(l["size"])) for l in b.get("asks") or []]
                best_bid = max(bids, default=None)
                best_ask = min(asks, default=None)
                depth = (best_bid[1] if best_bid else 0.0) + (best_ask[1] if best_ask else 0.0)
                key = str(b["asset_id"])
                out[key] = RefQuote("poly", key, best_bid[0] if best_bid else None,
                                    best_ask[0] if best_ask else None, depth, now)
        return out

    def midterm_events(self) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        offset = 0
        while True:
            r = self.gamma.get("/events", params={"tag_slug": "midterms", "closed": "false",
                                                  "limit": PAGE, "offset": offset})
            r.raise_for_status()
            page = r.json() or []
            out += page
            if len(page) < PAGE:
                return out
            offset += PAGE
```

- [ ] **Step 7: Write `src/sigbot/refs/defirate.py`**

```python
"""DeFi Rate's Senate race table (Kalshi/Polymarket average), used only as a cross-check.

Data: https://defirate.com/odds/2026-midterms/ (CSV, licensed for reuse with credit to DeFi Rate).
Download it a few times a day at most; their robots.txt disallows the /api/ path, so use the CSV.
"""
from __future__ import annotations

import csv
import io
from typing import Dict, Optional

import httpx

from ..catalog import STATES

SENATE_CSV = "https://defirate.com/odds/2026-midterms/data/midterms-senate-races.csv"


def senate_dem_chances(http: Optional[httpx.Client] = None) -> Dict[str, float]:
    """Race key (S-TX) → DeFi Rate's P(Democrat wins)."""
    client = http or httpx.Client(timeout=20.0, headers={"User-Agent": "sigbot (personal research)"})
    r = client.get(SENATE_CSV)
    r.raise_for_status()
    out: Dict[str, float] = {}
    for row in csv.DictReader(io.StringIO(r.text)):
        code = STATES.get((row.get("state") or "").strip())
        value = (row.get("dem_chance_midpoint") or "").strip()
        if code and value:
            out[f"S-{code}"] = float(value)
    return out
```

- [ ] **Step 8: Run the tests and see them pass**

```bash
.venv/Scripts/python -m pytest tests/test_refs_clients.py -v
.venv/Scripts/python -m pytest -q
```
Expected: 3 passed in the task's file(s); the whole suite passes.

- [ ] **Step 9: Commit**

```bash
git add src/sigbot/refs/__init__.py src/sigbot/refs/models.py src/sigbot/refs/kalshi.py src/sigbot/refs/polymarket.py src/sigbot/refs/defirate.py tests/test_refs_clients.py
git commit -m "feat: Kalshi, Polymarket and DeFi Rate reference clients"
```

### Task 6: Race mapping to Kalshi and Polymarket

**Files:**
- Create: `src/sigbot/refs/mapping.py`
- Test: `tests/test_mapping.py`

**Interfaces:**
- Consumes: `KalshiClient`, `PolyClient` (Task 5); `STATES` (Task 4)
- Produces: `sigbot.refs.mapping`:
    - `MapRow(race, party, kalshi="", poly="", status="auto"|"manual"|"off", note="")`; `Key = tuple[str, str]`
    - `load_mapping(path) -> dict[Key, MapRow]`, `save_mapping(path, rows)`, `by_race(mapping) -> dict[str,
      list[MapRow]]`
    - `merge(existing, kalshi: dict[Key, str], poly: dict[Key, str]) -> dict[Key, MapRow]` (manual/off rows kept)
    - `party_of(text) -> str | None`, `kalshi_series_for(race) -> list[str]`, `kalshi_party(market) -> str | None`,
      `event_is_2026(event) -> bool`, `discover_kalshi(client, races) -> dict[Key, str]` (2026 events only),
      `poly_race_key(slug) -> str | None`,
      `discover_poly(client, races) -> dict[Key, str]`

- [ ] **Step 1: Write the failing test `tests/test_mapping.py`**

```python
import json

import pytest

from sigbot.refs.mapping import (MapRow, by_race, discover_kalshi, discover_poly, event_is_2026, kalshi_series_for,
                                 load_mapping, merge, party_of, poly_race_key, save_mapping)


def test_party_of():
    assert party_of("James Talarico (D)") == "D"
    assert party_of("Will the Republicans win the Texas Senate race in 2026?") == "R"
    assert party_of("Dan Osborn (I)") == "I"
    assert party_of("Person A") is None


def test_kalshi_series_for():
    assert kalshi_series_for("S-TX") == ["SENATETX", "SENATETXS", "KXSENATETX", "KXSENATETXS"]
    assert kalshi_series_for("H-MI-07") == ["HOUSEMI7", "KXHOUSEMI7", "KXHOUSEMI07", "HOUSEPARTY-MI07"]
    assert kalshi_series_for("CH-HOUSE") == ["CONTROLH"]


@pytest.mark.parametrize("slug,race", [
    ("texas-senate-election-winner", "S-TX"),
    ("new-hampshire-governor-winner-2026", "G-NH"),
    ("ca-22-house-election-winner", "H-CA-22"),
    ("which-party-will-win-the-house-race-for-the-ca-27-seat", "H-CA-27"),
    ("which-party-will-win-the-senate-in-2026", "CH-SENATE"),
    ("ohio-senate-special-election-winner", "S-OH"),
    ("pa-07-house-margin-of-victory-2026", None),
    ("atlantis-senate-election-winner", None),
])
def test_poly_race_key(slug, race):
    assert poly_race_key(slug) == race


class FakeKalshi:
    def series_tickers(self):
        return ["SENATETX", "KXSENATETX", "CONTROLH"]

    def open_events(self, s):
        if s == "SENATETX":
            return [{"event_ticker": "SENATETX-26", "markets": [
                        {"ticker": "SENATETX-26-D", "open_interest_fp": "100"},
                        {"ticker": "SENATETX-26-R", "open_interest_fp": "100"}]},
                    {"event_ticker": "SENATETX-28", "markets": [  # the next cycle, deeper: must be ignored
                        {"ticker": "SENATETX-28-D", "open_interest_fp": "900"},
                        {"ticker": "SENATETX-28-R", "open_interest_fp": "900"}]}]
        if s == "KXSENATETX":
            return [{"event_ticker": "KXSENATETX-26", "markets": [
                        {"ticker": "KXSENATETX-26-TAL", "yes_sub_title": "Talarico (D)", "open_interest_fp": "5"}]}]
        return []


def test_discover_kalshi_picks_deepest_2026_event():
    out = discover_kalshi(FakeKalshi(), ["S-TX", "S-OH"])
    assert out == {("S-TX", "D"): "SENATETX-26-D", ("S-TX", "R"): "SENATETX-26-R"}


def test_event_is_2026():
    assert event_is_2026({"event_ticker": "CONTROLS-2026"}) and event_is_2026({"event_ticker": "SENATETX-26"})
    assert not event_is_2026({"event_ticker": "CONTROLS-2028"}) and not event_is_2026({"event_ticker": "SENATETX-28"})
    assert not event_is_2026({})


class FakePoly:
    def midterm_events(self):
        return [{"slug": "texas-senate-election-winner", "markets": [
            {"active": True, "closed": False, "groupItemTitle": "James Talarico (D)",
             "clobTokenIds": json.dumps(["yesD", "noD"]), "outcomes": json.dumps(["Yes", "No"])},
            {"active": True, "closed": False, "groupItemTitle": "Ken Paxton (R)",
             "clobTokenIds": json.dumps(["yesR", "noR"]), "outcomes": json.dumps(["Yes", "No"])},
            {"active": False, "closed": False, "groupItemTitle": "Person A",
             "clobTokenIds": json.dumps(["a", "b"]), "outcomes": json.dumps(["Yes", "No"])}]},
            {"slug": "blue-wave-in-2026", "markets": []}]


def test_discover_poly():
    assert discover_poly(FakePoly(), ["S-TX"]) == {("S-TX", "D"): "yesD", ("S-TX", "R"): "yesR"}


def test_mapping_roundtrip_and_merge(tmp_path):
    path = tmp_path / "mapping.csv"
    existing = {("S-TX", "D"): MapRow("S-TX", "D", "OLD-D", "", "manual", "pinned"),
                ("S-TX", "R"): MapRow("S-TX", "R", "OLD-R", "", "auto", ""),
                ("S-OH", "D"): MapRow("S-OH", "D", "", "", "off", "bad source")}
    merged = merge(existing, {("S-TX", "D"): "NEW-D", ("S-TX", "R"): "NEW-R"}, {("S-TX", "R"): "tokR"})
    assert merged[("S-TX", "D")].kalshi == "OLD-D"  # manual kept
    assert merged[("S-TX", "R")] == MapRow("S-TX", "R", "NEW-R", "tokR", "auto", "")
    assert merged[("S-OH", "D")].status == "off"
    save_mapping(path, merged.values())
    assert load_mapping(path) == merged
    assert [r.party for r in by_race(merged)["S-TX"]] == ["D", "R"]


def test_blank_status_reads_as_auto(tmp_path):
    path = tmp_path / "m.csv"
    path.write_text("race,party,kalshi,poly,status,note\nS-TX,D,KD,PD,,\n", encoding="utf-8")
    assert load_mapping(path)[("S-TX", "D")].status == "auto"
```

- [ ] **Step 2: Run it and see it fail**

```bash
.venv/Scripts/python -m pytest tests/test_mapping.py -v
```
Expected: FAIL at collection with `ModuleNotFoundError: No module named 'sigbot.refs.mapping'`.

- [ ] **Step 3: Write `src/sigbot/refs/mapping.py`**

```python
"""Which Kalshi ticker and Polymarket token price each (race, party): data/mapping.csv.

`sigbot map` discovers rows automatically (status "auto"). Edit a row and set status "manual" to
pin it (discovery never overwrites manual rows), or "off" to ignore that party's reference prices.
"""
from __future__ import annotations

import csv
import json
import re
from dataclasses import asdict, dataclass, fields
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

from ..catalog import STATES
from .kalshi import KalshiClient
from .polymarket import PolyClient

Key = Tuple[str, str]  # (race, party)
_SLUG_STATES = {name.lower().replace(" ", "-"): code for name, code in STATES.items()}


@dataclass(frozen=True)
class MapRow:
    race: str
    party: str
    kalshi: str = ""
    poly: str = ""
    status: str = "auto"  # auto | manual | off
    note: str = ""


COLUMNS = [f.name for f in fields(MapRow)]


def load_mapping(path: Path) -> Dict[Key, MapRow]:
    if not path.exists():
        return {}
    with path.open(newline="", encoding="utf-8") as fh:
        rows = [MapRow(**{c: (r.get(c) or "") for c in COLUMNS}) for r in csv.DictReader(fh)]
    rows = [r if r.status in ("auto", "manual", "off") else MapRow(r.race, r.party, r.kalshi, r.poly, "auto", r.note)
            for r in rows]
    return {(r.race, r.party): r for r in rows}


def save_mapping(path: Path, rows: Iterable[MapRow]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=COLUMNS)
        w.writeheader()
        for r in sorted(rows, key=lambda r: (r.race, r.party)):
            w.writerow(asdict(r))


def by_race(mapping: Dict[Key, MapRow]) -> Dict[str, List[MapRow]]:
    out: Dict[str, List[MapRow]] = {}
    for (race, _), row in sorted(mapping.items()):
        out.setdefault(race, []).append(row)
    return out


def merge(existing: Dict[Key, MapRow], kalshi: Dict[Key, str], poly: Dict[Key, str]) -> Dict[Key, MapRow]:
    """Manual and off rows stay as they are; every other row is rebuilt from discovery."""
    out = {k: r for k, r in existing.items() if r.status in ("manual", "off")}
    for key in set(kalshi) | set(poly):
        if key not in out:
            out[key] = MapRow(key[0], key[1], kalshi.get(key, ""), poly.get(key, ""), "auto", "")
    return out


def party_of(text: str) -> Optional[str]:
    if re.search(r"\(D\)|\bDemocrat", text, re.IGNORECASE):
        return "D"
    if re.search(r"\(R\)|\bRepublican", text, re.IGNORECASE):
        return "R"
    if re.search(r"\(I\)|\bIndependent", text, re.IGNORECASE):
        return "I"
    return None


# ---- Kalshi ----

def kalshi_series_for(race: str) -> List[str]:
    parts = race.split("-")
    if race == "CH-HOUSE":
        return ["CONTROLH"]
    if race == "CH-SENATE":
        return ["CONTROLS"]
    if parts[0] == "S":
        st = parts[1]
        return [f"SENATE{st}", f"SENATE{st}S", f"KXSENATE{st}", f"KXSENATE{st}S"]
    if parts[0] == "G":
        st = parts[1]
        return [f"GOVPARTY{st}", f"KXGOVPARTY{st}", f"KXGOV{st}"]
    if parts[0] == "H":
        st, d = parts[1], parts[2]
        n = str(int(d)) if d.isdigit() else d
        return list(dict.fromkeys([f"HOUSE{st}{n}", f"KXHOUSE{st}{n}", f"KXHOUSE{st}{d}", f"HOUSEPARTY-{st}{d}"]))
    return []


def kalshi_party(market: Dict[str, Any]) -> Optional[str]:
    suffix = str(market.get("ticker", "")).rsplit("-", 1)[-1]
    if suffix in ("D", "R", "I"):
        return suffix
    return party_of(str(market.get("yes_sub_title") or ""))


def _oi(event: Dict[str, Any]) -> float:
    return sum(float(m.get("open_interest_fp") or 0) for m in event.get("markets") or [])


_EVENT_2026 = re.compile(r"(?:^|-)(?:26|2026)(?:-|$)")


def event_is_2026(event: Dict[str, Any]) -> bool:
    """A series holds every cycle (CONTROLS-2026 and CONTROLS-2028): keep only the 2026 event."""
    return bool(_EVENT_2026.search(str(event.get("event_ticker", ""))))


def discover_kalshi(client: KalshiClient, races: Iterable[str]) -> Dict[Key, str]:
    known = set(client.series_tickers())
    out: Dict[Key, str] = {}
    for race in races:
        events = [e for s in kalshi_series_for(race) if s in known for e in client.open_events(s) if event_is_2026(e)]
        if not events:
            continue
        best = max(events, key=_oi)
        for m in best.get("markets") or []:
            party = kalshi_party(m)
            if party and (race, party) not in out:
                out[(race, party)] = m["ticker"]
    return out


# ---- Polymarket ----

def poly_race_key(slug: str) -> Optional[str]:
    if slug.startswith("which-party-will-win-the-senate-in-2026"):
        return "CH-SENATE"
    if slug.startswith("which-party-will-win-the-house-in-2026"):
        return "CH-HOUSE"
    m = (re.fullmatch(r"([a-z]{2})-(\d{1,2}|al)-house-election-winner(?:-\d+)?", slug)
         or re.fullmatch(r"which-party-will-win-the-house-race-for-the-([a-z]{2})-(\d{1,2}|al)-seat(?:-\d+)?", slug))
    if m:
        d = m.group(2).upper()
        return f"H-{m.group(1).upper()}-{d.zfill(2) if d.isdigit() else d}"
    m = re.fullmatch(r"([a-z-]+?)-(senate|governor)-(?:special-)?(?:election-)?winner(?:-2026)?(?:-\d+)?", slug)
    if m and m.group(1) in _SLUG_STATES:
        return f"{m.group(2)[0].upper()}-{_SLUG_STATES[m.group(1)]}"
    return None


def discover_poly(client: PolyClient, races: Iterable[str]) -> Dict[Key, str]:
    wanted = set(races)
    out: Dict[Key, str] = {}
    for event in client.midterm_events():
        race = poly_race_key(str(event.get("slug", "")))
        if race not in wanted:
            continue
        for m in event.get("markets") or []:
            if not m.get("active") or m.get("closed"):
                continue
            party = party_of(str(m.get("groupItemTitle") or "")) or party_of(str(m.get("question") or ""))
            tokens = json.loads(m.get("clobTokenIds") or "[]")
            outcomes = json.loads(m.get("outcomes") or "[]")
            if party and tokens and outcomes[:1] == ["Yes"]:
                out.setdefault((race, party), str(tokens[0]))
    return out
```

- [ ] **Step 4: Run the tests and see them pass**

```bash
.venv/Scripts/python -m pytest tests/test_mapping.py -v
.venv/Scripts/python -m pytest -q
```
Expected: 15 passed in the task's file(s); the whole suite passes.

- [ ] **Step 5: Commit**

```bash
git add src/sigbot/refs/mapping.py tests/test_mapping.py
git commit -m "feat: discover each race on Kalshi and Polymarket (data/mapping.csv)"
```

### Task 7: Fair value from real-money prices

**Files:**
- Create: `src/sigbot/fair.py`
- Test: `tests/test_fair.py`

**Interfaces:**
- Consumes: `Settings` (Task 1); `MapRow` (Task 6); `RefQuote` (Task 5)
- Produces: `sigbot.fair`:
    - `FairValue(race, probs: dict[str, float], uncertainty, sources: tuple[str, ...], as_of, disagreement)`;
      `probs` are unconditional (never scaled up; may sum to slightly under 1)
    - `fair_value(race, rows, quotes: Mapping[str, RefQuote], now: float, cfg) -> FairValue | None`
    - `source_probs(rows, quotes, source, cfg) -> (probs, widest_spread, oldest_fetch) | None`, `logit`, `sigmoid`

- [ ] **Step 1: Write the failing test `tests/test_fair.py`**

```python
import pytest

from sigbot.config import load_settings
from sigbot.fair import fair_value, source_probs
from sigbot.refs.mapping import MapRow
from sigbot.refs.models import RefQuote

CFG = load_settings({"SIG_API_KEY": "k", "TOURNAMENT_SLUG": "t"})
NOW = 1000.0
ROWS = [MapRow("S-TX", "D", "KD", "PD"), MapRow("S-TX", "R", "KR", "PR")]


def kq(key, bid, ask, depth=1e6, t=NOW):
    return RefQuote("kalshi", key, bid, ask, depth, t)


def pq(key, bid, ask, depth=1e5, t=NOW):
    return RefQuote("poly", key, bid, ask, depth, t)


def test_two_sources_agree():
    quotes = {"KD": kq("KD", 0.62, 0.63), "KR": kq("KR", 0.36, 0.37),
              "PD": pq("PD", 0.62, 0.63), "PR": pq("PR", 0.37, 0.38)}
    fv = fair_value("S-TX", ROWS, quotes, NOW, CFG)
    assert fv.sources == ("kalshi", "poly")
    assert 0.99 <= fv.probs["D"] + fv.probs["R"] <= 1.0
    assert 0.62 < fv.probs["D"] < 0.63
    assert fv.uncertainty == pytest.approx(0.005 + fv.disagreement / 2)


def test_single_source_has_extra_uncertainty():
    quotes = {"KD": kq("KD", 0.62, 0.63), "KR": kq("KR", 0.36, 0.37)}
    fv = fair_value("S-TX", ROWS, quotes, NOW, CFG)
    assert fv.sources == ("kalshi",)
    assert fv.uncertainty == pytest.approx(0.005 + 0.01)


def test_wide_spread_or_thin_source_is_dropped():
    quotes = {"KD": kq("KD", 0.55, 0.65), "KR": kq("KR", 0.36, 0.37),
              "PD": pq("PD", 0.62, 0.63, depth=10), "PR": pq("PR", 0.37, 0.38)}
    assert fair_value("S-TX", ROWS, quotes, NOW, CFG) is None


def test_stale_quotes_ignored():
    quotes = {"KD": kq("KD", 0.62, 0.63, t=NOW - 500), "KR": kq("KR", 0.36, 0.37, t=NOW - 500)}
    assert fair_value("S-TX", ROWS, quotes, NOW, CFG) is None


def test_disagreement_means_no_fair_value():
    quotes = {"KD": kq("KD", 0.62, 0.63), "KR": kq("KR", 0.36, 0.37),
              "PD": pq("PD", 0.50, 0.51), "PR": pq("PR", 0.49, 0.50)}
    assert fair_value("S-TX", ROWS, quotes, NOW, CFG) is None


def test_unlisted_candidate_blocks_normalizing():
    quotes = {"KD": kq("KD", 0.40, 0.41), "KR": kq("KR", 0.40, 0.41)}  # 19% on someone unmapped
    assert source_probs(ROWS, quotes, "kalshi", CFG) is None


def test_long_shot_without_bid_and_three_way_race():
    rows = [MapRow("S-NE", "D", "", "PD"), MapRow("S-NE", "R", "", "PR"), MapRow("S-NE", "I", "", "PI")]
    quotes = {"PD": pq("PD", None, 0.002), "PR": pq("PR", 0.71, 0.72), "PI": pq("PI", 0.28, 0.29)}
    fv = fair_value("S-NE", rows, quotes, NOW, CFG)
    assert set(fv.probs) == {"D", "R", "I"}
    assert sum(fv.probs.values()) == pytest.approx(1.0)
    assert fv.probs["R"] == pytest.approx(0.715, abs=0.002)


def test_off_rows_are_ignored():
    rows = [MapRow("S-TX", "D", "KD", "", "off"), MapRow("S-TX", "R", "KR", "")]
    quotes = {"KD": kq("KD", 0.62, 0.63), "KR": kq("KR", 0.36, 0.37)}
    assert fair_value("S-TX", rows, quotes, NOW, CFG) is None  # one party left: cannot normalize


def test_mids_under_one_are_not_scaled_up():
    # Kalshi: D 0.605, R 0.365 → 3% on an unlisted candidate. The tournament's D market pays only if D wins,
    # so P(D) stays 0.605, not 0.605 / 0.97 = 0.624 (phantom edge of almost a whole entry bar).
    quotes = {"KD": kq("KD", 0.60, 0.61), "KR": kq("KR", 0.36, 0.37)}
    probs, _, _ = source_probs(ROWS, quotes, "kalshi", CFG)
    assert probs == {"D": pytest.approx(0.605), "R": pytest.approx(0.365)}


def test_overround_is_scaled_down():
    quotes = {"KD": kq("KD", 0.62, 0.63), "KR": kq("KR", 0.39, 0.40)}  # mids sum to 1.02
    probs, _, _ = source_probs(ROWS, quotes, "kalshi", CFG)
    assert probs["D"] == pytest.approx(0.625 / 1.02) and probs["D"] + probs["R"] == pytest.approx(1.0)


def test_one_tick_polymarket_book_cannot_dominate_kalshi():
    quotes = {"KD": kq("KD", 0.60, 0.62), "KR": kq("KR", 0.38, 0.40),  # 2-cent spreads
              "PD": pq("PD", 0.655, 0.66), "PR": pq("PR", 0.34, 0.345)}  # half-cent spreads, 5.5 pts higher
    fv = fair_value("S-TX", ROWS, quotes, NOW, CFG)
    # with 1/spread² alone Polymarket would carry 94% of the weight; capped at 70% the blend stays nearer Kalshi
    assert 0.63 < fv.probs["D"] < 0.65
```

- [ ] **Step 2: Run it and see it fail**

```bash
.venv/Scripts/python -m pytest tests/test_fair.py -v
```
Expected: FAIL at collection with `ModuleNotFoundError: No module named 'sigbot.fair'`.

- [ ] **Step 3: Write `src/sigbot/fair.py`**

```python
"""Fair value of each party in a race, from Kalshi and Polymarket.

Per source: each mapped party's mid. The tournament's "Will party X win" market pays on the
unconditional probability, so mids are NOT scaled up when they sum to less than 1 (the remainder
is an unlisted candidate); they are only scaled down when they sum to more than 1 (overround).
A source is used only when every mapped party has a usable quote (spread ≤ REF_MAX_SPREAD, enough
depth, fresh) and the listed parties hold at least 1 − REF_MAX_OTHER of the probability. A long
shot with no bid but an ask ≤ 0.05 counts as mid = ask / 2.
Blend: log-odds average weighted by 1 / spread², no source above 70%. Uncertainty: the widest
half-spread plus half the disagreement between sources, + 0.01 when only one source is usable.
Sources disagreeing by more than REF_MAX_DISAGREE usually means a mapping mistake, so no fair
value is given.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Dict, Mapping, Optional, Sequence, Tuple

from .config import Settings
from .refs.mapping import MapRow
from .refs.models import RefQuote

SOURCES = ("kalshi", "poly")


@dataclass(frozen=True)
class FairValue:
    race: str
    probs: Dict[str, float]  # party → P(that party wins), unconditional; may sum to slightly under 1
    uncertainty: float
    sources: Tuple[str, ...]
    as_of: float  # wall-clock time of the oldest quote used
    disagreement: float


def logit(p: float) -> float:
    p = min(max(p, 1e-4), 1 - 1e-4)
    return math.log(p / (1 - p))


def sigmoid(x: float) -> float:
    return 1 / (1 + math.exp(-x))


def _mid_spread(q: RefQuote) -> Optional[Tuple[float, float]]:
    if q.bid is not None and q.ask is not None:
        return (q.bid + q.ask) / 2, q.ask - q.bid
    if q.bid is None and q.ask is not None and q.ask <= 0.05:
        return q.ask / 2, q.ask
    if q.ask is None and q.bid is not None and q.bid >= 0.95:
        return (q.bid + 1) / 2, 1 - q.bid
    return None


def source_probs(rows: Sequence[MapRow], quotes: Mapping[str, RefQuote], source: str,
                 cfg: Settings) -> Optional[Tuple[Dict[str, float], float, float]]:
    """(party → normalized probability, widest spread, oldest fetch time) for one source."""
    mids: Dict[str, float] = {}
    widest, oldest = 0.0, math.inf
    for row in rows:
        key = row.kalshi if source == "kalshi" else row.poly
        if not key:
            continue
        q = quotes.get(key)
        if q is None:
            return None
        ms = _mid_spread(q)
        min_depth = cfg.kalshi_min_oi if source == "kalshi" else cfg.poly_min_depth
        if ms is None or ms[1] > cfg.ref_max_spread + 1e-9 or q.depth < min_depth:
            return None
        mids[row.party] = ms[0]
        widest, oldest = max(widest, ms[1]), min(oldest, q.fetched_at)
    total = sum(mids.values())
    if len(mids) < 2 or total < 1 - cfg.ref_max_other:
        return None
    probs = {p: m / total for p, m in mids.items()} if total > 1 else dict(mids)
    return probs, widest, oldest


def fair_value(race: str, rows: Sequence[MapRow], quotes: Mapping[str, RefQuote], now: float,
               cfg: Settings) -> Optional[FairValue]:
    rows = [r for r in rows if r.status != "off"]
    got = {}
    for s in SOURCES:
        sp = source_probs(rows, quotes, s, cfg)
        if sp is not None and now - sp[2] <= cfg.ref_max_age_s:
            got[s] = sp
    if not got:
        return None
    parties = set.intersection(*(set(v[0]) for v in got.values()))
    if len(parties) < 2:
        return None
    disagreement = max(max(v[0][p] for v in got.values()) - min(v[0][p] for v in got.values()) for p in parties)
    if disagreement > cfg.ref_max_disagree:
        return None
    weights = {s: 1 / max(v[1], 0.01) ** 2 for s, v in got.items()}
    total_w = sum(weights.values())
    if len(weights) > 1:  # no single source dominates: a one-tick Polymarket book is not worth 10× Kalshi
        weights = {s: min(w, 0.7 * total_w) for s, w in weights.items()}
        total_w = sum(weights.values())
    probs = {p: sigmoid(sum(weights[s] * logit(got[s][0][p]) for s in got) / total_w) for p in parties}
    norm = sum(probs.values())
    if norm > 1:
        probs = {p: v / norm for p, v in probs.items()}
    uncertainty = max(v[1] for v in got.values()) / 2 + disagreement / 2 + (0.01 if len(got) == 1 else 0.0)
    return FairValue(race, probs, uncertainty, tuple(sorted(got)), min(v[2] for v in got.values()), disagreement)
```

- [ ] **Step 4: Run the tests and see them pass**

```bash
.venv/Scripts/python -m pytest tests/test_fair.py -v
.venv/Scripts/python -m pytest -q
```
Expected: 11 passed in the task's file(s); the whole suite passes.

- [ ] **Step 5: Commit**

```bash
git add src/sigbot/fair.py tests/test_fair.py
git commit -m "feat: fair value per race from Kalshi + Polymarket"
```

### Task 8: Store and ledger

**Files:**
- Create: `src/sigbot/ledger_types.py`
- Create: `src/sigbot/store.py`
- Create: `src/sigbot/ledger.py`
- Test: `tests/test_ledger.py`

**Interfaces:**
- Consumes: `Quote` (Task 3); `RefQuote` (Task 5); `FairValue` (Task 7)
- Produces: `sigbot.ledger_types`: `Holding(strategy, race, exchange_id, side, qty, cost, half_taken=False, opened_at=0.0,
    fair_entry=None)` with `.avg`, `.key`; `Fill(ts, mode, strategy, race, exchange_id, side, action, qty, price,
    reason, order_id=None, fair=None)`; `Intent(strategy, race, exchange_id, side, action, qty: int, limit: float,
    reason, group="", fair=None)` with `.is_entry`, `.max_cost`; `direction(party, side) -> 1 | -1 | 0`
  `sigbot.store.Store(path)`: `record_sig_quotes(ts, quotes)`, `record_ref_quotes(quotes)`, `record_fair(ts, fvs)`,
    `record_equity(ts, mode, cash, holdings)`, `record_event(ts, level, kind, message)`, `record_fill(fill)`,
    `record_paper_check(ts, exchange_id, side, action, price, contested)`, `paper_checks() -> (contested, total)`,
    `save_holding(mode, h)`, `delete_holding(mode, h)`, `load_holdings(mode)`, `get_cash(mode)`, `set_cash(mode, x)`,
    `fills(mode, since=0.0)`, `get_kv(key) -> str | None`, `set_kv(key, value)`, `sig_series(exchange_id)`,
    `ref_series(key)`, `latest_equity(mode) -> (ts, cash, equity) | None`
  `sigbot.ledger.Ledger(store, mode, start_cash)`: `.cash`, `.holdings`, `.apply(fill) -> realized profit`
    (a complete `conv-half` sell sets `half_taken`; `fill.fair` is averaged into `fair_entry`),
    `.settle(holding, payout_per_share, ts, settled_with) -> realized`, `.snapshot() -> list[Holding]`,
    `.of(strategy, race=None)`, `.owner(race)`, `.cost(race=None, strategy=None)`, `.net_direction(party_of_exchange)`,
    `.value(quotes, mark="exit"|"mid")`

- [ ] **Step 1: Write the failing test `tests/test_ledger.py`**

```python
import pytest

from sigbot.fair import FairValue
from sigbot.ledger import Ledger
from sigbot.ledger_types import Fill, direction
from sigbot.refs.models import RefQuote
from sigbot.sig.models import Quote
from sigbot.store import Store


def fill(action, qty, price, strategy="conv", race="S-TX", ex="1", side="yes", ts=1.0):
    return Fill(ts, "paper", strategy, race, ex, side, action, qty, price, "test")


def test_buy_sell_realizes_and_persists(tmp_path):
    store = Store(tmp_path / "db.sqlite")
    led = Ledger(store, "paper", 1000.0)
    assert led.apply(fill("buy", 100, 0.40)) == 0.0
    assert led.cash == pytest.approx(960.0)
    assert led.owner("S-TX") == "conv" and led.cost("S-TX") == pytest.approx(40.0)
    assert led.apply(fill("sell", 50, 0.50)) == pytest.approx(5.0)
    h = led.of("conv")[0]
    assert h.qty == 50 and h.avg == pytest.approx(0.40)

    again = Ledger(Store(tmp_path / "db.sqlite"), "paper", 1000.0)  # restart: state comes back
    assert again.cash == pytest.approx(985.0)
    assert again.of("conv")[0].qty == 50
    assert len(store.fills("paper")) == 2


def test_selling_everything_removes_holding():
    led = Ledger(Store(":memory:"), "paper", 1000.0)
    led.apply(fill("buy", 10, 0.5))
    led.apply(fill("sell", 10, 0.6))
    assert led.holdings == {} and led.owner("S-TX") is None


def test_cannot_oversell():
    led = Ledger(Store(":memory:"), "paper", 1000.0)
    with pytest.raises(ValueError):
        led.apply(fill("sell", 1, 0.5))


def test_direction_and_net():
    assert direction("D", "yes") == 1 and direction("R", "no") == 1
    assert direction("R", "yes") == -1 and direction("D", "no") == -1 and direction("I", "yes") == 0
    led = Ledger(Store(":memory:"), "paper", 10_000.0)
    led.apply(fill("buy", 100, 0.5, ex="d", side="yes"))  # +50 on D
    led.apply(fill("buy", 100, 0.3, ex="r", side="yes", race="S-OH"))  # −30
    led.apply(fill("buy", 100, 0.9, ex="x", side="no", strategy="arb", race="S-GA"))  # hedged basket: ignored
    assert led.net_direction({"d": "D", "r": "R", "x": "R"}) == pytest.approx(20.0)


def test_value_uses_exit_prices():
    led = Ledger(Store(":memory:"), "paper", 1000.0)
    led.apply(fill("buy", 100, 0.40, ex="1", side="yes"))
    led.apply(fill("buy", 100, 0.50, ex="2", side="no", race="S-OH"))
    quotes = {"1": Quote("1", "m", 0.45, 0.47, None), "2": Quote("2", "m", 0.40, 0.44, None)}
    assert led.value(quotes) == pytest.approx(100 * 0.45 + 100 * 0.56)
    assert led.value({}) == pytest.approx(40 + 50)


def test_store_history_dedupes(tmp_path):
    store = Store(tmp_path / "h.sqlite")
    q = Quote("1", "m", 0.4, 0.5, None)
    store.record_sig_quotes(1.0, [q])
    store.record_sig_quotes(2.0, [q])
    store.record_sig_quotes(3.0, [Quote("1", "m", 0.41, 0.5, None)])
    assert store.db.execute("SELECT COUNT(*) FROM sig_quotes").fetchone()[0] == 2
    store.record_ref_quotes([RefQuote("kalshi", "K", 0.6, 0.61, 10, 1.0), RefQuote("kalshi", "K", 0.6, 0.61, 10, 2.0)])
    assert store.db.execute("SELECT COUNT(*) FROM ref_quotes").fetchone()[0] == 1
    store.record_fair(5.0, [FairValue("S-TX", {"D": 0.6, "R": 0.4}, 0.01, ("kalshi",), 5.0, 0.0)])
    assert store.db.execute("SELECT COUNT(*) FROM fair_values").fetchone()[0] == 2
    store.record_equity(6.0, "paper", 900.0, 150.0)
    assert store.latest_equity("paper") == (6.0, 900.0, 1050.0)


def test_mid_marking_for_the_loss_stop():
    led = Ledger(Store(":memory:"), "paper", 1000.0)
    led.apply(fill("buy", 100, 0.50, ex="1", side="yes"))
    tight = {"1": Quote("1", "m", 0.48, 0.52, None)}
    assert led.value(tight) == pytest.approx(48.0) and led.value(tight, "mid") == pytest.approx(50.0)
    wide = {"1": Quote("1", "m", 0.30, 0.90, None)}  # says nothing about value: cost
    assert led.value(wide, "mid") == pytest.approx(50.0) and led.value(wide) == pytest.approx(30.0)


def test_half_taken_only_on_a_complete_half():
    led = Ledger(Store(":memory:"), "paper", 1000.0)
    led.apply(fill("buy", 1000, 0.50))
    led.apply(Fill(2, "paper", "conv", "S-TX", "1", "yes", "sell", 5, 0.55, "conv-half"))  # a 5-share "half"
    assert led.of("conv")[0].half_taken is False
    led.apply(Fill(3, "paper", "conv", "S-TX", "1", "yes", "sell", 497, 0.55, "conv-half"))  # 995 // 2
    assert led.of("conv")[0].half_taken is True


def test_fair_entry_is_averaged_over_buys():
    led = Ledger(Store(":memory:"), "paper", 1000.0)
    led.apply(Fill(1, "paper", "conv", "S-TX", "1", "yes", "buy", 100, 0.50, "conv-entry", fair=0.60))
    led.apply(Fill(2, "paper", "conv", "S-TX", "1", "yes", "buy", 300, 0.52, "conv-entry", fair=0.64))
    assert led.of("conv")[0].fair_entry == pytest.approx(0.63)
    led.apply(Fill(3, "paper", "conv", "S-TX", "1", "yes", "buy", 100, 0.52, "conv-entry"))  # no fair given
    assert led.of("conv")[0].fair_entry == pytest.approx(0.63)


def test_settle_pays_and_removes_the_holding(tmp_path):
    led = Ledger(Store(tmp_path / "s.sqlite"), "paper", 1000.0)
    led.apply(fill("buy", 100, 0.40, ex="1", side="no"))
    h = led.of("conv")[0]
    assert led.settle(h, 1.0, 5.0, "NO") == pytest.approx(60.0)
    assert led.holdings == {} and led.cash == pytest.approx(1000 - 40 + 100)
    assert led.store.fills("paper")[-1].reason == "settled-no"
```

- [ ] **Step 2: Run it and see it fail**

```bash
.venv/Scripts/python -m pytest tests/test_ledger.py -v
```
Expected: FAIL at collection with `ModuleNotFoundError: No module named 'sigbot.ledger'`.

- [ ] **Step 3: Write `src/sigbot/ledger_types.py`**

```python
"""Records shared by the store, the ledger, the strategies and the executors."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional


@dataclass
class Holding:
    """Shares of one side of one exchange, owned by one strategy."""
    strategy: str  # "arb" | "conv"
    race: str
    exchange_id: str
    side: str  # "yes" | "no"
    qty: float
    cost: float  # total paid for the shares still held
    half_taken: bool = False
    opened_at: float = 0.0
    fair_entry: Optional[float] = None  # fair value of this side when bought (stops are anchored to it)

    @property
    def avg(self) -> float:
        return self.cost / self.qty if self.qty else 0.0

    @property
    def key(self):
        return (self.strategy, self.race, self.exchange_id, self.side)


@dataclass(frozen=True)
class Fill:
    ts: float
    mode: str
    strategy: str
    race: str
    exchange_id: str
    side: str
    action: str  # "buy" | "sell"
    qty: float
    price: float  # side-relative average price
    reason: str
    order_id: Optional[str] = None
    fair: Optional[float] = None


@dataclass(frozen=True)
class Intent:
    """An order a strategy wants. `limit` is the worst side-relative price it accepts."""
    strategy: str
    race: str
    exchange_id: str
    side: str
    action: str
    qty: int
    limit: float
    reason: str  # arb-entry | arb-exit | conv-entry | conv-half | conv-exit | conv-stop
    group: str = ""  # legs of one basket share a group: filled together or not at all
    fair: Optional[float] = None  # fair value of the side bought (conv entries)

    @property
    def is_entry(self) -> bool:
        return self.action == "buy"

    @property
    def max_cost(self) -> float:
        return self.qty * self.limit


def direction(party: Optional[str], side: str) -> int:
    """+1 if the position wins when Democrats win, −1 for Republicans, 0 otherwise."""
    if party == "D":
        return 1 if side == "yes" else -1
    if party == "R":
        return -1 if side == "yes" else 1
    return 0
```

- [ ] **Step 4: Write `src/sigbot/store.py`**

```python
"""SQLite store: market history for later analysis, plus the bot's own ledger (holdings, cash, fills).

`mode` ("paper" or "live") keeps practice records apart from real ones.
"""
from __future__ import annotations

import sqlite3
import threading
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple

from .ledger_types import Fill, Holding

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
                                         contested INTEGER);
CREATE TABLE IF NOT EXISTS cash (mode TEXT PRIMARY KEY, amount REAL);
CREATE TABLE IF NOT EXISTS equity (ts REAL, mode TEXT, cash REAL, holdings REAL, equity REAL);
CREATE TABLE IF NOT EXISTS events (ts REAL, level TEXT, kind TEXT, message TEXT);
CREATE TABLE IF NOT EXISTS kv (key TEXT PRIMARY KEY, value TEXT);
"""


class Store:
    def __init__(self, path: Path):
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(path), check_same_thread=False)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript(SCHEMA)
        self._lock = threading.Lock()
        self._last_sig: Dict[str, Tuple] = {}
        self._last_ref: Dict[str, Tuple] = {}

    def _write(self, sql: str, rows: Iterable[Tuple]) -> None:
        rows = list(rows)
        if not rows:
            return
        with self._lock:
            self.db.executemany(sql, rows)
            self.db.commit()

    # ---- market history (only changes are stored) ----

    def record_sig_quotes(self, ts: float, quotes: Iterable) -> None:
        rows = []
        for q in quotes:
            v = (q.bid, q.ask, q.last)
            if self._last_sig.get(q.exchange_id) != v:
                self._last_sig[q.exchange_id] = v
                rows.append((ts, q.exchange_id, *v))
        self._write("INSERT INTO sig_quotes VALUES (?,?,?,?,?)", rows)

    def record_ref_quotes(self, quotes: Iterable) -> None:
        rows = []
        for q in quotes:
            v = (q.bid, q.ask)
            if self._last_ref.get(q.key) != v:
                self._last_ref[q.key] = v
                rows.append((q.fetched_at, q.source, q.key, q.bid, q.ask, q.depth))
        self._write("INSERT INTO ref_quotes VALUES (?,?,?,?,?,?)", rows)

    def record_fair(self, ts: float, fair_values: Iterable) -> None:
        self._write("INSERT INTO fair_values VALUES (?,?,?,?,?,?)",
                    [(ts, fv.race, party, p, fv.uncertainty, "+".join(fv.sources))
                     for fv in fair_values for party, p in fv.probs.items()])

    def record_equity(self, ts: float, mode: str, cash: float, holdings: float) -> None:
        self._write("INSERT INTO equity VALUES (?,?,?,?,?)", [(ts, mode, cash, holdings, cash + holdings)])

    def record_event(self, ts: float, level: str, kind: str, message: str) -> None:
        self._write("INSERT INTO events VALUES (?,?,?,?)", [(ts, level, kind, message)])

    # ---- ledger ----

    def record_fill(self, f: Fill) -> None:
        self._write("INSERT INTO fills VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                    [(f.ts, f.mode, f.strategy, f.race, f.exchange_id, f.side, f.action, f.qty, f.price, f.reason,
                      f.order_id, f.fair)])

    def record_paper_check(self, ts: float, exchange_id: str, side: str, action: str, price: float,
                           contested: bool) -> None:
        self._write("INSERT INTO paper_checks VALUES (?,?,?,?,?,?)",
                    [(ts, exchange_id, side, action, price, int(contested))])

    def paper_checks(self) -> Tuple[int, int]:
        """(contested, total) paper fills checked one cycle later."""
        with self._lock:
            row = self.db.execute("SELECT COALESCE(SUM(contested), 0), COUNT(*) FROM paper_checks").fetchone()
        return int(row[0]), int(row[1])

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
                                   "order_id, fair FROM fills WHERE mode=? AND ts>=? ORDER BY ts",
                                   (mode, since)).fetchall()
        return [Fill(*r) for r in rows]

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

    def latest_equity(self, mode: str) -> Optional[Tuple[float, float, float]]:
        with self._lock:
            row = self.db.execute("SELECT ts, cash, equity FROM equity WHERE mode=? ORDER BY ts DESC LIMIT 1",
                                  (mode,)).fetchone()
        return None if row is None else (float(row[0]), float(row[1]), float(row[2]))
```

- [ ] **Step 5: Write `src/sigbot/ledger.py`**

```python
"""The bot's own book of holdings and cash, saved in the store.

Each race is owned by at most one strategy at a time (the one holding shares in it), so an
arbitrage basket and a fair-value position never net against each other on the exchange.
Readers on other threads (the Telegram status) iterate a snapshot of the holdings, never the
live dict, so a fill landing mid-iteration cannot raise.
"""
from __future__ import annotations

from typing import Dict, List, Mapping, Optional

from .ledger_types import Fill, Holding, direction
from .sig.models import Quote
from .store import Store

WIDE_SPREAD = 0.10  # a book this wide says nothing about value: mark such a holding at cost


class Ledger:
    def __init__(self, store: Store, mode: str, start_cash: float):
        self.store = store
        self.mode = mode
        self.holdings: Dict[tuple, Holding] = {h.key: h for h in store.load_holdings(mode)}
        saved = store.get_cash(mode)
        self.cash = start_cash if saved is None else saved
        if saved is None:
            store.set_cash(mode, self.cash)

    def apply(self, f: Fill) -> float:
        """Book a fill; returns the realized profit (0 for buys)."""
        key = (f.strategy, f.race, f.exchange_id, f.side)
        h = self.holdings.get(key)
        realized = 0.0
        if f.action == "buy":
            if h is None:
                h = self.holdings[key] = Holding(f.strategy, f.race, f.exchange_id, f.side, 0.0, 0.0, False, f.ts)
            if f.fair is not None:  # fair value at entry, averaged over the shares bought
                known = h.fair_entry if h.fair_entry is not None else f.fair
                h.fair_entry = (known * h.qty + f.fair * f.qty) / (h.qty + f.qty)
            h.qty += f.qty
            h.cost += f.qty * f.price
            self.cash -= f.qty * f.price
        else:
            if h is None or h.qty < f.qty - 1e-9:
                raise ValueError(f"cannot sell {f.qty} of {key}: holding {0 if h is None else h.qty}")
            avg, before = h.avg, h.qty
            realized = f.qty * (f.price - avg)
            h.qty -= f.qty
            h.cost -= f.qty * avg
            self.cash += f.qty * f.price
            if f.reason == "conv-half" and f.qty >= int(before) // 2:  # only a complete half counts
                h.half_taken = True
        self._store(h)
        self.store.record_fill(f)
        return realized

    def settle(self, h: Holding, payout_per_share: float, ts: float, settled_with: str) -> float:
        """A market settled: every share pays `payout_per_share` (1, 0, or the cost for a refund)."""
        h = self.holdings.get(h.key, h)
        realized = h.qty * (payout_per_share - h.avg)
        self.cash += h.qty * payout_per_share
        self.store.record_fill(Fill(ts, self.mode, h.strategy, h.race, h.exchange_id, h.side, "sell", h.qty,
                                    payout_per_share, f"settled-{settled_with.lower()}"))
        h.qty, h.cost = 0.0, 0.0
        self._store(h)
        return realized

    def _store(self, h: Holding) -> None:
        if h.qty < 1e-9:
            self.holdings.pop(h.key, None)
            self.store.delete_holding(self.mode, h)
        else:
            self.store.save_holding(self.mode, h)
        self.store.set_cash(self.mode, self.cash)

    def snapshot(self) -> List[Holding]:
        return list(self.holdings.values())  # one atomic copy of the dict view

    def of(self, strategy: str, race: Optional[str] = None) -> List[Holding]:
        return [h for h in self.snapshot() if h.strategy == strategy and (race is None or h.race == race)]

    def owner(self, race: str) -> Optional[str]:
        return next((h.strategy for h in self.snapshot() if h.race == race), None)

    def cost(self, race: Optional[str] = None, strategy: Optional[str] = None) -> float:
        return sum(h.cost for h in self.snapshot()
                   if (race is None or h.race == race) and (strategy is None or h.strategy == strategy))

    def net_direction(self, party_of_exchange: Mapping[str, str]) -> float:
        """Cost riding on Democrats minus cost riding on Republicans (baskets are hedged: excluded)."""
        return sum(direction(party_of_exchange.get(h.exchange_id), h.side) * h.cost
                   for h in self.snapshot() if h.strategy != "arb")

    def value(self, quotes: Mapping[str, Quote], mark: str = "exit") -> float:
        """What the holdings are worth now: at the best sell price (`mark="exit"`, conservative, for
        reporting) or at the mid (`mark="mid"`, for the daily loss stop, so the spread alone cannot
        trip it). A holding with no price, or a book wider than WIDE_SPREAD, counts at cost."""
        total = 0.0
        for h in self.snapshot():
            q = quotes.get(h.exchange_id)
            px = None
            if q:
                px = q.exit_price(h.side)
                entry = q.entry_price(h.side)
                if mark == "mid":
                    if px is None or entry is None or entry - px > WIDE_SPREAD:
                        px = None
                    else:
                        px = (px + entry) / 2
            total += h.qty * px if px is not None else h.cost
        return total
```

- [ ] **Step 6: Run the tests and see them pass**

```bash
.venv/Scripts/python -m pytest tests/test_ledger.py -v
.venv/Scripts/python -m pytest -q
```
Expected: 10 passed in the task's file(s); the whole suite passes.

- [ ] **Step 7: Commit**

```bash
git add src/sigbot/ledger_types.py src/sigbot/store.py src/sigbot/ledger.py tests/test_ledger.py
git commit -m "feat: SQLite store and ledger with race ownership"
```

### Task 9: Book walking and basket arbitrage

**Files:**
- Create: `src/sigbot/strategies/__init__.py`
- Create: `src/sigbot/strategies/book.py`
- Create: `src/sigbot/strategies/arb.py`
- Test: `tests/test_arb.py`

**Interfaces:**
- Consumes: `Race` (Task 4); `Settings` (Task 1); `Book`, `Level`, `Quote` (Task 3); `Holding`, `Intent` (Task 8)
- Produces: `sigbot.strategies.book`: `TICK = 0.005`, `tick_down(p)`, `tick_up(p)`, `within(price, limit, buy)`,
    `walk(levels, limit, max_qty, buy, depth_frac=1.0) -> (qty, notional)`,
    `walk_sets(ladders, ok, max_sets, depth_frac=1.0) -> (sets, limits_per_leg) | None`
  `sigbot.strategies.arb`: `screen_entry(race, quotes, cfg) -> float | None`, `size_entry(race, books, cfg,
    max_sets=None) -> list[Intent]`, `held_sets(race, holdings) -> (sets, cost_per_set) | None`,
    `exit_bar(race, cost_per_set, cfg, allow_early=False) -> float`, `screen_exit(race, quotes, bar) -> bool`,
    `size_exit(race, books, sets_held, bar, cfg) -> list[Intent]`

> The two `walk_sets` regression tests guard the bug found in the public reference bot: every leg's limit must be updated before the walk stops, and each leg's limit must track its own level.

- [ ] **Step 1: Create `src/sigbot/strategies/__init__.py`** (empty file)

- [ ] **Step 2: Write the failing test `tests/test_arb.py`**

```python
import pytest

from sigbot.catalog import Leg, Race
from sigbot.config import load_settings
from sigbot.ledger_types import Holding
from sigbot.sig.models import Book, Level, Quote
from sigbot.strategies import arb
from sigbot.strategies.book import tick_down, tick_up, walk, walk_sets

CFG = load_settings({"SIG_API_KEY": "k", "TOURNAMENT_SLUG": "t"})
RACE = Race("S-TX", (Leg("S-TX", "D", "m1", "d", "D title"), Leg("S-TX", "R", "m2", "r", "R title")))


def book(ex, bids, asks):
    return Book(ex, tuple(Level(p, q) for p, q in bids), tuple(Level(p, q) for p, q in asks))


def test_ticks():
    assert tick_down(0.6249) == 0.62 and tick_up(0.6201) == 0.625 and tick_down(0.625) == 0.625


def test_walk_respects_limit_depth_and_max():
    levels = [Level(0.40, 100), Level(0.41, 100), Level(0.43, 100)]
    assert walk(levels, 0.41, 1000, buy=True) == (200, pytest.approx(81.0))
    assert walk(levels, 0.41, 150, buy=True)[0] == 150
    assert walk(levels, 0.41, 1000, buy=True, depth_frac=0.5)[0] == 100
    assert walk([Level(0.6, 10), Level(0.5, 10)], 0.55, 100, buy=False)[0] == 10


def test_walk_sets_stops_when_unprofitable():
    a = [Level(0.40, 100), Level(0.45, 100)]
    b = [Level(0.50, 150)]
    sets, limits = walk_sets([a, b], lambda p: 1 - sum(p) > 0.06, 1000)
    assert sets == 100 and limits == [0.40, 0.50]


def test_walk_sets_sets_every_limit_when_first_leg_runs_out():
    # Regression: stopping as soon as leg 0 ran out left leg 1's limit at 0.0 (it could never fill).
    sets, limits = walk_sets([[Level(0.40, 100)], [Level(0.50, 300)]], lambda p: 1 - sum(p) > 0.05, 1000)
    assert sets == 100 and limits == [0.40, 0.50]


# ---- arbitrage ----

def test_arb_screen_and_size():
    quotes = {"d": Quote("d", "m1", 0.62, 0.64, None), "r": Quote("r", "m2", 0.41, 0.43, None)}
    assert arb.screen_entry(RACE, quotes, CFG) == pytest.approx(0.03)
    books = {"d": book("d", [(0.62, 400), (0.60, 400)], [(0.64, 100)]),
             "r": book("r", [(0.41, 1000)], [(0.43, 100)])}
    intents = arb.size_entry(RACE, books, CFG)
    assert [(i.exchange_id, i.side, i.action, i.qty, i.limit) for i in intents] == [
        ("d", "no", "buy", 400, 0.40), ("r", "no", "buy", 400, 0.59)]  # half of each level (ARB_DEPTH_FRAC)
    assert {i.group for i in intents} == {"arb:S-TX"}


def test_arb_screen_rejects_thin_edge():
    quotes = {"d": Quote("d", "m1", 0.60, 0.62, None), "r": Quote("r", "m2", 0.404, 0.43, None)}
    assert arb.screen_entry(RACE, quotes, CFG) is None


def test_arb_exit():
    holds = [Holding("arb", "S-TX", "d", "no", 300, 300 * 0.38), Holding("arb", "S-TX", "r", "no", 300, 300 * 0.59)]
    sets, cps = arb.held_sets(RACE, holds)
    assert sets == 300 and cps == pytest.approx(0.97)
    assert arb.exit_bar(RACE, cps, CFG) == pytest.approx(1.005)  # default: only beat holding to settlement
    bar = arb.exit_bar(RACE, cps, CFG, allow_early=True)
    assert bar == pytest.approx(0.985)  # cost + half of the locked 0.03
    quotes = {"d": Quote("d", "m1", 0.55, 0.585, None), "r": Quote("r", "m2", 0.39, 0.40, None)}
    assert arb.screen_exit(RACE, quotes, bar)  # (1-0.585) + (1-0.40) = 1.015
    assert arb.screen_exit(RACE, quotes, 1.005)  # also beats holding
    books = {"d": book("d", [], [(0.585, 1000)]), "r": book("r", [], [(0.40, 1000)])}
    intents = arb.size_exit(RACE, books, sets, bar, CFG)
    assert [(i.action, i.qty, i.limit) for i in intents] == [("sell", 300, 0.415), ("sell", 300, 0.6)]


def test_arb_uneven_holdings_are_not_a_basket():
    holds = [Holding("arb", "S-TX", "d", "no", 300, 100), Holding("arb", "S-TX", "r", "no", 200, 100)]
    assert arb.held_sets(RACE, holds) is None


def test_walk_sets_keeps_limits_current_when_legs_advance_on_different_iterations():
    # Leg 0 moves to its second level after 100 sets, leg 1 after 150: both limits must track their own level.
    a = [Level(0.40, 100), Level(0.41, 200)]
    b = [Level(0.50, 150), Level(0.52, 200)]
    sets, limits = walk_sets([a, b], lambda p: 1 - sum(p) > 0.05, 1000)
    assert sets == 300 and limits == [0.41, 0.52]
```

- [ ] **Step 3: Run it and see it fail**

```bash
.venv/Scripts/python -m pytest tests/test_arb.py -v
```
Expected: FAIL at collection with `ImportError: cannot import name 'arb' from 'sigbot.strategies'`.

- [ ] **Step 4: Write `src/sigbot/strategies/book.py`**

```python
"""Walking order books: how much can be traded within a price limit. Pure functions."""
from __future__ import annotations

import math
from typing import Callable, List, Optional, Sequence, Tuple

from ..sig.models import Level

TICK = 0.005


def tick_down(p: float) -> float:
    return round(math.floor(p / TICK + 1e-9) * TICK, 3)


def tick_up(p: float) -> float:
    return round(math.ceil(p / TICK - 1e-9) * TICK, 3)


def within(price: float, limit: float, buy: bool) -> bool:
    return price <= limit + 1e-9 if buy else price >= limit - 1e-9


def walk(levels: Sequence[Level], limit: float, max_qty: float, buy: bool,
         depth_frac: float = 1.0) -> Tuple[int, float]:
    """(shares, notional) takeable from `levels` (best first) without passing `limit`."""
    qty, notional = 0, 0.0
    for lv in levels:
        if qty >= max_qty or not within(lv.price, limit, buy):
            break
        take = int(min(lv.quantity * depth_frac, max_qty - qty))
        if take <= 0:
            continue
        qty += take
        notional += take * lv.price
    return qty, notional


def walk_sets(ladders: List[Sequence[Level]], ok: Callable[[List[float]], bool], max_sets: int,
              depth_frac: float = 1.0) -> Optional[Tuple[int, List[float]]]:
    """Walk several ladders together, one set = one share of every leg, while ok(prices of the
    current levels) holds. Returns (sets, worst price reached per leg), or None."""
    ladders = [[Level(l.price, int(l.quantity * depth_frac)) for l in lad] for lad in ladders]
    ladders = [[l for l in lad if l.quantity >= 1] for lad in ladders]
    if not ladders or any(not lad for lad in ladders):
        return None
    idx = [0] * len(ladders)
    left = [lad[0].quantity for lad in ladders]
    sets = 0
    limits = [0.0] * len(ladders)
    while sets < max_sets:
        prices = [lad[i].price for lad, i in zip(ladders, idx)]
        if not ok(prices):
            break
        take = int(min(min(left), max_sets - sets))
        sets += take
        exhausted = False
        for j in range(len(ladders)):  # update every leg before stopping, so no limit is left stale
            limits[j] = prices[j]
            left[j] -= take
            if left[j] < 1:
                idx[j] += 1
                if idx[j] >= len(ladders[j]):
                    exhausted = True
                else:
                    left[j] = ladders[j][idx[j]].quantity
        if exhausted:
            break
    return (sets, limits) if sets else None
```

- [ ] **Step 5: Write `src/sigbot/strategies/arb.py`**

```python
"""Riskless NO baskets across the party markets of one race.

At most one party wins, so NO on every one of a race's k legs pays at least k − 1 per set.
Cost per set = Σ(1 − YES bid). Profit = Σ YES bids − 1: riskless whenever the bids sum above 1.
Exit: selling the basket pays Σ(1 − YES ask) now. Always sell when that beats the k − 1
settlement payout by ARB_MIN_PROFIT (riskless extra profit). Otherwise baskets are held to
settlement: an early sale doubles the traded volume for a fraction of the locked profit, which
hurts ROI. The one exception (the engine decides): when baskets are using most of their cap and a
sale returns at least ARB_EARLY_SHARE of the locked profit, free the capital for a better basket.
"""
from __future__ import annotations

from typing import Dict, List, Mapping, Optional, Tuple

from ..catalog import Race
from ..config import Settings
from ..ledger_types import Holding, Intent
from ..sig.models import Book, Quote
from .book import walk_sets


def screen_entry(race: Race, quotes: Mapping[str, Quote], cfg: Settings) -> Optional[float]:
    """Top-of-book profit per set, if it clears ARB_MIN_PROFIT (deeper levels can only be worse)."""
    if len(race.legs) < 2:
        return None
    bids = [quotes[l.exchange_id].bid if l.exchange_id in quotes else None for l in race.legs]
    if any(b is None for b in bids):
        return None
    edge = sum(bids) - 1  # type: ignore[arg-type]
    return edge if edge > cfg.arb_min_profit + 1e-9 else None


def size_entry(race: Race, books: Mapping[str, Book], cfg: Settings, max_sets: Optional[int] = None) -> List[Intent]:
    payout = len(race.legs) - 1
    ladders = [books[l.exchange_id].ladder("no", "buy") for l in race.legs]
    r = walk_sets(ladders, lambda prices: payout - sum(prices) > cfg.arb_min_profit + 1e-9,
                  max_sets or cfg.arb_max_sets, cfg.arb_depth_frac)
    if r is None or r[0] < cfg.min_order_qty:
        return []
    sets, limits = r
    return [Intent("arb", race.key, l.exchange_id, "no", "buy", sets, limits[i], "arb-entry", group=f"arb:{race.key}")
            for i, l in enumerate(race.legs)]


def held_sets(race: Race, holdings: List[Holding]) -> Optional[Tuple[int, float]]:
    """(sets, cost per set) when NO is held evenly on every leg of the race, else None."""
    by_ex: Dict[str, Holding] = {h.exchange_id: h for h in holdings if h.race == race.key and h.side == "no"}
    if len(race.legs) < 2 or any(l.exchange_id not in by_ex for l in race.legs):
        return None
    qty = [by_ex[l.exchange_id].qty for l in race.legs]
    if min(qty) < 1 or max(qty) - min(qty) >= 1:
        return None
    return int(min(qty)), sum(by_ex[l.exchange_id].avg for l in race.legs)


def exit_bar(race: Race, cost_per_set: float, cfg: Settings, allow_early: bool = False) -> float:
    """Proceeds per set a sale must reach: beat holding to settlement by ARB_MIN_PROFIT, or, when the
    engine allows an early exit, return the cost plus ARB_EARLY_SHARE of the locked-in profit."""
    payout = len(race.legs) - 1
    beats_holding = payout + cfg.arb_min_profit
    if not allow_early:
        return beats_holding
    return min(beats_holding, cost_per_set + cfg.arb_early_share * (payout - cost_per_set))


def screen_exit(race: Race, quotes: Mapping[str, Quote], bar: float) -> bool:
    asks = [quotes[l.exchange_id].ask if l.exchange_id in quotes else None for l in race.legs]
    if any(a is None for a in asks):
        return False
    return sum(1 - a for a in asks) >= bar - 1e-9  # type: ignore[operator]


def size_exit(race: Race, books: Mapping[str, Book], sets_held: int, bar: float, cfg: Settings) -> List[Intent]:
    ladders = [books[l.exchange_id].ladder("no", "sell") for l in race.legs]
    r = walk_sets(ladders, lambda prices: sum(prices) >= bar - 1e-9, sets_held, cfg.arb_depth_frac)
    if r is None:
        return []
    sets, limits = r
    return [Intent("arb", race.key, l.exchange_id, "no", "sell", sets, limits[i], "arb-exit", group=f"arb:{race.key}")
            for i, l in enumerate(race.legs)]
```

- [ ] **Step 6: Run the tests and see them pass**

```bash
.venv/Scripts/python -m pytest tests/test_arb.py -v
.venv/Scripts/python -m pytest -q
```
Expected: 9 passed in the task's file(s); the whole suite passes.

- [ ] **Step 7: Commit**

```bash
git add src/sigbot/strategies/__init__.py src/sigbot/strategies/book.py src/sigbot/strategies/arb.py tests/test_arb.py
git commit -m "feat: book walking and riskless NO-basket arbitrage"
```

### Task 10: Fair-value convergence strategy

**Files:**
- Create: `src/sigbot/strategies/convergence.py`
- Test: `tests/test_convergence.py`

**Interfaces:**
- Consumes: `FairValue` (Task 7); `Holding`, `Intent` (Task 8); `walk`, `tick_down`, `TICK` (Task 9)
- Produces: `sigbot.strategies.convergence`: `Opportunity(race, exchange_id, side, price, fair, required, edge,
    uncertainty=0.0, single_source=False)` with `.ret` (return beyond the bar); `opportunities(race, fv, quotes, cfg)
    -> list[Opportunity]` (best first); `kelly_qty(fair, price, kelly, bankroll) -> int`; `entry_intent(opp, book, cfg)
    -> Intent | None` (carries `fair`; half size on a single source); `exit_intent(holding, fair_of_held_side | None,
    uncertainty, quote, cfg, now=None) -> Intent | None` (reasons conv-half / conv-exit / conv-stop / conv-time)

- [ ] **Step 1: Write the failing test `tests/test_convergence.py`**

```python
from dataclasses import replace

import pytest

from sigbot.catalog import Leg, Race
from sigbot.config import load_settings
from sigbot.fair import FairValue
from sigbot.ledger_types import Holding
from sigbot.sig.models import Book, Level, Quote
from sigbot.strategies import convergence as conv

CFG = load_settings({"SIG_API_KEY": "k", "TOURNAMENT_SLUG": "t"})
RACE = Race("S-TX", (Leg("S-TX", "D", "m1", "d", "D title"), Leg("S-TX", "R", "m2", "r", "R title")))


def book(ex, bids, asks):
    return Book(ex, tuple(Level(p, q) for p, q in bids), tuple(Level(p, q) for p, q in asks))



FV = FairValue("S-TX", {"D": 0.62, "R": 0.38}, 0.005, ("kalshi", "poly"), 0.0, 0.0)


def test_opportunities_find_cheap_side():
    quotes = {"d": Quote("d", "m1", 0.56, 0.58, None), "r": Quote("r", "m2", 0.40, 0.42, None)}
    opps = conv.opportunities(RACE, FV, quotes, CFG)
    # D YES at 0.58 vs fair 0.62: edge 0.04 > 0.025. R NO at 0.60 vs 0.62: edge 0.02 < 0.025.
    assert [(o.exchange_id, o.side) for o in opps] == [("d", "yes")]
    assert opps[0].required == pytest.approx(0.025)


def test_kelly_qty():
    assert conv.kelly_qty(0.62, 0.58, 0.25, 40_000) == int(0.25 * (0.04 / 0.42) * 40_000 / 0.58)
    assert conv.kelly_qty(0.5, 0.6, 0.25, 40_000) == 0


def test_entry_intent_limited_by_book_and_bar():
    opp = conv.Opportunity("S-TX", "d", "yes", 0.58, 0.62, 0.025, 0.04)
    b = book("d", [], [(0.58, 600), (0.59, 1000), (0.60, 5000)])
    i = conv.entry_intent(opp, b, CFG)
    assert i.limit == 0.595 and i.qty == 800 and i.reason == "conv-entry"  # half of each level ≤ 0.595
    assert i.fair == 0.62
    single = replace(opp, single_source=True)
    assert conv.entry_intent(single, b, CFG).qty == 800  # the book, not Kelly, binds here
    small = book("d", [], [(0.58, 100_000)])
    assert conv.entry_intent(single, small, CFG).qty == conv.entry_intent(opp, small, CFG).qty // 2


def test_ret_is_beyond_the_bar():
    assert conv.Opportunity("S-TX", "d", "yes", 0.50, 0.60, 0.03, 0.10).ret == pytest.approx(0.14)


H = Holding("conv", "S-TX", "d", "yes", 1000, 580.0, opened_at=1000.0, fair_entry=0.62)  # avg 0.58


def q(bid, last=None):
    return Quote("d", "m1", bid, bid + 0.01, last)


def test_exit_rules():
    assert conv.exit_intent(H, 0.62, 0.01, q(0.59), CFG, 2000.0) is None  # closed 1/4 of the gap
    half = conv.exit_intent(H, 0.62, 0.01, q(0.60), CFG, 2000.0)
    assert (half.reason, half.qty, half.limit) == ("conv-half", 500, 0.60)
    full = conv.exit_intent(H, 0.62, 0.01, q(0.615), CFG, 2000.0)
    assert (full.reason, full.qty) == ("conv-exit", 1000)
    assert conv.exit_intent(replace(H, half_taken=True), 0.62, 0.01, q(0.60), CFG, 2000.0) is None
    assert conv.exit_intent(H, 0.62, 0.01, q(0.57), CFG, 2000.0) is None  # a loss, no stop hit: hold


def test_fair_stop_is_anchored_to_fair_at_entry():
    # fair 0.585 is only 0.5 pt above the 0.58 entry, but 3.5 pts below the 0.62 fair at entry: stop
    stop = conv.exit_intent(H, 0.585, 0.01, q(0.575), CFG, 2000.0)
    assert (stop.reason, stop.qty, stop.limit) == ("conv-stop", 1000, 0.555)
    assert conv.exit_intent(H, 0.595, 0.01, q(0.575), CFG, 2000.0) is None


def test_price_stop_needs_no_fair_value_but_a_confirming_last_trade():
    stop = conv.exit_intent(H, None, 0.0, q(0.55, last=0.56), CFG, 2000.0)  # bid and last under 0.57
    assert (stop.reason, stop.qty, stop.limit) == ("conv-stop", 1000, 0.54)
    assert conv.exit_intent(H, None, 0.0, q(0.55, last=0.60), CFG, 2000.0) is None  # a thin bid alone
    assert conv.exit_intent(H, None, 0.0, q(0.55), CFG, 2000.0).reason == "conv-stop"  # no last trade at all
    assert conv.exit_intent(H, None, 0.0, q(0.70), CFG, 2000.0) is None  # no fair value, no stop: hold


def test_time_stop_after_max_hold():
    late = 1000.0 + 73 * 3600
    assert conv.exit_intent(H, 0.62, 0.01, q(0.612), CFG, 2000.0).reason == "conv-half"  # young: normal rules
    old = conv.exit_intent(H, 0.62, 0.01, q(0.612), CFG, late)
    assert (old.reason, old.qty, old.limit) == ("conv-time", 1000, 0.612)
    assert conv.exit_intent(H, 0.62, 0.01, q(0.57), CFG, late) is None  # still far from fair: keep waiting
    loss = conv.exit_intent(replace(H, cost=615.0), 0.62, 0.01, q(0.612), CFG, late)  # bought at 0.615
    assert loss.reason == "conv-time"  # exits at a small loss once within the uncertainty
```

- [ ] **Step 2: Run it and see it fail**

```bash
.venv/Scripts/python -m pytest tests/test_convergence.py -v
```
Expected: FAIL at collection with `ImportError: cannot import name 'convergence' from 'sigbot.strategies'`.

- [ ] **Step 3: Write `src/sigbot/strategies/convergence.py`**

```python
"""Fair-value trades with short holds.

Entry: buy a side whose price sits below its fair value by more than
CONV_MIN_EDGE + CONV_UNC_MULT × uncertainty; one position per race, best return beyond the bar
first; size = CONV_KELLY × Kelly on the stage's deploy cap (halved when only one reference
source backs the fair value), limited by what the book offers within the bar.
Exits, checked every tick. Stops are anchored to the fair value at entry (`Holding.fair_entry`),
so a position opened 3 points under fair does not need a 6-point move to stop out:
  - price stop (needs no fair value): the tournament's own bid, confirmed by the last trade, is
    CONV_PRICE_STOP below the anchor → sell everything;
  - fair stop: the fair value fell CONV_STOP below the anchor → sell everything;
  - take profit: sell everything once the bid is within CONV_EXIT_BAND of fair, at a profit;
  - time stop: after CONV_MAX_HOLD_H, sell everything once the bid is within the uncertainty of fair,
    profit or not — a gap that has not closed in three days is a bet, not a convergence trade;
  - take half once the bid has closed CONV_TAKE_HALF_AT of the gap from entry to fair.
With no fresh fair value only the price stop can act.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import List, Mapping, Optional

from ..catalog import Race
from ..config import Settings
from ..fair import FairValue
from ..ledger_types import Holding, Intent
from ..sig.models import Book, Quote, flip
from .book import TICK, tick_down, walk


@dataclass(frozen=True)
class Opportunity:
    race: str
    exchange_id: str
    side: str
    price: float  # best entry price now
    fair: float  # fair value of that side
    required: float
    edge: float
    uncertainty: float = 0.0
    single_source: bool = False

    @property
    def ret(self) -> float:
        """Return beyond the bar, per unit of capital."""
        return (self.edge - self.required) / self.price


def opportunities(race: Race, fv: FairValue, quotes: Mapping[str, Quote], cfg: Settings) -> List[Opportunity]:
    required = cfg.conv_min_edge + cfg.conv_unc_mult * fv.uncertainty
    single = len(fv.sources) == 1
    out = []
    for leg in race.legs:
        p = fv.probs.get(leg.party)
        q = quotes.get(leg.exchange_id)
        if p is None or q is None:
            continue
        for side, fair in (("yes", p), ("no", 1 - p)):
            price = q.entry_price(side)
            if price is not None and fair - price > required + 1e-9:
                out.append(Opportunity(race.key, leg.exchange_id, side, price, fair, required, fair - price,
                                       fv.uncertainty, single))
    return sorted(out, key=lambda o: -o.ret)


def kelly_qty(fair: float, price: float, kelly: float, bankroll: float) -> int:
    if price >= 1 or fair <= price:
        return 0
    f = (fair - price) / (1 - price)
    return int(kelly * f * bankroll / price)


def entry_intent(opp: Opportunity, book: Book, cfg: Settings) -> Optional[Intent]:
    limit = tick_down(opp.fair - opp.required)
    if limit < TICK:
        return None
    target = kelly_qty(opp.fair, opp.price, cfg.conv_kelly, cfg.deploy_cap)
    if opp.single_source:
        target //= 2
    qty, _ = walk(book.ladder(opp.side, "buy"), limit, target, buy=True, depth_frac=cfg.conv_depth_frac)
    if qty < cfg.min_order_qty:
        return None
    return Intent("conv", opp.race, opp.exchange_id, opp.side, "buy", qty, limit, "conv-entry", fair=opp.fair)


def _sell(h: Holding, qty: int, limit: float, reason: str) -> Intent:
    return Intent("conv", h.race, h.exchange_id, h.side, "sell", qty, max(TICK, limit), reason)


def exit_intent(h: Holding, fair: Optional[float], unc: float, quote: Optional[Quote], cfg: Settings,
                now: Optional[float] = None) -> Optional[Intent]:
    """`fair` is the fair value of the held side (None when no fresh one exists)."""
    if quote is None:
        return None
    x = quote.exit_price(h.side)
    if x is None:
        return None
    entry, qty = h.avg, int(h.qty)
    anchor = h.fair_entry if h.fair_entry is not None else entry
    last = quote.last if h.side == "yes" or quote.last is None else flip(quote.last)
    stop_level = anchor - cfg.conv_price_stop
    if x < stop_level and (last is None or last < stop_level):  # the bid alone could be a thin book
        return _sell(h, qty, tick_down(x - 0.01), "conv-stop")
    if fair is None:
        return None
    if fair < anchor - cfg.conv_stop:
        return _sell(h, qty, tick_down(fair - cfg.conv_stop), "conv-stop")
    aged = now is not None and h.opened_at > 0 and now - h.opened_at >= cfg.conv_max_hold_h * 3600
    if x > entry and x >= fair - cfg.conv_exit_band - 1e-9:
        return _sell(h, qty, x, "conv-exit")
    if aged and x >= fair - unc - 1e-9:
        return _sell(h, qty, x, "conv-time")
    if x <= entry:
        return None
    if (not h.half_taken and x - entry >= cfg.conv_take_half_at * (fair - entry) - 1e-9
            and qty // 2 >= cfg.min_order_qty):
        return _sell(h, qty // 2, x, "conv-half")
    return None
```

- [ ] **Step 4: Run the tests and see them pass**

```bash
.venv/Scripts/python -m pytest tests/test_convergence.py -v
.venv/Scripts/python -m pytest -q
```
Expected: 8 passed in the task's file(s); the whole suite passes.

- [ ] **Step 5: Commit**

```bash
git add src/sigbot/strategies/convergence.py tests/test_convergence.py
git commit -m "feat: fair-value convergence entries and exits"
```

### Task 11: Risk limits and practice-mode executor

**Files:**
- Create: `src/sigbot/risk.py`
- Create: `src/sigbot/paper.py`
- Test: `tests/test_risk_paper.py`

**Interfaces:**
- Consumes: `Ledger`, `Intent`, `Fill`, `direction` (Task 8); `Book` (Task 3); `within` (Task 9)
- Produces: `sigbot.risk`: `RiskState(cash, equity, day_start_equity, paused)`; `RiskManager(cfg, ledger,
    party_of_exchange)` with `.approve(intents, state) -> (approved, notes)` and `.loss_stopped(state)`
  `sigbot.paper.PaperExecutor(ledger, clock=time.time)`: `.mode = "paper"`, `.execute(intents, books) -> list[Fill]`
    (the interface the live executor will also implement), `.check_fills(quotes, now) -> int` (contested fills)

- [ ] **Step 1: Write the failing test `tests/test_risk_paper.py`**

```python
from dataclasses import replace

import pytest

from sigbot.config import load_settings
from sigbot.ledger import Ledger
from sigbot.ledger_types import Fill, Intent
from sigbot.paper import PaperExecutor
from sigbot.risk import RiskManager, RiskState
from sigbot.sig.models import Book, Level
from sigbot.store import Store

CFG = load_settings({"SIG_API_KEY": "k", "TOURNAMENT_SLUG": "t", "KILL_FILE": "does-not-exist.KILL"})
PARTY = {"d": "D", "r": "R", "d2": "D", "r2": "R"}


def ledger(cash=100_000.0):
    return Ledger(Store(":memory:"), "paper", cash)


def state(cash=100_000.0, equity=100_000.0, start=100_000.0, paused=False):
    return RiskState(cash, equity, start, paused)


def conv(ex="d", qty=1000, limit=0.5, side="yes", race="S-TX", action="buy"):
    return Intent("conv", race, ex, side, action, qty, limit, "conv-entry" if action == "buy" else "conv-exit")


def test_exits_pass_when_paused_entries_do_not():
    rm = RiskManager(CFG, ledger(), PARTY)
    out, notes = rm.approve([conv(), conv(action="sell")], state(paused=True))
    assert [i.action for i in out] == ["sell"] and notes == ["paused: no new entries"]


def test_daily_loss_stop():
    rm = RiskManager(CFG, ledger(), PARTY)
    out, notes = rm.approve([conv()], state(equity=96_000, start=100_000))
    assert out == [] and "loss stop" in notes[0]


def test_race_cap_shrinks_order():
    rm = RiskManager(CFG, ledger(), PARTY)  # deploy cap 40k → race cap 3,200
    out, _ = rm.approve([conv(qty=10_000, limit=0.5)], state())
    assert out[0].qty == 6400


def test_cash_floor():
    rm = RiskManager(CFG, ledger(), PARTY)
    out, notes = rm.approve([conv(qty=1000, limit=0.5)], state(cash=20_100))
    assert out[0].qty == 200
    out, notes = rm.approve([conv(qty=1000, limit=0.5)], state(cash=20_005))
    assert out == [] and "no room" in notes[0]


def test_net_direction_cap():
    led = ledger()
    for n, race in enumerate(["S-A", "S-B", "S-C", "S-D"]):
        led.apply(Fill(0, "paper", "conv", race, "d2", "yes", "buy", 5000, 0.48, "x"))  # 9,600 on D
    rm = RiskManager(CFG, led, PARTY)  # net cap 10,000
    out, _ = rm.approve([conv(qty=2000, limit=0.5, race="S-TX")], state())
    assert out[0].qty == 800  # only 400 more on D
    out, _ = rm.approve([conv(ex="r", qty=2000, limit=0.5, race="S-TX")], state())
    assert out[0].qty == 2000  # an R bet reduces the net: allowed in full


def test_arb_legs_scaled_together():
    rm = RiskManager(CFG, ledger(), PARTY)
    legs = [Intent("arb", "S-TX", "d", "no", "buy", 5000, 0.40, "arb-entry", "arb:S-TX"),
            Intent("arb", "S-TX", "r", "no", "buy", 5000, 0.59, "arb-entry", "arb:S-TX")]
    out, _ = rm.approve(legs, state())
    assert [i.qty for i in out] == [3232, 3232]  # race cap 3,200 / 0.99 per set


def book(ex, bids, asks):
    return Book(ex, tuple(Level(p, q) for p, q in bids), tuple(Level(p, q) for p, q in asks))


def test_paper_fills_walk_and_deplete_book():
    led = ledger(1000.0)
    ex = PaperExecutor(led, clock=lambda: 7.0)
    books = {"d": book("d", [(0.55, 100)], [(0.58, 100), (0.59, 100), (0.61, 100)])}
    fills = ex.execute([conv(qty=150, limit=0.59), conv(qty=100, limit=0.59)], books)
    assert [(f.qty, f.price) for f in fills] == [(150, pytest.approx((100 * 0.58 + 50 * 0.59) / 150)), (50, 0.59)]
    assert led.of("conv")[0].qty == 200
    assert led.cash == pytest.approx(1000 - 58 - 29.5 - 29.5)


def test_paper_no_side_and_sells():
    led = ledger(1000.0)
    ex = PaperExecutor(led)
    books = {"d": book("d", [(0.60, 100)], [(0.62, 100)])}
    buy = ex.execute([conv(side="no", qty=50, limit=0.40)], books)
    assert (buy[0].qty, buy[0].price) == (50, 0.40)  # buy NO hits the 0.60 YES bid
    sell = ex.execute([conv(side="no", action="sell", qty=50, limit=0.38)], books)
    assert (sell[0].qty, sell[0].price) == (50, 0.38)  # sell NO lifts the 0.62 YES ask
    assert led.holdings == {}


def test_paper_basket_fills_equal_sets():
    led = ledger(10_000.0)
    books = {"d": book("d", [(0.62, 300)], []), "r": book("r", [(0.41, 100)], [])}
    legs = [Intent("arb", "S-TX", "d", "no", "buy", 200, 0.38, "arb-entry", "arb:S-TX"),
            Intent("arb", "S-TX", "r", "no", "buy", 200, 0.59, "arb-entry", "arb:S-TX")]
    fills = PaperExecutor(led).execute(legs, books)
    assert [f.qty for f in fills] == [100, 100]


def test_paper_skips_when_nothing_within_limit():
    led = ledger(1000.0)
    fills = PaperExecutor(led).execute([conv(qty=10, limit=0.50)], {"d": book("d", [], [(0.58, 100)])})
    assert fills == [] and led.holdings == {}


def test_arb_cap_and_deploy_cap():
    led = ledger()
    for n, race in enumerate(["S-A", "S-B", "S-C"]):
        led.apply(Fill(0, "paper", "arb", race, f"x{n}", "no", "buy", 7000, 0.5, "arb-entry"))  # 10,500 in baskets
    rm = RiskManager(CFG, led, PARTY)  # arb cap 12,000, race cap 3,200
    legs = [Intent("arb", "S-TX", "d", "no", "buy", 5000, 0.40, "arb-entry", "arb:S-TX"),
            Intent("arb", "S-TX", "r", "no", "buy", 5000, 0.59, "arb-entry", "arb:S-TX")]
    out, _ = rm.approve(legs, state())
    assert [i.qty for i in out] == [1515, 1515]  # 1,500 of arb room / 0.99 per set
    led2 = ledger()
    for n in range(10):
        led2.apply(Fill(0, "paper", "conv", f"S-{n}", f"y{n}", "yes", "buy", 7800, 0.5, "x"))  # 39,000 at work
    out, notes = RiskManager(CFG, led2, PARTY).approve([conv(qty=10_000, limit=0.5)], state())
    assert out[0].qty == 2000  # 1,000 left under the 40,000 deploy cap


def test_kill_file_blocks_entries(tmp_path):
    kill = tmp_path / "KILL"
    kill.write_text("")
    cfg = replace(CFG, kill_file=kill)
    out, notes = RiskManager(cfg, ledger(), PARTY).approve([conv(), conv(action="sell")], state())
    assert [i.action for i in out] == ["sell"] and notes == ["paused: no new entries"]


def test_group_dropped_when_scaled_below_min_order():
    led = ledger()
    led.apply(Fill(0, "paper", "conv", "S-TX", "d", "yes", "buy", 6380, 0.5, "x"))  # 3,190 of the 3,200 race cap
    out, notes = RiskManager(CFG, led, PARTY).approve([conv(qty=1000, limit=0.5)], state())
    assert out == [] and "no room" in notes[0]


def test_paper_basket_with_a_missing_book_fills_nothing():
    led = ledger(10_000.0)
    legs = [Intent("arb", "S-TX", "d", "no", "buy", 100, 0.38, "arb-entry", "arb:S-TX"),
            Intent("arb", "S-TX", "r", "no", "buy", 100, 0.59, "arb-entry", "arb:S-TX")]
    assert PaperExecutor(led).execute(legs, {"d": book("d", [(0.62, 300)], [])}) == []
    assert led.holdings == {}


def test_paper_fill_is_checked_one_cycle_later():
    led = ledger(1000.0)
    ex = PaperExecutor(led, clock=lambda: 1.0)
    ex.execute([conv(qty=10, limit=0.59)], {"d": book("d", [], [(0.58, 100)])})
    from sigbot.sig.models import Quote
    assert ex.check_fills({"d": Quote("d", "m", 0.55, 0.58, None)}, 2.0) == 0  # still there
    ex.execute([conv(qty=10, limit=0.59)], {"d": book("d", [], [(0.58, 100)])})
    assert ex.check_fills({"d": Quote("d", "m", 0.55, 0.60, None)}, 3.0) == 1  # gone: contested
    assert led.store.paper_checks() == (1, 2)
```

- [ ] **Step 2: Run it and see it fail**

```bash
.venv/Scripts/python -m pytest tests/test_risk_paper.py -v
```
Expected: FAIL at collection with `ModuleNotFoundError: No module named 'sigbot.paper'`.

- [ ] **Step 3: Write `src/sigbot/risk.py`**

```python
"""Hard limits that override whatever the strategies want.

Exits always pass: they only reduce risk. Entries are taken in the order given and shrunk to fit:
  - nothing new while paused / stopped / the KILL file exists, or after the daily loss stop;
  - cash never drops below CASH_FLOOR;
  - total open cost ≤ the stage's deploy cap; per race ≤ RACE_CAP_FRAC of it; baskets ≤ ARB_CAP_FRAC;
  - |Democrat-direction minus Republican-direction cost| ≤ NET_CAP_FRAC of it (one national bet);
  - a basket's legs are scaled together, and anything under MIN_ORDER_QTY is dropped.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, replace
from typing import Dict, List, Mapping, Tuple

from .config import Settings
from .ledger import Ledger
from .ledger_types import Intent, direction


@dataclass(frozen=True)
class RiskState:
    cash: float
    equity: float
    day_start_equity: float
    paused: bool


class RiskManager:
    def __init__(self, cfg: Settings, ledger: Ledger, party_of_exchange: Mapping[str, str]):
        self.cfg = cfg
        self.ledger = ledger
        self.party_of = party_of_exchange

    def loss_stopped(self, s: RiskState) -> bool:
        return s.equity < s.day_start_equity * (1 - self.cfg.daily_loss_frac)

    def approve(self, intents: List[Intent], s: RiskState) -> Tuple[List[Intent], List[str]]:
        exits = [i for i in intents if not i.is_entry]
        entries = [i for i in intents if i.is_entry]
        if not entries:
            return exits, []
        if s.paused or self.cfg.kill_file.exists():
            return exits, ["paused: no new entries"]
        if self.loss_stopped(s):
            return exits, ["daily loss stop: no new entries until 00:00 UTC"]
        cfg, cap = self.cfg, self.cfg.deploy_cap
        spendable = s.cash - cfg.cash_floor
        total = self.ledger.cost()
        arb_cost = self.ledger.cost(strategy="arb")
        race_cost: Dict[str, float] = defaultdict(float)
        for h in self.ledger.holdings.values():
            race_cost[h.race] += h.cost
        net = self.ledger.net_direction(self.party_of)
        approved: List[Intent] = []
        notes: List[str] = []
        for group in _groups(entries):
            first = group[0]
            cost = sum(i.max_cost for i in group)
            room = min(spendable, cap - total, cap * cfg.race_cap_frac - race_cost[first.race])
            if first.strategy == "arb":
                room = min(room, cap * cfg.arb_cap_frac - arb_cost)
                d = 0
            else:
                d = direction(self.party_of.get(first.exchange_id), first.side)
                if d:
                    room = min(room, cap * cfg.net_cap_frac - d * net)
            scale = min(1.0, max(0.0, room) / cost) if cost > 0 else 0.0
            qty = int(min(i.qty for i in group) * scale)
            if qty < cfg.min_order_qty:
                notes.append(f"{first.race} {first.reason}: no room ({room:.0f} for {cost:.0f})")
                continue
            scaled = [replace(i, qty=qty) for i in group]
            used = sum(i.max_cost for i in scaled)
            spendable -= used
            total += used
            race_cost[first.race] += used
            if first.strategy == "arb":
                arb_cost += used
            net += d * used
            approved += scaled
        return exits + approved, notes


def _groups(entries: List[Intent]) -> List[List[Intent]]:
    out: Dict[str, List[Intent]] = {}
    for n, i in enumerate(entries):
        out.setdefault(i.group or f"single:{n}", []).append(i)
    return list(out.values())
```

- [ ] **Step 4: Write `src/sigbot/paper.py`**

```python
"""Practice mode: fill intents against the real order books, without sending anything.

Every strategy only takes liquidity that is already on the book, so walking the book at decision
time is a fair simulation of the order itself. What it cannot see is whether that liquidity would
still be there a few seconds later (the market maker and other bots race for the same orders), so
each paper fill is checked one cycle later: if the price it got is no longer available, the fill
is marked "contested". `sigbot report` shows the contested share; only uncontested practice profit
should count towards going live.
Liquidity used by one intent is gone for the next one in the same tick. A basket's legs fill the
same number of sets, the smallest any leg can do.
"""
from __future__ import annotations

import time
from typing import Callable, Dict, List, Mapping, Optional, Tuple

from .ledger import Ledger
from .ledger_types import Fill, Intent
from .sig.models import Book, Quote, flip
from .strategies.book import within


class PaperExecutor:
    mode = "paper"

    def __init__(self, ledger: Ledger, clock: Callable[[], float] = time.time):
        self.ledger = ledger
        self.clock = clock
        self.pending: List[Fill] = []  # fills to check against the next cycle's quotes

    def execute(self, intents: List[Intent], books: Mapping[str, Book]) -> List[Fill]:
        depth: Dict[Tuple[str, str], List[List[float]]] = {}  # (exchange, "bids"|"asks") → [[yes price, qty]]

        def levels(i: Intent) -> Optional[List[List[float]]]:
            b = books.get(i.exchange_id)
            if b is None:
                return None
            yes_side = "asks" if (i.side == "yes") == (i.action == "buy") else "bids"
            key = (i.exchange_id, yes_side)
            if key not in depth:
                depth[key] = [[l.price, l.quantity] for l in (b.asks if yes_side == "asks" else b.bids)]
            return depth[key]

        def fillable(i: Intent) -> int:
            lv = levels(i)
            if lv is None:
                return 0
            qty = 0.0
            for yes_px, q in lv:
                px = yes_px if i.side == "yes" else flip(yes_px)
                if not within(px, i.limit, i.action == "buy"):
                    break
                qty += q
            return int(min(qty, i.qty))

        def take(i: Intent, qty: int) -> Optional[Fill]:
            lv = levels(i)
            left, notional = qty, 0.0
            for level in lv or []:
                if left <= 0:
                    break
                px = level[0] if i.side == "yes" else flip(level[0])
                n = min(level[1], left)
                level[1] -= n
                left -= n
                notional += n * px
            if lv is not None:
                lv[:] = [l for l in lv if l[1] > 1e-9]
            if qty <= 0:
                return None
            return Fill(self.clock(), self.mode, i.strategy, i.race, i.exchange_id, i.side, i.action, qty,
                        round(notional / qty, 6), i.reason, fair=i.fair)

        fills: List[Fill] = []
        groups: Dict[str, List[Intent]] = {}
        for n, i in enumerate(intents):
            groups.setdefault(i.group or f"single:{n}", []).append(i)
        for group in groups.values():
            qty = min(fillable(i) for i in group)
            for i in group:
                f = take(i, qty)
                if f is not None:
                    self.ledger.apply(f)
                    fills.append(f)
        self.pending += fills
        return fills

    def check_fills(self, quotes: Mapping[str, Quote], now: float) -> int:
        """Mark last cycle's fills contested when their price is gone. Returns how many were."""
        contested = 0
        for f in self.pending:
            q = quotes.get(f.exchange_id)
            available = (q.entry_price(f.side) if f.action == "buy" else q.exit_price(f.side)) if q else None
            gone = available is None or not within(available, f.price, f.action == "buy")
            contested += gone
            self.ledger.store.record_paper_check(now, f.exchange_id, f.side, f.action, f.price, gone)
        self.pending = []
        return contested
```

- [ ] **Step 5: Run the tests and see them pass**

```bash
.venv/Scripts/python -m pytest tests/test_risk_paper.py -v
.venv/Scripts/python -m pytest -q
```
Expected: 15 passed in the task's file(s); the whole suite passes.

- [ ] **Step 6: Commit**

```bash
git add src/sigbot/risk.py src/sigbot/paper.py tests/test_risk_paper.py
git commit -m "feat: risk limits and practice-mode executor"
```

### Task 12: Telegram alerts and remote commands

**Files:**
- Create: `src/sigbot/notify.py`
- Test: `tests/test_notify.py`

**Interfaces:**
- Consumes: nothing
- Produces: `sigbot.notify`: `API`; `Control()` with `.paused`, `.stopped`, `.request_cancel()`, `.take_cancel() -> bool`;
    `Telegram(token, chat_id, http=None, clock=time.time)` with `.enabled`, `.send(text)`, `.alert(kind, text,
    every=600.0)`, `.redact(text)`, `.poll(offset, timeout=25) -> (messages, next_offset)`; `handle_command(text,
    control, status) -> str`; `CommandListener(tg, control, status, sleep=time.sleep)` (daemon thread) with `.step()`

- [ ] **Step 1: Write the failing test `tests/test_notify.py`**

```python
import httpx
import respx

from sigbot.notify import API, CommandListener, Control, Telegram, handle_command


def test_commands():
    c = Control()
    assert handle_command("/status", c, lambda: "all good") == "all good"
    assert "Paused" in handle_command("/pause", c, str) and c.paused
    assert "Resumed" in handle_command("/resume@sigbot", c, str) and not c.paused
    assert "Stopped" in handle_command("/stop", c, str) and c.stopped and c.paused
    assert c.take_cancel() is True and c.take_cancel() is False  # handed over exactly once
    assert handle_command("hello", c, str).startswith("Commands")


@respx.mock
def test_alert_is_rate_limited():
    route = respx.post(f"{API}/botTOKEN/sendMessage").mock(return_value=httpx.Response(200, json={"ok": True}))
    now = [0.0]
    tg = Telegram("TOKEN", "42", http=httpx.Client(), clock=lambda: now[0])
    tg.alert("error", "boom")
    tg.alert("error", "boom again")
    now[0] = 601
    tg.alert("error", "boom later")
    assert route.call_count == 2
    assert route.calls[0].request.content and b'"chat_id":"42"' in route.calls[0].request.content.replace(b" ", b"")


def test_disabled_without_token():
    tg = Telegram("", "", http=httpx.Client())
    assert not tg.enabled
    tg.send("nothing happens")


@respx.mock
def test_listener_obeys_only_its_chat():
    respx.get(f"{API}/botTOKEN/getUpdates").mock(return_value=httpx.Response(200, json={"result": [
        {"update_id": 5, "message": {"chat": {"id": 999}, "text": "/pause"}},
        {"update_id": 6, "message": {"chat": {"id": 42}, "text": "/status"}}]}))
    sent = respx.post(f"{API}/botTOKEN/sendMessage").mock(return_value=httpx.Response(200, json={"ok": True}))
    control = Control()
    listener = CommandListener(Telegram("TOKEN", "42", http=httpx.Client()), control, lambda: "status text")
    listener.step()
    assert listener.offset == 7
    assert not control.paused  # the stranger's /pause was ignored
    assert sent.call_count == 1 and b"status text" in sent.calls[0].request.content


def test_token_is_redacted_from_error_text():
    tg = Telegram("123:SECRET", "42", http=httpx.Client())
    assert "SECRET" not in tg.redact("HTTP 404 for url https://api.telegram.org/bot123:SECRET/getUpdates")
```

- [ ] **Step 2: Run it and see it fail**

```bash
.venv/Scripts/python -m pytest tests/test_notify.py -v
```
Expected: FAIL at collection with `ModuleNotFoundError: No module named 'sigbot.notify'`.

- [ ] **Step 3: Write `src/sigbot/notify.py`**

```python
"""Telegram: alerts to your phone, and a few commands to control the bot remotely.

Only messages from TELEGRAM_CHAT_ID are obeyed. Without a token the bot just logs.
Commands: /status  /pause (no new entries; exits go on)  /resume  /stop (pause + pull resting orders)
"""
from __future__ import annotations

import logging
import threading
import time
from typing import Callable, Dict, List, Optional, Tuple

import httpx

log = logging.getLogger(__name__)
API = "https://api.telegram.org"


class Control:
    """Flags set from Telegram (another thread) and read by the engine."""

    def __init__(self) -> None:
        self.paused = False
        self.stopped = False
        self._cancel_requested = False
        self._lock = threading.Lock()

    def request_cancel(self) -> None:
        with self._lock:
            self._cancel_requested = True

    def take_cancel(self) -> bool:
        """True once per request; a request landing during the hand-over is never lost."""
        with self._lock:
            requested, self._cancel_requested = self._cancel_requested, False
        return requested


class Telegram:
    def __init__(self, token: str, chat_id: str, http: Optional[httpx.Client] = None,
                 clock: Callable[[], float] = time.time):
        self.token = token
        self.chat_id = str(chat_id)
        self.enabled = bool(token and chat_id)
        self.http = http or httpx.Client(timeout=35.0)  # long-poll
        self.send_http = http or httpx.Client(timeout=5.0)  # a slow Telegram must not stall a trading cycle
        self.clock = clock
        self._last_alert: Dict[str, float] = {}

    def redact(self, text: str) -> str:
        """httpx error messages embed the URL, which holds the bot token: never let it reach a log."""
        return text.replace(self.token, "<token>") if self.token else text

    def send(self, text: str) -> None:
        log.info("notify: %s", text)
        if not self.enabled:
            return
        try:
            r = self.send_http.post(f"{API}/bot{self.token}/sendMessage",
                                    json={"chat_id": self.chat_id, "text": text[:4000]})
            if r.status_code >= 400:
                log.warning("telegram send failed: HTTP %s", r.status_code)
        except httpx.HTTPError as e:
            log.warning("telegram send failed: %s", self.redact(str(e)))

    def alert(self, kind: str, text: str, every: float = 600.0) -> None:
        """Send at most one alert of each kind per `every` seconds."""
        now = self.clock()
        if now - self._last_alert.get(kind, -1e18) < every:
            return
        self._last_alert[kind] = now
        self.send(text)

    def poll(self, offset: int, timeout: int = 25) -> Tuple[List[Tuple[str, str]], int]:
        """New (chat id, text) messages and the next offset."""
        r = self.http.get(f"{API}/bot{self.token}/getUpdates", params={"offset": offset, "timeout": timeout})
        r.raise_for_status()
        out = []
        for u in r.json().get("result") or []:
            offset = max(offset, int(u["update_id"]) + 1)
            msg = u.get("message") or {}
            if msg.get("text"):
                out.append((str(msg.get("chat", {}).get("id")), str(msg["text"])))
        return out, offset


def handle_command(text: str, control: Control, status: Callable[[], str]) -> str:
    cmd = text.strip().split()[0].lower().split("@")[0] if text.strip() else ""
    if cmd == "/status":
        return status()
    if cmd == "/pause":
        control.paused = True
        return "Paused: no new entries. Exits continue. /resume to restart."
    if cmd == "/resume":
        control.paused = control.stopped = False
        return "Resumed."
    if cmd == "/stop":
        control.paused = control.stopped = True
        control.request_cancel()
        return "Stopped: no new entries, resting orders pulled. /resume to restart."
    return "Commands: /status /pause /resume /stop"


class CommandListener(threading.Thread):
    def __init__(self, tg: Telegram, control: Control, status: Callable[[], str],
                 sleep: Callable[[float], None] = time.sleep):
        super().__init__(daemon=True, name="telegram")
        self.tg, self.control, self.status, self.sleep = tg, control, status, sleep
        self.offset = 0

    def step(self) -> None:
        messages, self.offset = self.tg.poll(self.offset)
        for chat, text in messages:
            if chat != self.tg.chat_id:
                log.warning("ignored telegram message from chat %s", chat)
                continue
            self.tg.send(handle_command(text, self.control, self.status))

    def run(self) -> None:
        while self.tg.enabled:
            try:
                self.step()
            except Exception as e:  # keep listening whatever happens
                log.warning("telegram poll failed: %s: %s", type(e).__name__, self.tg.redact(str(e)))
                self.sleep(5)
```

- [ ] **Step 4: Run the tests and see them pass**

```bash
.venv/Scripts/python -m pytest tests/test_notify.py -v
.venv/Scripts/python -m pytest -q
```
Expected: 5 passed in the task's file(s); the whole suite passes.

- [ ] **Step 5: Commit**

```bash
git add src/sigbot/notify.py tests/test_notify.py
git commit -m "feat: Telegram alerts and /status /pause /resume /stop"
```

### Task 13: Engine: the trading cycle

**Files:**
- Create: `src/sigbot/engine.py`
- Test: `tests/test_engine.py`

**Interfaces:**
- Consumes: everything from Tasks 1–12
- Produces: `sigbot.engine.Engine(cfg, api, catalog, mapping: Mapping[str, Sequence[MapRow]], kalshi, poly, store, ledger,
    executor, telegram, control, clock=time.time)` with `.tick() -> list[Fill]`, `.run(stop: threading.Event,
    sleep=time.sleep)`, `.status_text() -> str`, `.equity(mark="exit") -> float`; attributes `.quotes`, `.fair`,
    `.books`, `.catalog`, `.day_start_equity`; `utc_day(ts) -> str`

- [ ] **Step 1: Write the failing test `tests/test_engine.py`**

```python
import threading

import pytest

from sigbot.catalog import Catalog
from sigbot.config import load_settings
from sigbot.engine import Engine
from sigbot.ledger import Ledger
from sigbot.notify import Control, Telegram
from sigbot.paper import PaperExecutor
from sigbot.refs.mapping import MapRow
from sigbot.refs.models import RefQuote
from sigbot.sig.models import Book, Level, MarketInfo, Quote
from sigbot.store import Store

CFG = load_settings({"SIG_API_KEY": "k", "TOURNAMENT_SLUG": "t", "KILL_FILE": "no.KILL"})
CATALOG = Catalog.build([
    MarketInfo("m1", "Will the Democratic Party win the Texas Senate?", "open", ("d",), None),
    MarketInfo("m2", "Will the Republican Party win the Texas Senate?", "open", ("r",), None),
    MarketInfo("m3", "Will the Democratic Party win the Ohio Senate?", "open", ("od",), None),
    MarketInfo("m4", "Will the Republican Party win the Ohio Senate?", "open", ("or",), None),
])
MAPPING = {"S-TX": [MapRow("S-TX", "D", "KD", "PD"), MapRow("S-TX", "R", "KR", "PR")]}


class FakeApi:
    def __init__(self):
        self.q = {}
        self.b = {}
        self.book_reads = 0
        self.market_list = []

    def quotes(self, ids):
        return {i: self.q[i] for i in ids if i in self.q}

    def book(self, ex):
        self.book_reads += 1
        return self.b[ex]

    def markets(self, status="open"):
        return list(self.market_list)

    def smart_score(self):
        return [{"marketType": "global", "smartScoreDecayed": 61.5, "rank": 7, "totalTraders": 100, "isElite": True,
                 "minimumEliteScore": 55}]


class CancellingExecutor(PaperExecutor):
    cancels = 0

    def cancel_all(self):
        self.cancels += 1


class FakeRefs:
    def __init__(self, quotes):
        self.q = quotes

    def quotes(self, keys):
        return {k: self.q[k] for k in keys if k in self.q}


def set_market(api, ex, bid, ask, bid_qty=1000, ask_qty=1000):
    api.q[ex] = Quote(ex, "m", bid, ask, None)
    api.b[ex] = Book(ex, (Level(bid, bid_qty),) if bid else (), (Level(ask, ask_qty),) if ask else ())


@pytest.fixture
def world():
    now = [1_000_000.0]
    clock = lambda: now[0]
    refs_k = FakeRefs({"KD": RefQuote("kalshi", "KD", 0.62, 0.63, 1e6, now[0]),
                       "KR": RefQuote("kalshi", "KR", 0.37, 0.38, 1e6, now[0])})
    refs_p = FakeRefs({})
    api = FakeApi()
    set_market(api, "d", 0.55, 0.57)
    set_market(api, "r", 0.42, 0.44)
    set_market(api, "od", 0.50, 0.52)
    set_market(api, "or", 0.47, 0.49)
    ledger = Ledger(Store(":memory:"), "paper", 100_000.0)
    engine = Engine(CFG, api, CATALOG, MAPPING, refs_k, refs_p, ledger.store, ledger, PaperExecutor(ledger, clock),
                    Telegram("", ""), Control(), clock=clock)
    return engine, api, ledger, now, refs_k


def test_fair_value_entry_then_exit(world):
    engine, api, ledger, now, refs = world
    fills = engine.tick()
    assert [(f.race, f.reason, f.side) for f in fills] == [("S-TX", "conv-entry", "yes")]
    held = ledger.of("conv")[0]
    assert held.exchange_id == "d" and held.qty > 0
    # SIG catches up with the fair value: the bot sells at a profit
    now[0] += 10
    set_market(api, "d", 0.62, 0.63)
    fills = engine.tick()
    assert [f.reason for f in fills] == ["conv-exit"]
    assert ledger.holdings == {} and ledger.cash > 100_000


def test_arbitrage_basket_bought_held_and_sold(world):
    engine, api, ledger, now, _ = world
    set_market(api, "od", 0.53, 0.55)
    set_market(api, "or", 0.50, 0.52)  # Ohio YES bids sum to 1.03: buy NO on both at 0.97 per set
    fills = engine.tick()
    assert sorted((f.race, f.reason) for f in fills if f.race == "S-OH") == [("S-OH", "arb-entry")] * 2
    sets = ledger.of("arb", "S-OH")[0].qty
    # Still a buy (bids sum 1.01) and a sale would pay 0.98: no churn, the basket grows instead
    now[0] += 10
    set_market(api, "od", 0.52, 0.525)
    set_market(api, "or", 0.49, 0.495)
    fills = engine.tick()
    assert all(f.reason == "arb-entry" for f in fills if f.race == "S-OH")
    assert ledger.of("arb", "S-OH")[0].qty > sets
    # No longer a buy (bids sum 0.99); a sale pays 0.99 < 1.005 and baskets are far from their cap: hold
    now[0] += 10
    set_market(api, "od", 0.50, 0.51)
    set_market(api, "or", 0.49, 0.50)
    assert [f for f in engine.tick() if f.race == "S-OH"] == []
    # Selling now pays 1.015 > 1.005: beats holding to settlement, riskless extra profit
    now[0] += 10
    set_market(api, "od", 0.49, 0.495, ask_qty=10_000)  # deep enough to sell the whole basket in one go
    set_market(api, "or", 0.47, 0.49, ask_qty=10_000)
    fills = engine.tick()
    assert sorted(f.reason for f in fills if f.race == "S-OH") == ["arb-exit", "arb-exit"]
    assert ledger.of("arb") == []


def test_paused_means_no_entries(world):
    engine, api, ledger, *_ = world
    engine.control.paused = True
    assert engine.tick() == []
    assert "PAUSED" in engine.status_text()


def test_stale_reference_prices_mean_no_fair_value(world):
    engine, api, ledger, now, refs = world
    now[0] += 10_000
    refs.q = {k: RefQuote(q.source, q.key, q.bid, q.ask, q.depth, 0.0) for k, q in refs.q.items()}
    assert engine.tick() == [] and engine.fair == {}


def test_book_budget_limits_reads(world):
    engine, api, *_ = world
    engine.cfg = engine.cfg.__class__(**{**engine.cfg.__dict__, "max_books_per_tick": 0})
    engine.tick()
    assert api.book_reads == 0


def test_run_stops_on_event(world):
    engine, *_ = world
    stop = threading.Event()
    calls = []

    def sleep(s):
        calls.append(s)
        stop.set()

    engine.run(stop, sleep=sleep)
    assert len(calls) == 1 and engine.last_tick is not None


def test_loss_baseline_survives_a_restart(world):
    engine, api, ledger, now, refs = world
    engine.tick()
    assert engine.day_start_equity == pytest.approx(100_000.0)
    ledger.cash -= 5000  # a loss while the process was down
    ledger.store.set_cash("paper", ledger.cash)
    again = Engine(CFG, api, CATALOG, MAPPING, refs, FakeRefs({}), ledger.store, ledger,
                   PaperExecutor(ledger, engine.clock), Telegram("", ""), Control(), clock=engine.clock)
    now[0] += 10
    again.tick()
    assert again.day_start_equity == pytest.approx(100_000.0)  # not reset to the depressed equity


def test_exits_bypass_the_book_budget(world):
    engine, api, ledger, now, _ = world
    engine.tick()  # opens the Texas position
    engine.cfg = engine.cfg.__class__(**{**engine.cfg.__dict__, "max_books_per_tick": 0})
    now[0] += 10
    api.book_reads = 0
    set_market(api, "d", 0.62, 0.63)
    assert [f.reason for f in engine.tick()] == ["conv-exit"] and api.book_reads == 1


def test_stop_request_is_handed_over_once(world):
    engine, api, ledger, now, _ = world
    engine.executor = CancellingExecutor(ledger, engine.clock)
    engine.control.request_cancel()
    engine.tick()
    now[0] += 10
    engine.tick()
    assert engine.executor.cancels == 1


def test_price_stop_works_without_reference_prices(world):
    engine, api, ledger, now, refs = world
    engine.tick()  # buys D YES at 0.57 with fair 0.625
    assert ledger.of("conv")[0].fair_entry == pytest.approx(0.6255, abs=0.001)
    refs.q = {}  # references gone
    now[0] += 200  # beyond REF_MAX_AGE_S
    api.q["d"] = Quote("d", "m", 0.55, 0.56, 0.55)  # bid and last 7 pts under the fair value at entry
    api.b["d"] = Book("d", (Level(0.55, 1000),), (Level(0.56, 1000),))
    fills = engine.tick()
    assert engine.fair == {} and [f.reason for f in fills] == ["conv-stop"] and ledger.holdings == {}


def test_catalog_refresh_settles_holdings(world):
    engine, api, ledger, now, _ = world
    engine.tick()  # buys D YES in Texas
    held = ledger.of("conv")[0]
    cost, qty = held.cost, held.qty
    api.market_list = [MarketInfo("m1", "Will the Democratic Party win the Texas Senate?", "settled", ("d",), "YES"),
                       MarketInfo("m2", "Will the Republican Party win the Texas Senate?", "settled", ("r",), "NO"),
                       MarketInfo("m3", "Will the Democratic Party win the Ohio Senate?", "open", ("od",), None),
                       MarketInfo("m4", "Will the Republican Party win the Ohio Senate?", "open", ("or",), None)]
    now[0] += CFG.catalog_refresh_s + 1
    engine.tick()
    assert ledger.holdings == {} and ledger.cash == pytest.approx(100_000 - cost + qty)
    assert "S-TX" not in engine.catalog.races and "S-OH" in engine.catalog.races
    assert ledger.store.fills("paper")[-1].reason == "settled-yes"


def test_contested_paper_fills_are_recorded(world):
    engine, api, ledger, now, _ = world
    engine.tick()  # buys at 0.57
    now[0] += 10
    set_market(api, "d", 0.56, 0.60)  # the 0.57 ask is gone before the next cycle
    engine.tick()
    assert ledger.store.paper_checks() == (1, 1)


def test_daily_summary_includes_smart_score(world):
    engine, api, ledger, now, _ = world
    engine.tick()
    sent = []
    engine.telegram.send = sent.append
    now[0] += 86_400
    engine.tick()
    assert any("Daily summary" in m and "Smart Score (global): 61.5" in m for m in sent)
    assert ledger.store.get_kv("smart_score")
```

- [ ] **Step 2: Run it and see it fail**

```bash
.venv/Scripts/python -m pytest tests/test_engine.py -v
```
Expected: FAIL at collection with `ModuleNotFoundError: No module named 'sigbot.engine'`.

- [ ] **Step 3: Write `src/sigbot/engine.py`**

```python
"""One trading cycle every SIG_POLL_S seconds:

  1. bulk SIG prices (1 read per 100 exchanges); Kalshi + Polymarket every REF_POLL_S (their budget, not ours);
     the market list every CATALOG_REFRESH_S (new markets appear, settled ones pay out)
  2. fair values for every mapped race
  3. intents: exits first (they may always read a book), then basket entries, then fair-value entries
     (best first); entries read books only for candidates that pass a top-of-book screen, at most
     MAX_BOOKS_PER_TICK a cycle
  4. risk limits → executor (paper or live) → ledger → Telegram

The daily loss stop compares mid-marked equity with the baseline taken at 00:00 UTC, which is
saved in the store so a restart cannot reset it. The daily summary also records the platform's
own Smart Score for this account.
"""
from __future__ import annotations

import json
import logging
import math
import threading
import time
from datetime import datetime, timezone
from typing import Callable, Dict, List, Mapping, Optional, Sequence

import httpx

from .catalog import Catalog
from .config import Settings
from .fair import FairValue, fair_value
from .ledger import Ledger
from .ledger_types import Fill, Intent
from .notify import Control, Telegram
from .refs.mapping import MapRow
from .risk import RiskManager, RiskState
from .sig.client import SigError
from .sig.models import Book, Quote
from .store import Store
from .strategies import arb, convergence as conv

log = logging.getLogger(__name__)
EQUITY_EVERY = 300.0
FAIR_LOG_EVERY = 300.0


def utc_day(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%d")


class Engine:
    def __init__(self, cfg: Settings, api, catalog: Catalog, mapping: Mapping[str, Sequence[MapRow]], kalshi, poly,
                 store: Store, ledger: Ledger, executor, telegram: Telegram, control: Control,
                 clock: Callable[[], float] = time.time):
        self.cfg, self.api = cfg, api
        self.all_mapping = {race: list(rows) for race, rows in mapping.items()}
        self.kalshi, self.poly = kalshi, poly
        self.store, self.ledger, self.executor = store, ledger, executor
        self.telegram, self.control, self.clock = telegram, control, clock
        self.risk = RiskManager(cfg, ledger, {})
        self._use_catalog(catalog)
        self.quotes: Dict[str, Quote] = {}
        self.ref: Dict[str, object] = {}
        self.fair: Dict[str, FairValue] = {}
        self.books: Dict[str, Book] = {}
        self._book_budget = 0
        self._next_ref = -math.inf
        self._next_equity = -math.inf
        self._next_fair_log = -math.inf
        self._next_catalog: Optional[float] = None  # the catalog was built just before start-up
        self._last_fair_at: Optional[float] = None
        self.day: Optional[str] = store.get_kv("day")
        saved = store.get_kv("day_start_equity")
        self.day_start_equity: Optional[float] = float(saved) if saved else None
        self.last_tick: Optional[float] = None

    def _use_catalog(self, catalog: Catalog) -> None:
        self.catalog = catalog
        self.mapping = {race: rows for race, rows in self.all_mapping.items() if race in catalog.races}
        self.risk.party_of = catalog.party_of_exchange()
        reads = (60 / self.cfg.sig_poll_s) * (math.ceil(len(catalog.by_exchange) / 100) + self.cfg.max_books_per_tick)
        if reads > self.cfg.read_budget:
            log.warning("up to %.0f reads/min planned vs READ_BUDGET %d: raise SIG_POLL_S", reads,
                        self.cfg.read_budget)

    # ---- data ----

    def _refresh_refs(self, now: float) -> None:
        rows = [r for rs in self.mapping.values() for r in rs if r.status != "off"]
        try:
            fresh = {**self.kalshi.quotes(r.kalshi for r in rows), **self.poly.quotes(r.poly for r in rows)}
        except Exception as e:  # an outage or a malformed payload: keep the last quotes, keep running
            log.warning("reference prices failed: %s: %s", type(e).__name__, e)
            self.telegram.alert("ref-error", f"Reference prices failed (keeping the last ones): {type(e).__name__}")
            return
        self.ref.update(fresh)
        self.store.record_ref_quotes(fresh.values())
        self._next_ref = now + self.cfg.ref_poll_s

    def _refresh_catalog(self, now: float) -> None:
        """Re-read the market list: pay out holdings in settled markets, pick up new ones."""
        try:
            catalog = Catalog.build(self.api.markets(status="any"))
        except (SigError, httpx.HTTPError) as e:
            log.warning("market list refresh failed: %s", e)
            return
        for h in self.ledger.snapshot():
            m = catalog.market_of_exchange.get(h.exchange_id)
            if m is None or m.status != "settled":
                continue
            outcome = (m.settled_with or "").upper()
            if outcome in ("YES", "NO"):
                payout = 1.0 if outcome == h.side.upper() else 0.0
            elif outcome == "REFUND":
                payout = h.avg
            else:
                log.warning("%s settled with %r: holding left as is", m.title, m.settled_with)
                continue
            realized = self.ledger.settle(h, payout, now, outcome)
            self.telegram.send(f"Settled {outcome}: {h.race} {h.side.upper()} x{h.qty:.0f} paid {payout:.2f} "
                               f"({realized:+,.0f})")
        self._use_catalog(catalog)

    def _fair_values(self, now: float) -> Dict[str, FairValue]:
        out = {}
        for race, rows in self.mapping.items():
            fv = fair_value(race, rows, self.ref, now, self.cfg)  # type: ignore[arg-type]
            if fv is not None:
                out[race] = fv
        if now >= self._next_fair_log:
            self.store.record_fair(now, out.values())
            self._next_fair_log = now + FAIR_LOG_EVERY
        if out or not self.mapping:
            self._last_fair_at = now
        elif self._last_fair_at is not None and now - self._last_fair_at >= self.cfg.fair_outage_alert_s:
            self.telegram.alert("fair-outage", f"No fair value for {(now - self._last_fair_at) / 60:.0f} min: "
                                               "reference prices stale or the mapping is broken. Only price stops "
                                               "protect open positions.", every=3600)
        return out

    def _book(self, exchange_id: str, force: bool = False) -> Optional[Book]:
        """Read a book once per cycle. Entries stop at the budget; exits (`force`) never do."""
        if exchange_id not in self.books:
            if self._book_budget <= 0 and not force:
                return None
            self._book_budget -= 1
            self.books[exchange_id] = self.api.book(exchange_id)
        return self.books[exchange_id]

    def _books_for(self, exchange_ids: Sequence[str], force: bool = False) -> Optional[Dict[str, Book]]:
        missing = [e for e in exchange_ids if e not in self.books]
        if len(missing) > self._book_budget and not force:
            return None
        return {e: self._book(e, force) for e in exchange_ids}  # type: ignore[misc]

    # ---- intents ----

    def _exits(self, now: float, claimed: set) -> List[Intent]:
        out: List[Intent] = []
        for h in self.ledger.of("conv"):
            fv = self.fair.get(h.race)
            leg = self.catalog.by_exchange.get(h.exchange_id)
            p = fv.probs.get(leg.party) if fv and leg else None
            fair_side = None if p is None else (p if h.side == "yes" else 1 - p)
            unc = fv.uncertainty if fv else 0.0
            i = conv.exit_intent(h, fair_side, unc, self.quotes.get(h.exchange_id), self.cfg, now)
            if i and self._book(h.exchange_id, force=True):
                out.append(i)
        cap = self.cfg.deploy_cap * self.cfg.arb_cap_frac
        capital_bound = self.ledger.cost(strategy="arb") >= self.cfg.arb_capital_bound_frac * cap
        for race_key in sorted({h.race for h in self.ledger.of("arb")}):
            race = self.catalog.races.get(race_key)
            held = arb.held_sets(race, self.ledger.of("arb", race_key)) if race else None
            if not held:
                continue
            # Selling a basket that is still a buy, then re-buying it, only loses the spread.
            still_a_buy = arb.screen_entry(race, self.quotes, self.cfg) is not None
            bar = arb.exit_bar(race, held[1], self.cfg, allow_early=capital_bound and not still_a_buy)
            if arb.screen_exit(race, self.quotes, bar):
                books = self._books_for([l.exchange_id for l in race.legs], force=True)
                intents = arb.size_exit(race, books, held[0], bar, self.cfg) if books else []
                if intents:
                    claimed.add(race_key)
                    out += intents
        return out

    def _arb_entries(self, claimed: set) -> List[Intent]:
        out: List[Intent] = []
        candidates = []
        for race in self.catalog.races.values():
            if race.key not in claimed and self.ledger.owner(race.key) in (None, "arb"):
                edge = arb.screen_entry(race, self.quotes, self.cfg)
                if edge is not None:
                    candidates.append((edge, race))
        for _, race in sorted(candidates, key=lambda c: -c[0]):
            books = self._books_for([l.exchange_id for l in race.legs])
            if books is None:
                break
            intents = arb.size_entry(race, books, self.cfg)
            if intents:
                claimed.add(race.key)
                out += intents
        return out

    def _conv_entries(self, claimed: set) -> List[Intent]:
        best = []
        for race_key, fv in self.fair.items():
            if race_key in claimed or self.ledger.owner(race_key) is not None:
                continue
            opps = conv.opportunities(self.catalog.races[race_key], fv, self.quotes, self.cfg)
            if opps:
                best.append(opps[0])
        out: List[Intent] = []
        for opp in sorted(best, key=lambda o: -o.ret):
            book = self._book(opp.exchange_id)
            if book is None:
                break
            i = conv.entry_intent(opp, book, self.cfg)
            if i:
                out.append(i)
        return out

    # ---- the cycle ----

    def equity(self, mark: str = "exit") -> float:
        return self.ledger.cash + self.ledger.value(self.quotes, mark)

    def tick(self) -> List[Fill]:
        now = self.clock()
        if self.control.take_cancel():
            getattr(self.executor, "cancel_all", lambda: None)()
        if self._next_catalog is None:
            self._next_catalog = now + self.cfg.catalog_refresh_s
        elif now >= self._next_catalog:
            self._refresh_catalog(now)
            self._next_catalog = now + self.cfg.catalog_refresh_s
        self.quotes = self.api.quotes(self.catalog.exchange_ids())
        self.store.record_sig_quotes(now, self.quotes.values())
        check = getattr(self.executor, "check_fills", None)
        if check:
            check(self.quotes, now)
        if now >= self._next_ref:
            self._refresh_refs(now)
        self.fair = self._fair_values(now)
        self.books, self._book_budget = {}, self.cfg.max_books_per_tick
        claimed: set = set()
        intents = self._exits(now, claimed) + self._arb_entries(claimed) + self._conv_entries(claimed)
        risk_equity = self.equity("mid")
        self._roll_day(now, risk_equity)
        state = RiskState(self.ledger.cash, risk_equity, self.day_start_equity or risk_equity,
                          self.control.paused or self.control.stopped)
        approved, notes = self.risk.approve(intents, state)
        fills = self.executor.execute(approved, self.books)
        self._report(now, fills, notes, risk_equity)
        self.last_tick = now
        return fills

    def _roll_day(self, now: float, equity: float) -> None:
        day = utc_day(now)
        if day == self.day and self.day_start_equity is not None:
            return
        if self.day is not None and self.day_start_equity is not None and day != self.day:
            self.telegram.send(f"Daily summary {self.day}: equity {equity:,.0f} "
                               f"({equity - self.day_start_equity:+,.0f} today)\n{self.status_text()}"
                               f"\n{self._smart_score_line()}")
        self.day, self.day_start_equity = day, equity
        self.store.set_kv("day", day)
        self.store.set_kv("day_start_equity", repr(equity))

    def _smart_score_line(self) -> str:
        try:
            rows = self.api.smart_score()
        except (SigError, httpx.HTTPError) as e:
            return f"Smart Score: unavailable ({e})"
        self.store.set_kv("smart_score", json.dumps(rows))
        if not rows:
            return "Smart Score: no snapshot yet"
        r = rows[0]
        return (f"Smart Score ({r.get('marketType')}): {r.get('smartScoreDecayed')} | rank {r.get('rank')}"
                f"/{r.get('totalTraders')} | elite: {r.get('isElite')} (cut {r.get('minimumEliteScore')})")

    def _report(self, now: float, fills: List[Fill], notes: List[str], equity: float) -> None:
        if fills:
            lines = [f"{f.race} {f.reason}: {f.action} {f.qty:.0f} {f.side.upper()} @ {f.price:.3f}" for f in fills]
            self.telegram.send(f"{self.executor.mode.upper()} fills\n" + "\n".join(lines))
        for n in notes:
            if "loss stop" in n:
                self.telegram.alert("loss-stop", f"Daily loss stop hit: equity {equity:,.0f} vs "
                                                 f"{self.day_start_equity:,.0f} at 00:00 UTC. Entries paused.")
            log.info("risk: %s", n)
        if now >= self._next_equity:
            self.store.record_equity(now, self.executor.mode, self.ledger.cash, self.equity() - self.ledger.cash)
            self._next_equity = now + EQUITY_EVERY

    def status_text(self) -> str:
        age = "never" if self.last_tick is None else f"{self.clock() - self.last_tick:.0f}s ago"
        flags = " | STOPPED" if self.control.stopped else " | PAUSED" if self.control.paused else ""
        return (f"{self.executor.mode.upper()} stage={self.cfg.stage}{flags}\n"
                f"equity {self.equity():,.0f} | cash {self.ledger.cash:,.0f} | at work {self.ledger.cost():,.0f}\n"
                f"net direction {self.ledger.net_direction(self.catalog.party_of_exchange()):+,.0f} | "
                f"positions {len(self.ledger.snapshot())} | fair values {len(self.fair)}/{len(self.mapping)} races\n"
                f"last cycle {age}")

    def run(self, stop: threading.Event, sleep: Callable[[float], None] = time.sleep) -> None:
        self.telegram.send(f"sigbot started\n{self.status_text()}")
        while not stop.is_set():
            started = time.monotonic()
            try:
                self.tick()
            except (SigError, httpx.HTTPError) as e:
                log.warning("cycle failed: %s", e)
                self.telegram.alert("cycle-error", f"Cycle failed (will retry): {e}")
            except Exception as e:  # never die silently: report, then let systemd restart us
                log.exception("unexpected error")
                self.telegram.send(f"sigbot crashed: {type(e).__name__}: {e}. systemd will restart it.")
                raise
            sleep(max(0.0, self.cfg.sig_poll_s - (time.monotonic() - started)))
        self.telegram.send("sigbot stopped")
```

- [ ] **Step 4: Run the tests and see them pass**

```bash
.venv/Scripts/python -m pytest tests/test_engine.py -v
.venv/Scripts/python -m pytest -q
```
Expected: 13 passed in the task's file(s); the whole suite passes.

- [ ] **Step 5: Commit**

```bash
git add src/sigbot/engine.py tests/test_engine.py
git commit -m "feat: engine cycle (exits, baskets, fair-value entries, risk, execution)"
```

### Task 14: Command line and the gap analysis

**Files:**
- Create: `src/sigbot/analyze.py`
- Create: `src/sigbot/cli.py`
- Test: `tests/test_analyze.py`
- Test: `tests/test_cli.py`

**Interfaces:**
- Consumes: everything from Tasks 1–13
- Produces: `sigbot.analyze`: `Episode`, `episodes(key, sig_series, ref_series) -> list[Episode]`, `summary(eps) -> str`,
    `run(store, mapping, catalog_legs) -> str`
  `sigbot.cli`: `main(argv=None) -> int` (console script `sigbot`), `cmd_check(cfg, api=None)`, `cmd_map(cfg)`,
    `cmd_verify(cfg)`, `cmd_run(cfg)`, `cmd_report(cfg)`, `cmd_analyze(cfg)`, `setup_logging(path)`

- [ ] **Step 1: Write the failing test `tests/test_analyze.py`**

```python
import pytest

from sigbot.analyze import episodes, run, summary
from sigbot.refs.mapping import MapRow
from sigbot.store import Store


def test_episode_closed_by_the_tournament_moving():
    ref = [(0, 0.60, 0.62), (7200, 0.60, 0.62)]  # reference mid 0.61 throughout
    sig = [(0, 0.60, 0.62), (100, 0.55, 0.57), (3700, 0.58, 0.60), (3800, 0.60, 0.62)]
    eps = episodes("S-TX/D", sig, ref)
    assert len(eps) == 1
    e = eps[0]
    assert e.gap0 == pytest.approx(-0.05) and e.closed_after_h == pytest.approx((3800 - 100) / 3600)
    assert e.by_sig == pytest.approx(1.0)
    assert "1 gap episodes" in summary(eps) and "100% of the closing" in summary(eps)


def test_episode_closed_by_the_reference_moving_and_one_left_open():
    sig = [(0, 0.50, 0.52)]
    ref = [(0, 0.56, 0.58), (3600, 0.51, 0.53), (7200, 0.60, 0.62)]
    eps = episodes("x", sig, ref)
    assert [e.closed_after_h for e in eps] == [pytest.approx(1.0), None]
    assert eps[0].by_sig == pytest.approx(0.0) and eps[1].observed_h == 0.0


def test_run_reads_the_store():
    store = Store(":memory:")
    store.db.executemany("INSERT INTO sig_quotes VALUES (?,?,?,?,?)", [(0, "d", 0.50, 0.52, None), (10, "d", 0.60, 0.62, None)])
    store.db.executemany("INSERT INTO ref_quotes VALUES (?,?,?,?,?,?)", [(0, "kalshi", "KD", 0.60, 0.62, 1e6)])
    out = run(store, {"S-TX": [MapRow("S-TX", "D", "KD", "")]}, {"S-TX": {"D": "d"}})
    assert "1 gap episodes" in out
    assert "No gap episodes" in run(store, {}, {})
```

- [ ] **Step 2: Write the failing test `tests/test_cli.py`**

```python
from dataclasses import replace

import httpx
import respx

from sigbot import cli
from sigbot.config import load_settings
from sigbot.ledger import Ledger
from sigbot.ledger_types import Fill
from sigbot.sig.api import SigApi
from sigbot.sig.client import SigClient
from sigbot.store import Store

BASE = "https://api.test/api/v1"


def cfg(tmp_path, **kw):
    return replace(load_settings({"SIG_API_KEY": "k", "TOURNAMENT_SLUG": "midterms"}),
                   db_path=tmp_path / "db.sqlite", mapping_path=tmp_path / "mapping.csv", **kw)


def test_run_refuses_live(tmp_path, capsys):
    assert cli.cmd_run(cfg(tmp_path, stage="live10")) == 2
    assert "not built yet" in capsys.readouterr().out


def test_report(tmp_path, capsys):
    c = cfg(tmp_path)
    led = Ledger(Store(c.db_path), "paper", c.paper_start_cash)
    led.apply(Fill(1, "paper", "conv", "S-TX", "d", "yes", "buy", 1000, 0.58, "conv-entry"))
    led.apply(Fill(2, "paper", "conv", "S-TX", "d", "yes", "sell", 500, 0.60, "conv-half"))
    assert cli.cmd_report(c) == 0
    out = capsys.readouterr().out
    assert "conv +10" in out and "conv-entry 1" in out and "(half taken)" in out


@respx.mock
def test_check(tmp_path, capsys):
    respx.get(f"{BASE}/tournaments/midterms").mock(return_value=httpx.Response(200, json={
        "id": "t-1", "slug": "midterms", "name": "Midterms", "status": "active", "endDate": "2026-11-04T17:00:00Z",
        "myBalance": 100000, "marketCount": 3}))
    respx.get(f"{BASE}/tournaments/midterms/markets").mock(return_value=httpx.Response(200, json={
        "data": [{"id": "1", "title": "Will the Democratic Party win the Texas Senate?", "status": "open",
                  "exchanges": [{"id": "11"}]},
                 {"id": "2", "title": "Will the Republican Party win the Texas Senate?", "status": "open",
                  "exchanges": [{"id": "12"}]},
                 {"id": "3", "title": "Will turnout beat 2022?", "status": "open", "exchanges": [{"id": "13"}]}],
        "pagination": {"hasMore": False, "nextCursor": None}}))
    api = SigApi(SigClient("k", BASE, http=httpx.Client(base_url=BASE), sleep=lambda s: None), "midterms")
    assert cli.cmd_check(cfg(tmp_path), api) == 0
    out = capsys.readouterr().out
    assert "Races: 1 (1 senate), 2 party markets" in out and "Will turnout beat 2022?" in out


def test_report_prints_contested_share(tmp_path, capsys):
    c = cfg(tmp_path)
    store = Store(c.db_path)
    store.record_paper_check(1.0, "d", "yes", "buy", 0.57, True)
    store.record_paper_check(2.0, "d", "yes", "buy", 0.57, False)
    assert cli.cmd_report(c) == 0
    assert "Contested fills: 1 of 2 (50%)" in capsys.readouterr().out
```

- [ ] **Step 3: Run it and see it fail**

```bash
.venv/Scripts/python -m pytest tests/test_analyze.py tests/test_cli.py -v
```
Expected: FAIL at collection with `ModuleNotFoundError: No module named 'sigbot.analyze'`.

- [ ] **Step 4: Write `src/sigbot/analyze.py`**

```python
"""`sigbot analyze`: does the tournament's price follow real money, and how fast?

From the recorded quote changes, for each mapped party: a gap episode opens when the tournament's
mid and the reference mid are more than OPEN_GAP apart, and closes when they are within CLOSED_GAP.
For each episode: hours to close, and how much of the closing came from the tournament's price
moving (what pays a convergence trade) versus the reference moving (holding would not have paid).
This, not practice P&L alone, is what the live decision should rest on.
"""
from __future__ import annotations

import statistics
from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence, Tuple

Point = Tuple[float, Optional[float], Optional[float]]  # (ts, bid, ask)
OPEN_GAP = 0.03
CLOSED_GAP = 0.015


@dataclass
class Episode:
    key: str
    start: float
    gap0: float  # tournament mid − reference mid at the start
    closed_after_h: Optional[float] = None
    by_sig: Optional[float] = None  # share of the closing done by the tournament's price
    observed_h: float = 0.0


def _mid(p: Optional[Point]) -> Optional[float]:
    if p is None or p[1] is None or p[2] is None:
        return None
    return (p[1] + p[2]) / 2


def episodes(key: str, sig: Sequence[Point], ref: Sequence[Point]) -> List[Episode]:
    """Walk both step series in time order."""
    out: List[Episode] = []
    i = j = 0
    cur_sig: Optional[Point] = None
    cur_ref: Optional[Point] = None
    open_ep: Optional[Episode] = None
    sig0 = ref0 = 0.0
    while i < len(sig) or j < len(ref):
        if j >= len(ref) or (i < len(sig) and sig[i][0] <= ref[j][0]):
            cur_sig, i = sig[i], i + 1
            ts = cur_sig[0]
        else:
            cur_ref, j = ref[j], j + 1
            ts = cur_ref[0]
        s, r = _mid(cur_sig), _mid(cur_ref)
        if s is None or r is None:
            continue
        gap = s - r
        if open_ep is None:
            if abs(gap) > OPEN_GAP:
                open_ep = Episode(key, ts, gap)
                sig0, ref0 = s, r
                out.append(open_ep)
            continue
        open_ep.observed_h = (ts - open_ep.start) / 3600
        if abs(gap) <= CLOSED_GAP:
            moved_sig, moved_ref = abs(s - sig0), abs(r - ref0)
            open_ep.closed_after_h = open_ep.observed_h
            open_ep.by_sig = moved_sig / (moved_sig + moved_ref) if moved_sig + moved_ref > 0 else None
            open_ep = None
    return out


def summary(eps: List[Episode]) -> str:
    if not eps:
        return "No gap episodes recorded yet (a gap is a tournament mid more than 3 points from the reference)."
    lines = [f"{len(eps)} gap episodes across {len({e.key for e in eps})} party markets"]
    closed = [e for e in eps if e.closed_after_h is not None]
    if closed:
        lines.append(f"closed: {len(closed)} of {len(eps)}, median after {statistics.median(e.closed_after_h for e in closed):.1f} h")
    for h in (1, 6, 24):
        seen = [e for e in eps if e.observed_h >= h or (e.closed_after_h is not None and e.closed_after_h <= h)]
        if seen:
            n = sum(1 for e in seen if e.closed_after_h is not None and e.closed_after_h <= h)
            lines.append(f"closed within {h:>2} h: {n} of {len(seen)} observed that long ({n / len(seen):.0%})")
    via = [e.by_sig for e in closed if e.by_sig is not None]
    if via:
        lines.append(f"the tournament's price did {statistics.mean(via):.0%} of the closing on average "
                     f"(the rest was the reference moving towards the tournament)")
    lines.append("\nkey                 gap0    closed   by tournament")
    for e in sorted(eps, key=lambda e: e.start)[-25:]:
        c = "    -" if e.closed_after_h is None else f"{e.closed_after_h:5.1f}h"
        b = "   -" if e.by_sig is None else f"{e.by_sig:4.0%}"
        lines.append(f"{e.key:18} {e.gap0:+.3f}  {c}   {b}")
    return "\n".join(lines)


def run(store, mapping: Dict[str, list], catalog_legs: Dict[str, Dict[str, str]]) -> str:
    """mapping: race → [MapRow]; catalog_legs: race → {party: exchange_id}."""
    eps: List[Episode] = []
    for race, rows in mapping.items():
        for row in rows:
            ex = catalog_legs.get(race, {}).get(row.party)
            if not ex or not row.kalshi or row.status == "off":
                continue
            sig, ref = store.sig_series(ex), store.ref_series(row.kalshi)
            if sig and ref:
                eps += episodes(f"{race}/{row.party}", sig, ref)
    return summary(eps)
```

- [ ] **Step 5: Write `src/sigbot/cli.py`**

```python
"""`sigbot` command line.

  sigbot check        verify the API key; list races found and titles not understood
  sigbot map          find each race on Kalshi + Polymarket, save data/mapping.csv; show where they disagree
  sigbot verify-map   compare our Senate fair values with DeFi Rate's table
  sigbot run          the 24/7 loop (practice mode until live trading is added)
  sigbot report       practice results: cash, positions, realized profit by strategy, contested fills
  sigbot analyze      from the recorded quotes: how often and how fast tournament prices close gaps to real money

`check`, `map`, `report` and `analyze` share the account's read budget with a running `sigbot run`
(100 reads a minute for every key); run them sparingly while the bot is live.
"""
from __future__ import annotations

import argparse
import logging
import signal
import sys
import threading
import time
from collections import Counter, defaultdict
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import List, Optional

from . import analyze
from .catalog import Catalog, office
from .config import ConfigError, Settings, load_settings
from .engine import Engine
from .fair import fair_value, source_probs
from .ledger import Ledger
from .notify import CommandListener, Control, Telegram
from .paper import PaperExecutor
from .refs.defirate import senate_dem_chances
from .refs.kalshi import KalshiClient
from .refs.mapping import by_race, discover_kalshi, discover_poly, load_mapping, merge, save_mapping
from .refs.polymarket import PolyClient
from .sig.api import SigApi
from .sig.client import SigClient
from .store import Store


def setup_logging(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    for h in (logging.StreamHandler(sys.stdout), RotatingFileHandler(path, maxBytes=5_000_000, backupCount=5, encoding="utf-8")):
        h.setFormatter(fmt)
        root.addHandler(h)
    logging.getLogger("httpx").setLevel(logging.WARNING)


def make_api(cfg: Settings) -> SigApi:
    return SigApi(SigClient(cfg.sig_api_key, cfg.sig_base_url, cfg.read_budget, cfg.write_budget), cfg.tournament_slug)


def cmd_check(cfg: Settings, api: Optional[SigApi] = None) -> int:
    api = api or make_api(cfg)
    t = api.tournament()
    print(f"Tournament: {t.name} ({t.slug}) id={t.id} status={t.status} ends={t.end_date}")
    print(f"Your balance: {t.my_balance:,.2f} | markets: {t.market_count}")
    cat = Catalog.build(api.markets())
    counts = Counter(office(k) for k in cat.races)
    print(f"Races: {len(cat.races)} ({', '.join(f'{n} {o}' for o, n in sorted(counts.items()))}), "
          f"{len(cat.by_exchange)} party markets")
    if cat.unparsed:
        print(f"{len(cat.unparsed)} titles not understood (extend catalog.py if these are races):")
        for title in cat.unparsed[:30]:
            print(f"  - {title}")
    return 0


def cmd_map(cfg: Settings) -> int:
    api = make_api(cfg)
    cat = Catalog.build(api.markets())
    kalshi, poly = KalshiClient(), PolyClient()
    print(f"Discovering {len(cat.races)} races on Kalshi and Polymarket...")
    merged = merge(load_mapping(cfg.mapping_path), discover_kalshi(kalshi, cat.races), discover_poly(poly, cat.races))
    save_mapping(cfg.mapping_path, merged.values())
    races = by_race(merged)
    quotes = {**kalshi.quotes(r.kalshi for rs in races.values() for r in rs),
              **poly.quotes(r.poly for rs in races.values() for r in rs)}
    now, usable, flagged = time.time(), 0, []
    print(f"{'race':10} {'kalshi P(D)':>11} {'poly P(D)':>10} {'fair P(D)':>10}  kalshi ticker (D)")
    for race, rows in races.items():
        k = source_probs(rows, quotes, "kalshi", cfg)
        p = source_probs(rows, quotes, "poly", cfg)
        fv = fair_value(race, rows, quotes, now, cfg)
        fmt = lambda sp: f"{sp[0].get('D', float('nan')):.3f}" if sp else "-"
        fair_d = f"{fv.probs.get('D', float('nan')):.3f}" if fv else "-"
        ticker = next((r.kalshi for r in rows if r.party == "D"), "")
        print(f"{race:10} {fmt(k):>11} {fmt(p):>10} {fair_d:>10}  {ticker}")
        usable += fv is not None
        if k and p and fv is None:
            flagged.append(race)
    print(f"\nSaved {cfg.mapping_path}: {len(races)} races mapped, {usable} with a usable fair value, "
          f"{len(cat.races) - len(races)} not found on either site.")
    if flagged:
        print(f"Kalshi and Polymarket disagree on: {', '.join(flagged)}. Check those rows; set status=manual "
              f"after fixing a row, or status=off to ignore it.")
    return 0


def cmd_verify(cfg: Settings) -> int:
    races = by_race(load_mapping(cfg.mapping_path))
    kalshi, poly = KalshiClient(), PolyClient()
    quotes = {**kalshi.quotes(r.kalshi for rs in races.values() for r in rs),
              **poly.quotes(r.poly for rs in races.values() for r in rs)}
    theirs = senate_dem_chances()
    now, bad = time.time(), 0
    for race, p_theirs in sorted(theirs.items()):
        fv = fair_value(race, races.get(race, []), quotes, now, cfg)
        ours = fv.probs.get("D") if fv else None
        mark = ""
        if ours is not None and abs(ours - p_theirs) > 0.05:
            mark, bad = "  <-- check mapping", bad + 1
        print(f"{race:6} DeFi Rate {p_theirs:.3f}  ours {'-' if ours is None else f'{ours:.3f}'}{mark}")
    print(f"\n{bad} Senate races differ by more than 5 points. (Data: DeFi Rate, defirate.com)")
    return 1 if bad else 0


def cmd_run(cfg: Settings) -> int:
    if cfg.live:
        print("Live trading is not built yet: set STAGE=paper.")
        return 2
    setup_logging(cfg.log_path)
    api = make_api(cfg)
    catalog = Catalog.build(api.markets())
    store = Store(cfg.db_path)
    ledger = Ledger(store, "paper", cfg.paper_start_cash)
    telegram, control = Telegram(cfg.telegram_token, cfg.telegram_chat_id), Control()
    engine = Engine(cfg, api, catalog, by_race(load_mapping(cfg.mapping_path)), KalshiClient(), PolyClient(),
                    store, ledger, PaperExecutor(ledger), telegram, control)
    CommandListener(telegram, control, engine.status_text).start()
    stop = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    try:
        engine.run(stop)
    except KeyboardInterrupt:
        stop.set()
    return 0


def cmd_report(cfg: Settings) -> int:
    store = Store(cfg.db_path)  # read only: no Ledger here, its constructor would seed the cash row
    cash = store.get_cash("paper")
    holdings = store.load_holdings("paper")
    replay = Ledger(Store(":memory:"), "paper", cfg.paper_start_cash)
    realized, counts = defaultdict(float), Counter()
    for f in store.fills("paper"):
        realized[f.strategy] += replay.apply(f)
        counts[f.reason] += 1
    eq = store.latest_equity("paper")
    print(f"Practice cash {cfg.paper_start_cash if cash is None else cash:,.0f} | at work "
          f"{sum(h.cost for h in holdings):,.0f}" + (f" | last equity {eq[2]:,.0f}" if eq else ""))
    print("Realized profit: " + (", ".join(f"{s} {v:+,.0f}" for s, v in sorted(realized.items())) or "none yet"))
    print("Fills: " + (", ".join(f"{r} {n}" for r, n in sorted(counts.items())) or "none yet"))
    contested, checked = store.paper_checks()
    if checked:
        print(f"Contested fills: {contested} of {checked} ({contested / checked:.0%}) were no longer available one "
              f"cycle later; practice profit on those is optimistic")
    for h in sorted(holdings, key=lambda h: h.key):
        print(f"  {h.strategy:4} {h.race:10} ex {h.exchange_id:>6} {h.side.upper():3} {h.qty:>8.0f} @ {h.avg:.3f}"
              f"{' (half taken)' if h.half_taken else ''}")
    return 0


def cmd_analyze(cfg: Settings) -> int:
    store = Store(cfg.db_path)
    mapping = by_race(load_mapping(cfg.mapping_path))
    catalog = Catalog.build(make_api(cfg).markets())
    legs = {race: {l.party: l.exchange_id for l in r.legs} for race, r in catalog.races.items()}
    print(analyze.run(store, mapping, legs))
    return 0


COMMANDS = {"check": cmd_check, "map": cmd_map, "verify-map": cmd_verify, "run": cmd_run, "report": cmd_report,
            "analyze": cmd_analyze}


def main(argv: Optional[List[str]] = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")  # Windows consoles cannot print every character
    parser = argparse.ArgumentParser(prog="sigbot", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=sorted(COMMANDS))
    args = parser.parse_args(argv)
    try:
        cfg = load_settings()
    except ConfigError as e:
        print(f"Config error: {e}")
        return 2
    return COMMANDS[args.command](cfg)


if __name__ == "__main__":
    sys.exit(main())
```

- [ ] **Step 6: Run the tests and see them pass**

```bash
.venv/Scripts/python -m pytest tests/test_analyze.py tests/test_cli.py -v
.venv/Scripts/python -m pytest -q
```
Expected: 7 passed in the task's file(s); the whole suite passes.

- [ ] **Step 7: Commit**

```bash
git add src/sigbot/analyze.py src/sigbot/cli.py tests/test_analyze.py tests/test_cli.py
git commit -m "feat: sigbot check / map / verify-map / run / report / analyze"
```

### Task 15: Deploy, runbook, and start practice mode

**Files:**
- Create: `deploy/sigbot.service`, `deploy/install.sh`, `README.md`

**Interfaces:**
- Consumes: the `sigbot` console script (Task 14)
- Produces: a systemd service `sigbot` running `/opt/sigbot/.venv/bin/sigbot run` as user `sigbot`, sandboxed
  (read-only system, writes only under `/opt/sigbot/data`), restarted automatically; `/opt/sigbot/.env` and
  `/opt/sigbot/data/` (database, mapping, KILL file) are never overwritten by updates

- [ ] **Step 1: Write `deploy/sigbot.service`**

```ini
[Unit]
Description=sigbot - Susquehanna Predictions Cup trader
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=sigbot
WorkingDirectory=/opt/sigbot
ExecStart=/opt/sigbot/.venv/bin/sigbot run
Restart=always
RestartSec=30
Environment=PYTHONUNBUFFERED=1
# The process holds an API key: no new privileges, read-only system, writes only under data/
NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=strict
ProtectHome=true
ReadWritePaths=/opt/sigbot/data

[Install]
WantedBy=multi-user.target
```

- [ ] **Step 2: Write `deploy/install.sh`**

```bash
#!/usr/bin/env bash
# Install or update sigbot on a fresh Ubuntu 24.04 server. Run as root from the unpacked folder:
#   tar xzf sigbot.tgz -C /root/sigbot-src && cd /root/sigbot-src && bash deploy/install.sh
set -euo pipefail

apt-get update -q
apt-get install -y -q python3-venv rsync
timedatectl set-timezone UTC

id sigbot >/dev/null 2>&1 || useradd --system --home-dir /opt/sigbot --shell /usr/sbin/nologin sigbot
mkdir -p /opt/sigbot/data
# Copy the code; never overwrite the server's .env or data/ (database, mapping, KILL file).
rsync -a --delete --exclude .env --exclude data --exclude .venv --exclude .git ./ /opt/sigbot/
python3 -m venv /opt/sigbot/.venv
/opt/sigbot/.venv/bin/pip install -q --upgrade pip
/opt/sigbot/.venv/bin/pip install -q /opt/sigbot
chown -R sigbot:sigbot /opt/sigbot
if [ -f /opt/sigbot/.env ]; then chmod 600 /opt/sigbot/.env; fi

cp deploy/sigbot.service /etc/systemd/system/sigbot.service
systemctl daemon-reload
systemctl enable sigbot
if [ -f /opt/sigbot/.env ] && [ -f /opt/sigbot/data/mapping.csv ]; then
  systemctl restart sigbot
  echo "sigbot (re)started. Logs: journalctl -u sigbot -f"
else
  echo "Installed. Next: create /opt/sigbot/.env, run 'sudo -u sigbot /opt/sigbot/.venv/bin/sigbot map'"
  echo "from /opt/sigbot, then: systemctl start sigbot"
fi
```

- [ ] **Step 3: Write `README.md`**

````markdown
# sigbot

Automated trader for the **Susquehanna Predictions Cup – Midterm Elections** (Oct 1 – Nov 4, 2026, 12:00 ET),
using the official Super Market API. Goal: a steady top-percentile finish with a clean trading record.

It runs two strategies, both of which only take orders already on the book:

- **Baskets (risk-free):** when a race's party markets have YES bids adding up to more than 1, buy NO on every
  party. One of them must lose, so the basket pays at least `k − 1` per set. Sell it early once that locks in a profit.
- **Fair value (short holds):** fair value = Kalshi + Polymarket prices (real money), blended. Buy when the
  tournament's price is more than ~2–4 points cheaper than fair; take half at half-way, the rest near fair; stop out
  if the fair value moves against the position.

This version runs in **practice mode** (`STAGE=paper`): it reads real prices and books, fills its own orders on paper
against the real order book, and reports, but never sends an order. Live trading comes next.

## Run it on your PC (to try it)

```bash
python -m venv .venv
.venv/Scripts/python -m pip install -e ".[dev]"      # Linux/macOS: .venv/bin/python
cp .env.example .env                                 # then fill in SIG_API_KEY and TOURNAMENT_SLUG
.venv/Scripts/sigbot check        # key works? races found? titles not understood?
.venv/Scripts/sigbot map          # match races to Kalshi + Polymarket -> data/mapping.csv
.venv/Scripts/sigbot verify-map   # cross-check Senate fair values against DeFi Rate
.venv/Scripts/sigbot run          # practice loop (Ctrl+C to stop)
.venv/Scripts/sigbot report       # practice results, incl. the share of fills that were "contested"
.venv/Scripts/sigbot analyze      # how often/fast tournament prices closed gaps to real money
.venv/Scripts/python -m pytest    # tests
```

`check`, `map`, `report` and `analyze` share the account's API budget (100 reads a minute across all keys)
with a running bot: a 429 costs the bot a full minute, so run them sparingly while it is live.

The API returns 403 until the account has a confirmed email, has accepted the current Terms, and has a
complete Predictions Cup registration (state/territory). `sigbot check` tells you which one is missing.

## Run it 24/7 on a server

1. Rent a small Ubuntu 24.04 server (1 vCPU / 1–2 GB is plenty), in or near the country you live in.
2. On your PC, pack the code: `tar czf sigbot.tgz --exclude=.venv --exclude=data --exclude=.env .`
3. Copy and install:
   ```bash
   scp sigbot.tgz root@SERVER:/root/
   ssh root@SERVER
   mkdir -p /root/sigbot-src && tar xzf /root/sigbot.tgz -C /root/sigbot-src && cd /root/sigbot-src
   bash deploy/install.sh
   ```
4. Create the settings file on the server (`nano /opt/sigbot/.env`, same content as your local `.env`), then
   `chown sigbot:sigbot /opt/sigbot/.env && chmod 600 /opt/sigbot/.env`.
5. Build the mapping and start:
   ```bash
   cd /opt/sigbot && sudo -u sigbot .venv/bin/sigbot check && sudo -u sigbot .venv/bin/sigbot map
   systemctl start sigbot && journalctl -u sigbot -f
   ```
6. Updating later: repeat steps 2–3. Your `.env` and `data/` (database, mapping, KILL file) are never overwritten.

## Telegram (alerts + remote control)

1. In Telegram, message **@BotFather**, send `/newbot`, follow the prompts, copy the token into `TELEGRAM_TOKEN`.
2. Send any message to your new bot, then open `https://api.telegram.org/bot<TOKEN>/getUpdates` in a browser and copy
   `"chat":{"id": ...}` into `TELEGRAM_CHAT_ID`.
3. Restart the bot. Commands: `/status`, `/pause` (no new entries, exits go on), `/resume`, `/stop`.
   Only your chat id is obeyed.

## Emergency stop

- Telegram `/stop`, or on the server `touch /opt/sigbot/data/KILL` (no new entries while the file exists), or
  `systemctl stop sigbot`.

## Data credits

Senate cross-check data: [DeFi Rate](https://defirate.com/odds/2026-midterms/). Reference prices: Kalshi and
Polymarket public market data.
````

- [ ] **Step 4: Run the whole suite and commit**

```bash
.venv/Scripts/python -m pytest -q
git add deploy/sigbot.service deploy/install.sh README.md
git commit -m "docs: runbook and server install for 24/7 practice mode"
```
Expected: 154 passed.

- [ ] **Step 5 (Owner): Create a read-only API key and the local `.env`**

On the tournament site: confirm your email, accept the current Terms, and complete the Predictions Cup registration
(state/territory) first — the API answers 403 until all three are done. Then **My Profile → API Keys → Create New
API Key**, scope `read` only, validity 90 days. Copy it once. Run `copy .env.example .env` (Windows) or
`cp .env.example .env`, then fill `SIG_API_KEY` and `TOURNAMENT_SLUG` in `.env` yourself. Don't paste the key into
chat.

- [ ] **Step 6: Check the key and the titles**

```bash
.venv/Scripts/sigbot check
```
Expected: the tournament name, your balance, `Races: N (...)`. If it prints titles it does not understand and they
are races:
1. Add each real title as a new case in the `test_parse_title` parametrize list in `tests/test_catalog.py`.
2. Run `.venv/Scripts/python -m pytest tests/test_catalog.py -v` and see it fail.
3. Widen `_TITLE`, `_HOUSE`, `_DISTRICT`, `_AT_LARGE` or `_STATEWIDE` in `src/sigbot/catalog.py` until it passes.
4. Rerun the suite and commit: `fix: parse <pattern> titles`.

- [ ] **Step 7: Build and check the mapping**

```bash
.venv/Scripts/sigbot map
.venv/Scripts/sigbot verify-map
```
Expected:
- `map` prints one row per race with the Kalshi ticker it chose (every ticker must carry `-26` or `-2026`) and saves
  `data/mapping.csv`. Races in the tournament with real-money markets should mostly show a fair value.
- `verify-map` prints `0 Senate races differ by more than 5 points` (DeFi Rate data can be a few hours old, so a
  1–3 point gap is normal).
- For any race flagged as a disagreement, open `data/mapping.csv` and fix the ticker or token. Set `status=manual`
  to keep your fix, or `status=off` to drop that source.

- [ ] **Step 8: Practice run on the PC for 10 minutes**

```bash
.venv/Scripts/sigbot run
```
Let it run for 10 minutes, then press Ctrl+C.
```bash
.venv/Scripts/sigbot report
```
Expected: log lines every ~15 s and no tracebacks. If the log warns `up to N reads/min planned vs READ_BUDGET`, set
`SIG_POLL_S` higher in `.env` (for example 20). `report` prints practice cash, any practice fills, the share of
fills that were contested, and the positions held.

- [ ] **Step 9 (Owner): Telegram bot**

Follow README → Telegram: create a bot with @BotFather and put `TELEGRAM_TOKEN` and `TELEGRAM_CHAT_ID` in `.env`.
Rerun `sigbot run` for a minute. Expected: the message "sigbot started", and `/status` answers.

- [ ] **Step 10 (Owner): Rent the server**

Ubuntu 24.04, smallest plan (1 vCPU, 1–2 GB), located in or near your country of residence. Add your SSH key while
creating it.

- [ ] **Step 11: Deploy**

Follow README → "Run it 24/7 on a server", steps 2–5. Then check:
```bash
systemctl status sigbot --no-pager
journalctl -u sigbot -n 50 --no-pager
```
Expected: `active (running)`, cycles in the log, "sigbot started" in Telegram. Reboot the server once
(`reboot`) and confirm the bot comes back by itself.

- [ ] **Step 12: Done criteria (leave it running at least 2 days)**

- `/status` shows recent cycles and fair values for most mapped races.
- No `cycle-error`, `ref-error` or `fair-outage` alerts beyond occasional network blips.
- `sudo -u sigbot /opt/sigbot/.venv/bin/sigbot report` (run from `/opt/sigbot`): practice P&L above zero **on
  uncontested fills** (if more than a third of fills are contested, the paper profit is not real — say so before
  Plan 2).
- `sudo -u sigbot /opt/sigbot/.venv/bin/sigbot analyze`: gap episodes are being recorded, and the share closed by the
  tournament's price moving (not the reference moving) is known. This number is the main input to the Plan 2
  go/no-go.
- `sqlite3 /opt/sigbot/data/sigbot.db "select count(*) from sig_quotes"` keeps growing.

---

## What comes next (separate plans, written once this one has run)

- **Plan 2: Live trading (target Oct 13–18).**
  - `live.py` executor: single orders and atomic multi-leg baskets with `expirationDate` (15 s), idempotency keys,
    and repairing uneven baskets (buy the missing legs at up to break-even + 0.02 within 2 minutes, else sell the
    excess and alert). Multi-leg atomicity is placement-only: legs fill independently.
  - Engine semantics the executor must honour (from the API docs): a buy on an exchange where resting buys already
    commit the balance returns `orderId: null` (a no-op, not an error); a `sell` larger than the holding is converted
    by the engine into its complement `buy`, so trust the response's canonical `action`/`side`/`price` and reconcile
    before every sell; a balance drop shrinks or cancels resting buys; `GET .../portfolio/positions` returns 409 while
    a holding has no valuation.
  - Reconcile with `GET /tournaments/{slug}/portfolio/positions` and `.../settlements` every 60 s; on a mismatch,
    pause and alert. Cash from `myBalance`; cancel-all at start-up and on `/stop`.
  - Stages `live10` → `live40` → `live80`, each gated on: clean days, uncontested practice P&L ≥ 0, and `sigbot
    analyze` showing gaps that close by the tournament's price moving.
  - Go/no-go check: replay tournament 1-hour candles (`GET /exchanges/{id}/price-history`) against Kalshi
    candlesticks since Oct 1.
  - Prototype the realtime WebSocket client (`POST /realtime/token`, supabase private channels) during the practice
    days — Plan 3 depends on it and nobody has tested it against the live feed.
- **Plan 3: Election night (target Oct 19–28).** The spec's §3.3: the realtime feed for books and trades (REST
  polling cannot fit the read budget at 3-second cadence), the ET schedule (DST ends Nov 1: 12:00 ET Nov 4 is
  17:00 UTC), flattening unconverged positions by 16:00 ET Nov 3, sniping at real money ≥ 0.97 on both sources
  with a 4%-per-race cap, `/called`, capital recycling, and shutdown at 11:55 ET Nov 4. Includes a rehearsal on
  recorded data and a free Kalshi API key for a documented rate limit.
