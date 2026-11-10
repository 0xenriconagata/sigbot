# sigbot: project guide

Start here. One page for where the project stands, where each rule lives, how to run it, what comes next, and
which document holds what. Keep it current: update "Where we are" and "Next steps" whenever something ships.

## Final result (2026-11-09)

The tournament has ended and every position has settled: balance **108,841.62 (+8,842, +8.84%)**, rank 550 of
1,969 (top 28%). Baskets +3,915 (51 races, none lost), favourites +4,648 (54 races, two small stop-outs), hand
trades +279. Full account: [`reviews/2026-11-09-final-review.md`](reviews/2026-11-09-final-review.md). The bot's
services were stopped on Nov 10 and the server's data (trade database, feed recordings, logs) was archived offline;
it is not part of this repository.

Commit ids quoted in these documents (for example "main 88e910c") come from before the history was rewritten to
the author's current address. They no longer exist: find a commit by its subject line instead.

## Where we were before election night (2026-11-03)

- **Running:** live100 (the whole balance) on the server since 2026-10-26 03:16 UTC, after live40 (Oct 21) and
  live80 (Oct 23); code at `main` 88e910c (Plan 3, 530 tests), deployed Oct 28. `.env`: `ARB_EARLY_SHARE=0.75`,
  `FAV_SIZING_CAP=60000`, `RACE_CAP_FRAC=0.16`, `FAV_SKIP_STATES=`.
- **Strategies:** baskets and favourites, both held to settlement.
- **Results (Nov 3 04:30 UTC):** +5,536 at settlement (realized arb +1,409, fav +153; 42 favourites 24.0k expected
  +1,771; the rest locked in baskets); 0 errors since going live; cash ~0. Leaderboard rank 544 / 1,931 at +1,570
  (it marks at market); lines: top 25% +2,284, 20% +3,954, 15% +6,564.
- **Review:** [`reviews/2026-10-27-live100-review.md`](reviews/2026-10-27-live100-review.md). Fully deployed, so
  the value now moves only by recycling (+41 a day). Next levers: `RACE_CAP_FRAC=0.16` (the best baskets sit at
  the 8% race cap while cash idles), favourite top-ups (code), and election night (Plan 3, section 4 of the
  review): about +4,700 to +6,300 at settlement in all, around the top 20%.
