# sigbot: design spec

Date: 2026-10-09 (revised after review the same day) · Status: for review · Plans: `docs/superpowers/plans/`

## 1. Goal and success criteria

A bot that trades the Susquehanna Predictions Cup (Midterm Elections) 24/7 for **goal B**: a solid top-percentile
finish and a clean trading record. The record matters as much as the rank: the platform scores traders with a
"Smart Score" built from profit, ROI, win rate and Sharpe-scaled volatility, with an "elite" cut-off.

Success means:
- Profit every week; new entries pause for the day once equity is 3% below its 00:00 UTC baseline.
- Final balance in the top 1–5% of ranked players (checked against the live leaderboard).
- No rule problems: one account, no inside information, API limits respected.
- Running through election night (Nov 3 evening → Nov 4 noon ET) without a gap, and without carrying unconverged
  directional positions into it (§3.3).

Not the goal: maximising the chance of first place. That needs concentrated bets on one national outcome, which
contradicts goal B.

## 2. Facts the design rests on (verified 2026-10-09)

**Tournament.** Oct 1 – Nov 4, 2026, 12:00 ET (17:00 UTC; US daylight time ends Nov 1). 100,000 SUSQies to start.
Final rank is the balance after every market settles; at least one trade is needed to be ranked. Bots and the API
are explicitly allowed; one account per person; no trading on non-public information; the sponsor may update
rules, outcomes or resolutions at any time. Prizes go to the top 3 only.

**Markets.** Each race is one YES/NO market per party ("Will the Democratic Party win the PA-07 House race?").
Prices run 0–1 on a 0.005 tick (0.005–0.995). Tournaments are peer-to-peer order books seeded with a designated
market maker's quotes; the maker's ladders can also take resting user orders. Order books are YES-normalized: buying
NO at q is selling YES at 1 − q. Holding YES and NO in the same market nets out and pays 1 at once.

**API** (`https://www.thesuper.market/api/v1`; the OpenAPI spec is served from `sig.thesuper.market`; `sigbot check`
confirms which host answers).
- Budget: 100 reads + 30 writes per minute per account, shared by all keys and by any command-line use.
- Bulk top-of-book: `GET /exchanges/prices` takes up to 100 ids per read. Books: `GET /exchanges/{id}/orderbook`.
- Orders: single, batch (≤ 50, one write), atomic-placement multi-leg (≤ 10; legs fill independently). An
  idempotency key is required on every order. Optional `expirationDate`. Resting buys don't reserve cash; a buy that
  cannot afford one share is rejected; a sell beyond the holding is converted to its complement buy; a balance drop
  shrinks resting buys. `tournamentId` goes on every call. The built-in relationship/arbitrage endpoints are empty for
  this tournament.
- Realtime: `POST /realtime/token` (one write) returns a 3-hour token plus the server URL and anon key for Supabase
  private channels; `tournament:{id}:markets` pushes, in one-second batches, the full versioned book (`asOf`) of
  every exchange that changed, and open connections do not count against the read budget. The feed has no replay:
  per-market revisions reveal gaps, and REST reconciliation is required after every gap or reconnect and
  periodically. Plan 2b records it (`sigbot feed`, `data/feed.db`).
- Leaderboard ROI is period profit ÷ traded volume (bid + ask notional, so a round trip counts twice). Win rate
  counts resolved markets only. The Smart Score is time-decayed and the elite cut has minimum trade-count and stake
  thresholds; its component weights are not exposed, but `GET /tournaments/{slug}/me/smart-score` returns the
  account's own score, rank and elite flag.

**Real-money reference prices** (free, no account; checked on 14 sample races, all matched on both sites).
- Kalshi `api.elections.kalshi.com/trade-api/v2`. Series are SENATE{ST} (+S for specials), GOVPARTY{ST},
  HOUSE{ST}{N} and CONTROLH/CONTROLS, plus KX variants; a series holds every cycle (CONTROLS-2026 and CONTROLS-2028),
  so discovery keeps only events whose ticker carries `-26`/`-2026`. Tickers end in -D/-R. Batch quotes via
  `GET /markets?tickers=`. Hourly history via `/series/{s}/markets/{t}/candlesticks`. Unauthenticated rate limits are
  undocumented; a free key gives a documented budget (Plan 3).
- Polymarket: Gamma `GET /events?tag_slug=midterms` for discovery; CLOB `POST /books` for batch books (500 requests
  per 10 s).
