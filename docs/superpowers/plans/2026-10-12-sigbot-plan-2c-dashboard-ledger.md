# SDD ledger — plan: docs/superpowers/plans/2026-10-12-sigbot-plan-2c-dashboard.md
Spec: docs/superpowers/specs/2026-10-12-sigbot-dashboard-design.md (parent 2026-10-09-sigbot-design.md). Base main bc10446, branch plan-2c-dashboard.
Pre-flight (shared interfaces):
| T1 -> T3 | status:<mode> kv JSON {ts, stage, loss_stopped}; equity_series; connect_read_only | views.status / overview / feed_status read the same names | consistent |
| T1 -> T4 | Store.read_only, data_version, connect_read_only | server.Dash uses them | consistent |
| T2 -> T3 | replay/realized/trip_stats/baskets/section | overview & strategies use them | consistent |
| T2,T3 -> T4 | overview/trades_view/results_view(store,cfg,mode,now); status(store,cfg,now); feed_status(conn,now) | VIEWS + Dash.view | consistent |
| T4 -> T5 | FILES, STATIC, routes & JSON keys, make_server/serve | page + demo + page tests | consistent |
| T4 -> T6 | cmd_dash, exit 2 on ConfigError | unit RestartPreventExitStatus=2 | consistent |
Task 1: complete (commits bc10446..69d4167, tests: .venv/Scripts/python -m pytest -q -p no:cacheprovider → 444 passed in 35.79s)
Task 2: complete (commits 69d4167..29d7f18, tests: .venv/Scripts/python -m pytest -q -p no:cacheprovider → 452 passed in 35.97s)
Task 3: complete (commits 29d7f18..bcfff0c, tests: .venv/Scripts/python -m pytest -q -p no:cacheprovider → 473 passed in 35.71s)
Task 4: complete (commits bcfff0c..0205057, tests: .venv/Scripts/python -m pytest -q -p no:cacheprovider → 502 passed in 45.55s)
Task 5: Ruling: launch.json for the visual check went to C:/ABC/Competition/Susquehanna/.claude/launch.json (the session's working folder, outside the repo) instead of the repo's .claude/ + .git/info/exclude — the preview tool reads the session folder; nothing enters git — cost if wrong: none (a scratch file)
Task 5: visual check done (demo, dark+light, Overview/Trades/Results, filter, live S-NV trade appeared, no console errors; palette validator PASS light+dark; node --check ok)
Task 5: complete (commits 0205057..ac20716, tests: .venv/Scripts/python -m pytest -q -p no:cacheprovider → 506 passed in 47.54s)
Task 6: complete (commits ac20716..0a3b658, tests: .venv/Scripts/python -m pytest -q -p no:cacheprovider → 506 passed in 46.27s)
Final review: opus reviewer, 0 critical, 1 important, 8 minor; 506/506 at review; reviewer ran app.js in Node on empty/demo/odd data with 0 runtime errors.
Final: fixed I1 settings frozen at start (after a key/token/stage change the page showed the wrong gate and cap, and blanked the old secrets) — settings_from_env reloads .env on change and drops the cached views; README notes it — test_settings_follow_the_env_file + test_the_page_follows_new_settings_without_a_restart RED→GREEN, suite 509/509
Final: fixed M7 re-graded Important (a DASH_PORT typo stopped the trader at its next restart: int() ran in load_settings) — dash_port kept as text, parsed only in check_dash — test_a_dash_port_that_is_not_a_number_never_stops_the_trader RED→GREEN, suite 509/509 (test_dash_port_is_checked_only_by_the_dashboard now expects the text "80"/"8080")
Final: minor (deferred): M2 an unreadable feed.db makes /api/version fail, so the whole page stops loading (feed counter not guarded)
Final: minor (deferred): M3 switching Live/Practice keeps the old mode's numbers on screen until the new view loads; a failed load leaves them under the new button
Final: minor (deferred): M4 a JS render error is reported as "Can't reach the dashboard / SSH tunnel" instead of a drawing error
Final: minor (deferred): M5 your own live positions count at 0 when their book is wider than 0.10 or bid-less (no saved cost), so "Today" can show a false dip
Final: minor (deferred): M6 cli imports the dash package at module top: an import-time bug there would stop every command, the trader included (tests would catch it first)
Final: minor (deferred): M8 a sale the replay cannot match leaves a phantom replayed holding in Results' baskets/open totals (rare: reconciliation books corrections as fills)
Final: minor (deferred): M9 the dashboard keeps its first database connections: a replaced sigbot.db/feed.db shows the old file until sigbot-dash restarts
Final: Ruling: time-dependent views (24 h error count, gate day counts) stay frozen while the bot is stopped — the spec recomputes on database change; the header's status ages live — cost if wrong: a stale count while the bot is down, which the red "stopped" pill already flags
Final: Ruling: the equity chart's table shows the last snapshot per UTC day, not every 5-minute point — readable; the chart has the detail — cost if wrong: one table change
Final: Ruling: report/gate (and the bot's own gate check) crash on a sale the replay cannot match — pre-existing in report.py, not Plan 2c; the dashboard contains it — cost if wrong: `sigbot report` fails in that rare case
Final: Ruling: running `sigbot dash` as root could leave root-owned -wal/-shm files — README runs commands as `sudo -u sigbot`; the service runs as sigbot — cost if wrong: a permissions fix by hand
Final: Ruling: the Trades tab re-renders up to 5,000 rows each bot cycle and closes an open dropdown — within the plan's TRADES_SHOWN; acceptable for a check-in page — cost if wrong: a laggy Trades tab later in the tournament
Final: Ruling: the practice "Today" baseline goes stale once the bot runs live — the spec does not define practice figures during live trading — cost if wrong: one misleading tile in Practice view
Final: Ruling: section() logs a warning each recomputation while live_pnl fails — journal noise only — cost if wrong: noisy logs
Final: Ruling: package-data not verified by building a wheel (no offline setuptools) — standard form; the server install shows the page or a "files are missing" 500 at once — cost if wrong: one re-install after a pyproject fix
