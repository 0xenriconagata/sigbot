# sigbot

Automated trader for the **Susquehanna Predictions Cup – Midterm Elections** (Oct 1 – Nov 4, 2026, 12:00 ET),
using the official Super Market API. Goal: a steady top-percentile finish with a clean trading record.

> **Status: finished.** The tournament ended on 2026-11-04. The bot traded the tournament's own currency
> (100,000 SUSQies to start; not real money) live for 14.5 days and finished at **108,841.62 (+8.84%), rank 550 of
> 1,969**: baskets +3,915, favourites +4,648. What worked and what did not:
> [`docs/reviews/2026-11-09-final-review.md`](docs/reviews/2026-11-09-final-review.md).
>
> The rest of this page is the operating manual as it stood while the bot was running. Nothing here is financial
> advice.

**Where the project stands, where each rule lives and what comes next: [`docs/PROJECT.md`](docs/PROJECT.md).**

It runs these strategies, all of which only take orders already on the book. `STRATEGIES` says which may open new
positions (default `arb,fav`); whatever any of them holds is always managed.

- **Baskets (risk-free):** when a race's party markets have YES bids adding up to more than 1, buy NO on every
  party. One of them must lose, so the basket pays at least `k − 1` per set. Baskets are held to settlement; they
  are sold early only for more than they will pay at settlement or, when most of the basket budget is tied up, for
  at least half of the profit they locked in. Baskets may use what the favourites' cap leaves (60% of the stage's
  cap up to live40, 64,000 in live80), and a race already at its limits never uses up the cycle's order-book reads.
- **Favourites (held to settlement):** fair value = Kalshi + Polymarket prices (real money), blended. The
  tournament prices favourites a few points under real money and long shots over it, and that gap does not close for
  days. So the bot buys a side that real money prices at 0.90 or more when the tournament sells it about 2.5 points
  cheaper (more with only one source), 2% of the cap per race (half with one source, 40% of the cap in all, the cap
  counted at most 40,000: `FAV_SIZING_CAP`; `FAV_*` settings), and holds it until the race resolves. It sells early
  only when the tournament pays the fair value, or when real money drops the side under 0.85 and the tournament
  still bids near the new fair value. Since the tournament usually bids a few points under real money, that second
  sale is rare: a favourite whose reference falls is mostly held to settlement. Never on chamber control, and never
  in AK, AZ, CA, GA, LA, ME, NV, OR or WA (`FAV_SKIP_STATES`: slow counts and runoffs could leave a race unresolved
  when the tournament ends). Expect favourites to look slightly negative at the bid until they settle: `sigbot
  report` also shows what they should pay at their latest fair values.
- **Fair value (short holds): removed 2026-10-21.** It bought when the tournament was a few points under real money
  and waited for the gap to close. In practice the gaps did not close (a steady favourite–longshot bias), and it lost
  −1,044 on 45 round trips. Its code and its gap-study tools (`sigbot analyze`, `sigbot history`) are gone; what it
  still held is held to settlement, and its past results still show in `sigbot report` and the dashboard.

The net-direction limit (`NET_CAP_FRAC`, Democrat-direction minus Republican-direction cost) is 10% of the cap, so
the favourites stay roughly balanced between the parties.

It starts in **practice mode** (`STAGE=paper`): it reads real prices and books, fills its own orders on paper against
the real order book, and reports, but never sends an order. **Live trading** (`STAGE=live40`, then `live80` and
`live100`, the whole balance) sends real orders; each stage opens only when its gate's evidence is in (see [Go live](#go-live)).

## Run it on your PC (to try it)

Commands are for PowerShell or Git Bash (not cmd.exe). On Linux/macOS use `.venv/bin/` instead of `.venv/Scripts/`.

