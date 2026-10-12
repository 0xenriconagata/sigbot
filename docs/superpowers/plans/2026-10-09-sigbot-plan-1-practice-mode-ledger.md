<!-- Decision record of Plan 1's build: every ruling (with its cost if wrong), review outcome, and the deferred
     items and Plan 2/3 notes. Copied from the build workspace at merge; read it before writing Plan 2. -->
# SDD ledger — plan: docs/superpowers/plans/2026-10-09-sigbot-plan-1-practice-mode.md

Spec: docs/superpowers/specs/2026-10-09-sigbot-design.md (read; binding authority)
Branch: plan-1-practice-mode, started from main @ 0dec083 (MERGE_BASE)

## Pre-flight scan

Evidence behind the table: before the plan was written, every code block was run from a scratch copy: for each
task N, the files of tasks < N plus task N's tests were copied into an empty folder, the tests failed with the
exact error the plan states, then task N's implementation was added and the whole suite passed
(10, 22, 27, 58, 61, 76, 87, 97, 106, 114, 129, 134, 147, 154 tests after Tasks 1–14). A script also confirmed that
no file is created by more than one task (49 files, none shared).

### Cross-task rows (shared files or interfaces)

| Tasks | Producer → consumer | Found |
|---|---|---|
| 1 → all | `Settings`, `load_settings`, `STAGE_CAPS` used by 6–14 tests via `load_settings({...})` | consistent (incremental runs pass) |
| 2 → 3, 14 | `SigClient(api_key, base_url, ..., http=, sleep=)`, `SigError` | consistent |
| 3 → 4, 8, 9, 10, 11, 13 | `MarketInfo`, `Book`, `Level`, `Quote`, `flip`, `SigApi.smart_score()` | consistent |
| 4 → 5, 6, 9, 10, 13, 14 | `STATES`, `Race`, `Leg`, `Catalog.build`, `.market_of_exchange` | consistent |
| 5 → 6, 7, 13 | `RefQuote`, `KalshiClient`, `PolyClient`, `senate_dem_chances` | consistent |
| 6 → 7, 13, 14 | `MapRow`, `by_race`, `load_mapping` | consistent |
| 7 → 8 (store.record_fair test), 10, 13 | `FairValue`, `fair_value`, `source_probs` | consistent |
| 8 → 9, 10, 11, 13, 14 | `Holding(fair_entry)`, `Fill(fair)`, `Intent(fair)`, `direction`, `Store` kv/paper_checks, `Ledger.settle/snapshot/value(mark)` | consistent |
| 9 → 10, 11, 13 | `tick_down`, `walk`, `within`, `TICK`, arb functions; `exit_bar(allow_early=False)` | consistent |
| 10 → 13 | `exit_intent(h, fair, unc, quote, cfg, now)`, `Opportunity`, `entry_intent` | consistent |
| 11 → 13, 14 | `RiskManager`, `RiskState`, `PaperExecutor.execute/check_fills` | consistent |
| 12 → 13, 14 | `Control.request_cancel/take_cancel`, `Telegram`, `CommandListener` | consistent |
| 13 → 14 | `Engine(...)`, `.run`, `.status_text` | consistent |
| 14 → 15 | console script `sigbot`; README documents the commands | consistent |

### Per-task rows (does each task agree with itself)

| Task | Tests vs code | Files created vs touched | Found |
|---|---|---|---|
| 1 | 10 tests ↔ config.py | creates pyproject, .gitignore, .env.example, __init__, config, test | ok |
| 2 | 12 ↔ ratelimit, client | creates sig/__init__ | ok |
| 3 | 5 ↔ models, api | ok | ok |
| 4 | 31 ↔ catalog | ok | ok |
| 5 | 3 ↔ refs clients | creates refs/__init__ | ok |
| 6 | 15 ↔ mapping | ok | ok |
| 7 | 11 ↔ fair | ok | ok |
| 8 | 10 ↔ ledger_types, store, ledger | ok | ok |
| 9 | 9 ↔ book, arb | creates strategies/__init__ | ok |
| 10 | 8 ↔ convergence | ok | ok |
| 11 | 15 ↔ risk, paper | ok | ok |
| 12 | 5 ↔ notify | ok | ok |
| 13 | 13 ↔ engine | ok | ok |
| 14 | 7 ↔ analyze, cli | ok | ok |
| 15 | suite only ↔ deploy files, README | ok | Steps 5–12 need the owner (see ruling) |

### Rulings
- Ruling: work on branch `plan-1-practice-mode` in the main checkout instead of a separate worktree — a brand-new
  solo repo with nothing else in flight; a branch already keeps the work off `main` — costs nothing if wrong
  (the branch can be moved into a worktree at any time).
- Ruling: Task 15's implementer does Steps 1–4 only (deploy files, README, suite, commit); Steps 5–12 are owner
  actions (API key, Telegram, server) handled with the user after the final review — the plan marks them Owner and
  they need credentials the agent must never handle — costs a later hand-off if wrong.

