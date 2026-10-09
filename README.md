# sigbot

Automated trader for the **Susquehanna Predictions Cup – Midterm Elections** (Oct 1 – Nov 4, 2026, 12:00 ET),
using the official Super Market API. Goal: a steady top-percentile finish with a clean trading record.

It runs two strategies, both of which only take orders already on the book:

- **Baskets (risk-free):** when a race's party markets have YES bids adding up to more than 1, buy NO on every
  party. One of them must lose, so the basket pays at least `k − 1` per set. Sell it early once that locks in a profit.
- **Fair value (short holds):** fair value = Kalshi + Polymarket prices (real money), blended. Buy when the
  tournament's price is more than ~2–4 points cheaper than fair; take half at half-way, the rest near fair; stop out
  if the fair value moves against the position.

This version runs in **practice mode** (`STAGE=paper`): it reads real prices and books, fills its own orders on paper
against the real order book, and reports, but never sends an order. Live trading comes next.

## Run it on your PC (to try it)

```bash
python -m venv .venv
.venv/Scripts/python -m pip install -e ".[dev]"      # Linux/macOS: .venv/bin/python
cp .env.example .env                                 # then fill in SIG_API_KEY and TOURNAMENT_SLUG
.venv/Scripts/sigbot check        # key works? races found? titles not understood?
.venv/Scripts/sigbot map          # match races to Kalshi + Polymarket -> data/mapping.csv
.venv/Scripts/sigbot verify-map   # cross-check Senate fair values against DeFi Rate
.venv/Scripts/sigbot run          # practice loop (Ctrl+C to stop)
.venv/Scripts/sigbot report       # practice results, incl. the share of fills that were "contested"
.venv/Scripts/sigbot analyze      # how often/fast tournament prices closed gaps to real money
.venv/Scripts/python -m pytest    # tests
```

`check`, `map`, `report` and `analyze` share the account's API budget (100 reads a minute across all keys)
with a running bot: a 429 costs the bot a full minute, so run them sparingly while it is live.

The API returns 403 until the account has a confirmed email, has accepted the current Terms, and has a
complete Predictions Cup registration (state/territory). `sigbot check` tells you which one is missing.

## Run it 24/7 on a server

1. Rent a small Ubuntu 24.04 server (1 vCPU / 1–2 GB is plenty), in or near the country you live in.
2. On your PC, pack the code: `tar czf sigbot.tgz --exclude=.venv --exclude=data --exclude=.env .`
3. Copy and install:
   ```bash
   scp sigbot.tgz root@SERVER:/root/
   ssh root@SERVER
   mkdir -p /root/sigbot-src && tar xzf /root/sigbot.tgz -C /root/sigbot-src && cd /root/sigbot-src
   bash deploy/install.sh
   ```
4. Create the settings file on the server (`nano /opt/sigbot/.env`, same content as your local `.env`), then
   `chown sigbot:sigbot /opt/sigbot/.env && chmod 600 /opt/sigbot/.env`.
5. Build the mapping and start:
   ```bash
   cd /opt/sigbot && sudo -u sigbot .venv/bin/sigbot check && sudo -u sigbot .venv/bin/sigbot map
   systemctl start sigbot && journalctl -u sigbot -f
   ```
6. Updating later: repeat steps 2–3. Your `.env` and `data/` (database, mapping, KILL file) are never overwritten.

## Telegram (alerts + remote control)

1. In Telegram, message **@BotFather**, send `/newbot`, follow the prompts, copy the token into `TELEGRAM_TOKEN`.
2. Send any message to your new bot, then open `https://api.telegram.org/bot<TOKEN>/getUpdates` in a browser and copy
   `"chat":{"id": ...}` into `TELEGRAM_CHAT_ID`.
3. Restart the bot. Commands: `/status`, `/pause` (no new entries, exits go on), `/resume`, `/stop`.
   Only your chat id is obeyed. Use a private chat with the bot, not a group: in a group, every member could
   `/resume` or `/stop` it.

## Emergency stop

- Telegram `/stop`, or on the server `touch /opt/sigbot/data/KILL` (no new entries while the file exists), or
  `systemctl stop sigbot`.

## Data credits

Senate cross-check data: [DeFi Rate](https://defirate.com/odds/2026-midterms/). Reference prices: Kalshi and
Polymarket public market data.