```bash
python -m venv .venv
.venv/Scripts/python -m pip install -e ".[dev]"
cp .env.example .env              # once only (it would overwrite your .env); fill in SIG_API_KEY, TOURNAMENT_SLUG
.venv/Scripts/sigbot check        # key works? races found? titles not understood?
.venv/Scripts/sigbot map          # match races to Kalshi + Polymarket -> data/mapping.csv
.venv/Scripts/sigbot verify-map   # cross-check Senate fair values against DeFi Rate
.venv/Scripts/sigbot run          # practice loop (Ctrl+C to stop)
.venv/Scripts/sigbot report       # practice results, incl. the share of fills that were "contested"; live results
.venv/Scripts/sigbot gate         # is the next stage open? the evidence, check by check
.venv/Scripts/sigbot feed         # the realtime feed recorder (Ctrl+C to stop; on a server it is its own service)
.venv/Scripts/sigbot feed-report  # what the feed has recorded, and whether it is ready for election night
.venv/Scripts/sigbot dash         # the dashboard on http://localhost:8080 (Ctrl+C to stop)
.venv/Scripts/python -m pytest    # tests
```

`check` and `map` share the account's API budget (100 reads a minute across all keys) with a running bot: a 429
costs the bot a full minute, so run them sparingly while it is live (`gate` and `report` make no API call).

The API returns 403 until the account has a confirmed email, has accepted the current Terms, and has a
complete Predictions Cup registration (state/territory). `sigbot check` tells you which one is missing.

## Run it 24/7 on a server

1. Rent a small Ubuntu 24.04 server (1 vCPU / 1–2 GB is plenty), in or near the country you live in.
2. On your PC, stop any `sigbot run` there (one bot per account: two would share the API budget and the Telegram
   bot), then pack the code into the parent folder, so the archive never packs itself:
   `tar czf ../sigbot.tgz --exclude=.venv --exclude=data --exclude=.env --exclude=.git --exclude=.superpowers .`
3. Copy and install:
   ```bash
   scp ../sigbot.tgz root@SERVER:/root/
   ssh root@SERVER
   rm -rf /root/sigbot-src && mkdir -p /root/sigbot-src && tar xzf /root/sigbot.tgz -C /root/sigbot-src
   cd /root/sigbot-src && bash deploy/install.sh
   ```
   If it stops on an apt lock (a fresh server still updating itself), wait a minute and run the last line again.
4. Create the settings file on the server, private from the start, then fill it in (same content as your local
   `.env`):
   ```bash
   [ -f /opt/sigbot/.env ] || install -m 600 -o sigbot -g sigbot /dev/null /opt/sigbot/.env
   nano /opt/sigbot/.env
   ```
5. If you corrected `data/mapping.csv` on your PC (`status=manual` or `status=off` rows), copy it over before the
   next step: on your PC `scp data/mapping.csv root@SERVER:/opt/sigbot/data/`, then on the server
   `chown sigbot:sigbot /opt/sigbot/data/mapping.csv`. `map` keeps manual and off rows.
6. Optional, once before the first start: run the tests on the server's own Python (pytest goes into a throwaway
   venv, not into the bot's):
   ```bash
   python3 -m venv /tmp/t && /tmp/t/bin/pip install -q '/root/sigbot-src[dev]'
   cd /root/sigbot-src && /tmp/t/bin/python -m pytest -q
   ```
   Then build and check the mapping, and start:
   ```bash
   cd /opt/sigbot
   sudo -u sigbot .venv/bin/sigbot check
   sudo -u sigbot .venv/bin/sigbot map
   sudo -u sigbot .venv/bin/sigbot verify-map
   systemctl start sigbot sigbot-feed sigbot-dash && journalctl -u sigbot -f
   ```
   If `verify-map` flags a race, fix its row in `/opt/sigbot/data/mapping.csv` (the right ticker or token with
   `status=manual`, or `status=off` to drop that source) before `systemctl start sigbot`.
