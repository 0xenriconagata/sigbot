# Strategy review before going live (2026-10-21)

A review of the whole plan before live trading, with the data it rests on. The decisions and next steps that follow
from it are in [`docs/PROJECT.md`](../PROJECT.md).

## 1. Where we are

Practice has run on the server since 2026-10-12 20:38 UTC (8.4 days), starting from 100,000 SUSQies.

| Figure | Value |
|---|---|
| Value at settlement (`/status`) | **100,818 (+818, +0.8%)** |
| Baskets | realized +306; locked in held baskets +637 uncontested, +85 contested |
| Favourites | 42 races, cost 12,917; expected +801 at their latest fair values |
| Fair-value short holds (removed) | realized −1,044 (45 round trips, 39 losers) |
| Contested practice fills | 5% (practice profit on those is optimistic) |
| live10 gate | OPEN, uncontested simulated P&L +769 |

The live account itself has not traded yet: it ranks 810 of 1,731.

## 2. What the competition rewards

The final rank is the SUSQie balance after settlement, and cash prizes go to the top 3 only. The design spec chose
**goal B**: a top 1–5% finish with a clean record (Smart Score), not a bet on first place.

The tournament leaderboard on 2026-10-21 (1,731 ranked, sorted by P&L):

| Place | P&L | Trades | Volume | ROI (P&L ÷ volume) |
|---|---|---|---|---|
| #1 | +951,332 | 4,573 | 16.2 M | 5.9% |
| #3 | +854,690 | 22,236 | 25.9 M | 3.3% |
| top 1% (#17) | +154,146 | 2,449 | 6.0 M | 2.6% |
| top 2% (#35) | +53,938 | 4,675 | 6.4 M | 0.8% |
| top 5% (#87) | +14,929 | 1,508 | 0.76 M | 2.0% |
| top 10% (#173) | +5,891 | 7 | 0.06 M | 9.8% |
| top 25% (#433) | +728 | 135 | 0.02 M | 3.4% |
| median (#866) | −34 | 2 | 0.001 M | −3.1% |

The top 20 trade 1–26 million SUSQies each, 50–250 times their starting balance, at an ROI of 1–13% and win rates
of 55–98%. They win by **turnover**: modest profit per SUSQie traded, on a very large volume. The top-10% entry
(+5.9k from 7 trades) is a different kind of player: a few lucky directional bets.

Whether the leaderboard's P&L counts open positions at their market price is not documented.

## 3. What the market data says

The feed recorder (`data/feed.db`) has logged every tournament trade since Oct 13. Over the last 7 days:

- **Flow is large:** 30,000–65,000 trades and 7–24 million SUSQies a day.
- **Trades sit far from real money:** 83% of the traded volume was at least 3 points away from the Kalshi/Polymarket
  fair value at the time; the median gap is 5 points. This is the favourite–longshot bias the favourites strategy
  is built on, and it is everywhere, every day.
- **Books are tight:** the bid–ask spread is one tick (0.005) 77% of the time. Quoting both sides to earn the spread
  pays very little; competitors (and the designated market maker) are already there.

## 4. The verdict

**What is strong — keep it.**
- **Baskets** are riskless and work: +943 so far, only 5% of fills doubtful.
- **Favourites** exploit a bias that is measured, large and persistent; the expected +6% on their cost is the best
  return per SUSQie we have.
- **Risk control is solid:** caps per race, per strategy and per party direction; a daily loss stop; cash floor;
  stage gates; reconciliation with the exchange every minute; a kill file and Telegram /stop.
- **The process is honest:** every strategy is judged on practice data, and the one that lost (fair-value short
  holds) was switched off and then removed. 523 tests, an independent review of each plan, a decision record for
  each.
- **Operations are in place:** a 24/7 server, Telegram alerts and commands, a dashboard, one-command installs.

**What is too weak for goal B: scale.** Both strategies hold to settlement, so each SUSQie is used once. Expected
final result with live80 running from about Oct 25:

| Part | Capital | Return | Profit |
|---|---|---|---|
| Baskets | up to 64,000, if the books offer that much | ~2.5% | ~+1,000 to +1,600 |
| Favourites | 16,000 | ~+6% if the reference is right | ~+1,000 (a national swing can turn it into a loss) |
| Total | | | **~+2,000 to +2,500** |

That is roughly the top 15–20%. The top 5% needs about +15,000 (6–7 times more); the top 1% needs +154,000. Prizes
(top 3, ~+850,000) need concentrated bets, which goal B rules out.

## 5. How to get stronger (best value first)

1. **Go live with what works, now.** It is low-risk, it pays, and real fills are the only proof the practice numbers
   hold. Nothing below needs to wait for it.
2. **A turnover study (1–2 days, data only, nothing changes in the bot).** Replay the recorded trades and books to
   price two ideas that use the same bias many times instead of once:
   - *Recycling favourites:* sell a held favourite when someone pays close to its fair value, buy it back when it
     is cheap again. The flow (5-point gaps, tens of thousands of trades a day) suggests prices swing around the
     biased level; the study measures by how much, how often, and after the cost of the spread.
   - *Resting bids on favourites:* bid at the bar (fair − 2.5 points) instead of waiting for a seller's ask; count
     how often trades printed at or through that price.
   Go/no-go: build it (Plan 4) only if the replay shows at least several thousand SUSQies over the remaining days
   after costs. The earlier take-only reversion test lost money, so this is a real test, not a formality.
3. **Election night (Plan 3), a must.** On Nov 3–4 results reach Kalshi and Polymarket seconds before most students
   react. Prepare: no favourite under 0.90 carried into the count; net direction 0; buying near-certain sides that
   the tournament still sells cheap (both sources ≥ 0.97, price ≤ fair − 0.03); a `/called` command for races
   called publicly; stop at 16:55 UTC Nov 4 and cancel everything. This is the largest single-day opportunity and
   the largest single-day risk.
4. **Ask the organisers one question:** how are markets that are still unresolved at noon ET Nov 4 closed out (final
   price, last trade, average, refund)? The answer decides whether favourites and baskets in slow-count races can be
   held to the deadline, and whether the 9 skipped states stay skipped.
5. **Optional, once live fills are proven:** favourites earn about twice what baskets earn per SUSQie. Raising their
   cap from 16,000 to 24,000 in live80 (`FAV_SIZING_CAP=60000`, which also lifts the stake from 800 to 1,200 a
   race) would add roughly +500 expected, with a larger loss if a national swing goes against them. Your call on
   the risk.

## 6. How the data was gathered

Read-only scripts on the server (2026-10-21): the public tournament leaderboard (`GET /tournaments/{slug}/leaderboard`,
percentile rows by offset), the feed recorder's `feed_trades` and `feed_tops`, and the bot's `fair_values`; trades
matched to the latest fair value at most 15 minutes older. No secret was printed.
