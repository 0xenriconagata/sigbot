# SDD ledger — plan: docs/superpowers/plans/2026-10-14-sigbot-plan-2d-baskets-and-favourites.md
Spec: docs/superpowers/specs/2026-10-09-sigbot-design.md. Base main ea99296, branch plan-2d-baskets-favourites. Fixes after the review: d18be90 (541 tests).

Setup: Ruling: branch plan-2d-baskets-favourites in the main checkout, no separate worktree — the plan's Global Constraints say so and Plans 2/2b/2c were built this way — cost if wrong: none (main untouched until a merge the owner approves)

Pre-flight (interfaces; the whole plan was dry-run on 2026-10-14 in a throwaway worktree, every step applied, 539 tests):
- T1 -> T2: Settings.arb_cap_frac/fav_cap_frac/net_cap_frac consumed by RiskManager._room — names match. Clean.
- T1 -> T3: Settings.fav_min_fair/fav_min_edge/fav_exit_fair/fav_stake_frac/fav_depth_frac/fav_skipped, deploy cap — match. Clean.
- T1 -> T4: Settings.enabled checked by _fav_entries like _arb_entries/_conv_entries. Clean.
- T2 -> T4: Engine._room_for(strategy, race, min_cost, exchange_id=None, side=None) -> bool used by _fav_entries. Clean.
- T3 -> T4: favourites.eligible/pick/entry_intent/exit_intent, Pick.ret/.price/.exchange_id/.side/.single_source. Clean.
- T3/T4 -> T5: strategy "fav", reasons fav-entry/fav-exit/fav-stop, Holding.fair used by expected_at_settlement. Clean.
Task 1: Ruling: test_a_strategy_left_out... passes before the engine change — expected by the plan (it guards exits for a strategy left out, the race it trades is already held) — cost if wrong: none
Task 1: complete (commits ea99296..3f357ee, tests: .venv/Scripts/python -m pytest -q → 517 passed in 70.54s (0:01:10))
Task 2: complete (commits 3f357ee..a2ed6d9, tests: .venv/Scripts/python -m pytest -q → 524 passed in 81.87s (0:01:21))
Task 3: complete (commits a2ed6d9..abca72d, tests: .venv/Scripts/python -m pytest -q → 532 passed in 80.24s (0:01:20))
Task 4: complete (commits abca72d..e5922ac, tests: .venv/Scripts/python -m pytest -q → 537 passed in 62.13s (0:01:02))
Task 5: note: page check on the demo (dash-demo, port 8765): Overview 'Profit by strategy' has Baskets/Favourites/Fair value (favourites: realized +9, at the bid -12, expected at settlement +51 = 600x0.045 + 600x0.04); Results: 3-entry legend, Favourites column (+9 on 10-15); Trades names favourite entry/exit; dark + light; 375 px: no page-level horizontal scroll; no console errors
Task 5: complete (commits e5922ac..f999ab0, tests: .venv/Scripts/python -m pytest -q → 539 passed in 82.57s (0:01:22))
Task 6: Ruling: .env.example (not in the plan's file list) still showed `# NET_CAP_FRAC=0.25` as the default — set it to 0.10 and added commented STRATEGIES and FAV_SKIP_STATES lines — an owner copying the example would otherwise re-set the old net cap — cost if wrong: none (comments only)
Task 6: Ruling: the §3.4 replacement text is re-wrapped to fit the bullet's two-space indent and the 120-character limit; the words are the plan's — cost if wrong: none
Task 6: complete (commits f999ab0..c13e22c, tests: .venv/Scripts/python -m pytest -q → 539 passed in 47.24s)
Final review: opus reviewer (fresh context), range ea99296..c13e22c: 0 critical, 2 important, 8 minor; verdict "with fixes".
Final: fixed fav-stop dumping far under the fair value in a pulled book (floor = tick_down(fair - FAV_MIN_EDGE); no intent when the bid is under it) — test_a_stop_never_sells_far_under_the_fair_value RED→GREEN, suite 541/541
Final: fixed a basket race skipped for the read budget being taken by a favourite (added to `claimed`) — test_a_basket_race_left_unread_is_not_given_to_a_favourite RED→GREEN, suite 541/541
Final: Ruling: reviewer minor 3 (fair-outage alert "ignores favourites") checked and kept Minor — the outage guard is `catalog.races or ledger.of("conv")`, so the alert still fires with only favourites held; only its wording ("Only price stops protect open positions") is off — cost if wrong: a misleading line in an alert
Final: minor (deferred): live40's gap study still tests the switched-off conv strategy; README "Go live" should say its FAIL is expected and FORCE_STAGE=live40 is the owner's call
Final: minor (deferred): STRATEGIES="," opens nothing silently; FAV_SKIP_STATES="," skips no state (Ruling 9 says empty keeps the default)
Final: minor (deferred): fair-outage alert text says only price stops protect positions; favourites have none
Final: minor (deferred): candidates that can never buy (thin book under the bar; paused/KILL/loss-stopped) are still read every cycle
Final: minor (deferred): the pre-read room check costs fav/conv minimum orders at the ask, approve() at the bar (≈0.4 SUSQ band)
Final: minor (deferred): NO on an Independent / non-D/R leg has direction 0 and escapes the net cap (pre-existing; e.g. NE Senate)
Final: minor (deferred): spec §3.5 sits before §3.4 (cosmetic)
Final: minor (deferred): test gaps: fav entry skipping _blocked/claimed races; fav exits with fav left out of STRATEGIES; 3-leg basket minimum-cost check
Final: Ruling: daily loss stop tripped by a correlated markdown of favourites — stands (spec §4 unchanged; needs a ~19-point drop across 16k of favourites) — cost if wrong: a day without new baskets
Final: Ruling: 17 legacy conv positions keep their own exits — stands (plan Ruling 2) — cost if wrong: practice P&L noise until they close
Final: Ruling: a favourite with no fresh fair value is unmanaged and there is no flatten command — stands (plan Ruling 8; the outage alert fires; Plan 3 owns flattening) — cost if wrong: a stop missed during an outage
Final: Ruling: FAV_SKIP_STATES composition — stands (plan Ruling 9; close-out rule unconfirmed) — cost if wrong: some favourites left alone or some unresolved at noon Nov 4
Final: Ruling: favourites 0.85–0.90 on election night — Plan 3 — cost if wrong: none now
Final: Ruling: favourites marked at the bid in live P&L — stands (plan Ruling 10) — cost if wrong: live40 gate held closed, FORCE_STAGE overrides
Final: Ruling: correlated stops forcing reads beyond MAX_BOOKS_PER_TICK — stands (spec §4: exits always get their read; the token bucket throttles) — cost if wrong: a slower cycle
Final: Ruling: no confirmation before a single-source favourite stop — stands (matches conv's fair stop; the new floor bounds a glitch's cost to ≈FAV_MIN_EDGE) — cost if wrong: a 1.5-point exit on a glitch
Final: Ruling: a bad STRATEGIES/FAV_SKIP_STATES also stops the feed and dashboard — stands (pre-existing for every trader setting) — cost if wrong: one restart after fixing .env
Final: Ruling: paper fills apply FAV_DEPTH_FRAC to the total, live remainder rests 15 s at the bar — stands (pre-existing executor design shared with conv) — cost if wrong: paper slightly optimistic on deep walks
Final: Ruling: tests that change engine.cfg leave engine.risk.cfg on the old settings — stands (test-only) — cost if wrong: none in production

Pre-merge review (owner asked for it, 2026-10-15): opus reviewer, fresh context, range ea99296..78421c3: 0 critical, 2 important, 2 minor; verdict "with fixes".
Final: fixed a thin-book basket candidate read every cycle and (via the d18be90 reservation) locking out every lower basket race for baskets and favourites — candidates whose books held nothing to buy are skipped for UNSIZABLE_S (300 s) while their quotes stand, for baskets (keyed on the legs' bids) and favourites (keyed on exchange, side, ask); the reservation now applies only to a budget skip of a race the budget could ever read, not to a failed read — test_a_thin_basket_is_not_read_again_while_its_quotes_stand and test_a_thin_favourite_is_not_read_again_while_its_quote_stands RED→GREEN, suite 545/545 (this also covers the first review's deferred minor 4 for arb and fav; conv, off by default, is not memoised)
Final: fixed "expected at settlement" going stale without bound once the stop floor holds a favourite whose reference fell (plan Ruling 11 relied on the 0.85 stop) — the engine saves each favourite's latest side fair value in kv `<mode>:fav_fair` (only on change; the last value stands through an outage); report and dashboard use it, falling back to the entry fair value, and the report line says which — test_expected_at_settlement_follows_the_reference and test_favourites_expected_at_settlement_uses_the_latest_fair_value RED→GREEN, suite 545/545
Final: Ruling: README/spec now say plainly that at the usual bias the fair-value stop is rare and a favourite whose reference falls is mostly held to settlement — the reviewer's point that the old wording hid this — cost if wrong: none
Final: minor (deferred): conv entries are not memoised like arb/fav (conv is off by default)
Final: Ruling: reviewer minor 3 (a race that can never be read is reserved every cycle) — fixed by the same change (no reservation on a failed read or a race with more legs than MAX_BOOKS_PER_TICK) — cost if wrong: none
