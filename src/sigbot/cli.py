"""`sigbot` command line.

  sigbot check        verify the API key; list races found and titles not understood; show the market statuses
                      and settlement values, one order book and the Smart Score as the API returns them
  sigbot map          find each race on Kalshi + Polymarket, save data/mapping.csv; show where they disagree
  sigbot verify-map   compare our Senate fair values with DeFi Rate's table
  sigbot run          the 24/7 loop: practice (STAGE=paper) or live (live10 / live40 / live80, each through its gate)
  sigbot gate         is the next stage open? (the evidence the gate reads, check by check)
  sigbot report       practice results (contested fills, uncontested simulated P&L), then live results
  sigbot analyze      from the recorded quotes: how often and how fast tournament prices close gaps to real money
  sigbot history      the same study on hourly history since Oct 1 (tournament trades against Kalshi), ~10 minutes
  sigbot feed         the realtime feed recorder (Plan 2b; its own service on the server): records the books and
                      trades the feed pushes, checked against the REST prices, in data/feed.db. It never trades
  sigbot feed-report  what the feed has recorded, and whether it is ready for election night
  sigbot dash         the dashboard (Plan 2c; its own service on the server): a private page on 127.0.0.1:8080
                      with the bot's state, positions, trades and results, updated while open. View only

`check`, `map`, `report` and `analyze` share the account's read budget with a running `sigbot run`
(100 reads a minute for every key); run them sparingly while the bot is live.
"""
from __future__ import annotations

import argparse
import logging
import signal
import sys
import threading
import time
from collections import Counter
from datetime import datetime, timezone
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Dict, List, Optional

import httpx

from . import analyze, gate, history
from .catalog import Catalog, office
from .config import ConfigError, Settings, check_dash, check_feed, load_settings
from .dash import server as dash_server
from .engine import Engine
from .feed import report as feed_report
from .feed.client import FeedClient
from .feed.state import FeedState
from .feed.store import FeedStore
from .fair import fair_value, source_probs
from .ledger import Ledger
from .live import LiveExecutor
from .notify import CommandListener, Control, Telegram
from .paper import PaperExecutor
from .reconcile import Reconciler
from .refs.defirate import senate_dem_chances
from .refs.kalshi import KalshiClient
from .refs.mapping import by_race, discover_kalshi, discover_poly, load_mapping, merge, save_mapping
from .refs.polymarket import PolyClient
from .report import fav_fair_now, favourites_line, live_results, practice_results
from .sig.api import SigApi
from .sig.client import KEY_PROBLEMS, SigClient, SigError
from .store import Store


HISTORY_FROM = datetime(2026, 10, 1, tzinfo=timezone.utc).timestamp()  # the tournament began
HISTORY_READS_PER_MIN = 20  # a running bot needs about 40 of the account's 100 reads a minute