- DeFi Rate CSVs (`defirate.com/odds/2026-midterms/data/…`) are a Senate cross-check only: licensed for reuse with
  credit, served from a one-hour cache, read only by the manual `verify-map` command (their robots.txt disallows
  `/api/`, not this path).

**Observed prices.** On headline markets the platform tracks real money within about 1–4 points (Senate control,
House control, Texas Senate). How fast the market maker re-quotes after a Kalshi move is unknown and is the central
question practice mode must answer (§8).

**Reference bot** (github.com/benjamingao93/SIG-prediction-bot). No license, so ideas are reused, not code: NO
baskets, Kalshi-based fair value with an uncertainty bar, short holds, a net-direction cap, model/execution
separation, staged rollout with a kill file. Its basket book-walk has a bug (when one leg's ladder runs out it
returns before setting the other legs' limits, leaving them stale or 0 — a one-sided fill); ours is fixed and
regression-tested.

**Scale.** With per-party binaries for 35–37 Senate, 36 governor and 435 House races plus two chambers, the
tournament can hold ~1,000 exchanges: 10–11 bulk price reads per cycle.

## 3. Strategy

Every strategy only takes liquidity already on the book: practice-mode fills are then an honest simulation of the
order itself (resting quotes would need guessed fill rates), and every trade is deliberate. See §3.4 for the
resting-quote question.

### 3.1 Baskets (risk-free)
- **Entry:** for a race with k ≥ 2 legs, Σ YES bids − 1 > `ARB_MIN_PROFIT` (0.005). Walk all legs' NO ladders
  together, using `ARB_DEPTH_FRAC` (½) of each level, up to `ARB_MAX_SETS` (2,000), while each set still clears the
  bar. NO on every leg pays k − 1 whoever wins (an unlisted winner pays all k).
- **Exit:** always sell when Σ(1 − YES ask) ≥ k − 1 + 0.005 (beats holding to settlement: riskless extra profit).
  Otherwise baskets are **held to settlement**: an early sale doubles the traded volume for a fraction of the locked
  profit, which hurts ROI, and the losing leg still counts as a resolved loss whether sold or settled. The one
  exception: when baskets use ≥ 80% of their cap and a sale returns at least half of the locked profit, free the
  capital. A basket that is still a buy (bids above the bar) is never sold early: selling and re-buying only loses
  the spread.
- **Live only (Plan 2):** one multi-leg order with a 15-second expiry; uneven fills are repaired within 2 minutes at
  up to break-even + 0.02, otherwise the excess is sold and an alert sent. A repair buy completes a basket already
  held, so the risk limits treat it as an exit.
- **Amended 2026-10-15 (Plan 2d):** baskets may use `ARB_CAP_FRAC` 0.60 of the deploy cap (was 0.30, full after one
  day of practice). Before reading a candidate's books the engine asks the risk limits for room
  (`RiskManager.room`): two baskets at their race cap had taken every book read for days.
- **Amended 2026-10-20 (Plan 2e):** baskets get the deploy cap the favourites' cap leaves (`Settings.arb_cap`;
  `ARB_CAP_FRAC` is now 1.0, only a ceiling): 24,000 at 40,000, 6,000 in live10, 64,000 in live80.