## Progress
Task 1: implemented 0dec083..0182184 (files byte-identical to the validated code); review: spec ✅, 2 Important (plan-mandated)
Task 1: Ruling: fix `Settings` repr leaking SIG_API_KEY / TELEGRAM_TOKEN (field(repr=False)) — spec §6 says secrets never in logs; deviates from the plan's verbatim config.py, nothing downstream depends on repr — costs nothing if wrong
Task 1: Ruling: extend validation (arb_min_profit, conv_min_edge, conv_stop > 0; conv_exit_band, conv_unc_mult >= 0; every float finite; READ_BUDGET <= 100, WRITE_BUDGET <= 30) — a typo must not invert or silently disable trading; later tasks build Settings via load_settings defaults or dataclasses.replace, which these checks do not affect — costs a stricter config if wrong
Task 1: minor (deferred): env=None path (.env file read, precedence, empty-as-unset) untested; live40/live80 caps and missing TOURNAMENT_SLUG untested
Task 1: minor (deferred): parse type inferred from the default's runtime type (a float field with an int default would parse as int)
Task 1: minor (deferred): Settings validated only via load_settings (direct construction with a bad stage raises KeyError)
Task 1: minor (deferred): typing.Mapping/Optional instead of collections.abc / X | None
Task 1: fix round 1/5 (2 addressed, 0 open; commits 0182184..f1d80a7)
Task 1: complete (commits 0dec083..f1d80a7, review clean)
Task 2: implemented f1d80a7..26e3890 (byte-identical to validated code); review: spec ❌ (retry policy partly honoured), 5 Important (plan-mandated)
Task 2: Ruling: fix all five now (POST without idempotencyKey retries only RATE_LIMITED; non-dict `error` bodies handled; HTTP 429 always RATE_LIMITED; drain before the last-attempt raise; burst = budget // 10 so 80 → ≤ 88 and 25 → ≤ 27 per minute) — Plan 2 places real orders through this client, and a double order or a 429 storm costs real balance; Plan 1 has no POST callers, so nothing downstream breaks — costs slightly slower bursts if wrong
Task 2: Ruling: also fold in three one-line minors in the same lines (Retry-After 0 honoured, Retry-After clamped to 0–300 s and non-finite ignored, drain never shortens an existing longer drain) — cheaper now than a later round — costs nothing if wrong
Task 2: minor (deferred): READ_BUDGET near the 100 ceiling plus burst can exceed the account limit (config allows up to 100; defaults are safe)
Task 2: minor (deferred): additive 0–0.5 s jitter weakly de-correlates clients; magic numbers 90/30/0.5 not named; max_attempts <= 0 unvalidated; httpx.DecodingError escapes raw; UnsupportedProtocol retried as NETWORK
Task 2: minor (deferred): no tests for default 2/4/8 backoff or bucket concurrency; two tests don't assert sleeps; report overclaimed refill/ORDER_STATUS_UNKNOWN coverage
Task 2: fix round 1/5 (5 addressed + 3 one-liners, 0 open; commits 26e3890..a129c8d)
Task 2: minor (deferred): no committed tests for an unkeyed POST retried after 429, drain() non-shortening, NaN/inf/negative Retry-After; max_attempts=0 hits AssertionError
Task 2: complete (commits f1d80a7..a129c8d, review clean)
Task 3: implemented a129c8d..200d8e4 (byte-identical to validated code); review: spec ✅, 1 Important (plan-mandated)
Task 3: Ruling: validate side ∈ {yes,no} and action ∈ {buy,sell} in Book.ladder / Quote.entry_price / exit_price (ValueError otherwise) — a silent YES↔NO inversion costs money; every later caller passes lowercase literals, so nothing downstream changes — costs nothing if wrong
Task 3: Ruling: fold in the Minor repeated-pagination-cursor guard (raise SigError BAD_PAGINATION) — a 24/7 loop must not hang on a server bug; the engine already catches SigError — costs nothing if wrong
Task 3: minor (deferred): null myBalance/avgCost become 0.0; explicit null status becomes "None"; Quote has no from_json (api.py imports private _f); tournament_id property hides a network call; smart_score list() coercion; possible None bodies → AttributeError
Task 3: minor (deferred): tests only check ladder[0]; no tests for chunk sizes/dedupe/missingIds, limit/status params, book(), positions(), smart_score(), HeldPosition.from_json; E741/E731 style
Task 3: fix round 1/5 (2 addressed, 0 open; commits 200d8e4..9272f8e)
Task 3: complete (commits a129c8d..9272f8e, review clean)
Task 4: implemented 9272f8e..a4e86b9 (byte-identical to validated code); review: spec ✅, 2 Important (plan-mandated)
Task 4: Ruling: "win control of" is accepted only for a chamber (U.S. House / U.S. Senate / House / Senate); "control of the Pennsylvania Senate" (a state legislature) no longer parses as S-PA — trading the federal contract on a state-chamber title loses money — costs a missed race only if the tournament words a federal race as "control of <State> Senate", which is implausible
Task 4: Ruling: a race+party claimed by two open markets (e.g. a general and a runoff market both parsing to S-GA/D) is dropped entirely and both titles go to `unparsed` (plan kept the first by API order) — never trade a contract chosen by page order; costs not trading that party's race until the titles are told apart in catalog.py
Task 4: Ruling: fold in cheap minors in the same lines: curly apostrophe normalised, `_HOUSE` requires a real state code and a district ≥ 1, status compared case-insensitively, `_state` called once per branch — costs nothing if wrong
Task 4: minor (deferred): Alaska could appear as AK-AL and as "Alaska's 1st congressional district" (two keys); CHAMBERS constant unused; "7th congressional district race" / "PA-07 U.S. House race" / "majority of the U.S. House" not parsed (safe: unparsed); test_office lacks an S- key
Task 4: fix round 1/5 (5 addressed, 1 open — curly apostrophe: replace() was straight→straight, no U+2019 test; commits a4e86b9..1e734b8)
Task 4: fix round 2/5 (1 addressed, 0 open; literal U+2019 in source instead of the escape — functionally identical, verified by controller; commits 1e734b8..68ccb6f)
Task 4: minor (deferred): DC-AL now rejected (DC not in STATES; non-voting seat, not a tournament race)
Task 4: complete (commits 9272f8e..68ccb6f, review clean)
Task 5: implemented 68ccb6f..a764bb3 (byte-identical to validated code); review: spec ✅, approved, minors only
Task 5: minor (deferred, FLAG FOR FINAL REVIEW): quotes() is all-or-nothing — one malformed record or one failed chunk discards every reference quote in that refresh (engine keeps last quotes, so one bad market can stale all races); parse per record, skip with a log
Task 5: minor (deferred, FLAG FOR FINAL REVIEW): Polymarket midterm_events has no page cap / repeated-page guard and accepts a non-list body (only `sigbot map` calls it)
Task 5: minor (deferred): Kalshi retry sleeps after the final attempt, ignores Retry-After, does not retry transport errors; first-page-only series/events listings
Task 5: minor (deferred): DeFi Rate one non-numeric row aborts the read; client never closed; no follow_redirects on default clients
Task 5: minor (deferred): thin tests (retry path, >50 chunking, pagination, missing Polymarket side, request params); dedupe+chunk skeleton duplicated; depth mixes units across sources
Task 5: complete (commits 68ccb6f..a764bb3, review clean)
Task 6: implemented a764bb3..79b1bc3 (byte-identical to validated code); review: spec ✅, 3 Important (plan-mandated)
Task 6: Ruling: fix all three — load_mapping reads utf-8-sig (Excel BOM), strips/normalises fields, drops rows with blank race/party, treats blank status as auto and RAISES on an unknown status (a typo must never let discovery overwrite a pin); party_of returns a party only when exactly one is named — the mapping decides which fair value is traded, so silent mistakes cost money — costs a loud start-up error on a typo'd status if wrong
Task 6: Ruling: fold in cheap minors — which-party slugs matched exactly (optional -N suffix) instead of startswith; save_mapping writes a temp file then os.replace — costs nothing if wrong
Task 6: minor (deferred): json.loads/KeyError/ValueError on one odd market aborts discovery for all races; same-party markets in the best Kalshi event pick the first, not the deepest, and market status unchecked; merge drops auto rows absent from a partial discovery (caller must pass the full race list); HOUSEPARTY event tickers may lack -26; no KXCONTROL variants
Task 6: minor (deferred): test gaps — yes_sub_title path never asserted, no tests for question fallback, closed markets, H-XX-AL, reversed outcomes
Task 6: fix round 1/5 (5 addressed, 0 open; commits 79b1bc3..f9cc2a9)
Task 6: minor (deferred): stale mapping.csv.tmp left if a write fails midway; rows differing only by case now collapse (last wins); header names not stripped
Task 6: NOTE for Task 14: load_mapping now raises ValueError on an unknown status — the CLI should report it as a config error, not crash into a systemd restart loop
Task 6: complete (commits a764bb3..f9cc2a9, review clean)
Task 7: implemented f9cc2a9..ef5a112 (byte-identical to validated code); review: spec ❌ (cap, long shots), 3 Important (plan-mandated)
Task 7: Ruling: replace the weight clip with capped normalised shares (no source above 70%, excess to the others) and assert the exact 70/30 blend in the dominance test — the spec's cap is the guard against a thin one-tick book steering the fair value — costs a slightly different blend if wrong
Task 7: Ruling: the ask-only long shot (and the bid-only near-certainty) gets spread = half the gap to 0/1 (ask/2, (1-bid)/2), so asks up to 0.05 pass the 0.04 spread gate as the spec says — costs up to +0.0125 uncertainty on races with a long shot if wrong
Task 7: Ruling: fold in cheap safety minors — _mid_spread rejects non-finite or crossed quotes (bid > ask); fair_value ignores rows of other races — a NaN or crossed book must never become a fair value — costs nothing if wrong
Task 7: minor (deferred): two valid sources sharing < 2 parties give None instead of falling back to one source; future fetched_at counts as fresh; 0.01 spread floor and bid ≥ 0.95 branch untested; report overstated coverage
Task 7: fix round 1/5 (4 addressed, 0 open; commits ef5a112..c3a49a4; controller re-ran: 16 in test_fair, full suite green)
Task 7: minor (deferred): NaN depth passes the depth gate (q.depth < min_depth is False for NaN); bid-only near-certainty spread untested; fix report's pytest output was hand-formatted
Task 7: complete (commits f9cc2a9..c3a49a4, review clean)
Task 8: implemented c3a49a4..15d07ea (byte-identical to validated code); review: spec ✅, 1 Important (plan-mandated)
Task 8: Ruling: Store.commit_fill writes holding + cash + fill in one transaction; Ledger.apply/settle compute on a copy and change memory only after the commit — the ledger is the bot's money; a torn write after a crash corrupts the loss baseline and can double-settle — costs nothing if wrong
Task 8: Ruling: fold in cheap minors in the same code — reject fills with qty <= 0, an unknown action or a mode mismatch; settle only a booked, non-empty holding; value() rejects an unknown mark; the 0.10 wide-book boundary rounded; fills ordered by (ts, rowid); de-dup caches updated only after a successful write — costs nothing if wrong
Task 8: NOTE for Task 13: kv has no mode column — namespace the engine's kv keys by mode (paper vs live) or the paper day baseline leaks into the first live day
Task 8: minor (deferred): half_taken requires one fill of a complete half (a live executor that splits a conv-half into several fills never sets it — Plan 2); paper cash may go negative without the risk layer; no schema migration (positional INSERTs); Store has no close(); no .gitattributes (CRLF warnings)
Task 8: fix round 1/5 → bf55c14 (commit_fill one transaction, validation, settle guard, mark check, 0.10 rounding, fills by (ts,rowid), cache-after-write); re-review: all 7 addressed (rollback verified on the same connection with a scratch script), no new breakage; 135 passed (controller ran)
Task 8: Ruling: fix round 2 — Store._write uses `with self._lock, self.db:` so a batch that fails partway rolls back — round 1's cache-after-write made a retry possible, and a half-written batch in an open implicit transaction would be committed by the next commit_fill and then duplicated by the retry — costs nothing if wrong
Task 8: NOTE for Tasks 9–13: Ledger.apply now replaces the Holding object (no in-place mutation); a Holding taken from snapshot()/of() is stale after a fill — re-fetch after apply/settle
Task 8: fix round 2/5 → a9eb8de (_write in one transaction; partial-batch regression test; failed-write test asserts on the same connection); re-review: addressed, old/new behavior compared by scratch script, 4-thread no-deadlock check; 136 passed (controller ran)
Task 8: complete (commits c3a49a4..a9eb8de, review clean)
Task 9: dispatched implementer (haiku), BASE a9eb8de
Task 9: implemented a9eb8de..b6e59e6 (byte-identical to validated code; 145 passed, controller ran); review dispatched (sonnet)
Task 9: review: spec ✅ (entry/exit bars, NO limits, walk_sets regressions verified by reimplementing the reference bug), 2 Important (plan-mandated), 6 Minor
Task 9: Ruling: held_sets counts only strategy "arb" holdings — the planned engine already passes ledger.of("arb", race), but a public function that a conv NO holding on the same leg silently corrupts is one clause from safe — costs nothing if wrong
Task 9: Ruling: size_entry caps max_sets at ARB_MAX_SETS and treats max_sets=0 as zero (was `max_sets or cap`: 0 → 2000, 5000 → 5000); walk_sets truncates max_sets to int (a fractional cap looped forever — a hung trading cycle); size_entry/size_exit return [] when a leg's book is missing (was KeyError) — spec §3.1 caps sets at 2,000; a hang or crash in the cycle stops every strategy — costs nothing if wrong
Task 9: NOTE for Task 13: exit_bar(allow_early=True) alone can sell a basket that is still a buy — the engine must pass allow_early = capital_bound and screen_entry(...) is None (the reference engine does: check it at the Task 13 review)
Task 9: minor (deferred): basket limits are raw book prices, not clamped/ticked (fine for exchange books); uneven arb legs (e.g. 300/200) can never exit via held_sets — paper fills groups all-or-nothing; Plan 2's repair must even them out
Task 9: fix round 1/5 → a86b6d3 (held_sets arb-only; size_entry cap min(max_sets, ARB_MAX_SETS), 0 → none; walk_sets int cap; missing book → []; 4 tests incl k=3); 149 passed (controller ran); re-review dispatched
Task 9: re-review: all 4 addressed, no new breakage
Task 9: NOTE for Task 13: size_entry returns [] (not a smaller basket) when the capped max_sets is below MIN_ORDER_QTY (25)
Task 9: complete (commits a9eb8de..a86b6d3, review clean)
Task 10: dispatched implementer (haiku), BASE a86b6d3
Task 10: implemented a86b6d3..531b680 (byte-identical to validated code; 157 passed, controller ran); review dispatched (sonnet)
Task 11: pre-check: reference risk.py/paper.py + test_risk_paper.py run against current (post-fix) src in a temp copy — 15 passed; no interface drift from Task 8/9 fixes
Task 10: review: spec ✅, Approved, 0 Critical/Important, 7 Minor (NO side and Kelly verified by scratch run)
Task 10: Ruling: fold in Minor 1, 2 and 7 — NO-side entry/exit tests (a YES/NO mix-up inverts every price and nothing pinned the NO path), a price > 0 guard in opportunities() and kelly_qty() (one zero quote raised ZeroDivisionError and aborted the whole scan — reproduced), conv-time in the Intent.reason comment — the convergence strategy is where Plan 2's real orders go — costs one cheap fix round if wrong
Task 10: minor (deferred): entry limit can equal the bar exactly (plan-pinned 0.595); fair-stop limit is not tied to the bid (deliberate: no dumping into a thin bid); int(h.qty) truncates float noise; Opportunity.uncertainty unused
Task 10: NOTE for Task 13: take only the best opportunity per race (D YES and R NO are the same bet); always pass now= to exit_intent (None disables the time stop); the executor must accept exit sells below MIN_ORDER_QTY (dust); price stop fires on the bid alone when there is no last trade, and Quote.last has no timestamp
Task 10: fix round 1/5 → 1a9ec42 (price > 0 guard in opportunities/kelly_qty; NO-side entry/exit tests, values pre-checked by controller scratch run; conv-time in reason comment); 160 passed (controller ran); re-review dispatched
Task 11: dispatched implementer (haiku), BASE 1a9ec42 (parallel with the read-only Task 10 re-review; if that re-review needs a fix, it waits until Task 11 is committed)
Task 10: re-review: all 3 addressed (tests shown to discriminate a missing bid/ask or last flip), no new breakage
Task 10: complete (commits a86b6d3..1a9ec42, review clean)
Tasks 11–14: pre-check: reference modules + tests for Tasks 11–14 run on current src (with all Task 1–10 fixes) in a temp copy — full suite passes (no interface drift)
Task 11: implemented 1a9ec42..d35eafa (byte-identical to validated code; 175 passed, controller ran); review dispatched (sonnet)
Task 12: dispatched implementer (haiku), BASE d35eafa (parallel with the read-only Task 11 review; a Task 11 fix waits until Task 12 is committed)
Task 12: implemented d35eafa..6957f5c (byte-identical to validated code; 180 passed, controller ran); review dispatched (sonnet, security lens). Task 13 waits for the Task 11/12 reviews (it consumes both)
Task 11: review: spec ✅, Approved, 1 Important (plan-mandated), 9 Minor (exits never blocked, cap accumulation, equal-leg scaling, YES/NO ladders, contested logic verified by scratch)
Task 11: Ruling: PaperExecutor.execute keeps booked fills in `pending` (try/finally) and caps every sell at the held qty — an oversell (two exits on one holding) raised mid-batch, skipped every later intent (incl. other exits) and lost the booked fills from the contested check that gates going live — costs nothing if wrong
Task 11: Ruling: fold in — check_side() in the executor (it rebuilt ladders by hand, so an upper-case side was silently treated as NO); the daily loss stop trips at exactly 3% (spec "loss stop at 3%"; was strict <); tests for in-call cap accumulation, exits under the loss stop, the boundary, sell capping, failed-write pending, side check — prototyped by the controller in a temp copy: 185 passed — costs nothing if wrong
Task 11: minor (deferred): take() within one group over-claims when two legs share an exchange ladder (latent: baskets use one leg per exchange); sizing floors one share low at exact room (safe side); a missing quote counts as contested (conservative); contested is top-of-book only (no size in Quote); unequal-leg basket cost over-estimated (safe)
Task 11: NOTE for Task 13: RiskState.equity must be cash + ledger.value(quotes, mark="mid") (not the default exit mark) against the persisted 00:00 UTC baseline; call check_fills with the cycle's full quote map before execute
Task 11: NOTE for Plan 3: the net cap must drop to 0 from 16:00 ET Nov 3 — RiskManager has no clock yet
Task 12: review: spec ✅ on interfaces and chat authorization; ❌ secrets constraint; 2 Important (plan-mandated), 10 Minor
Task 12: Ruling: a logging.Filter on the "httpx" logger redacts the bot token from every httpx record (httpx logs each request URL at INFO and the URL holds the token) — Task 14's setup_logging already lowers httpx to WARNING, but any other entry point or a debug session at INFO would write the token every 25 s; the filter holds at any level — costs nothing if wrong
Task 12: Ruling: CommandListener.step handles each message in its own try/except and replies "Command failed" (a raising /status dropped a following /stop in the same batch); offset still advances so a bad command is not replayed forever — costs nothing if wrong
Task 12: Ruling: fold in Minor 4 (`"chat": null` wedged the listener on the same update forever, blocking /stop), Minor 6 (send caught only httpx.HTTPError: an InvalidURL escaped into the trading cycle), Minor 9 (disabled-Telegram test now fails on any request) — prototyped in a temp copy: 7/7, full suite passes — costs nothing if wrong
Task 12: minor (deferred): chat-id-only authorization (a group chat would let any member command the bot — README must say "your private chat id", Task 15); queued commands replay at boot; fixed 5 s retry (no backoff); one injected client serves both polls and sends (tests only); wall-clock alert limiter; paused/stopped set without the lock; no allowed_updates
Task 12: NOTE for Task 15: README must tell the owner to use their private chat id (a group id lets every member /resume)
Task 11: fix round 1/5 → c0d1175 (identical to controller prototype; 185 passed, controller ran); re-review dispatched
Task 12: fix round 1 sent (prototype-identical edits), after Task 11's fix commit
Task 13: pre-check of reference engine against queued notes: mid-mark RiskState equity ✓, check_fills before execute with the full quote map ✓, opps[0] per race ✓, allow_early = capital_bound and not still_a_buy ✓, now passed to exit_intent ✓; kv keys "day"/"day_start_equity" NOT namespaced by mode
Task 13: Ruling: the dispatch carries one deliberate deviation from the brief — kv keys become f"{ledger.mode}:day" and f"{ledger.mode}:day_start_equity" (smart_score stays account-level) — Plan 2 runs live on the same database, and a paper baseline on the first live day either loss-stops live trading at once or loosens the 3% stop; no test reads these keys — costs nothing if wrong
Task 11: re-review: all 4 addressed (sell-cap key, equal-leg min, try/finally re-raise verified by probe), no new breakage; fix report present (heading "Fix Round 1"; its test arithmetic says +10, actual +5 — controller's own run: 185)
Task 11: minor (deferred): a capped/zeroed sell leaves no log line; check_side is per group (a bad intent late in a batch raises after earlier groups booked — fail-loud, finally keeps pending)
Task 11: complete (commits 1a9ec42..c0d1175 excluding 6957f5c, review clean)
Task 12: fix round 1/5 → 57e2548 (identical to controller prototype; 187 passed, controller ran); re-review dispatched
Task 13: dispatched implementer (haiku) with the kv-namespacing ruling as 4 exact edits, BASE 57e2548 (parallel with the read-only Task 12 re-review)
Task 12: re-review round 1: items 1–4 addressed (httpx logs on the "httpx" logger itself in 0.28.1 — filter verified at INFO and DEBUG; non-string args fine); item 5 NOT addressed — the disabled-Telegram test could not fail (send's new catch-all swallows respx's unmocked error; unmatched calls are not counted)
Task 12: Ruling: fix round 2 — catch-all host route + `not route.called` in the disabled test; dedupe _RedactToken per token and give the log test a token no other test uses (a leftover filter from another test could mask a regression); guard getMessage() in the filter — prototyped: 7/7, and both tests now fail on the regression they target (send ignoring `enabled`; filter not registered) — costs nothing if wrong
Task 12: fix round 2 waits for the Task 13 implementer's commit (shared index)
Task 13: implemented 57e2548..cc30e4f (test byte-identical; engine identical to validated code except the 4 ruled kv edits; 200 passed, controller ran).
Task 12: fix round 2 sent after the Task 13 commit
Task 13: review dispatched (opus — highest-risk file; brief carries the 6 queued contracts)
Task 12: fix round 2/5 → 56a02f2 (identical to controller prototype; 200 passed, controller ran); re-review dispatched
Task 12: re-review round 2: all 3 addressed (each test reproduced failing on its target regression), no new breakage
Task 12: minor (deferred): a malformed record on the "httpx" logger (never produced by httpx itself) passes unredacted to logging's handleError, which prints its args to stderr
Task 12: complete (commits d35eafa..56a02f2 excluding c0d1175 and cc30e4f, review clean)
Task 14: Ruling: the dispatch carries one deliberate deviation (the Task 6 note) — cli._mapping(cfg) turns load_mapping's ValueError into ConfigError, every command uses it, and main() catches ConfigError around the command too ("Config error: ..." and exit 2, not a traceback); plus one test — a mistyped status in mapping.csv otherwise crashed every command with a traceback (and `run` crash-looped under systemd with no readable reason) — prototyped: 8 in the task files, 208 overall; the new test fails on the plan's cli.py — costs nothing if wrong
Task 14: dispatched implementer (haiku), BASE 56a02f2 (parallel with the read-only Task 13 review; a Task 13 fix waits for this commit)
Task 14: implemented 56a02f2..006d4db (analyze + its test byte-identical; cli + its test identical to controller prototype; 208 passed, controller ran)
Task 14: review dispatched (sonnet)
Task 15: Ruling: the dispatch adds one README sentence to the Telegram section (use a private chat with the bot, not a group: every group member could /resume or /stop it) — the Task 12 review's chat-id-only authorization note — costs nothing if wrong
Task 15: NOTE: the brief's "Expected: 154 passed" is stale (plan written before the review fixes); expected is the current suite count
Task 15: dispatched implementer (haiku) for steps 1–4 only (steps 5+ are the owner's), BASE 006d4db (parallel with the read-only Task 13/14 reviews)
Task 15: implemented 006d4db..37d1ec7 (service + install byte-identical, LF; README identical except the ruled sentence; 208 passed per implementer, suite unchanged by docs)
Task 13: review (opus): contracts 1–6 ✅ (mid-mark equity, check_fills before execute, opps[0], now passed, allow_early gate, per-mode kv, race ownership); ❌ 5 Important (all plan-mandated, each reproduced by a fake-only probe), 12 Minor
Task 13: Ruling: _roll_day saves the new day and baseline BEFORE building the summary, and _smart_score_line never raises (checks the reply is a list of dicts) — a JSON-object smart-score reply raised AttributeError mid-roll, the day never saved, and every restart crashed again at its first tick: exits never ran again — costs nothing if wrong
Task 13: Ruling: a failed book read skips only the order that needed it (alert "book-error"); _books_for returns None when any leg failed; arb/conv entry loops `continue` instead of `break` — one 404 on an entry candidate aborted the tick after exits were computed: spec §4 "exits are never blocked" — costs nothing if wrong
Task 13: Ruling: Kalshi and Polymarket refresh in separate try blocks (alerts per source); after any failure the next refresh waits REF_RETRY_S=60 s — a Polymarket outage discarded Kalshi's fresh quotes (no fair values within 120 s, spec §7), and a source stuck in retries slowed every cycle's exits — costs: Kalshi refresh slows to 60 s while the other source is down (still inside REF_MAX_AGE_S 120)
Task 13: Ruling: the fair-outage clock starts at the first cycle without a fair value (start-up included), and an empty mapping no longer counts as healthy — a mapping broken from day one never alerted — costs an hourly alert if the owner deliberately runs with no mapping
Task 13: Ruling: held exchanges are always quoted; a market-list refresh that loses a held market (not settled) or every open race is not trusted — the current catalog is kept, hourly alert "catalog-suspect"; status compared case-insensitively; any refresh exception (incl. malformed JSON) is caught and alerted — an empty/truncated list silently unquoted held positions (no price stop, loss stop blind) and a KeyError crashed the bot every 15 min — costs an hourly alert after the tournament ends
Task 13: prototyped by the controller: test_engine 18 (13 + 5 regressions), full suite 213; all 5 new tests fail on the committed engine
Task 13: minor (deferred): loss-stop alert repeats every 10 min all day; smart_score kv overwritten daily (no history; first day not recorded); summary header mid-marked vs status exit-marked; /status does not show KILL; no tests for run()'s error paths, NO/REFUND settlement, exits while paused; series carried across bot outages
Task 13: NOTE for Plan 2: take_cancel() clears the /stop request before cancel_all() runs — a failing cancel_all loses the /stop
Task 13: fix round 1 → sent to implementer (copy the two prototype files)
Task 13: fix round 1/5 → 2c4ee89 (identical to controller prototype; 213 passed, controller ran); re-review dispatched (opus, resumed)
Task 14: review: CLI half sound (live refused before network, SIGTERM, no secrets; ruled deviation correct and narrow); ❌ 2 Important in analyze.py (plan-mandated), 9 Minor. Reviewer disclosed: one scratch script let `sigbot run` reach the real API once with a dummy key and no .env → 401 INVALID_API_KEY; no credential involved; later scripts blocked sockets (to be reported to the owner)
Task 14: Ruling: gap attribution is signed — the tournament earns credit only for moving towards the reference, the reference only for moving towards the tournament; the share is clipped to 0..1 — |Δ| attribution credited a tournament moving AWAY (e.g. 40% instead of 0%), inflating the headline go/no-go number — costs nothing if wrong
Task 14: Ruling: an open episode counts as observed until end_ts = the last equity heartbeat or recorded quote (series store only changes); the closed-median line says "among the closed ones" — an unchanged open gap had observed_h 0 and dropped out of every "closed within N h" denominator, inflating the closure rate — costs nothing if wrong; bot-down gaps are still not detected (deferred)
Task 14: Ruling: fold in — cmd_run and cmd_map read mapping.csv before any network call; _mapping prefixes the path when the error lacks it (e.g. a cp1252 save); cmd_run passes sleep=stop.wait (prompt SIGTERM) — prototyped: 12 in the two files, 217 overall; all 4 new tests fail on the committed code — costs nothing if wrong
Task 14: minor (deferred): raw mids with no quality filter, Kalshi-only reference in analyze; cmd_analyze needs a live read and sees only open markets; exceptions before engine.run get no Telegram message; SigError tracebacks in check/map/analyze; report silent when no contested checks yet; map's "not found" count with pinned rows; tests for cmd_run/cmd_map/cmd_verify happy paths
Task 15: review: spec ✅ (unit, sandbox, .env 600, update safety, SIGTERM, Python 3.12 all checked); 2 Important (plan-mandated, README), 9 Minor
Task 15: Ruling: the server flow runs verify-map after map, and the README says how to carry a corrected mapping.csv to the server (scp + chown; map keeps manual/off rows) — the tarball excludes data/, so the owner's verified pins were silently lost and the server never cross-checked its fresh auto-mapping — costs nothing if wrong
Task 15: Ruling: the emergency-stop section says /stop and /pause last only until a restart; KILL is the durable stop (rm to clear; /resume does not); systemctl stop needs disable to survive reboot/update — the runbook implied all three were equivalent — costs nothing if wrong
Task 15: Ruling: fold in — install.sh refuses to run outside the unpacked project (it rsyncs ./ as root with --delete); code and venv root-owned, only data/ (700) and .env owned by sigbot; apt waits for the dpkg lock non-interactively; unit gets UMask=0077 and RestartPreventExitStatus=2 (a config error stays stopped instead of restarting every 30 s — the Task 14 review's note); README: tarball into the parent folder excluding .git/.superpowers, clean re-extract on update, .env created 600 before editing (never truncating an existing one), Telegram getUpdates before the bot polls + private window + /revoke, server restart wording, one bot per account, day-to-day server commands, exit-2 meaning, PowerShell/Git Bash, basket wording matches the spec (held to settlement) — costs: unverified on a real server until the owner's deploy step (systemctl status is the check)
Task 15: minor (deferred): extra systemd hardening (ProtectKernelTunables, RestrictAddressFamilies, …) — safe but unverifiable here
Task 15: fix round 1 waits for the Task 14 fix commit (shared index)
Task 14: fix round 1/5 → 79076c6 (identical to controller prototype; 217 passed, controller ran); re-review dispatched
Task 15: Ruling: add .gitattributes `* text=auto eol=lf` — core.autocrlf=true on the owner's PC would check deploy/install.sh out with CRLF after any fresh clone/checkout, and the README's tarball is made from the working tree: bash on the server would fail on `\r` — every tracked file is already LF in the index, so no renormalization — costs nothing if wrong (closes the Task 8 deferred .gitattributes minor)
Task 15: fix round 1 sent (4 prototype files incl. .gitattributes, LF verified by byte count), after the Task 14 fix commit; Task 14 re-review dispatched (resumed, told to block sockets)
Task 15: fix round 1/5 → 275dc5a (4 files byte-identical to controller prototype, LF in index and tree; 217 passed, controller ran)
Task 14: re-review: all 5 addressed (signed attribution fuzzed for mirror symmetry; end_ts errs conservative; mapping before network verified with sockets blocked), no blocking breakage
Task 14: minor (final review): analyze.run() now holds every series in memory to compute end_ts (use MAX(ts) queries / a first pass); stop.wait cannot be interrupted by Ctrl+C on Windows until the timeout (slice the wait into ≤1 s steps); no tests for main()→2, the path prefix, sleep=stop.wait
Task 14: complete (commits 56a02f2..79076c6 excluding 2c4ee89, review clean)
Task 13: re-review round 1: all 5 addressed under probes; NEW Important N1 — the catalog-suspect rule refused legitimate lists forever (tournament end: every market settled → 0 open races; a held market delisted → new races never picked up); Minor: shared _next_ref slowed the healthy source to 60 s; empty mapping alerted hourly after the tournament
Task 13: Ruling: fix round 2 — distrust a list only when known markets (held ∪ current catalog) are ABSENT from it (present-but-settled/closed is complete); accept after CATALOG_SUSPECT_MAX=4 refreshes in a row (~1 h) with a message (held ones stay quoted); per-source ref schedule; no fair-outage alert when there are no open races and no conv holdings — prototyped: test_engine 21, full suite 220; the 3 new tests fail on the round-1 engine — costs: a genuinely truncated list is trusted after ~1 h (held positions keep price stops)
Task 13: fix round 2/5 → 9c71d8a (identical to controller prototype; 220 passed, controller ran); re-review dispatched (opus, resumed)
Task 15: re-review round 1: Important 1 addressed; Important 2 partially — NEW: README said `systemctl disable` survives an update, but install.sh always re-enabled and restarted (a false assurance in the emergency-stop procedure); Minors: chown window under a running bot; code modes inherited from the archive; basket wording; no guidance when verify-map flags a race; apt-get update lock not covered by DPkg::Lock::Timeout; `cp .env.example .env` overwrites
Task 15: Ruling: fix round 2 — install.sh remembers whether the unit existed and was enabled, stops the bot before replacing code, and leaves a disabled bot stopped (enable+restart only on a first install or an enabled bot); umask 022 + chmod -R go-w,a+rX on the root-owned code; README: update/emergency wording to match, verify-map guidance, apt-lock re-run note, ".env once only", exact basket early-sale rule — costs: an update now briefly stops a running bot (it is restarted at the end)
Task 13: re-review round 2: N1 + both Minors addressed (P6 tournament end accepted at once, P7 Iowa picked up on the 4th refresh, counter reset path, per-source refs, outage alert still fires while conv positions are held), no blocking breakage
Task 13: minor (final review): N2 — a held market that stays missing re-enters `known` after acceptance, so every later list waits ~1 h again and Telegram gets ~2 messages/h (remember accepted-missing ids; a daily reminder instead); an API returning zero markets for good while nothing is held is accepted after 1 h and then silent; open races with no mapping alert hourly (by ruling)
Task 13: complete (commits 57e2548..9c71d8a excluding the Task 12/14/15 commits in between, review clean)
Task 15: fix round 2/5 → 063a459 (identical to controller prototype, LF; 220 passed, controller ran); re-review dispatched
Task 15: re-review round 2: all 4 addressed (set -e safety of the && guards, first-install path, failed-but-enabled update restarted, early exit after unit copy + daemon-reload), no blocking breakage
Task 15: minor (final review): `chmod -R go-w,a+rX /opt/sigbot` recurses into data/ and .env (.env 644 for a moment; data files stay 644 inside the 700 dir) — prune those two paths; a failed update leaves the bot stopped (README sentence or ERR trap); README should say `systemctl enable --now sigbot` to bring a disabled bot back; an update now sends "stopped"+"started" to Telegram
Task 15: complete (commits 006d4db..063a459 excluding the Task 13/14 commits in between, review clean)
All tasks 1–15 complete. Final whole-branch review: MERGE_BASE 0dec083, HEAD 063a459, package review-0dec083..063a459.diff (34 commits, 50 files); dispatched (opus)
FINAL REVIEW (opus, 0dec083..063a459): With fixes — 1 Critical, 5 Important, 12 Minor; architecture, ledger safety, failure isolation, YES/NO handling, secrets and deploy confirmed sound. Probes ran with sockets blocked, outside the repo.
Final: Ruling: C1 (spec defect, §3.2) — an entry is skipped when the side's exit price is already within one tick of its own price stop (fair − CONV_PRICE_STOP), and a race gets no new fair-value entry for CONV_STOP_COOLDOWN_H (new setting, default 12 h, from stored conv-stop fills so it survives restarts); spec §3.2 amended to say so — the fair-anchored price stop sat above the bid of any entry > ~5 points under fair: entry/stop churn every other cycle (probe), loss stop within hours, real losses in Plan 2 — costs: the largest gaps (> ~5 points) are not traded (they are also the likeliest stale/mis-mapped fair values)
Final: Ruling: I1 — PaperExecutor remembers the shares it took per (exchange, book side, YES price) across cycles and subtracts them from that level's displayed size; an entry is dropped when its price leaves the book; no time-based refill (conservative); the engine test that let a basket grow on the same liquidity is rewritten — spec §3 "honest simulation" held only for the first fill (probe: 27× real size, 0% contested) — costs: practice size understated when the maker refreshes the same level (conservative), memory forgotten on restart
Final: Ruling: I2 — paper_checks gains fill_ts (Store adds the column to an existing table on open); `report` prints realized P&L split uncontested/contested round trips, locked basket profit (sets × (legs − 1) − cost) split likewise, "no fills checked yet", and how contested is judged; spec §4 defines "uncontested simulated P&L" = uncontested realized round trips + uncontested locked basket profit — the go/no-go gate asked for a number nothing produced — costs nothing if wrong
Final: Ruling: I3 — analyze ignores quotes wider than REF_MAX_SPREAD (reference) or 0.10 (tournament), takes end_ts from MAX(ts) queries, and processes one series at a time — costs nothing if wrong
Final: Ruling: I4 — Kalshi and Polymarket quotes() skip a bad record or a failed chunk (logged with its keys) and raise only if every chunk failed — costs nothing if wrong
Final: Ruling: I5 — `sigbot check` also lists markets(status="any") counts by status and the settledWith values seen, reads one book and the Smart Score; the engine alerts every 6 h while the accepted catalog has zero open races — settlement/discovery depend on API behaviour never seen live — costs one extra API read per check
Final: Ruling: fold in M1 (loss-stop alert once per UTC day), M2 (/status shows KILL and LOSS-STOPPED), M3 (Smart Score kept per day), M4 (a malformed bulk-price reply raises SigError BAD_JSON, bad records skipped, non-finite numbers become None), M5 (CLI prints "API error"/"Network error" and exits 1 instead of a traceback), M6 (install.sh chmod prunes data/ and .env; README: enable --now, failed-update note), M8 (README: optional one-time test run on the server's Python 3.12), M10 (report says contested is top-of-book vs the fill's average), M12 (README du/df) — costs nothing if wrong
Final: deferred (Plan 2/3/never, per the reviewer's triage): M7 pinned deps, M9 events table, M11 per-race outage alert, Polymarket pagination guard, Task 6 discovery abort, READ_BUDGET+burst validation, N2 repeat-hour while a held market is missing; Plan 2: half_taken on split fills, raw basket limits, uneven-leg repair, price stop on an untimestamped last, take_cancel ordering, persisted pause/stop, paper_checks mode column, live sell cap at the exchange position, async live fills; Plan 3: net cap 0 from 16:00 ET Nov 3, NO/REFUND settlement tests
Final: ONE fix wave dispatched (opus) with the complete list: final-fix-brief.md; FIX_BASE 063a459
Final: fix wave → 063a459..2720cb3 (10 commits: C1, I1, I2, I3, I4, I5, M1–M3, M4, M5, M6/M8/M12); 252 passed (controller ran); LF; install.sh bash -n ok
Final: Ruling: accept the C1 consequence the fixer flagged — with rule 1, a single-source entry (uncertainty +0.01) fits between "bid at least a tick above the stop" and "ask past the bar" only on a tight tournament spread, so single-source races trade rarely; the engine fixture's D market moved to 0.58/0.585 accordingly — single-source entries are already half-size and less trusted; anchoring the price stop at the entry price instead would be a bigger spec change for Plan 2 to weigh — costs: fewer single-source convergence trades
Final: NOTE: checks recorded before I2 have no fill_ts and would count as uncontested — no practice DB exists yet (the owner has not run the bot), so this only matters if one is created before this branch is used; the handover says to start from an empty data/
Final: scoped re-review dispatched (opus, the final reviewer resumed), package review-063a459..2720cb3.diff
Final: scoped re-review: all 16 ruled findings ADDRESSED (churn probe 0 fills; 120-share probe holds 120 sets, was 3,298); the fixer's 4 concerns acceptable; NEW Important N1 — I4's per-chunk tolerance makes each failing chunk pay its own retries/timeouts: a full Kalshi 503 or Polymarket hang stalls every cycle ~3 min before exits (600 tickers, 12 chunks); Minors: find -exec chmod follows venv symlinks (harmless), partial chunk failures never alert, last cycle's fills before a restart are never checked
Final: Ruling: no second fix wave (process cap) — N1 is load-bearing (delays exits during any reference outage) and is surfaced to the owner at finishing as a recommended fix before deploy (stop requesting further chunks after a transport error, 429 or ≥ 500; Kalshi price reads single-attempt; two tests); the three Minors are parked — costs: if deployed without N1's fix, exits and price stops run about every 4 min instead of 15 s during a reference outage
Final: N1 fixed at the owner's request (7dada15): source_down (transport error, 429, >=500) ends a source's price run, earlier chunks kept, raises when none succeeded; Kalshi price reads single-attempt; discovery keeps retries (no sleep after the last attempt). Probe: 600-ticker full outage = 1 request, 0 s sleep (was 48 requests, 180 s)
Final: N1 scoped re-review: Spec ✅, Quality approved; Minors 1-3 folded in (7f5419b: exhaustion test, Poly 503 case, keyword-only attempts); 259 passed
Final: Ruling: reviewer Minor 4 parked — a mid-run outage after >=1 good chunk counts as success (no 60 s back-off, no alert), so a Polymarket hang on a later chunk costs up to one 15 s timeout per cycle — costs: exits up to 15 s late per cycle in that rare partial hang
Final: complete — final review clean (C1, I1-I5, M1-M6, M8, M10, M12, N1 fixed)