- **Tournament end:** trading closes 2026-11-04 12:00 ET = 17:00 UTC (the site's timer agrees). Final standings are
  locked only after every market has settled ([settlement docs](https://sig.thesuper.market/docs/settlement-and-payouts)):
  positions still open at the close are paid 1 or 0 later, a cancelled or N/A market refunds the cost, chamber races
  and runoffs are settled by administrators once official. So the value at settlement is what counts, not the
  leaderboard's market mark.

## How it makes money

| Strategy | What it does | Code | Settings |
|---|---|---|---|
| Baskets (`arb`) | When a race's YES bids add up to more than 1, buy NO on every party: pays at least k − 1 per set, whoever wins. Held to settlement; sold early only for more than settlement pays, or for half the locked profit when basket capital is nearly full. | `strategies/arb.py`; `engine.py` `_arb_entries`, `_exits`, `_repairs` | `ARB_*` |
| Favourites (`fav`) | Buy a side real money prices at ≥ 0.90 when the tournament sells it ≥ 2.5 points cheaper (the favourite–longshot bias). Held to settlement; sold if the tournament pays fair value or the reference drops under 0.85. Gaps over 20 points are refused as likely mapping errors. | `strategies/favourites.py`; `engine.py` `_fav_entries`, `_exits` | `FAV_*` |
| Fair value | Kalshi + Polymarket mids, blended by spread; the reference both strategies use. | `fair.py`; `refs/`; `data/mapping.csv` | `REF_*`, `KALSHI_MIN_OI`, `POLY_MIN_DEPTH` |

## Where to change what

| To change… | Look in | Notes |
|---|---|---|
| A setting's value | server `/opt/sigbot/.env` (then `systemctl restart sigbot`) | Every setting and its default: `src/sigbot/config.py`; examples: `.env.example` |
| Which strategies open positions | `STRATEGIES` (default `arb,fav`) | What a strategy already holds is always managed |
| Election night | `deploy/election-night.env.example` (copy its values into `.env`, restart) | 5-second cycle, 4% stakes on sides ≥ 0.97, `FAV_MAX_GAP` 0.35, `FAV_EXIT_UNDER_FAIR` 0.01 |
| How much each stage may use | `config.py` `STAGE_CAPS`; `Settings.arb_cap`, `fav_cap`, `fav_base` | live40 40k, live80 80k, live100 100k (the whole balance); favourites sized from at most 40k |
| Risk limits | `risk.py` | cash floor (0 by default: `CASH_FLOOR`), race cap, strategy caps, net direction, daily loss stop |
| Stage gates (when to move up) | `gate.py` (`DAYS_IN_PREVIOUS`) | `FORCE_STAGE=<stage>` overrides one closed gate |
| How live orders are sent and checked | `live.py`, `reconcile.py` | orders expire after 15 s; positions compared every minute |
| How practice fills are simulated | `paper.py` | takes only what the book shows; "contested" checks |
| What `/status`, `report`, the dashboard show | `engine.status_text`, `report.py`, `cli.py`, `dash/` | |
| Race ↔ Kalshi/Polymarket matching | `data/mapping.csv` (`sigbot map`, `sigbot verify-map`) | set `status=manual` to pin a row, `off` to drop it |
| Telegram alerts and commands | `notify.py` | `/status /pause /resume /stop` |
| Server install and services | `deploy/install.sh`, `deploy/*.service` | |

Every change: write the failing test first, run `.venv/Scripts/python -m pytest -q` (about 2 minutes), then deploy.

## Operating it

Server: `root@<server IP>` (Ubuntu 24.04, DigitalOcean). Code in `/opt/sigbot`, data in `/opt/sigbot/data`.

- **Deploy (PC, PowerShell, from the `sigbot` folder):**
  1. `tar czf ../sigbot.tgz --exclude=.venv --exclude=data --exclude=.env --exclude=.git --exclude=.superpowers .`
  2. `scp ../sigbot.tgz root@<server IP>:/root/`
  3. `ssh root@<server IP>`, then on the server:
     `rm -rf /root/sigbot-src && mkdir -p /root/sigbot-src && tar xzf /root/sigbot.tgz -C /root/sigbot-src`
     and `cd /root/sigbot-src && bash deploy/install.sh`. `.env` and `data/` are never touched.
- **Check (server):** `systemctl is-active sigbot sigbot-feed sigbot-dash`;
  `cd /opt/sigbot && sudo -u sigbot .venv/bin/sigbot gate` (or `report`); `tail -n 50 data/sigbot.log`.
- **Telegram:** `/status` shows equity at sell prices and at settlement; `/pause` stops new entries; `/stop` also
  pulls resting orders; `/resume`.
- **Emergency:** `/stop` on Telegram, or `touch /opt/sigbot/data/KILL` on the server (no new entries until removed).
- **Dashboard:** on the PC `ssh -N -L 8080:127.0.0.1:8080 root@<server IP>`, then open http://localhost:8080.
- **Going live:** a new API key with the read and trade scopes; in `.env` replace `SIG_API_KEY` and set
  `STAGE=live40`; `systemctl restart sigbot sigbot-feed`; revoke the old key. Then `STAGE=live80` after two clean
  days, `live100` after one more, each when `sigbot gate` says OPEN.

## Next steps

| # | When | Who | What | Done when |
|---|---|---|---|---|
| 1 | done Oct 26 | owner | How markets unresolved at the close are handled: they settle later and count (see Tournament end) | — |
| 2 | done Oct 21–26 | owner | live40 → live80 → live100 | `LIVE stage=live100` since Oct 26 03:16 UTC |
| 3 | done Oct 21 | Claude | Turnover study ([`reviews/2026-10-21-turnover-study.md`](reviews/2026-10-21-turnover-study.md)): **no-go**; Plan 4 not built | — |
| 4 | done Oct 28 | owner | `RACE_CAP_FRAC=0.16` and `FAV_SKIP_STATES=` in `.env` | — |
| 5 | done Oct 28 | Claude | Plan 3 code (favourite top-ups, `FAV_MAX_GAP`, `FAV_EXIT_UNDER_FAIR`, `FAV_SKIP_STATES=` clears the list; 530 tests) merged (88e910c) and deployed 03:45 UTC | — |
| 6 | done Nov 3 04:30 UTC | Claude | Rehearsal: `verify-map` 0 Senate races differ; the night profile passes `sigbot check` (run with its values as environment variables) | KILL cron still to add (owner, root crontab) |
| 7 | skipped (owner, Nov 3) | owner | No cash reserve: the night's buys are funded by favourites sold at 0.985+ once their races are called (`FAV_EXIT_UNDER_FAIR`) and by basket exits | — |
| 8 | Nov 3 ~22:00 UTC | owner | Switch `.env` to the night profile (table in the review), restart | `/status` shows the 5-second cycle |
| 9 | Nov 3–4 | both | Watch election night; `/stop` at 16:55 UTC Nov 4 (or earlier if anything looks wrong) | |
| 10 | done Nov 9–10 | both | Final review written (Nov 9); services stopped and the server's data archived (Nov 10); deleting the droplet and publishing the repo are the owner's | |

## Backlog (known small issues, none blocks going live)

- Fair-outage alert text still says "only price stops protect open positions"; favourites have no price stop.
- A hand trade on an exchange with an unresolved bot order is booked as the bot's fill (Plan 2 M5).
- A malformed order-fills reply crashes the process and can crash-loop on restart (Plan 2 M7).
- `/status` can occasionally answer "Command failed" while reconciliation updates the owner's positions (Plan 2 M8).
- NO on an Independent leg has direction 0 and escapes the net-direction cap (e.g. NE Senate).
- The dashboard has no settlement figure yet (Telegram and `report` do).
- Full lists with costs: the "Deferred minors" lines of each decision record below.

## Document map

| Document | What it is |
|---|---|
| `README.md` | Setup, server install, going live, feed, dashboard, Telegram |
| `docs/PROJECT.md` | This guide |
| `docs/reviews/` | Dated reviews with their data (Oct 21: strategy review, turnover study; Oct 23, 26, 27: live40, live80, live100 reviews; Nov 9: final review) |
| `docs/superpowers/specs/2026-10-09-sigbot-design.md` | The design spec: goal, facts, strategies, risk, stages (amended per plan) |
| `docs/superpowers/specs/2026-10-12-sigbot-dashboard-design.md` | The dashboard spec |
| `docs/superpowers/plans/*.md` | One plan per change, each with a `-ledger.md` decision record (rulings, reviews, deferred minors) |

Plans, all built and deployed:

| Plan | Date | What it did |
|---|---|---|
| 1 | Oct 9 | Practice mode: prices, fair values, baskets, fair-value trades, paper fills, Telegram |
| 2 | Oct 12 | Live trading: orders, reconciliation, stage gates, basket repair |
| 2b | Oct 12 | Realtime feed recorder (`sigbot-feed`, `data/feed.db`) |
| 2c | Oct 12 | Dashboard (`sigbot-dash`) |
| 2d | Oct 14 | Baskets first, favourites held to settlement, fair-value trades off |
| 2e | Oct 20 | Settlement value in `/status`, gate for today's strategies, bigger basket cap, faster ladder |
| — | Oct 21 | Audit fixes (gap guard, labels, early basket exit); fair-value short holds removed |
| 3 | Oct 27 | Election night (plan: live100 review §4): favourite top-ups, `FAV_MAX_GAP`, `FAV_EXIT_UNDER_FAIR`, night profile `deploy/election-night.env.example` |