### 3.2 Fair value (short holds)
> **Amended 2026-10-15 (Plan 2d): off by default** (`STRATEGIES=arb,fav`). The practice review found that the gaps
> this strategy trades are a steady favourite–longshot bias (favourites ~3.5 points under the reference, long shots
> ~4.5 over) that does not close in days: all 16 stops lost, and the 33 entries' gaps widened from 3.9 to 4.8 points.
> §3.5 replaces it. The code stays for election night (§3.3), when real news reaches the tournament too.
>
> **Removed 2026-10-21** (owner's call): the strategy's code, its settings (`CONV_*`) and its gap-study tools
> (`sigbot analyze`, `sigbot history`) are deleted; `STRATEGIES` takes only `arb` and `fav`. The positions it still
> held are kept to settlement; its past results still show in `sigbot report` and the dashboard. §3.3's
> "fair-value positions" are now the favourites (§3.5), and its sniping rule is a favourite entry with a stricter bar.
- **Fair value per race** from Kalshi and Polymarket:
  - Take each party's mid. The tournament's "Will party X win" market pays on the unconditional probability, so mids
    are never scaled up when they sum to less than 1 (the remainder is an unlisted candidate); they are scaled down
    only when they sum to more than 1. A source is used only if every party's quote is usable: spread ≤ 0.04,
    enough depth (Kalshi open interest ≥ 2,000; Polymarket ≥ 500 shares at the top), fresh (≤ 120 s), and the
    unlisted remainder ≤ 5%. A long shot with no bid and an ask ≤ 0.05 counts as ask/2.
  - Blend the sources in log-odds, weighted by 1/spread², with no source above 70% of the weight.
  - Uncertainty = the widest half-spread + half the disagreement between sources (+0.01 with only one source).
  - Sources more than 8 points apart → no fair value (usually a mapping mistake).
- **Entry:** fair − price > `CONV_MIN_EDGE` (0.02) + uncertainty. One position per race, best return beyond the
  bar first. Size = ¼ Kelly on the stage's deploy cap, halved when only one source backs the fair value, limited to
  half of each book level within the bar. The fair value at entry is stored with the position. An entry is skipped
  when the side's exit price is already within one tick of its own price stop, and a race gets no new fair-value
  entry for `CONV_STOP_COOLDOWN_H` (12 h) after a stop.
- **Exits** (stops are anchored to the fair value at entry, so a position bought 3 points under fair does not need
  a 6-point move to stop out):
  - Price stop, needs no reference data: the tournament's own bid, confirmed by the last trade, is 0.05 below the
    anchor → sell everything. The last trade carries no time, so an old one cannot veto the stop: a bid that stays
    below for `CONV_STOP_CONFIRM_S` (2 minutes) confirms it on its own.
  - Fair stop: the fair value fell 0.03 below the anchor → sell everything.
  - Take profit: sell everything once the bid is within 0.005 of fair, at a profit.
  - Time stop: after 72 hours, sell everything once the bid is within the uncertainty of fair, profit or not — a
    gap that has not closed in three days is a bet, not a convergence trade.
  - Take half once the bid has closed half the gap from entry to fair (the flag is set only when the whole half
    fills).
  - With no fresh fair value only the price stop acts; after 30 minutes without any fair value an alert fires.

### 3.3 Election night (Plan 3)
Real money reacts to results within seconds; student orders and stale quotes don't.
- **Data:** the realtime feed (`tournament:{id}:markets`) for books and trades, with REST reconciliation every
  60–120 s. REST polling at 3-second cadence would need ~220 reads/min against a 100 limit.
- **From 16:00 ET Nov 3 (21:00 UTC):** flatten every fair-value position whose fair is below 0.90 (at ≥ entry if
  available, otherwise down to fair − uncertainty); keep baskets and ≥ 0.90 positions; net-direction cap 0 from
  then on; new entries only on a side with fair ≥ 0.90 that both sources agree on.
- **Sniping:** when both sources are ≥ 0.97 on a side and the tournament sells it ≤ fair − 0.03, buy, capped at 4%
  of the deploy cap per race (a recount or an outcome override costs 0.97 per share against a 0.03 gain).
- **Called races:** a Telegram `/called S-TX D` sets fair to 0.995 (public broadcasts only; never a trade whose
  only justification is a hoped-for sponsor ruling).
- **Recycling:** when cash runs low, sell positions whose bid is ≥ 0.985 to fund better ones.
- Stop at 11:55 ET Nov 4 and cancel everything resting. Confirm with the organisers how unresolved markets are closed
  out at the deadline (the API has end-settlement endpoints that imply a VWAP close-out for some tournament types);
  until confirmed, hold no late-night positions in races likely to be uncalled at noon.

> **Amended 2026-10-27 (Plan 3, live100 review §4).** Settlement counts (settlement docs, Oct 26), so nothing is
> flattened before the count and no `/called` command is built: Kalshi and Polymarket are the reference and react
> within seconds. The favourites strategy is the night's sniper, run on a settings profile
> (`deploy/election-night.env.example`: fair ≥ 0.97, 4% stakes sized from the whole balance, a 5-second cycle,
> `FAV_MAX_GAP` 0.35, `FAV_EXIT_UNDER_FAIR` 0.01, net cap 0.20, loss stop 5%), with a cash reserve built by
> `CASH_FLOOR=15000` from Nov 2. A race already held as a favourite is topped up to the stake on the side held;
> basket races get no favourite. The feed stays a recorder (no realtime client inside the bot). Stop: `/stop` at
> 16:55 UTC Nov 4, a KILL-file cron as backstop.

### 3.5 Favourites held to settlement (Plan 2d)
The final rank is the balance after every market settles, so the favourite–longshot gap is paid at settlement when
the reference is right. Expected on the review's data: about +7% on the capital used, with an 8–12% chance of a
loss across a balanced book (worst 1 in 100: −4k to −9k on 40k, depending on how much one national swing moves every
race).
- **Entry:** fair value ≥ `FAV_MIN_FAIR` (0.90); the ask ≤ fair − (`FAV_MIN_EDGE` 0.015 + uncertainty); one or two
  sources (one: half the stake). `FAV_STAKE_FRAC` (2%) of the deploy cap per race, at most half of each book level
  within the bar; one entry per race; best expected return first; after the baskets in every cycle.
- **Limits:** favourites ≤ `FAV_CAP_FRAC` (40%) of the cap; the net-direction cap applies (`NET_CAP_FRAC` 0.10).
  **Amended 2026-10-20 (Plan 2e):** favourites are sized from min(deploy cap, `FAV_SIZING_CAP` 40,000), so their cap
  (16,000) and stakes (800 a race) never grow past what practice tested; their cap is 0 when `STRATEGIES` leaves them
  out, and baskets get that room.
- **Exits:** sell everything when the tournament bids at least the fair value (above cost), or when the fair value
  falls under `FAV_EXIT_FAIR` (0.85), then never for less than fair − `FAV_MIN_EDGE` (with no bid that high,
  hold: by the reference holding is worth more). At the usual bias the tournament bids a few points under the
  reference, so this stop is rare: a favourite whose reference falls is mostly held to settlement, and the report's
  "expected at settlement" uses each favourite's latest fair value. No price stop, no time stop; nothing without a
  fresh fair value.
- **Baskets first:** a basket race the cycle could not read (book-read budget) is not given to a favourite. A
  candidate whose books held nothing to buy is not read again for 5 minutes while its quotes stand.
- **Never:** chamber races, or states on `FAV_SKIP_STATES` (AK, AZ, CA, GA, LA, ME, NV, OR, WA: slow counts,
  ranked-choice tabulation and runoffs), until the organisers confirm how unresolved markets close out (§3.3).
- **Gates:** live10 counts held favourites at their last bid (Plan 2e; before, only once sold or settled), and only
  the strategies `STRATEGIES` lists; live P&L marks them at their bid.

### 3.4 Deliberately not doing (and what would change the decision)
- **Resting market-making quotes.** Against: fill rates cannot be simulated honestly, a resting quote carries news
  risk, and the volume dilutes ROI. For: on a book seeded by a maker that tracks Kalshi within 1–4 points, a 3-point
  entry bar leaves few take-only entries on liquid races, and the main structural edge may be earning the spread
  from student flow inside the maker's spread. Decided 2026-10-15: not built. In 85,848 recorded trades, taking
  the book and turning around lost 0.6 points per round trip on average (the maker's spread is mostly one tick),
  and gaps closed within 24 h only 12% of the time. No resting quotes on election night either way.
- A vote-count model, YES baskets (an unlisted winner breaks them), a fundamentals model, forecaster ratings.
  Without real-money prices for a race, its fair value is not traded.

## 4. Risk and ramp

| Stage | Deploy cap (open cost) | When |
|---|---|---|
| `paper` | 40,000 simulated | from Plan 1 |
| `live10` | 10,000 | after ≥ 2 days of practice with uncontested simulated P&L > 0 (of the strategies `STRATEGIES` lists: realized uncontested round trips, locked profit of uncontested baskets, other uncontested open positions at their last bid, as `sigbot report` prints it) and no errors |
| `live40` | 40,000 | after 1 clean live10 day (no unhandled errors, no unhedged basket > 2 min, P&L ≥ 0) |
| `live80` | 80,000 | after 2 clean live40 days, P&L ≥ 0 |

Gates are checked by `sigbot run` the first time a stage starts (`sigbot gate` shows the evidence);
`FORCE_STAGE=<stage>` is the owner's override for that one stage. Errors count over the last 2 days (live10), the
last day (live40) or the last 2 days (live80);
live P&L is the bot's own (realized, locked basket profit, open positions at their last bid). "No errors" means no
error events: crashes, position mismatches, unhedged baskets.
**Amended 2026-10-20 (Plan 2e):** with 14 days left the ladder was shortened (it was 3 days per stage), the live40
gap study dropped (it tested the fair-value short holds, now off) and the live80 date (`LIVE80_FROM`, Nov 1) dropped
(it was for election-week fair-value risk).
**Amended 2026-10-21 (owner):** live trading starts at `live40` (`live10` removed; its practice gate now opens
live40), then `live80` after 2 clean live40 days and a new `live100` (100,000, the whole balance) after 1 clean live80
day. `CASH_FLOOR` defaults to 0: no cash is kept back.

Limits are always enforced in code (`risk.py`) and override the strategies:
- Cash ≥ `CASH_FLOOR` (0 since 2026-10-21, the owner's call; it was 20,000).
- Per race ≤ 8% of the cap; favourites ≤ 40% of it, the cap counted at most 40,000; baskets ≤ what the favourites'
  cap leaves (Plans 2d, 2e).
- |Democrat-direction − Republican-direction cost| ≤ 10% of the cap (was 25%; 0 from 16:00 ET Nov 3).
- Daily loss stop at 3%: equity is marked at the mid (at cost when the book is wider than 0.10, so spread noise alone
  cannot trip it) against a baseline taken at 00:00 UTC and saved in the store, so a restart cannot reset it.
  Entries pause until the next day; exits continue.
- Telegram `/pause` and `/stop` (saved: they last through restarts until `/resume`), plus a `data/KILL` file.
- Exits are never blocked and always get their order-book read.

## 5. Architecture

```
SIG API ─► sig/ (client: budget + retries; api: typed reads) ─► quotes, books, market list, smart score
Kalshi, Polymarket ─► refs/ (clients, mapping.csv) ─► fair.py ─► fair values
                                   catalog.py (titles → races/legs; settled markets kept for lookup)
quotes + fair + ledger ─► strategies/ (arb, convergence; pure) ─► intents
intents ─► risk.py ─► executor (paper.py now; live.py in Plan 2) ─► fills ─► ledger.py ─► store.py (SQLite)
engine.py runs one cycle every SIG_POLL_S (15 s); notify.py = Telegram; cli.py = commands; analyze.py = gap study
```

| Unit | Job | Depends on |
|---|---|---|
| `config.py` | Settings from `.env` with range checks, stage caps | — |
| `sig/ratelimit.py`, `sig/client.py` | Token buckets (80 r / 25 w per min); documented retry policy; non-JSON bodies retried | httpx |
| `sig/models.py`, `sig/api.py` | Typed reads: tournament, markets (any status), bulk quotes, books, positions, smart score | client |
| `catalog.py` | Title → race key (S-TX, G-PA, H-PA-07, CH-HOUSE) and party; tolerant of title variants | sig.models |
| `refs/kalshi.py`, `refs/polymarket.py`, `refs/defirate.py` | Reference quotes and discovery | httpx |
| `refs/mapping.py` | `data/mapping.csv` (auto / manual / off rows), 2026-only discovery | refs clients |
| `fair.py` | Unconditional fair value + uncertainty per race | mapping, refs.models |
| `ledger_types.py`, `store.py`, `ledger.py` | Holdings (with fair-at-entry), cash, fills, settlements, history, key/values | sqlite3 |
| `strategies/book.py`, `arb.py`, `convergence.py` | Pure decision logic → `Intent`s | models, fair |
| `risk.py` | Approves / shrinks entries | ledger |
| `paper.py` | Fills intents against real books; flags contested fills a cycle later | ledger |
| `notify.py` | Telegram send / alert / commands (own thread), token never logged | httpx |
| `engine.py` | The cycle; catalog refresh and settlement; exits first; persisted loss baseline | all above |
| `analyze.py`, `cli.py` | Gap-closing study; check, map, verify-map, run, report, analyze | all above |

The executor interface is `execute(intents, books) -> fills`, with optional `cancel_all()` and `check_fills()`.
The live executor (Plan 2) slots in without touching the strategies.

## 6. Operations
- **Server:** Ubuntu 24.04 VM (about $4–6/month), systemd service with `Restart=always` (30 s), sandboxed
  (`ProtectSystem=strict`, writes only under `data/`), UTC clock.
- **Secrets:** only in `/opt/sigbot/.env` (mode 600); never in logs (the Telegram token is redacted from errors).
  Logs go to journald and `data/sigbot.log` (rotated, UTF-8).
- **Telegram:** a start message, fills, settlements, errors (at most one per kind every 10 minutes), the loss stop,
  a fair-value outage warning, and a daily summary at 00:00 UTC that includes the account's Smart Score, rank and
  elite flag. `/status`, `/pause`, `/resume` and `/stop` work only from the owner's chat id.
- **Data kept:** price changes (SIG and reference), fair values every 5 min, equity every 5 min, every fill,
  contested-fill checks, the daily Smart Score. This is the input for `sigbot analyze` and the Plan 2 go/no-go.
- **Read budget:** ~11 price reads + ≤ 6 books per 15-second cycle ≈ 68/min, leaving room for the catalog refresh
  (every 15 min) and for Plan 2's position reads. `check`, `map`, `report` and `analyze` share the same budget.

## 7. Error handling
- **SIG API:** follow the documented policy (429 → wait Retry-After; 503 → back off with jitter; 409 in-flight →
  90 s; 502 unknown status → retry with the same idempotency key; a non-JSON or 3xx body is an error, retried when
  safe). Other 4xx errors raise.
- **A failed cycle** sends a Telegram alert and the bot retries next cycle. An unexpected exception sends a message
  and exits, and systemd restarts it after 30 s.
- **Reference outage or malformed payload:** keep the last quotes and keep running. Once they're older than 120 s
  there's no fair value: no new fair-value entries, only price stops act; after 30 minutes an alert fires. Baskets
  don't depend on references.
- **Market changes:** the market list is re-read every 15 minutes; holdings in settled markets are paid out at the
  recorded outcome (YES/NO/REFUND) and new markets are picked up. Exchanges missing from a price read are logged.
- **Restarts:** the ledger and the daily loss baseline live in SQLite, so the bot resumes where it was. In live mode
  it also cancels all resting orders at start-up, books what the last run's orders filled, and reconciles with the
  exchange's positions.
- **Reconciliation (live, every 60 s):** positions and balance are read from the exchange. The owner's own positions
  are kept apart and the bot stays out of their races. A difference in the bot's own positions, seen twice in a row
  (reports can lag fills), corrects its books to the exchange, pauses new entries and alerts. Cash is the exchange's
  balance.

## 8. Testing
- **Unit tests** (pytest + respx) for every module: pure logic tested directly, HTTP mocked. 154 tests pass against
  the reference implementation used to check this plan, including regressions for every issue found in review
  (same-tick basket churn, lost loss baseline, exits blocked by the book budget, fair-value inflation, the 2028
  Kalshi event, stale basket limits, the partial half-exit flag).
- **Live smoke test** (done 2026-10-09): discovery matched 14 races on both sites, and fair values came out for all
  14, including three-way Nebraska and a Kalshi-only House seat.
- **Practice mode** on the server for at least 2 days before any real order. Its output is judged on three things:
  uncontested practice P&L (a fill whose price is gone one cycle later is "contested" and counts as optimistic),
  `sigbot analyze` (how often gaps close and whether the tournament's price or the reference did the moving), and the
  absence of alerts. Plan 2 adds the candle-based history check.

## 9. Delivery

| Plan | Scope | Target |
|---|---|---|
| 1. Practice mode | Everything in §5 + deploy + Telegram; runs 24/7 in practice | Oct 10–12 |
| 2. Live trading | Live executor (multi-leg baskets, repairs, expiries, canonical-response handling), reconciliation every 60 s, cash sync, start-up cancel-all, stage gating, history-based go/no-go (the realtime-client prototype moved to its own plan, 2b, so live trading is not held up by it) | Oct 13–18 |
| 2b. Realtime feed | `sigbot feed` as its own service: the private markets topic, revision gaps, versioned books, REST checks, recordings and `feed-report` (recording only; the bot does not use it yet) | Oct 13–18, beside live10 |
| 2c. Dashboard | `sigbot dash` as its own service: a private page (overview, trades, results) that updates while open, over read-only databases, reached through an SSH tunnel; spec `2026-10-12-sigbot-dashboard-design.md` | Oct 13–14, before live10 |
| 3. Election night | §3.3 on the realtime feed (2b's client inside the bot); rehearsal on 2b's recordings | Oct 19–28 |
| Freeze | Rehearsal only; fixes but no features | Oct 29 – Nov 2 |

The timeline has no slack; the riskiest unbuilt piece is the realtime client, so it is prototyped during the practice
days. Plans 2 and 3 are written after Plan 1 runs, because they depend on what the real data shows.

## 10. To confirm with real data
- Exact market titles. `sigbot check` lists any it doesn't understand.
- Whether chamber-control markets exist as per-party binaries.
- How fast the market maker re-quotes after a Kalshi move (`sigbot analyze`), and how often practice fills are
  contested.
- How unresolved markets are closed out at the deadline (ask the organisers).
- The Smart Score weights are unknown; the daily snapshot shows whether the record is moving the right way.
