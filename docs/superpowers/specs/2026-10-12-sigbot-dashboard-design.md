# sigbot dashboard: design spec (Plan 2c)

Date: 2026-10-12 · Status: for review · Parent spec: `2026-10-09-sigbot-design.md` · Plans: `docs/superpowers/plans/`

## 1. Goal and success criteria

A private web page, opened on the owner's PC, that shows what the bot is doing and how it is doing, kept up to
date while it is open. The owner uses it mostly to **check in** a few times a day (is it running, is it making
money, what does it hold, what did it just do) and to **study results** (which strategy pays, trade by trade, day by
day). Watching election night second by second is secondary; Plan 3 may extend the page for it.

Success means:
- One page answers "is it running and healthy, how much has it made or lost, what does it hold, what did it do
  recently" within seconds of opening it.
- A trade the bot records appears on the open page within about 2 seconds, without reloading.
- Every profit figure equals what `sigbot report` and `sigbot gate` print, because it is computed by the same code.
- It can never change, slow or stop the trader, never uses the tournament API budget, and is reachable only through
  the owner's SSH tunnel.
- Ready before the live10 gate opens (2026-10-14 20:40 UTC), without delaying Plan 3.

What the owner said: a dashboard for the bot's trades; mostly for checking in (A) and studying results (B); PC only;
option 1 (a dashboard built for sigbot); the page should update live. Assumptions the owner accepted: view only (no
controls: `/pause` and `/stop` stay in Telegram), practice and live records shown apart, race codes rather than
full market titles.

## 2. The page

A bar across the top shows the bot's state, the stage, the feed's state, a **Live / Practice** switch (it opens on
live once a live equity snapshot exists, on practice before) and the time of the last update. Below it, three tabs.

**Overview** (checking in):
- Tiles: account value and its change since the start (practice: against `PAPER_START_CASH`; live: against the first
  live snapshot); today's change against the 00:00 UTC baseline, marked at the mid as the loss stop marks it, with
where the 3% loss stop sits; money at work
  against the stage cap; cash against the 20,000 floor; the latest Smart Score and rank (it is saved once a day).
- Account value over time: the 5-minute snapshots plus the current value, with 1 day / 7 days / all.
- Open positions: race, strategy, side, quantity, average price paid, current exit price, profit or loss so far, how
  long held. Baskets are one row per race with their locked profit, as `sigbot report` counts it.
- The latest trades (10): time, race, why (entry, exit, stop, time limit, repair, settlement), the trade, quantity,
  price, fair value at the time, and the profit a closing trade realized.
- Profit by strategy (baskets, fair value), and how fair-value trades ended.
- Health: errors and warnings in the last 24 hours with the latest few, orders resting on the book (live), pause /
  stop / KILL flags, and the next stage's gate checks.

**Trades** (studying): every trade of the selected mode, newest first, filterable by race, strategy, reason and
date; closing trades show their realized profit; practice trades checked "contested" are marked (their practice
profit is optimistic).

**Results** (studying):
- Realized profit per UTC day, per strategy (bar chart).
- Profit per strategy; realized round trips and locked basket profit, each split uncontested / contested in
  practice, as `sigbot report` prints them.
- Fair-value round trips (a position from opening to fully closed): how they ended (target, stop, time limit,
  settlement), win rate, average win and average loss.
- Baskets held, with sets and locked profit.
- Practice only: the share of contested fills.

Status rules: **running** when the bot's last cycle was under 60 s ago (4 cycles); **late** from 60 s to 5 min;
**stopped** beyond 5 min or with no cycle recorded. The feed is **recording** when its last record is under 10 min
old (the same cut as `feed-report`), **silent** beyond that, **not installed** when its database does not exist.

Charts follow the dataviz method: the account value is a single 2 px line with no legend (its title names it), a
dashed line at the starting value, and a hover crosshair with a tooltip; profit per day is bars by strategy (two
fixed categorical colours checked with the palette validator for light and dark, a legend, hover tooltips, losses
below the zero line); headline numbers are tiles, not charts. Every chart has a table with the same numbers. The
page follows the PC's light or dark setting.

## 3. Live updates

While the page is open it asks the dashboard every 2 seconds for the databases' change counters (SQLite's
`PRAGMA data_version` on the bot's and the feed's databases), with the server's clock. When a counter moves, the
page fetches the open tab's data again. Views are recomputed only when the bot's database changed (at most once per
change, shared by every request), so an unchanged poll costs one PRAGMA each; the feed's line is one small query
per request, since the feed's database changes every second. Ages ("last cycle 9 s ago") count up
in the page between polls, measured against the server's clock so a wrong PC clock does not matter. If a poll fails,
a banner says the dashboard cannot be reached (is the SSH tunnel open?) and the numbers shown are marked as old.

Freshness is the bot's: practice trades are recorded as they are simulated; live fills when the bot learns of them
(within one 15-second cycle); prices of held positions are the last ones the bot recorded (every cycle). The account
value tile and the open positions are recomputed from cash, holdings and those prices on every update, not taken
from the 5-minute snapshot. Plan 3 may switch held positions to the feed's prices.

