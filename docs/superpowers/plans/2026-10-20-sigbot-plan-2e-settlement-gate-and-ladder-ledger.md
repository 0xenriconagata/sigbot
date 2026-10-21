# sigbot Plan 2e decision record (executor's ledger)

Branch plan-2e-settlement-gate-ladder from main 32be791 (546 tests). Spec: docs/superpowers/specs/2026-10-09-sigbot-design.md.
Pre-flight:
- Task 2 -> Task 4: both edit tests/test_gate.py and gate.py's docstring; Task 2 calls gate.check(stage, store, cfg, now) with no tournament_share, which Task 4's new signature keeps. No conflict.
- Task 3 -> Task 1/2/4: Task 3's arb_cap/fav_cap are consumed only inside Task 3 (risk, favourites, engine:262). No conflict.
Task 1: complete (commits 32be791..0d3581f, tests: .venv/Scripts/python -m pytest -q → 549 passed in 114.25s (0:01:54))
Task 2: Ruling: tests/test_cli.py's two report tests built from conv fills (the contested split, the unchecked fill) get STRATEGIES=arb,fav,conv; the basket one keeps the default — they test the report's split logic, which the gate line now limits to STRATEGIES — cost if wrong: two test configs
Task 2: complete (commits 0d3581f..1566068, tests: .venv/Scripts/python -m pytest -q → 552 passed in 113.51s (0:01:53))
Task 3: Ruling: the plan's "spec §3.4" for favourites is §3.5 (Favourites held to settlement; §3.4 is "Deliberately not doing") — amended §3.1, §3.5 (limits; and its gate line, which Task 2 changed) and the limits list — cost if wrong: a misplaced note
Task 3: Ruling: the live80 stake test calls fav.pick/entry_intent with replace(CFG, stage="live80") rather than copying the paper test whole — it asserts the same 860 shares, which the old code gives as 1,720 — cost if wrong: none
Task 3: complete (commits fdf4a76..9a0f1d0, tests: .venv/Scripts/python -m pytest -q → 560 passed in 116.52s (0:01:56))
Task 4: complete (commits 9a0f1d0..3ea277f, tests: .venv/Scripts/python -m pytest -q → 559 passed in 111.19s (0:01:51))
Final review: opus reviewer, 0 critical, 0 important, 4 minor; suite 559/559; "Ready to merge: Yes".
Final: minor (deferred): the dashboard's "Uncontested simulated P&L (what the live10 gate reads)" sits under the all-strategy round trips/locked lines and no longer equals their sum (app.js:429; the CLI line was relabelled)
Final: minor (deferred): app.js:346's "check with sigbot gate" verdict (open === null) can no longer appear: dead
Final: minor (deferred): with STRATEGIES=arb while favourites are still held, the early-exit capital bound (80% of arb_cap) can't be reached (engine.py:263)
Final: minor (deferred): engine.py's `from .report import settlement_value` is not in alphabetical import order
Final: Ruling: 1 day of live10 / 2 days of live40 are enough evidence — Ruling 7, the owner's choice with 14 days left — cost if wrong: a live fault found at 40k/80k instead of 10k
Final: Ruling: gates mark held favourites at the bid, not at fair — Ruling 4, conservative on purpose — cost if wrong: a gate opens a day later
Final: Ruling: no settlement figure on the dashboard — Ruling 2 defers it; /status and the daily summary carry it — cost if wrong: the dashboard alone still shows only sell-price equity
Final: Ruling: live80's gate reads cumulative live P&L with favourites at the bid (pre-2e) — ~-150 to -300 of spread vs locked basket profit; FORCE_STAGE=live80 is the override — cost if wrong: live80 a day late
Final: Ruling: 3% daily loss stop unchanged with 64k of baskets marked at mid — baskets are hedged, their mid barely moves — cost if wrong: an unneeded pause of entries for a day
Final: Ruling: conv's Kelly sizing on the full deploy cap if conv is re-enabled (pre-2e) — conv is off — cost if wrong: only if someone turns conv back on in live80
Final: Ruling: uneven basket legs count 0 in /status during a repair — Ruling 1, as locked_profit — cost if wrong: /status under-reads for up to 2 minutes
Final: Ruling: STRATEGIES="," prints "of  (" — the Plan 2d deferred minor stands — cost if wrong: one odd line
Final: Ruling: status_text reads engine state from the listener thread — pre-2e pattern, the added reads are atomic — cost if wrong: a rare failed /status reply
