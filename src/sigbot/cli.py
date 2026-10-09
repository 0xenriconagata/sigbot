"""`sigbot` command line.

  sigbot check        verify the API key; list races found and titles not understood; show the market statuses
                      and settlement values, one order book and the Smart Score as the API returns them
  sigbot map          find each race on Kalshi + Polymarket, save data/mapping.csv; show where they disagree
  sigbot verify-map   compare our Senate fair values with DeFi Rate's table
  sigbot run          the 24/7 loop (practice mode until live trading is added)
  sigbot report       practice results: cash, positions, contested fills, uncontested simulated P&L
  sigbot analyze      from the recorded quotes: how often and how fast tournament prices close gaps to real money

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
from collections import Counter, defaultdict
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Dict, List, Optional

import httpx

from . import analyze
from .catalog import Catalog, office
from .config import ConfigError, Settings, load_settings
from .engine import Engine
from .fair import fair_value, source_probs
from .ledger import Ledger
from .notify import CommandListener, Control, Telegram
from .paper import PaperExecutor
from .refs.defirate import senate_dem_chances
from .refs.kalshi import KalshiClient
from .refs.mapping import by_race, discover_kalshi, discover_poly, load_mapping, merge, save_mapping
from .refs.polymarket import PolyClient
from .sig.api import SigApi
from .sig.client import SigClient, SigError
from .store import Store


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


def cmd_run(cfg: Settings) -> int:
    if cfg.live:
        print("Live trading is not built yet: set STAGE=paper.")
        return 2
    mapping = by_race(_mapping(cfg))  # a bad mapping.csv fails before any network call
    setup_logging(cfg.log_path)
    api = make_api(cfg)
    catalog = Catalog.build(api.markets())
    store = Store(cfg.db_path)
    ledger = Ledger(store, "paper", cfg.paper_start_cash)
    telegram, control = Telegram(cfg.telegram_token, cfg.telegram_chat_id), Control()
    engine = Engine(cfg, api, catalog, mapping, KalshiClient(), PolyClient(),
                    store, ledger, PaperExecutor(ledger), telegram, control)
    CommandListener(telegram, control, engine.status_text).start()
    stop = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    try:
        engine.run(stop, sleep=stop.wait)  # SIGTERM ends the wait between cycles at once
    except KeyboardInterrupt:
        stop.set()
    return 0


def cmd_report(cfg: Settings) -> int:
    """Practice results. Only uncontested profit counts towards going live (spec §4): a realized sale is contested
    when it, or any buy since its holding was last opened, was checked contested; a held basket is contested when
    any of its legs' buys since then was."""
    store = Store(cfg.db_path)  # read only: no Ledger here, its constructor would seed the cash row
    cash = store.get_cash("paper")
    holdings = store.load_holdings("paper")
    replay = Ledger(Store(":memory:"), "paper", cfg.paper_start_cash)
    checked_contested = store.contested_fills()
    realized, counts = defaultdict(float), Counter()
    trips = {False: 0.0, True: 0.0}  # realized round trips: uncontested, contested
    tainted: Dict[tuple, bool] = {}  # holding → a buy since it was last opened was checked contested
    for f in store.fills("paper"):
        key = (f.strategy, f.race, f.exchange_id, f.side)
        hit = (f.ts, f.exchange_id, f.side, f.action) in checked_contested
        if f.action == "buy":
            tainted[key] = (key in replay.holdings and tainted.get(key, False)) or hit
        profit = replay.apply(f)
        realized[f.strategy] += profit
        if f.action == "sell":
            trips[tainted.get(key, False) or hit] += profit
        counts[f.reason] += 1
    baskets: Dict[str, list] = defaultdict(list)
    for h in replay.snapshot():
        if h.strategy == "arb":
            baskets[h.race].append(h)
    locked = {False: 0.0, True: 0.0}
    basket_lines = []
    for race, legs in sorted(baskets.items()):
        sets = min(h.qty for h in legs)
        profit = sets * (len(legs) - 1) - sum(h.cost for h in legs)  # NO on every leg pays legs − 1 per set
        bad = any(tainted.get(h.key, False) for h in legs)
        locked[bad] += profit
        basket_lines.append(f"  {race}: {sets:.0f} sets, {profit:+,.0f} locked{' (contested)' if bad else ''}")
    eq = store.latest_equity("paper")
    print(f"Practice cash {cfg.paper_start_cash if cash is None else cash:,.0f} | at work "
          f"{sum(h.cost for h in holdings):,.0f}" + (f" | last equity {eq[2]:,.0f}" if eq else ""))
    print("Realized profit: " + (", ".join(f"{s} {v:+,.0f}" for s, v in sorted(realized.items())) or "none yet"))
    print(f"Realized round trips: uncontested {trips[False]:+,.0f}, contested {trips[True]:+,.0f}")
    if basket_lines:
        print(f"Locked basket profit: uncontested {locked[False]:+,.0f}, contested {locked[True]:+,.0f}")
        print("\n".join(basket_lines))
    else:
        print("Locked basket profit: no baskets held")
    print("Fills: " + (", ".join(f"{r} {n}" for r, n in sorted(counts.items())) or "none yet"))
    contested, checked = store.paper_checks()
    if checked:
        print(f"Contested fills: {contested} of {checked} ({contested / checked:.0%}): a fill is contested when its "
              f"average price is no longer at the top of the book one cycle later; practice profit on those is "
              f"optimistic")
    else:
        print("Contested fills: none checked yet")
    for h in sorted(holdings, key=lambda h: h.key):
        print(f"  {h.strategy:4} {h.race:10} ex {h.exchange_id:>6} {h.side.upper():3} {h.qty:>8.0f} @ {h.avg:.3f}"
              f"{' (half taken)' if h.half_taken else ''}")
    print(f"Uncontested simulated P&L: {trips[False] + locked[False]:+,.0f}")
    return 0


def cmd_analyze(cfg: Settings) -> int:
    store = Store(cfg.db_path)
    mapping = by_race(_mapping(cfg))
    catalog = Catalog.build(make_api(cfg).markets())
    legs = {race: {l.party: l.exchange_id for l in r.legs} for race, r in catalog.races.items()}
    print(analyze.run(store, mapping, legs, cfg))
    return 0


COMMANDS = {"check": cmd_check, "map": cmd_map, "verify-map": cmd_verify, "run": cmd_run, "report": cmd_report,
            "analyze": cmd_analyze}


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
