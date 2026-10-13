# SDD ledger — plan: docs/superpowers/plans/2026-10-12-sigbot-plan-2b-realtime-feed.md
Spec: docs/superpowers/specs/2026-10-09-sigbot-design.md (reachable). Branch plan-2b-feed from main d529600; plan committed as cb33f46.
Pre-flight (shared interfaces):
| T1 -> T3 | Book.as_of/parse_version/parse_instant/_f, MarketInfo, Quote | state.py consumes the same names and types | clean |
| T1 -> T5 | SigApi.realtime_token/tournament_id/markets/quotes, KEY_PROBLEMS in sig.client | client.py + FakeApi use the same | clean |
| T2 -> T5 | protocol: connect, ws_url, channel_topic, join, heartbeat, access_token, parse, Msg, reply_status, broadcast, shape, describe, Closed, Conn | client.py uses exactly these | clean |
| T3 -> T4 | Held, Top, Trade, CheckResult(asked, compared, agreed, applied, missing) | store.py rows use these fields | clean |
| T3 -> T5 | FeedState methods + BatchResult fields | client.py uses on_batch/on_prices/mark_stale/mark_all_stale/due/known/set_markets/exchanges/books | clean |
| T4 -> T5 | FeedStore.record/event/minute/check/prune/check_disk, Minute | client.py | clean |
| T4 -> T6 | table + column names | report.py SQL | clean |
| T5 -> T6 | FeedClient(cfg, api, state, store), Settings.feed_* | cli.cmd_feed, test FakeFeed | clean |
| T6 -> T7 | `sigbot feed` command | sigbot-feed.service ExecStart | clean |
Task 1: complete (commits cb33f46..1b15f7c, tests: .venv/Scripts/python -m pytest -q → 380 passed in 32.32s)
Task 2: Ruling: websockets 17.1+ deprecates using connect()'s result without entering it (DeprecationWarning on send) — protocol.connect calls .__enter__() on it; 15/16 return the connection from __enter__ too, so the pin >=15,<18 still holds — cost if wrong: a warning in the log, nothing else
Task 2: complete (commits 1b15f7c..93dd4bf, tests: .venv/Scripts/python -m pytest -q → 389 passed in 45.09s)
Task 3: complete (commits 93dd4bf..98d53e2, tests: .venv/Scripts/python -m pytest -q → 405 passed in 32.62s)
Task 4: complete (commits 98d53e2..3c4a16d, tests: .venv/Scripts/python -m pytest -q → 409 passed in 32.66s)
Task 5: complete (commits 3c4a16d..850e08c, tests: .venv/Scripts/python -m pytest -q → 424 passed in 32.19s)
Task 6: complete (commits 850e08c..272a203, tests: .venv/Scripts/python -m pytest -q → 431 passed in 33.36s)
Task 7: complete (commits 272a203..315798b, tests: .venv/Scripts/python -m pytest -q → 433 passed in 32.84s)
Final review: dispatched (opus, whole branch d529600..315798b)
Final review: opus, whole branch d529600..315798b: 0 critical, 3 important (all plan-level; code matches the plan verbatim), 12 minor. Re-graded by effect: I1 (feed budget check in Settings._validate can stop the trader), I2 (any non-ok join = permanent refusal), I3 (feed-report YES for a dead feed / too few samples) stand as Important -> fix pass. Minors stay minor.
Final: minor (deferred): M4 one malformed markets_batch entry (e.g. trades: 5) raises and skips the rest of that message; recovered by the next gap/REST check
Final: minor (deferred): M5 unexpected-message count in feed-report stops at MAX_UNKNOWN=20 (events double as the counter)
Final: minor (deferred): M6 report omits duplicates/no-revision/bad-items/rest-error/mismatch counts; revisions persist across reconnects (each reconnect counts as a gap; a server-side revision reset would drop trades as duplicates until it passes the old revision)
Final: minor (deferred): M7 a REST top clears the version floor, so a late older pushed book can apply (self-heals at the next push or check)
Final: minor (deferred): M8 a quote missing from the REST reply drops the held book without a recorded row
Final: minor (deferred): M9 a duplicate batch flagged resyncRequired, or a re-sent batch without a revision, records its trades twice
Final: minor (deferred): M10 a push in flight when the REST check runs is scored as a disagreement (understates agreement)
Final: minor (deferred): M11 token-bucket bursts let bot+feed writes reach 31 in a 60-s window at a 28 cap (the feed writes ~once per 3 h)
Final: minor (deferred): M12 heartbeat/join intervals use the wall clock; an NTP step > 25 s could end a session spuriously
Final: minor (deferred): M13 sigbot-feed.service caps memory but not CPU (Nice/CPUWeight)
Final: minor (deferred): M14 untested: real Worker result arriving in a later session, malformed entry; test_deploy only checks strings
Final: minor (deferred): M15 a trade without a sequence also doubts the carried exchange's market siblings; "dropped" counts failed token mints
Final: Ruling: declined "Rulings 2-6, 10 (protocol details unproven offline, bulk REST tops, flattering agreement, no user channel, no trade backfill, install restarts the bot)" — plan rulings the owner approved; the first live run tests Ruling 2 — cost if wrong: as each ruling states
Final: Ruling: declined "string revisions/sequences treated as missing; nextExpiryAt ignored" — the API doc says numbers, and the expiry sweep pushes the book anyway — cost if wrong: a market in doubt until the next REST check (2 min)
Final: Ruling: declined "which scope POST /realtime/token needs; cmd_feed says the read scope is enough" — unknown offline; after live10 the key has read+trade anyway — cost if wrong: a misleading hint in one error message
Final: Ruling: declined "pre-existing: install stops the bot before pip; BAD_JSON quotes 80 chars of a non-JSON 2xx body" — documented / the token reply is JSON — cost if wrong: unchanged from Plan 2
Final: Ruling: declined "masked unit aborts the install; feed-report as root makes root-owned WAL files; full disk crash-loops the feed; first prune after long downtime runs on the loop" — unusual owner actions or self-recovering; README says sudo -u sigbot — cost if wrong: the feed (never the bot) needs a manual start
Final: note: the first RED run of test_feed_does_not_start_with_budgets_that_do_not_fit ran cmd_feed's real FeedClient once (one POST /realtime/token to the live API with the dummy key 'k'); the test now replaces FeedClient with a fake that fails if started
Final: fixed I1 (a feed setting could stop the trader: shared-budget and FEED_* checks moved from Settings._validate to config.check_feed, called by cmd_feed) — test_feed_settings_and_the_shared_budget (rewritten: load_settings accepts, check_feed rejects) + test_feed_does_not_start_with_budgets_that_do_not_fit RED→GREEN, suite 437/437
Final: fixed I2 (every non-ok join reply was a permanent refusal) — REFUSALS regex (Unauthorized|Too many channels); other join errors raise Disconnected — test_a_join_error_that_is_not_a_refusal_is_retried_soon RED→GREEN, suite 437/437
Final: fixed I3 (feed-report YES for a stopped feed or 3 samples) — span to now, "last record N ago", NOT YET when idle > 10 min or < 50 timed book changes / comparisons — test_a_feed_that_stopped_is_not_ready + test_a_verdict_needs_enough_evidence RED→GREEN (test_a_healthy_feed_is_ready now seeds 50 samples; test_a_weak_feed reads at the last record), suite 437/437
