"""A made-up database for looking at the dashboard without the bot.

  .venv/Scripts/python tests/dash_demo.py [port]

builds one in a new temporary folder and serves it on http://localhost:<port> (default 8765) until Ctrl+C. Every
20 seconds it records a status, and every minute a small trade, so the page's live updates can be watched. It reads
no .env and never goes to the network. (Not a test module: pytest collects only test_*.py.)
"""
from __future__ import annotations

import json
import random
import sys
import tempfile
import threading
import time
from dataclasses import replace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from sigbot.config import load_settings  # noqa: E402
from sigbot.dash import server as dash_server  # noqa: E402
from sigbot.feed.store import FeedStore  # noqa: E402
from sigbot.ledger import Ledger  # noqa: E402
from sigbot.ledger_types import Fill  # noqa: E402
from sigbot.sig.models import Quote  # noqa: E402
from sigbot.store import Store  # noqa: E402

DAY = 86_400.0
RACES = ["S-TX", "S-NC", "G-AZ", "H-PA-07", "S-MI", "G-WI"]


def _trades(store: Store, led: Ledger, mode: str, t0: float, now: float, rnd: random.Random) -> None:
    n_trips = 14 if mode == "paper" else 5
    ts = t0 + 600
    for n in range(n_trips):
        race, ex = RACES[n % len(RACES)], f"{mode}-{n}"
        buy = round(rnd.uniform(0.35, 0.6), 3)
        led.apply(Fill(ts, mode, "conv", race, ex, "yes", "buy", 500, buy, "conv-entry", None, round(buy + 0.04, 3)))
        if mode == "paper" and n % 4 == 0:
            store.record_paper_check(ts + 15, ex, "yes", "buy", buy, True, ts)
        ts += (now - t0) / (n_trips * 2.5)
        if n < n_trips - 2:  # the last two stay open
            reason = rnd.choice(["conv-exit", "conv-exit", "conv-exit", "conv-stop", "conv-time"])
            out = buy + {"conv-exit": 0.04, "conv-stop": -0.03, "conv-time": 0.0}[reason]
            led.apply(Fill(ts, mode, "conv", race, ex, "yes", "sell", 500, round(out, 3), reason))
            ts += (now - t0) / (n_trips * 5)
        else:
            store.record_sig_quotes(now - 30, [Quote(ex, "m", round(buy + 0.02, 3), round(buy + 0.04, 3), None)])
    for ex, px in ((f"{mode}-oh-d", 0.31), (f"{mode}-oh-r", 0.33), (f"{mode}-oh-i", 0.32)):
        led.apply(Fill(now - 5 * 3600, mode, "arb", "S-OH", ex, "no", "buy", 400, px, "arb-entry"))
    for race, ex, px, fair in (("G-NY", f"{mode}-ny", 0.91, 0.955), ("S-SC", f"{mode}-sc", 0.88, 0.92)):
        led.apply(Fill(now - 3 * 3600, mode, "fav", race, ex, "yes", "buy", 600, px, "fav-entry", None, fair))
        store.record_sig_quotes(now - 30, [Quote(ex, "m", round(px - 0.01, 3), px, None)])
    led.apply(Fill(now - 3600, mode, "fav", "S-TN", f"{mode}-tn", "no", "buy", 300, 0.93, "fav-entry", None, 0.96))
    led.apply(Fill(now - 600, mode, "fav", "S-TN", f"{mode}-tn", "no", "sell", 300, 0.96, "fav-exit"))


def build(folder: Path, now: float) -> None:
    """Practice over 3 days and live over the last day: trades, baskets, snapshots, events, a status and a feed."""
    rnd = random.Random(7)
    store = Store(folder / "sigbot.db")
    for mode, start, days in (("paper", 100_000.0, 3), ("live", 99_500.0, 1)):
        led = Ledger(store, mode, start)
        t0 = now - days * DAY
        _trades(store, led, mode, t0, now, rnd)
        end = led.cash + sum(h.cost for h in led.snapshot())
        steps = int((now - t0) / 300)
        for i in range(steps):  # the 5-minute snapshots, drifting from the start to about where the trades ended
            value = start + (end - start) * i / steps + rnd.gauss(0, 12)
            store.record_equity(t0 + i * 300, mode, value, 0.0)
        store.set_kv(f"{mode}:day_start_equity", repr(end - 120))
    store.record_event(now - 3 * 3600, "warning", "cycle-error", "Kalshi slow to answer: fair values kept")
    store.record_event(now - 40 * 60, "warning", "order-problem", "an order expired unfilled")
    store.set_kv("status:live", json.dumps({"ts": now - 9, "stage": "live40", "loss_stopped": False}))
    store.set_kv("stage:entered:live40", repr(now - DAY))
    store.set_kv("smart_score", json.dumps([{"marketType": "global", "smartScoreDecayed": 0.71, "rank": 312,
                                             "totalTraders": 4120, "isElite": False}]))
    feed = FeedStore(folder / "feed.db")
    with feed.db:
        feed.db.executemany("INSERT INTO feed_minutes (minute) VALUES (?)", [(now - 60 * k,) for k in range(2, 60)])


def _keep_moving(folder: Path, stop: threading.Event) -> None:
    store = Store(folder / "sigbot.db")
    led = Ledger(store, "live", 0.0)
    held = False
    while not stop.wait(20):
        now = time.time()
        store.set_kv("status:live", json.dumps({"ts": now, "stage": "live40", "loss_stopped": False}))
        if int(now) % 60 < 20:
            px = round(random.uniform(0.45, 0.55), 3)
            led.apply(Fill(now, "live", "conv", "S-NV", "live-nv", "yes", "sell" if held else "buy", 100, px,
                           "conv-exit" if held else "conv-entry"))
            held = not held


def main() -> None:
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8765
    folder = Path(tempfile.mkdtemp(prefix="sigbot-dash-demo-"))
    build(folder, time.time())
    cfg = replace(load_settings({"SIG_API_KEY": "demo", "TOURNAMENT_SLUG": "demo", "STAGE": "live40"}),
                  db_path=folder / "sigbot.db", feed_db_path=folder / "feed.db", kill_file=folder / "KILL",
                  dash_port=port)
    server = dash_server.make_server(cfg)
    stop = threading.Event()
    threading.Thread(target=_keep_moving, args=(folder, stop), daemon=True).start()
    print(f"Demo dashboard on http://localhost:{port} (made-up data in {folder}). Ctrl+C to stop.", flush=True)
    try:
        dash_server.serve(server, stop)
    except KeyboardInterrupt:
        stop.set()


if __name__ == "__main__":
    main()