def setup_logging(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    for h in (logging.StreamHandler(sys.stdout), RotatingFileHandler(path, maxBytes=5_000_000, backupCount=5, encoding="utf-8")):
        h.setFormatter(fmt)
        root.addHandler(h)
    logging.getLogger("httpx").setLevel(logging.WARNING)


def make_api(cfg: Settings) -> SigApi:
    return SigApi(SigClient(cfg.sig_api_key, cfg.sig_base_url, cfg.read_budget, cfg.write_budget), cfg.tournament_slug)


def _mapping(cfg: Settings):
    """mapping.csv rows; a bad row is a configuration error to fix, not a crash with a traceback."""
    try:
        return load_mapping(cfg.mapping_path)
    except ValueError as e:  # a bad status, or a file saved in another encoding
        msg = str(e)
        raise ConfigError(msg if str(cfg.mapping_path) in msg else f"{cfg.mapping_path}: {msg}") from e


def cmd_check(cfg: Settings, api: Optional[SigApi] = None) -> int:
    api = api or make_api(cfg)
    t = api.tournament()
    print(f"Tournament: {t.name} ({t.slug}) id={t.id} status={t.status} ends={t.end_date}")
    print(f"Your balance: {t.my_balance:,.2f} | markets: {t.market_count}")
    cat = Catalog.build(api.markets())
    counts = Counter(office(k) for k in cat.races)
    print(f"Races: {len(cat.races)} ({', '.join(f'{n} {o}' for o, n in sorted(counts.items()))}), "
          f"{len(cat.by_exchange)} party markets")
    if cat.unparsed:
        print(f"{len(cat.unparsed)} titles not understood (extend catalog.py if these are races):")
        for title in cat.unparsed[:30]:
            print(f"  - {title}")

    # Settlement, books and the Smart Score rest on API behaviour not yet seen live: show what it returns.
    def all_markets() -> None:
        markets = api.markets(status="any")
        counts = Counter(m.status or "?" for m in markets)
        settled = sorted({str(m.settled_with) for m in markets if m.settled_with is not None})
        print(f"All markets: {', '.join(f'{n} {s}' for s, n in sorted(counts.items())) or 'none'} | settled with: "
              f"{', '.join(settled) or 'none yet'}")

    def one_book() -> None:
        ex = next(iter(cat.by_exchange), None)
        if ex is None:
            print("Order book: no race market to read")
            return
        b = api.book(ex)
        show = lambda lv: f"{lv[0].price:.3f} x {lv[0].quantity:,.0f}" if lv else "none"
        print(f"Order book of exchange {ex} ({cat.by_exchange[ex].title}): best bid {show(b.bids)}, "
              f"best ask {show(b.asks)}")

    def smart_score() -> None:
        rows = api.smart_score()
        print(f"Smart Score: {rows[0]}" if rows else "Smart Score: no snapshot yet")

    for label, step in (("Market list (any status)", all_markets), ("Order book", one_book),
                        ("Smart Score", smart_score)):
        try:
            step()
        except Exception as e:  # one failing read must not hide the others
            print(f"{label} failed: {type(e).__name__}: {e}")
    return 0


def cmd_map(cfg: Settings) -> int:
    current = _mapping(cfg)  # a bad mapping.csv fails before any network call
    api = make_api(cfg)
    cat = Catalog.build(api.markets())
    kalshi, poly = KalshiClient(), PolyClient()
    print(f"Discovering {len(cat.races)} races on Kalshi and Polymarket...")
    merged = merge(current, discover_kalshi(kalshi, cat.races), discover_poly(poly, cat.races))
    save_mapping(cfg.mapping_path, merged.values())
    races = by_race(merged)
    quotes = {**kalshi.quotes(r.kalshi for rs in races.values() for r in rs),
              **poly.quotes(r.poly for rs in races.values() for r in rs)}
    now, usable, flagged = time.time(), 0, []
    print(f"{'race':10} {'kalshi P(D)':>11} {'poly P(D)':>10} {'fair P(D)':>10}  kalshi ticker (D)")
    for race, rows in races.items():
        k = source_probs(rows, quotes, "kalshi", cfg)
        p = source_probs(rows, quotes, "poly", cfg)
        fv = fair_value(race, rows, quotes, now, cfg)
        fmt = lambda sp: f"{sp[0].get('D', float('nan')):.3f}" if sp else "-"
        fair_d = f"{fv.probs.get('D', float('nan')):.3f}" if fv else "-"
        ticker = next((r.kalshi for r in rows if r.party == "D"), "")
        print(f"{race:10} {fmt(k):>11} {fmt(p):>10} {fair_d:>10}  {ticker}")
        usable += fv is not None
        if k and p and fv is None:
            flagged.append(race)
    print(f"\nSaved {cfg.mapping_path}: {len(races)} races mapped, {usable} with a usable fair value, "
          f"{len(cat.races) - len(races)} not found on either site.")
    if flagged:
        print(f"Kalshi and Polymarket disagree on: {', '.join(flagged)}. Check those rows; set status=manual "
              f"after fixing a row, or status=off to ignore it.")
    return 0


def cmd_verify(cfg: Settings) -> int:
    races = by_race(_mapping(cfg))
    kalshi, poly = KalshiClient(), PolyClient()
    quotes = {**kalshi.quotes(r.kalshi for rs in races.values() for r in rs),
              **poly.quotes(r.poly for rs in races.values() for r in rs)}
    theirs = senate_dem_chances()
    now, bad = time.time(), 0
    for race, p_theirs in sorted(theirs.items()):
        fv = fair_value(race, races.get(race, []), quotes, now, cfg)
        ours = fv.probs.get("D") if fv else None
        mark = ""
        if ours is not None and abs(ours - p_theirs) > 0.05:
            mark, bad = "  <-- check mapping", bad + 1
        print(f"{race:6} DeFi Rate {p_theirs:.3f}  ours {'-' if ours is None else f'{ours:.3f}'}{mark}")
    print(f"\n{bad} Senate races differ by more than 5 points. (Data: DeFi Rate, defirate.com)")
    return 1 if bad else 0


def _legs(catalog: Catalog) -> Dict[str, Dict[str, str]]:
    return {race: {l.party: l.exchange_id for l in r.legs} for race, r in catalog.races.items()}


def _gate(stage: str, cfg: Settings, store: Store, mapping, api: SigApi) -> gate.Gate:
    share = lambda: analyze.share_by_tournament(  # noqa: E731  (read only by the live40 gate: costs reads)
        analyze.collect(store, mapping, _legs(Catalog.build(api.markets())), cfg))
    return gate.check(stage, store, cfg, time.time(), share)


def open_stage(cfg: Settings, store: Store, mapping, api: SigApi) -> bool:
    """A live stage starts through its gate, checked until the stage has started (cmd_run enters it once the key has
    shown it may trade). FORCE_STAGE=<that stage> overrides a closed gate for that stage only."""
    if not cfg.live or gate.entered(store, cfg.stage) is not None:
        return True
    g = _gate(cfg.stage, cfg, store, mapping, api)
    print(g.text())
    if g.ok:
        return True
    if cfg.force_stage == cfg.stage:
        print(f"FORCE_STAGE={cfg.stage}: starting {cfg.stage} although its gate is closed.")
        return True
    print(f"{cfg.stage} is not open yet: keep STAGE at the stage you are in, or set FORCE_STAGE={cfg.stage} to start "
          "it anyway.")
    return False


def cmd_run(cfg: Settings) -> int:
    mapping = by_race(_mapping(cfg))  # a bad mapping.csv fails before any network call
    store = Store(cfg.db_path)
    api = make_api(cfg)
    if not open_stage(cfg, store, mapping, api):
        return 2  # a configuration matter: systemd does not restart it
    setup_logging(cfg.log_path)
    catalog = Catalog.build(api.markets())
    telegram, control = Telegram(cfg.telegram_token, cfg.telegram_chat_id), Control(store)
    reconciler = None
    if cfg.live:
        try:
            api.cancel_all()  # also proves the key may trade: a read-only key stops here, not in a restart loop
        except SigError as e:
            if e.code not in KEY_PROBLEMS:
                raise  # passing (an upstream 401, a 5xx): exit 1, and systemd starts it again
            text = (f"sigbot did not start {cfg.stage}: {e.code}: {e.message}. Live trading needs a valid API key "
                    "with the read and trade scopes, on an account that has accepted the Terms. Fix .env, then "
                    "systemctl start sigbot.")
            print(text)
            telegram.send(text)
            return 2
        gate.enter(store, cfg.stage, time.time())  # the stage counts from here: the key may trade
        ledger = Ledger(store, "live", api.balance())
        executor = LiveExecutor(api, ledger, cfg)
        reconciler = Reconciler(api, ledger, executor)
    else:
        ledger = Ledger(store, "paper", cfg.paper_start_cash)
        executor = PaperExecutor(ledger)
    engine = Engine(cfg, api, catalog, mapping, KalshiClient(), PolyClient(),
                    store, ledger, executor, telegram, control, reconciler=reconciler)
    CommandListener(telegram, control, engine.status_text).start()
    stop = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    try:
        engine.run(stop, sleep=stop.wait)  # SIGTERM ends the wait between cycles at once
    except KeyboardInterrupt:
        stop.set()
    return 0


def _holding_lines(holdings) -> List[str]:
    return [f"  {h.strategy:4} {h.race:10} ex {h.exchange_id:>6} {h.side.upper():3} {h.qty:>8.0f} @ {h.avg:.3f}"
            f"{' (half taken)' if h.half_taken else ''}" for h in sorted(holdings, key=lambda h: h.key)]


def cmd_report(cfg: Settings) -> int:
    """Practice results, then live results once live trading has begun (see report.py)."""
    store = Store(cfg.db_path)  # read only: no Ledger here, its constructor would seed the cash row
    r = practice_results(store, cfg)
    print(f"Practice cash {r.cash:,.0f} | at work {sum(h.cost for h in r.holdings):,.0f}"
          + (f" | last equity {r.last_equity:,.0f}" if r.last_equity is not None else ""))
    print("Realized profit: " + (", ".join(f"{s} {v:+,.0f}" for s, v in sorted(r.realized.items())) or "none yet"))
    print(f"Realized round trips: uncontested {r.trips[False]:+,.0f}, contested {r.trips[True]:+,.0f}")
    if r.basket_lines:
        print(f"Locked basket profit: uncontested {r.locked[False]:+,.0f}, contested {r.locked[True]:+,.0f}")
        print("\n".join(r.basket_lines))
    else:
        print("Locked basket profit: no baskets held")
    print("Fills: " + (", ".join(f"{k} {n}" for k, n in sorted(r.counts.items())) or "none yet"))
    if r.checked:
        print(f"Contested fills: {r.contested} of {r.checked} ({r.contested / r.checked:.0%}): a fill is contested "
              f"when its average price is no longer at the top of the book one cycle later; practice profit on those "
              f"is optimistic")
    else:
        print("Contested fills: none checked yet")
    for line in _holding_lines(r.holdings) + [favourites_line(r.holdings, fav_fair_now(store, "paper")) or ""]:
        if line:
            print(line)
    print(f"Uncontested simulated P&L of {', '.join(sorted(cfg.enabled))} (open positions at the bid; what the live10 "
          f"gate counts): {r.uncontested_pnl:+,.0f}")
    lv = live_results(store)
    if lv.active:
        since = datetime.fromtimestamp(lv.started, timezone.utc).strftime("%Y-%m-%d %H:%M UTC") if lv.started else "?"
        print(f"\nLive trading since {since}")
        if lv.first_equity is not None and lv.last_equity is not None:
            print(f"Live equity {lv.last_equity:,.0f} (began at {lv.first_equity:,.0f}: "
                  f"{lv.last_equity - lv.first_equity:+,.0f}) | cash {lv.cash or 0:,.0f} | at work "
                  f"{sum(h.cost for h in lv.holdings):,.0f}")
        print("Live realized profit: " + (", ".join(f"{s} {v:+,.0f}" for s, v in sorted(lv.realized.items()))
                                          or "none yet"))
        print("Live fills: " + (", ".join(f"{k} {n}" for k, n in sorted(lv.counts.items())) or "none yet"))
        print(f"Error events since live trading began: {lv.errors}")
        for line in _holding_lines(lv.holdings) + [favourites_line(lv.holdings, fav_fair_now(store, "live")) or ""]:
            if line:
                print(line)
    return 0


def cmd_gate(cfg: Settings) -> int:
    """The gate of the stage that comes next: STAGE itself until it has run, then the one after it."""
    store = Store(cfg.db_path)
    stage = cfg.stage if cfg.live and gate.entered(store, cfg.stage) is None else gate.NEXT.get(cfg.stage)
    if stage is None:
        print("live80 is the last stage.")
        return 0
    print(_gate(stage, cfg, store, by_race(_mapping(cfg)), make_api(cfg)).text())
    return 0


def cmd_analyze(cfg: Settings) -> int:
    store = Store(cfg.db_path)
    mapping = by_race(_mapping(cfg))
    print(analyze.run(store, mapping, _legs(Catalog.build(make_api(cfg).markets())), cfg))
    return 0


def cmd_history(cfg: Settings) -> int:
    mapping = by_race(_mapping(cfg))
    client = SigClient(cfg.sig_api_key, cfg.sig_base_url, HISTORY_READS_PER_MIN, cfg.write_budget)
    api = SigApi(client, cfg.tournament_slug)
    legs = _legs(Catalog.build(api.markets()))
    n = sum(1 for race, rows in mapping.items() for r in rows
            if r.kalshi and r.status != "off" and legs.get(race, {}).get(r.party))
    print(f"Reading the history of {n} parties (about {n / HISTORY_READS_PER_MIN:.0f} minutes at "
          f"{HISTORY_READS_PER_MIN} reads a minute, so a running bot keeps its budget)...")
    print(history.run(api, KalshiClient(), mapping, legs, cfg, HISTORY_FROM, time.time()))
    return 0


def cmd_feed(cfg: Settings) -> int:
    """The realtime feed recorder: its own process, budget, database and log; it never trades."""
    check_feed(cfg)  # a ConfigError is exit 2: systemd leaves the feed stopped, the bot runs on
    setup_logging(cfg.feed_log_path)
    logging.getLogger("websockets").setLevel(logging.WARNING)
    api = SigApi(SigClient(cfg.sig_api_key, cfg.sig_base_url, cfg.feed_read_budget, cfg.feed_write_budget),
                 cfg.tournament_slug)
    feed = FeedClient(cfg, api, FeedState(), FeedStore(cfg.feed_db_path))
    stop = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    try:
        feed.run(stop)
    except KeyboardInterrupt:
        stop.set()
    except SigError as e:
        if e.code not in KEY_PROBLEMS:
            raise
        print(f"sigbot feed stopped: {e.code}: {e.message}. It needs a valid API key (the read scope is enough): fix "
              ".env, then systemctl restart sigbot sigbot-feed.")
        return 2
    return 0


def cmd_feed_report(cfg: Settings) -> int:
    path = cfg.feed_db_path
    if not path.exists():
        print("No feed recorded yet: the sigbot-feed service writes data/feed.db once it runs "
              "(systemctl status sigbot-feed).")
        return 0
    size = sum(p.stat().st_size for p in (path, Path(f"{path}-wal")) if p.exists())
    print(feed_report.text(FeedStore(path), time.time(), size))
    return 0


def cmd_dash(cfg: Settings) -> int:
    """The dashboard: its own process, reading the bot's and the feed's databases read only; no API call."""
    check_dash(cfg)  # a ConfigError is exit 2: systemd leaves the dashboard stopped, the bot runs on
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    try:
        server = dash_server.make_server(cfg, settings=dash_server.settings_from_env(cfg))
    except OSError as e:
        print(f"sigbot dash could not listen on 127.0.0.1:{cfg.dash_port}: {type(e).__name__} (another dashboard "
              "running? DASH_PORT picks another port)")
        return 1
    print(f"Dashboard on http://127.0.0.1:{cfg.dash_port}. From your PC: ssh -N -L {cfg.dash_port}:127.0.0.1:"
          f"{cfg.dash_port} root@SERVER, then open http://localhost:{cfg.dash_port}", flush=True)
    stop = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    try:
        dash_server.serve(server, stop)
    except KeyboardInterrupt:
        pass
    return 0


COMMANDS = {"check": cmd_check, "map": cmd_map, "verify-map": cmd_verify, "run": cmd_run, "gate": cmd_gate,
            "report": cmd_report, "analyze": cmd_analyze, "history": cmd_history, "feed": cmd_feed,
            "feed-report": cmd_feed_report, "dash": cmd_dash}


def main(argv: Optional[List[str]] = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")  # Windows consoles cannot print every character
    parser = argparse.ArgumentParser(prog="sigbot", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=sorted(COMMANDS))
    args = parser.parse_args(argv)
    cfg: Optional[Settings] = None
    try:
        cfg = load_settings()
        return COMMANDS[args.command](cfg)
    except ConfigError as e:
        print(f"Config error: {e}")
        return 2
    except SigError as e:  # one line, not a traceback (a 403 is the usual first-run problem)
        print(f"API error: {_one_line(e, cfg)}")
        return 1
    except httpx.HTTPError as e:
        print(f"Network error: {type(e).__name__}: {_one_line(e, cfg)}")
        return 1


def _one_line(e: Exception, cfg: Optional[Settings]) -> str:
    """The error's first line. Headers are never part of it; a secret that slipped into a URL is blanked out."""
    text = (str(e).strip().splitlines() or [""])[0]
    for secret in (cfg.sig_api_key, cfg.telegram_token) if cfg else ():
        if secret:
            text = text.replace(secret, "<secret>")
    return text


if __name__ == "__main__":
    sys.exit(main())