## 4. Architecture

```
data/sigbot.db (bot, WAL) ──read only──┐
data/feed.db (feed, WAL) ──read only───┼─► dash/views.py (pure: stores + settings + now → dicts)
report.py, ledger.py, gate.py ─────────┘        │
                                    dash/server.py (127.0.0.1:DASH_PORT, GET only) ─► dash/static (page, JS, CSS)
                                                    ▲ SSH tunnel from the owner's PC
```

| Unit | Job |
|---|---|
| `store.py` | `Store.read_only(path)`: opens an existing database with SQLite's read-only mode (`file:…?mode=ro`); never creates the file or its tables; `data_version()`. Verified: SQLite refuses writes on such a connection, and its `data_version` moves when the bot commits. |
| `engine.py` (the one bot change) | At the end of each cycle, the kv `status:<mode>` = `{ts, stage, loss_stopped}`. A failure to write it is logged as a warning and never stops or fails the cycle. |
| `dash/views.py` | Overview, trades, results and status as plain dicts. Profit comes from `report.practice_results`, `report.live_results`, `report.live_pnl` and a `Ledger` replay on an in-memory store (as `report.py` does); the account value is cash plus `ledger.value_of` of the bot's holdings and (live) the owner's positions saved by reconciliation, at the last recorded prices: the bot's own equity formula. Gate checks come from `gate.check`, except the live40 gap study, which needs the market list from the API: its line reads "run `sigbot gate`". |
| `dash/server.py` | Python's `ThreadingHTTPServer`, bound to 127.0.0.1 only; routes `/`, `/static/*`, `/api/version`, `/api/overview`, `/api/trades`, `/api/results` (each with `mode=live|paper`); one lock around database access; views cached per change counter. |
| `dash/static/` | `index.html`, `app.js`, `app.css`: plain JavaScript, charts drawn as SVG by `app.js`, nothing loaded from other sites. Shipped as package data. |
| `cli.py`, `config.py` | `sigbot dash`; `DASH_PORT` (default 8080, 1024–65535) checked by `check_dash` when `sigbot dash` starts and never for the trader, as with the feed. |
| `deploy/` | `sigbot-dash.service`; `install.sh` installs and restarts it with the other two units; README and `.env.example`. |

No new dependency. It runs on the server's Python 3.12 and the PC's 3.14.

## 5. Security and isolation

- Listens on 127.0.0.1 only: nothing on the server is open to the internet. The owner opens it with
  `ssh -N -L 8080:127.0.0.1:8080 root@<server IP>` and `http://localhost:8080`.
- Answers only requests whose Host is `localhost`, `127.0.0.1` or `[::1]` (any port), so a web page in the owner's
  browser cannot read it by DNS rebinding; GET only; headers `Content-Security-Policy: default-src 'self';
  frame-ancestors 'none'`, `X-Content-Type-Options: nosniff`, `Cache-Control: no-store`, `Referrer-Policy:
  no-referrer`.
- No secret in any response: settings are never sent whole, only named values (stage, caps, floor, loss limit, start
  cash). Errors are reported by their kind, never their text.
- Never builds an API client, so it cannot use the tournament budget. It loads `.env` like `sigbot report` does.
- systemd: `User=sigbot`, `MemoryMax=150M`, `CPUQuota=25%`, `IPAddressDeny=any` with `IPAddressAllow=localhost`
  (it cannot reach the internet even by mistake), and the same sandboxing as the other units.

## 6. Error handling

- The bot's database does not exist yet: the page says so; the server keeps running and checks again.
- A database is busy or unreadable: the request waits at most 1 s, then answers 503; the page keeps the last numbers
  and marks them old.
- A view fails: 500 with the error's kind; the page shows that section as unavailable; the rest keeps working.
- A bad `DASH_PORT`: exit 2, which systemd does not restart (as with the feed). The port in use: exit 1 with a
  clear message; systemd retries in 30 s.

## 7. Testing

- Views on temporary stores with known fills: overview profit equals `practice_results` / `live_pnl`; the account
  value equals cash plus `value_of`; per-trade profit sums to the realized total; round-trip outcomes and win rate;
  UTC day buckets; the gate panel without the gap study; the status and feed states at their boundaries.
- `Store.read_only`: refuses writes; a missing file raises and is not created; `data_version` moves after another
  connection commits.
- The engine's status write: written every cycle; a failing write neither raises nor stops the cycle.
- The server over real HTTP on a free port: the page and its headers; JSON routes; a foreign Host gets 403, POST 405,
  unknown paths 404; the change counter moves after a write; the database file is byte-identical after every route
  is served; every route with network access patched to fail.
- Deploy: the unit's sandbox and network lines; `install.sh` handles three units.
- A visual check before review: `sigbot dash` on a demo database, viewed in a browser in light and dark.

## 8. Not doing (and why)

Phone access (Telegram covers it), logins (the tunnel is the lock), buttons that act on the bot (Telegram does that
with its own checks), full market titles (needs the API or a new table), second-by-second prices (Plan 3), a Smart
Score history chart (one value a day; the tile is enough).
