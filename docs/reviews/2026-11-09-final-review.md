# Final review: Susquehanna Predictions Cup, Midterm Elections

Data read on 2026-11-10 01:24 UTC, read-only, from the server's `sigbot.db` (fills, events, equity) and the
tournament API (balance, positions, leaderboard; key read on the server, never printed). Every position has
settled: 0 open positions, 0 holdings in the bot's ledger.

## 1. Result

| | |
|---|---|
| Final balance | **108,841.62** (began at 100,000): **+8,841.62, +8.84%** |
| Leaderboard | **rank 550 of 1,969** ranked traders (top 27.9%); 5,141 enrolled |
| Trades / volume | 2,129 trades, 389,119 traded; 2.27% on volume |
| Live trading | 2026-10-21 05:31 UTC to 2026-11-04 17:00 UTC (14.5 days), 2,145 orders |

Final leaderboard lines (P&L): top 1% +206,361, 2% +105,001, 5% +53,541, 10% +27,940, 15% +18,496,
20% +14,080, 25% +10,427, 30% +7,524, median +234, bottom quarter below −8,287. 1,179 traders ended positive,
789 negative. The top three made +1.29M to +1.42M.

## 2. The two strategies

| Strategy | Profit | Bought | Return | Races | Losing races |
|---|---|---|---|---|---|
| Baskets (`arb`) | **+3,915** | 185,720 | 2.1% per turn | 51 | 0 (one flat) |
| Favourites (`fav`) | **+4,648** | 56,234 | 8.3% | 54 | 2 (stops: −36, −30) |
| Bot total | **+8,563** | | | | |
| Outside the bot's ledger | +279 | | | | |

The +279 is the account total minus the bot's ledger: the owner's hand trades (the position held before the bot
went live, and exchange 1071 on Nov 3). It is a difference, not traced trade by trade.

Where the profit came from:

- **Baskets:** early exits above the payout +2,678; settlements +1,336 (winning legs +5,859, losing legs −4,523);
  unwinding uneven baskets −98. Basket capital turned over about 2.5 times. Best races: G-RI +501, S-NE +292,
  S-MT +277, S-AK +271.
- **Favourites:** settlements +3,738; exits at or near fair value +1,052; three stop-outs −142. All 34 favourites
  held to settlement paid in full. Best races: G-SD +332, S-AR +314, S-OK +285, S-TN +265.

By when it was booked: before election night (to Nov 3 22:00 UTC) +2,159; from then to the close +1,332;
settlements after the close +5,074. The value at settlement was +5,536 on Nov 3 04:30 UTC, so the last day and a
half added about +3,300.

## 3. Forecasts against the result

| Date | Forecast for the end | |
|---|---|---|
| Oct 21 (strategy review) | +2,000 to +2,500, top 15–20% | |
| Oct 27 (live100 review) | +4,700 to +6,300, around the top 20% | |
| Nov 9 (final) | **+8,842, top 28%** | profit above every forecast, rank below every forecast |

The field's lines moved far more than ours in the last two days: top 25% +2,284 (Nov 3) → +10,427; top 20%
+3,954 → +14,080; top 15% +6,564 → +18,496. Part of that jump is the leaderboard itself: it marked open positions
at market until they settled, for everyone. The rest is election night.

## 4. What went well

- **Practice mode saved real money.** The first idea (trading the gap to fair value and selling when it closed)
  lost 1,044 on paper in 45 trades. It was switched off before any real trade and later deleted.
- **The data pointed to the right edge.** The Oct 15 review showed the gaps were a steady bias against
  favourites, not something that reverts. Holding favourites to settlement became the best earner per unit of
  capital (8.3% against 2.1% per turn for baskets).
- **No strategy lost money and no basket race lost.** 105 race results, 2 small losses.
- **The bot ran cleanly.** One real incident in 14.5 days (H-VA-05, an uneven basket on election night, the excess
  sold automatically). The other 17 events are three 503s from the platform and the planned key change at go-live.
  The stop at 16:55 UTC on Nov 4 worked.
- **Reviews paid for themselves.** The double-booking bug was found on day 3 and fixed before it cost anything.
  The race-cap finding (Oct 27) put idle cash back to work. Asking how unresolved markets close out (Oct 26) let
  us hold everything through the night instead of flattening.
- **Selling baskets early above their payout** was worth +2,678: more than two thirds of the basket profit.

## 5. What went badly

- **Rank target missed.** The aim was the top 15–20%; the result is the top 28%. The top 20% needed +14,080.
- **Election night was underestimated.** We entered it fully invested with no cash reserve (the planned 15,000
  reserve was skipped on Nov 3), so the night's buying was limited to recycled proceeds: 78k traded in the last
  19 hours against 310k in the 13.7 days before.
- **Late start, slow ramp.** The tournament opened Oct 1; the project began Oct 9; live trading began Oct 21 and
  reached the whole balance on Oct 26. The first baskets locked 2.2–3.3%, the later ones about 1.2%.
- **Favourites were kept small.** They never held more than about a quarter of the capital while returning four
  times what baskets did per turn. Part of the clean record is luck: at those prices two or three of 54 losing
  would have been normal, and the correlation risk that kept the size down was real.
- **The turnover study was too narrow.** It replayed only our own taking rules (recycling favourites, resting
  bids at the bar) and concluded no-go. The top 20 traders had a median volume of 21.5M, 55 times ours, at 3.4%
  on volume. Real two-sided market making was never tested.
- **One wrong estimate.** The live80 review said `FAV_SIZING_CAP=60000` would add about +500. It did nothing
  until the Plan 3 top-up code shipped two days later.
- **The ranking rewards risk, and we took almost none.** Traders ranked within 50 places of us had a median of 84
  trades and 123k volume: a few directional bets reached the same profit as our 2,129 near-riskless trades. The
  design chose a floor over a chance at the top; the top 5% (+53,541) was out of reach by design.

## 6. What to do differently next time

1. Go live in the first week with small size, and practise in parallel instead of before.
2. Plan the event night first, with cash kept back for it: that is where the field made its money.
3. Move capital to whichever strategy earns most per unit as soon as the data shows it.
4. Test real market making before ruling out turnover.
5. Decide at the start whether the goal is a safe positive result or a high rank. They need different risk.

## 7. Left to do (owner)

- Copy `/opt/sigbot/data/sigbot.db` (and `feed.db` if wanted, 750 MB) to the PC: the server holds the only copy.
- Stop the services and delete the droplet.
- Decide on publishing the repository.
