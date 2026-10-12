# sigbot Plan 2 - decision record

The execution ledger of Plan 2 (live trading): tasks, the final review, every ruling with its cost if wrong, and the deferred minor findings. The plan's own 20 rulings are in the plan.

Executor: superpowers:executing-plans (Native, chosen by the owner 2026-10-12). Branch plan-2-live from main 34daff2 (in place, no separate worktree: the repo's .venv has an editable install of this checkout).
Spec: docs/superpowers/specs/2026-10-09-sigbot-design.md (read while writing the plan in this session).
Pre-flight (shared interfaces; the plan text was applied end to end on a fresh main before it was committed: 357 tests pass, no diff to the prototype):
| Producer -> Consumer | Produced | Consumed | Found |
|---|---|---|---|
| T1 -> T3 | OrderLeg, place_order/place_multi_leg/cancel_all/order_fills, OrderResult, OrderFills, TICK | same names | match |
| T2 -> T3 | LiveOrder(.of), Store.save_order/pending_orders, Ledger.mark_half_taken | same | match |
| T2 -> T4 | Ledger.net_by_exchange, sync_cash | same | match |
| T3 -> T4 | LiveExecutor.orders, uncertain(), resolve(), COLLECT_GRACE_S | same | match |
| T5 -> T6 | REPAIR/UNWIND, uneven, repair_intents(race, holdings, books, cfg, give_up), Intent.is_entry | same | match |
| T2-T5 -> T6 | Control(store), events_since, LiveExecutor, Reconciler, ReconcileResult.refresh_catalog | same | match |
| T2-T4,T6 -> T7 | Store.events_since/first_equity/equity_since, LiveExecutor, Reconciler, Engine(reconciler=) | same | match |
| T1 -> T8 | SigApi.price_history, Candle | same | match |
| T7 -> T8 | cli._legs | same | match |
Pre-flight: clean, no rulings needed.
Task 1: complete (commits 34daff2..3e1a1b6, tests: .venv/Scripts/python -m pytest -q → 279 passed in 22.97s)
Task 2: complete (commits 3e1a1b6..7aa1c58, tests: .venv/Scripts/python -m pytest -q → 288 passed in 23.27s)
Task 3: complete (commits 7aa1c58..380baa4, tests: .venv/Scripts/python -m pytest -q → 311 passed in 23.09s)
Task 4: complete (commits 380baa4..f768e3c, tests: .venv/Scripts/python -m pytest -q → 324 passed in 23.15s)
Task 5: complete (commits f768e3c..52918ec, tests: .venv/Scripts/python -m pytest -q → 332 passed in 23.95s)
Task 6: complete (commits 52918ec..890df5b, tests: .venv/Scripts/python -m pytest -q → 343 passed in 26.97s)
Task 7: complete (commits 890df5b..5a0105b, tests: .venv/Scripts/python -m pytest -q → 353 passed in 27.67s)
Task 8: complete (commits 5a0105b..ba95bfc, tests: .venv/Scripts/python -m pytest -q → 357 passed in 27.66s)
Task 9: complete (commits ba95bfc..6a9818c, tests: .venv/Scripts/python -m pytest -q → 357 passed in 28.09s)
Final review: dispatched (opus, fresh context) on review-34daff2..6a9818c.diff; branch trees for src/tests/README/.env.example/spec identical to the verified prototype b70661b.
Final review result (opus): With fixes. 1 Critical, 6 Important, 9 Minor. Re-graded by effect:
- C1 (entries go ahead before any reconciliation succeeded; owner's shares absorbed and sold) -> Critical, fix.
- I1 (partial basket exit bought back by repair) -> Important, fix. I2 (cash sync while an order rests double-counts its late fill) -> Important, fix.
- I3 (settled-flag position: payout counted twice until the 15-min refresh) -> Important, fix. I4 (a lagging fills report becomes a false mismatch + pause + error event) -> Important, fix.
- I5 (unwind sells into any bid depth) -> Important, fix. I6 (gates: one old error closes for good; P&L from exit-marked equity incl. owner's; FORCE_STAGE sticks; stage entered before the scope check) -> Important, fix all four.
- M1 re-graded Important: any 401/403 at live start exits 2 with no message, so a transient engine 401 after a crash-restart leaves the bot down silently with live positions. Fix.
- M2 re-graded Important: a market listed later for a held basket's race makes the basket "uneven": the bot sells a profitable locked basket (thin new book) and records an unhedged-basket error, in practice mode too. Fix.
- M3 fixed with I2: the I2 fix pauses the cash sync while orders are pending, so an uncertain order stuck on a closed market must be dropped or it would hold the sync for good.
- M4..M9 stay Minor: deferred (see below).
Final: Ruling: declined "realtime feed, flattening, net cap 0, sniping" — Plan 2b/3 by the plan's Rulings 1 and 20 — cost if wrong: none for live10-live40.
Final: Ruling: declined "NO/REFUND payouts and legs settling at different times" — Plan 1 code, left to Plan 3 (Ruling 20) — cost if wrong: a wrong payout booking corrected by the cash sync within a minute.
Final: Ruling: declined "avgCost terms for NO positions in _correct" — only the cost basis of a correction (Ruling 5 accepts approximate P&L); cash stays exact — cost if wrong: realized P&L of a corrected race is off.
Final: Ruling: declined "sales within the holding reported in other terms (sell NO as buy YES)" — not checkable offline; such a reply is not booked and reconciliation fixes the books (with a pause) — cost if wrong: a false mismatch pause on the first such exit; check during the first live hour.
Final: Ruling: declined "clock skew vs expirationDate" — Ubuntu runs NTP (systemd-timesyncd) by default — cost if wrong: orders expire a little early or late.
Final: Ruling: declined "history method (hourly last trade vs Kalshi mid)" — analysis only, read by the owner — cost if wrong: a misleading go/no-go number.
Final: Ruling: declined "Rulings 2, 7, 8, 13, 14 as stated" — accepted with their stated costs.
Final: Ruling: declined "forced book reads while a repair waits" — the client's token bucket throttles — cost if wrong: fewer entry book reads for 2 minutes.
Final: Ruling: declined "repair timers, unhedged flags, stop watch and the new exit marks reset on restart" — resetting is the conservative direction (a fresh 2 minutes) — cost if wrong: a restart mid-exit can buy a leg back once.
Final: fixed C1 (entries before any reconciliation) — test_no_entries_until_the_positions_have_been_read + test_entries_pause_while_the_positions_cannot_be_read RED→GREEN, suite 359/359
Final: fixed I2+I3 (+M3) (cash sync double counts; settled payout until refresh; stuck uncertain order) — test_cash_is_not_synced_while_an_order_is_still_to_account_for, test_a_settled_bot_position_asks_for_the_market_list_and_holds_the_cash_sync, test_an_uncertain_order_on_a_market_that_closed_is_dropped RED→GREEN, suite 362/362
Final: fixed I4 (lagging fills report -> false mismatch) — test_fills_the_report_showed_late_are_found_before_anything_is_called_a_mismatch + test_a_fills_report_behind_the_placement_reply_books_nothing_twice RED→GREEN, suite 364/364. Note: the engine test fake now records each order's fills (the real API reports any order's fills).
Final: fixed I5 (unwind sweeps any bid depth) — test_the_excess_is_sold_only_near_the_top_of_the_book RED→GREEN, suite 365/365
Final: fixed I1 (partial basket exit bought back) — test_a_basket_exit_that_fills_unevenly_finishes_selling_instead_of_buying_back RED→GREEN, suite 366/366
Final: fixed M2 (re-graded Important: new market makes a held basket uneven) — test_a_market_listed_after_a_basket_was_bought_leaves_the_basket_alone RED→GREEN, suite 367/367. Ruling: a leg left at 0 counts as missing for 1 h after the race's last basket fill — cost if wrong: a basket left uneven by a crash during entry and a restart over an hour later is not repaired.
Final: fixed I6a+b (gate: one old error closes for good; P&L from exit-marked equity incl. owner's) — test_an_error_older_than_the_last_three_days_no_longer_closes_the_gate, test_live_pnl_counts_a_held_basket_at_its_locked_profit_not_at_the_bid, test_an_open_fair_value_position_counts_at_its_last_recorded_bid RED→GREEN, suite 370/370. Ruling: live P&L for live40/live80 is the whole live P&L, not 'since the previous stage began' — 'still clean' reads as overall, and a per-stage split would need valuations at the stage start — cost if wrong: a live10 profit can carry a weak live40 into live80. Test helper live() now books a round trip instead of equity rows (3 existing gate tests re-expressed, same intent).
Final: fixed I6c+d and M1 (re-graded Important) (FORCE_STAGE sticks; stage entered before the scope check; any 401/403 exits 2 silently) — test_force_stage_overrides_only_the_stage_it_names, test_force_stage_must_name_a_live_stage, test_a_live_stage_is_entered_only_once_the_key_may_trade, test_a_passing_auth_failure_at_live_start_is_left_to_the_restart RED→GREEN, suite 374/374. Two existing gate tests re-expressed (FORCE_STAGE=live10; entering moved to cmd_run).
Final: minor (deferred): M4 the owner's position is dropped from `external` when its market is merely closed (not settled): an equity dip and the race unblocked until settlement.
Final: minor (deferred): M5 a hand trade on an exchange with an unresolved bot order is booked as the bot's fill at the order's limit.
Final: minor (deferred): M6 cancel-all runs twice at live start (cli scope check + executor.start); a 503 on the second is a crash event.
Final: minor (deferred): M7 a malformed fills reply (KeyError/TypeError in OrderFills.from_json) crashes the process and can crash-loop on restart.
Final: minor (deferred): M8 /status iterates `external` from the Telegram thread while reconciliation changes it: an occasional "Command failed".
Final: minor (deferred): M9 history's 20 reads/min plus the bot's 80 is the account's full 100: one extra command can cost the bot a 429.