7. Updating later: repeat steps 2–3. The install stops all three services (the bot, the feed recorder and the
   dashboard, see [Realtime feed](#realtime-feed-recording-only) and [Dashboard](#dashboard-view-only)), replaces
   the code and starts them again; a service you disabled (`systemctl disable sigbot`) stays stopped. Your `.env` and `data/` (databases, mapping, KILL file) are never
   overwritten. If the install stops with an error, all three stay stopped: fix the cause and run it again (or
   `systemctl start sigbot sigbot-feed sigbot-dash`).

### Day to day on the server

Run `sigbot` commands as the `sigbot` user from `/opt/sigbot` (run as root, they could leave files in `data/` that
the service cannot write):

```bash
systemctl status sigbot --no-pager         # running?
journalctl -u sigbot -n 100 --no-pager     # recent log (also in /opt/sigbot/data/sigbot.log)
cd /opt/sigbot && sudo -u sigbot .venv/bin/sigbot report
cd /opt/sigbot && sudo -u sigbot .venv/bin/sigbot gate
systemctl status sigbot-feed --no-pager    # the feed recorder running?
cd /opt/sigbot && sudo -u sigbot .venv/bin/sigbot feed-report
systemctl status sigbot-dash --no-pager    # the dashboard running?
du -sh /opt/sigbot/data; df -h /           # disk used by the database and logs; space left on the disk
```

If the service stops with exit code 2, it found a configuration problem (a bad `.env` or `mapping.csv`) and will
not restart by itself: the log says what is wrong. Fix it, then `systemctl start sigbot`.

## Go live

Live trading sends real orders with your tournament balance, from the server only (never from two machines).

1. After 2 days of practice on the server, look at the evidence:
   ```bash
   cd /opt/sigbot && sudo -u sigbot .venv/bin/sigbot gate
   ```
   `gate` must say `Gate for live40: OPEN`.
2. On the tournament site create a new API key with the **read and trade** scopes (My Profile -> API Keys). In
   `/opt/sigbot/.env` replace `SIG_API_KEY` with it and set `STAGE=live40`, then
   `systemctl restart sigbot sigbot-feed` (both read the key; the dashboard notices the change by itself).
   Telegram's start message now says `LIVE stage=live40`. Then revoke the old read-only key on the site.
3. Moving up: when `sigbot gate` shows the next gate OPEN (live80: 2 clean days in live40 and live P&L >= 0;
   live100: 1 clean day in live80 and live P&L >= 0), set `STAGE` to it and restart. live100 may use every SUSQie
   (no cash is kept back unless `CASH_FLOOR` is set). A gate is checked once, when
   its stage first starts. `FORCE_STAGE=live40` (for example) in `.env` starts that one stage although its gate is
   closed: your call. It does not open any later stage.

What changes once it is live:
- Every order is a limit order that takes what the book shows and expires after 15 s. When the bot starts, and
  on `/stop`, it cancels **every** resting order in the tournament, including any you placed by hand.
- Every minute it compares the exchange's positions and balance with its books. Positions you hold yourself are
  left alone and the bot stays out of those races. If its own positions differ from the exchange, it corrects its
  books, pauses new entries and tells you: look at `sigbot report`, then send `/resume`.
- New entries wait until the positions have been read once after a start, and pause while they cannot be read for
  more than 5 minutes (exits go on). This one resumes by itself when the reads work again.
- Do not trade by hand in a race the bot holds: that looks like a mismatch and pauses it.
- A basket whose legs filled unevenly is completed within 2 minutes if that stays near break-even; otherwise the
  extra shares are sold and you get a message.
- Do not switch back to `STAGE=paper` while live positions are open: practice mode does not manage them. To stop
  trading, send `/stop` (exits go on) and let the positions close.

## Realtime feed (recording only)

A second service, `sigbot-feed`, keeps the tournament's realtime feed open. The feed carries every market's book,
pushed within about a second of each change. The service checks it against the REST prices every 2 minutes and
records what it sees in `data/feed.db`. It never trades, and the bot does not use it yet: it is the groundwork for
election night, when polling every 15 seconds is too slow. `sigbot feed-report` shows how reliable and fast the
feed has been, and whether it is ready for election night.

- It has its own share of the account's API budget: 10 reads and 2 writes a minute (`FEED_READ_BUDGET`,
  `FEED_WRITE_BUDGET`). With the bot's they may not exceed 90 and 28; the feed checks that when it starts, so a
  feed setting never stops the bot. Its token costs one write every ~3 hours.
- Both services read the same `.env`. After changing it (a new key), restart both:
  `systemctl restart sigbot sigbot-feed`. A key the feed cannot use stops it (exit code 2) until then.
- Recordings older than 14 days are deleted (`FEED_KEEP_DAYS`). With less than 2 GB free on the disk it stops
  recording books and trades.
- To do without it: `systemctl disable --now sigbot-feed`. The bot runs the same without it.

## Dashboard (view only)

A third service, `sigbot-dash`, serves a private page with what the bot is doing: its state, account value,
positions, trades and results, for practice and live separately. While the page is open it updates itself within
about 2 seconds of anything the bot records. It only reads the bot's records: it cannot change, slow or stop the
trader, and it makes no API calls.

It listens on the server itself only (127.0.0.1:8080), so nothing is open to the internet. To look at it from your
PC, open a tunnel in a terminal and leave that window open while you use the page:

```bash
ssh -N -L 8080:127.0.0.1:8080 root@SERVER
```

then open http://localhost:8080 in your browser. Ctrl+C in the terminal closes the tunnel. If port 8080 is taken on
your PC, change the first number (`-L 8081:127.0.0.1:8080`, then http://localhost:8081).

- To see it on your PC without the bot: `.venv/Scripts/python tests/dash_demo.py`, then http://localhost:8765
  (made-up records).
- It reads `.env` again whenever the file changes (a new key or stage), so it needs no restart for that.
- `DASH_PORT` changes the server's port (1024–65535). The dashboard checks it when it starts, so it never stops the
  bot; a bad value stops the dashboard (exit code 2).
- To do without it: `systemctl disable --now sigbot-dash`. The bot runs the same without it.

## Telegram (alerts + remote control)

1. In Telegram, message **@BotFather**, send `/newbot`, follow the prompts, copy the token into `TELEGRAM_TOKEN`.
2. Before the bot is running (a running bot consumes the messages), send any message to your new bot in a private
   chat, then open `https://api.telegram.org/bot<TOKEN>/getUpdates` in a private browser window and copy
   `"chat":{"id": ...}` into `TELEGRAM_CHAT_ID`. If the token is ever pasted anywhere else, replace it with
   `/revoke` in @BotFather.
3. Restart the bot (on the server: edit `/opt/sigbot/.env`, then `systemctl restart sigbot`). Commands: `/status`,
   `/pause` (no new entries, exits go on), `/resume`, `/stop`.
   Only your chat id is obeyed. Use a private chat with the bot, not a group: in a group, every member could
   `/resume` or `/stop` it.

## Emergency stop

- Telegram `/stop` or `/pause`: immediate, and saved: they last through restarts (a crash, a reboot, an update)
  until `/resume`. `/stop` also pulls every resting order.
- A stop that survives restarts: `touch /opt/sigbot/data/KILL` on the server (no new entries while the file exists;
  exits go on). `/resume` does not remove it; `rm /opt/sigbot/data/KILL` does.
- `systemctl stop sigbot` stops the process; it starts again on a reboot unless you also run
  `systemctl disable sigbot`. A disabled bot stays stopped through updates too; `systemctl enable --now sigbot`
  brings it back (enabled again and started).

## Data credits

Senate cross-check data: [DeFi Rate](https://defirate.com/odds/2026-midterms/). Reference prices: Kalshi and
Polymarket public market data.

## License

MIT: see [LICENSE](LICENSE).
