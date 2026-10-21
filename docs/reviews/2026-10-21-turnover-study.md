# Turnover study: recycling favourites and resting bids (2026-10-21)

The data-only study the strategy review asked for ([§5.2](2026-10-21-strategy-review.md)): can the favourite–longshot
bias be traded many times instead of once? Nothing in the bot or on the server was changed.

## Verdict: no-go for Plan 4

| | Over the 8 recorded days | Expected from Plan 4, Oct 25 – Nov 3 21:00 UTC (~10 days) |
|---|---|---|
| Hold to settlement (today's rule, from an empty book) | +826 on 16,000 | — (the capital is already deployed) |
| Best turnover variant: resting sells at fair − 2 pts + resting bids | **+186 more than holding** | **~+150 to +250** (~+330 if it could run from today) |
| Same at live80 with 80,000 in favourites (5 × the risk) | +170 to +500 more | ~+200 to +600 |

The go bar was "at least several thousand SUSQies over the remaining days after costs". The best variant reaches
about a tenth of that. Resting bids do worse than the current taker on price, and add no capital while the
favourites' cap is full.

**Why:** the bias is one-sided. 90% of the volume traded on favourite sides prints at or under the entry bar, so
buying cheaply is easy. But only 5% prints within 2 points of fair, and the favourite's best bid is within 2 points
of fair just 12.5% of the time. A recycler can buy as much as it likes and has almost nobody to sell back to. Profit
on favourites scales with **how much capital sits in them** (~+5% of it, earned once, at the latest fair value), not
with how often it turns over.

**What this means for the plan:**
- Plan 4 (turnover) is not built. The time goes to Plan 3 (election night).
- Today's exit (`fav-exit`: sell when the bid reaches fair, then re-enter when cheap again) already *is* a recycler
  at X = 0: it fired twice in 8 days, for +52. Keep it.
- The real lever is **size**, which is a risk decision, not a code one. Buy-side liquidity under the bar is around
  10 million a day, so a larger favourites cap would fill within a day. Each extra 16,000 in favourites adds about
  +800 at the latest fair value, with the national-swing risk the Oct 15 study priced (`FAV_SIZING_CAP`, the
  optional row in [`PROJECT.md`](../PROJECT.md)).
- A small, optional rule change: let favourites **top up** a race that holds less than its stake (today's rule
  takes one entry per race, so a thin first fill stays thin). It is worth only +55 at today's 16,000 cap. It matters
  only if the cap is raised: uncapped it deploys 37,600 at 4.9 points under fair, the same capital resting bids
  reach, but at a better price.

## Data

- `data/feed.db` on the server, read-only: every tournament top-of-book change and trade from **2026-10-13 04:18 to
  2026-10-21 04:33 UTC (8.0 days)**, restricted to the 59 races where favourites can trade (Senate, governor and
  House, not on `FAV_SKIP_STATES`, a side ≥ 0.88 at some point): 2.06 M book snapshots, 176 k trades.
- `data/sigbot.db`, read-only: `fair_values`, recorded every 5 minutes (234 k rows for those races).
- Exchange → race and party: `Catalog.build` on one market listing (the helper read the API key itself and printed
  only counts). The extract was copied to the PC and deleted from the server; the scripts stay outside the repo.

## Method

A replay of the recorded books and trades, in time order, applying the favourites rules of
`strategies/favourites.py` and `engine._fav_entries` with these variations:

- **Hold:** today's entry rule, never sold except by the reference stop (fair < 0.85).
- **Current:** plus today's `fav-exit` (sell at the bid once it reaches fair, then re-enter if cheap again).
- **Recycle X:** sell at the bid once it reaches fair − X (X = 0.5, 1, 1.5, 2 points), never at or under cost; buy
  back when the ask is at or under the bar again.
- **Resting sells X:** instead of waiting for the bid, a resting sell order at fair − X on every held favourite.
- **Resting bids:** a resting bid at the bar on every favourite side of a race that holds less than its stake,
  alone ("rest only") or alongside today's taking ("rest + take").

**Assumptions** (pessimistic where there was a choice):

1. **Fair value and bar exactly as today:** the latest recorded fair value at most 10 minutes old (nothing is done
   otherwise); the bar is `tick_down(fair − 0.015 − uncertainty)`; a side counts if its fair value is ≥ 0.90; gaps
   over 0.20 are refused; the best expected return per race is picked.
2. **Size as at live80:** 800 per race (400 when one source backs the fair value), at most 16,000 in favourites
   (40,000 sizing base × 0.40). The sensitivity table scales this up.
3. **Taking:** decided on the snapshot at time t, filled against the snapshot 2 seconds later (a feed-driven bot),
   only if that price still meets the limit. Only the top level counts, and at most 50% of its quantity
   (`FAV_DEPTH_FRAC`), minimum 25 shares. A 15-second latency (today's polling) was tested as well.
4. **Our own footprint:** the recording does not contain our trades, so after any fill on an exchange no further fill
   there is counted for 15 seconds.
5. **Resting orders:** live 2 seconds after placement; when the bar moves, the order is replaced and starts again at
   the back of the queue. An order fills only when a later trade prints **strictly through** its price (the
   "touch" rule was tested too), for no more than that trade's quantity, at our limit price. Resting sells are
   re-priced as soon as the fair value moves (slightly optimistic).
6. **Timing:** trades are timed by when the recorder received them, about 3 seconds after execution (pessimistic for
   resting fills).
7. **Value:** whatever is still held at the end is valued at its latest fair value (2026-10-21 04:29 UTC), which is
   the expected settlement value if the reference is right. The tournament charges no fees.
8. **Sanity check:** "hold" fills the 16,000 cap on the first day for +826 at fair. Practice actually holds 42
   favourites costing 12,917, with +801 expected: the replay matches the real strategy.

## Results

### 1. Recycling favourites (16,000 cap)

| Variant | Sells (round trips) | Per day | Profit per sell | Realized on sells | Total at fair | vs hold | Average capital in use |
|---|---|---|---|---|---|---|---|
| Hold | 0 | 0 | — | 0 | +826 | — | 15,191 |
| Current (sell at fair) | 2 | 0.25 | +26 | +52 | +860 | +34 | 15,191 |
| Recycle X = 0.5 | 4 | 0.5 | +20 | +81 | +877 | +51 | 15,190 |
| Recycle X = 1 | 10 | 1.25 | +8 | +83 | +871 | +45 | 15,189 |
| Recycle X = 1.5 | 7 | 0.9 | +13 | +94 | +928 | +102 | 15,162 |
| Recycle X = 2 | 23 | 2.9 | +5 | +126 | +938 | +112 | 15,122 |
| Resting sells X = 2 | 27 | 3.4 | +5 | +143 | +980 | +154 | 15,113 |
| Resting sells X = 2 + resting bids | 21 | 2.6 | +6 | +135 | **+1,012** | **+186** | 15,304 |
| Recycle X = 1, 15 s latency | 9 | 1.1 | +9 | +77 | +897 | +52 vs hold at 15 s | 15,233 |

"Sells" counts every partial sale. The profit per sale is small because a sale takes at most half of the top bid's
quantity, and the bid reaches fair − 2 rarely and briefly. The capital stays tied up: recycling never frees more than
about 1% of the cap on average.

### 2. Resting bids at the bar (16,000 cap)

| Variant | Fills | Price paid under fair | Capital deployed | Total at fair |
|---|---|---|---|---|
| Take (today) | 39 | **4.67 pts** | 16,000 | +826 |
| Rest only (strictly through) | 78 | 2.91 pts | 15,998 | +528 |
| Rest + take (strictly through) | 34 taken + 16 rested | 4.84 / 3.00 pts | 16,000 | +827 |
| Rest + take ("touch" rule) | same | same | 15,999 | +824 |
| Rest + take, 15 s latency | 34 + 15 | 4.86 / 3.00 pts | 15,999 | +836 |

A resting bid fills at the bar, about 3 points under fair. Today's taker buys asks that are already under the bar,
4.7 points under fair on average. Resting costs about **1.7 points more per share**. Once the cap is full (it fills
on day 1), resting bids only replace better entries.

Without a cap, resting bids do deploy more capital (36,100 against 23,100 for one-shot taking, +1,519 against
+1,125). But the reason is that today's rule never tops up a race after a thin first fill. Taking with top-ups
deploys 37,600 at 4.9 points under fair, for **+2,022**. With top-ups allowed, resting bids add 4 fills and nothing
else.

### 3. Larger favourites (sensitivity, same 8 days)

| Stake per race / cap | Hold | Recycle X = 2 | Resting sells X = 2 + bids | Best extra vs hold |
|---|---|---|---|---|
| 800 / 16,000 (live80 today) | +826 | +938 | +1,012 | +186 |
| 1,600 / 40,000 | +1,997 | +2,174 | +2,097 | +177 |
| 3,200 / 80,000 | +3,719 | +3,886 | +4,219 | +500 |
| 6,400 / 80,000 | +4,929 | +5,422 | +5,201 | +493 |

Profit tracks capital: about +5% of it, at the latest fair value. Turnover adds 4–14% on top at any size.

### 4. Where the flow is (why turnover is small)

Notional traded on favourite sides (side price × quantity; a trade on the long-shot leg counts as its NO side), by
price against fair:

| Day (UTC) | All | At or under the bar | Within 2 pts of fair | Within 1 pt | At fair or above |
|---|---|---|---|---|---|
| Oct 13 | 12.4 M | 10.3 M | 1.17 M | 0.34 M | 0.10 M |
| Oct 14 | 14.3 M | 13.0 M | 0.65 M | 0.23 M | 0.04 M |
| Oct 15 | 25.1 M | 22.7 M | 1.16 M | 0.46 M | 0.15 M |
| Oct 16 | 9.9 M | 8.9 M | 0.42 M | 0.19 M | 0.02 M |
| Oct 17 | 6.6 M | 6.0 M | 0.27 M | 0.06 M | 0 |
| Oct 18 | 3.7 M | 3.5 M | 0.07 M | 0.01 M | 0.003 M |
| Oct 19 | 3.9 M | 3.4 M | 0.31 M | 0.03 M | 0.02 M |
| Oct 20 | 7.9 M | 7.5 M | 0.28 M | 0.16 M | 0.03 M |
| Oct 21 (4.5 h) | 1.6 M | 1.5 M | 0.04 M | 0.01 M | 0 |
| **Total** | **85.3 M** | **76.8 M (90%)** | **4.4 M (5%)** | **1.5 M** | **0.37 M** |

The notional-weighted median favourite trade prints **8.1 points** under fair. The favourite's best bid is within
1 point of fair 3% of the time, within 2 points 12.5%, and within 3 points 23%. The flow near fair is also shrinking:
about 1 M a day on Oct 13–15, about 0.3 M a day since Oct 17.

### 5. Day by day

Daily profit at fair (extra vs hold in brackets). Day 1 books the entry gaps; after that, holding just waits.

| Variant | Oct 13 | Oct 14 | Oct 15 | Oct 16 | Oct 17 | Oct 18 | Oct 19 | Oct 20 | Oct 21 |
|---|---|---|---|---|---|---|---|---|---|
| Hold | +826 | +47 | −17 | +23 | −40 | −5 | −6 | +1 | −3 |
| Recycle X = 2 | +840 (+14) | +90 (+43) | +44 (+61) | +4 (−19) | −59 (−19) | −14 (−9) | +22 (+28) | +4 (+3) | +7 (+10) |
| Resting sells X = 2 + bids | +856 (+30) | +79 (+32) | +21 (+38) | +5 (−18) | −23 (+17) | −24 (−19) | +36 (+43) | +61 (+59) | 0 (+3) |

The turnover gain is not stable. Most of it came on Oct 13–15, when the flow near fair was largest; two or three of
the nine days were negative against holding. Since Oct 16 the best variant has added about +16 a day.

### 6. Concentration

- **Holding:** 39 races. The top 5 (S-FL +90, S-RI +52, G-NM +46, S-CO +38, H-NJ-07 +36) give 32% of the profit,
  the top 10 give 51%; one race lost (−5).
- **The turnover extra** comes from a handful of races: the top 5 give 62% (resting sells: G-AL, H-IA-01, H-TX-28,
  S-IL, S-KY) to 94% (recycle X = 2: H-IA-01, S-WV, S-IL, G-IA, G-SD) of it. A few episodes in a few races, not a
  steady flow.

## The forward estimate

Plan 4 would need about 3–4 days to write, build, review and practice-test (live trading has no resting-order
handling today), so it could run from about Oct 25 until Plan 3 flattens favourites on Nov 3 at 21:00 UTC: about 10
days. At the 8-day average (+14 to +23 a day over holding) that is **+140 to +230**. At the rate since Oct 16
(about +16 a day) it is about +160. Even running from today to the end (14.5 days) it would be about +330. With
80,000 in favourites (5 times today's risk) it is about +200 to +600. **No-go.**

## What Plan 4 would have had to build (for the record)

If the numbers had cleared the bar, Plan 4 would have needed:

1. The realtime feed inside the bot (Plan 3 builds this anyway).
2. Resting orders in live trading: today orders take what the book shows and expire after 15 seconds
   (`live.py`). It would need long-lived orders, cancel/replace on every fair-value move, partial-fill tracking, and
   reconciliation of resting orders.
3. Risk accounting for resting buys (the exchange does not reserve cash for them) against the favourites' cap.
4. Practice-mode fills for resting orders (`paper.py` only simulates taking): fill on a trade printing through the
   price.
5. Favourite top-ups and a resting sell at fair − X on every held favourite, with its own exit reason in reports.

## How it was computed

Scripts in a scratch folder outside the repo (extract, replay, flow tables). The server read the two databases
read-only, wrote one temporary extract to `/tmp`, and the extract was deleted after it was copied. No secret was
printed.
