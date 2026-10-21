import json
import sqlite3
import threading
from dataclasses import replace

import pytest

from sigbot.catalog import Catalog
from sigbot.config import load_settings
from sigbot.engine import Engine, utc_day
from sigbot.ledger import Ledger
from sigbot.ledger_types import Fill
from sigbot.notify import Control, Telegram
from sigbot.paper import PaperExecutor
from sigbot.report import fav_fair_now, favourites_line
from sigbot.refs.mapping import MapRow
from sigbot.refs.models import RefQuote
from sigbot.sig.models import Book, Level, MarketInfo, Quote
from sigbot.store import Store

# This file tests fair-value short holds and the pre-Plan-2d caps: it switches them back on.
CFG = load_settings({"SIG_API_KEY": "k", "TOURNAMENT_SLUG": "t", "KILL_FILE": "no.KILL", "STRATEGIES": "arb,conv",
                     "ARB_CAP_FRAC": "0.30", "NET_CAP_FRAC": "0.25"})
CATALOG = Catalog.build([
    MarketInfo("m1", "Will the Democratic Party win the Texas Senate?", "open", ("d",), None),
    MarketInfo("m2", "Will the Republican Party win the Texas Senate?", "open", ("r",), None),
    MarketInfo("m3", "Will the Democratic Party win the Ohio Senate?", "open", ("od",), None),
    MarketInfo("m4", "Will the Republican Party win the Ohio Senate?", "open", ("or",), None),
])
MAPPING = {"S-TX": [MapRow("S-TX", "D", "KD", "PD"), MapRow("S-TX", "R", "KR", "PR")]}


class FakeApi:
    def __init__(self):
        self.q = {}
        self.b = {}
        self.book_reads = 0
        self.market_list = []

    def quotes(self, ids):
        return {i: self.q[i] for i in ids if i in self.q}

    def book(self, ex):
        self.book_reads += 1
        return self.b[ex]

    def markets(self, status="open"):
        return list(self.market_list)

    def smart_score(self):
        return [{"marketType": "global", "smartScoreDecayed": 61.5, "rank": 7, "totalTraders": 100, "isElite": True,
                 "minimumEliteScore": 55}]


class CancellingExecutor(PaperExecutor):
    cancels = 0

    def cancel_all(self):
        self.cancels += 1


class FakeRefs:
    def __init__(self, quotes):
        self.q = quotes

    def quotes(self, keys):
        return {k: self.q[k] for k in keys if k in self.q}


def set_market(api, ex, bid, ask, bid_qty=1000, ask_qty=1000):
    api.q[ex] = Quote(ex, "m", bid, ask, None)
    api.b[ex] = Book(ex, (Level(bid, bid_qty),) if bid else (), (Level(ask, ask_qty),) if ask else ())


@pytest.fixture
def world():
    now = [1_000_000.0]
    clock = lambda: now[0]
    refs_k = FakeRefs({"KD": RefQuote("kalshi", "KD", 0.62, 0.63, 1e6, now[0]),
                       "KR": RefQuote("kalshi", "KR", 0.37, 0.38, 1e6, now[0])})
    refs_p = FakeRefs({})
    api = FakeApi()
    set_market(api, "d", 0.58, 0.585)  # fair 0.625: 4 points cheap, the bid a tick above its price stop (0.575)
    set_market(api, "r", 0.42, 0.44)
    set_market(api, "od", 0.50, 0.52)
    set_market(api, "or", 0.47, 0.49)
    ledger = Ledger(Store(":memory:"), "paper", 100_000.0)
    engine = Engine(CFG, api, CATALOG, MAPPING, refs_k, refs_p, ledger.store, ledger, PaperExecutor(ledger, clock),
                    Telegram("", ""), Control(), clock=clock)
    return engine, api, ledger, now, refs_k


def test_fair_value_entry_then_exit(world):
    engine, api, ledger, now, refs = world
    fills = engine.tick()
    assert [(f.race, f.reason, f.side) for f in fills] == [("S-TX", "conv-entry", "yes")]
    held = ledger.of("conv")[0]
    assert held.exchange_id == "d" and held.qty > 0
    # SIG catches up with the fair value: the bot sells at a profit
    now[0] += 10
    set_market(api, "d", 0.62, 0.63)
    fills = engine.tick()
    assert [f.reason for f in fills] == ["conv-exit"]
    assert ledger.holdings == {} and ledger.cash > 100_000


def test_arbitrage_basket_bought_held_and_sold(world):
    engine, api, ledger, now, _ = world
    set_market(api, "od", 0.53, 0.55)
    set_market(api, "or", 0.50, 0.52)  # Ohio YES bids sum to 1.03: buy NO on both at 0.97 per set
    fills = engine.tick()
    assert sorted((f.race, f.reason) for f in fills if f.race == "S-OH") == [("S-OH", "arb-entry")] * 2
    # The same book a few more cycles: the rest of what it shows can be bought, but the bot's own fills never refill
    for _ in range(3):
        now[0] += 10
        engine.tick()
    sets = ledger.of("arb", "S-OH")[0].qty
    assert sets <= 1000
    # New orders at new prices, still a buy (bids sum 1.01), and a sale would pay 0.98: no churn, the basket grows
    now[0] += 10
    set_market(api, "od", 0.52, 0.525)
    set_market(api, "or", 0.49, 0.495)
    fills = engine.tick()
    assert all(f.reason == "arb-entry" for f in fills if f.race == "S-OH")
    assert ledger.of("arb", "S-OH")[0].qty > sets
    # No longer a buy (bids sum 0.99); a sale pays 0.99 < 1.005 and baskets are far from their cap: hold
    now[0] += 10
    set_market(api, "od", 0.50, 0.51)
    set_market(api, "or", 0.49, 0.50)
    assert [f for f in engine.tick() if f.race == "S-OH"] == []
    # Selling now pays 1.015 > 1.005: beats holding to settlement, riskless extra profit
    now[0] += 10
    set_market(api, "od", 0.49, 0.495, ask_qty=10_000)  # deep enough to sell the whole basket in one go
    set_market(api, "or", 0.47, 0.49, ask_qty=10_000)
    fills = engine.tick()
    assert sorted(f.reason for f in fills if f.race == "S-OH") == ["arb-exit", "arb-exit"]
    assert ledger.of("arb") == []


def test_paused_means_no_entries(world):
    engine, api, ledger, *_ = world
    engine.control.paused = True
    assert engine.tick() == []
    assert "PAUSED" in engine.status_text()


def test_stale_reference_prices_mean_no_fair_value(world):
    engine, api, ledger, now, refs = world
    now[0] += 10_000
    refs.q = {k: RefQuote(q.source, q.key, q.bid, q.ask, q.depth, 0.0) for k, q in refs.q.items()}
    assert engine.tick() == [] and engine.fair == {}


def test_book_budget_limits_reads(world):
    engine, api, *_ = world
    engine.cfg = engine.cfg.__class__(**{**engine.cfg.__dict__, "max_books_per_tick": 0})
    engine.tick()
    assert api.book_reads == 0


def test_run_stops_on_event(world):
    engine, *_ = world
    stop = threading.Event()
    calls = []

    def sleep(s):
        calls.append(s)
        stop.set()

    engine.run(stop, sleep=sleep)
    assert len(calls) == 1 and engine.last_tick is not None


def test_loss_baseline_survives_a_restart(world):
    engine, api, ledger, now, refs = world
    engine.tick()
    assert engine.day_start_equity == pytest.approx(100_000.0)
    ledger.cash -= 5000  # a loss while the process was down
    ledger.store.set_cash("paper", ledger.cash)
    again = Engine(CFG, api, CATALOG, MAPPING, refs, FakeRefs({}), ledger.store, ledger,
                   PaperExecutor(ledger, engine.clock), Telegram("", ""), Control(), clock=engine.clock)
    now[0] += 10
    again.tick()
    assert again.day_start_equity == pytest.approx(100_000.0)  # not reset to the depressed equity


def test_exits_bypass_the_book_budget(world):
    engine, api, ledger, now, _ = world
    engine.tick()  # opens the Texas position
    engine.cfg = engine.cfg.__class__(**{**engine.cfg.__dict__, "max_books_per_tick": 0})
    now[0] += 10
    api.book_reads = 0
    set_market(api, "d", 0.62, 0.63)
    assert [f.reason for f in engine.tick()] == ["conv-exit"] and api.book_reads == 1


def test_stop_request_is_handed_over_once(world):
    engine, api, ledger, now, _ = world
    engine.executor = CancellingExecutor(ledger, engine.clock)
    engine.control.request_cancel()
    engine.tick()
    now[0] += 10
    engine.tick()
    assert engine.executor.cancels == 1


def test_price_stop_works_without_reference_prices(world):
    engine, api, ledger, now, refs = world
    engine.tick()  # buys D YES at 0.585 with fair 0.625
    assert ledger.of("conv")[0].fair_entry == pytest.approx(0.6255, abs=0.001)
    refs.q = {}  # references gone
    now[0] += 200  # beyond REF_MAX_AGE_S
    api.q["d"] = Quote("d", "m", 0.55, 0.56, 0.55)  # bid and last 7 pts under the fair value at entry
    api.b["d"] = Book("d", (Level(0.55, 1000),), (Level(0.56, 1000),))
    fills = engine.tick()
    assert engine.fair == {} and [f.reason for f in fills] == ["conv-stop"] and ledger.holdings == {}


def test_catalog_refresh_settles_holdings(world):
    engine, api, ledger, now, _ = world
    engine.tick()  # buys D YES in Texas
    held = ledger.of("conv")[0]
    cost, qty = held.cost, held.qty
    api.market_list = [MarketInfo("m1", "Will the Democratic Party win the Texas Senate?", "settled", ("d",), "YES"),
                       MarketInfo("m2", "Will the Republican Party win the Texas Senate?", "settled", ("r",), "NO"),
                       MarketInfo("m3", "Will the Democratic Party win the Ohio Senate?", "open", ("od",), None),
                       MarketInfo("m4", "Will the Republican Party win the Ohio Senate?", "open", ("or",), None)]
    now[0] += CFG.catalog_refresh_s + 1
    engine.tick()
    assert ledger.holdings == {} and ledger.cash == pytest.approx(100_000 - cost + qty)
    assert "S-TX" not in engine.catalog.races and "S-OH" in engine.catalog.races
    assert ledger.store.fills("paper")[-1].reason == "settled-yes"


def test_contested_paper_fills_are_recorded(world):
    engine, api, ledger, now, _ = world
    engine.tick()  # buys at 0.585
    now[0] += 10
    set_market(api, "d", 0.56, 0.60)  # the 0.585 ask is gone before the next cycle
    engine.tick()
    assert ledger.store.paper_checks() == (1, 1)


def test_daily_summary_includes_smart_score(world):
    engine, api, ledger, now, _ = world
    engine.tick()
    first_day = utc_day(now[0])
    sent = []
    engine.telegram.send = sent.append
    now[0] += 86_400
    engine.tick()
    assert any("Daily summary" in m and "Smart Score (global): 61.5" in m for m in sent)
    assert any("equity at mid " in m for m in sent)  # /status below it shows equity at sell prices
    assert ledger.store.get_kv("smart_score")  # the latest
    assert "61.5" in ledger.store.get_kv(f"smart_score:{first_day}")  # and kept for the day it summarises


def test_a_bad_smart_score_reply_cannot_stop_the_midnight_roll(world):
    engine, api, ledger, now, _ = world
    engine.tick()
    api.smart_score = lambda: ["marketType", "rank"]  # an object where a list of rows was expected
    sent = []
    engine.telegram.send = sent.append
    now[0] += 86_400
    engine.tick()
    assert ledger.store.get_kv("paper:day") == utc_day(now[0])  # the day rolled: a restart will not crash again
    assert any("Daily summary" in m and "Smart Score: unavailable" in m for m in sent)


def test_a_failing_book_read_skips_only_that_order(world):
    engine, api, ledger, now, _ = world
    engine.tick()  # opens the Texas position
    now[0] += 10
    set_market(api, "d", 0.62, 0.63)  # its exit is due
    set_market(api, "od", 0.54, 0.56)
    set_market(api, "or", 0.50, 0.52)  # Ohio bids sum to 1.04: a basket candidate...
    del api.b["or"]  # ...whose book read fails
    assert [f.reason for f in engine.tick()] == ["conv-exit"]


def test_one_reference_outage_keeps_the_other_sources_quotes(world):
    engine, *_ = world

    def down(keys):
        raise ConnectionError("polymarket down")

    engine.poly.quotes = down
    engine.tick()
    assert set(engine.ref) == {"KD", "KR"} and "S-TX" in engine.fair


def test_fair_outage_alert_fires_without_any_fair_value_since_start(world):
    engine, api, ledger, now, refs = world
    refs.q = {}  # no reference prices from the start
    sent = []
    engine.telegram.send = sent.append
    engine.tick()
    now[0] += CFG.fair_outage_alert_s + 1
    engine.tick()
    assert any("No fair value" in m for m in sent)


def test_a_market_list_that_loses_a_held_market_is_not_trusted(world):
    engine, api, ledger, now, _ = world
    engine.tick()  # buys D YES in Texas
    sent = []
    engine.telegram.send = sent.append
    api.market_list = [MarketInfo("m3", "Will the Democratic Party win the Ohio Senate?", "open", ("od",), None),
                       MarketInfo("m4", "Will the Republican Party win the Ohio Senate?", "open", ("or",), None)]
    now[0] += CFG.catalog_refresh_s + 1
    engine.tick()
    assert "S-TX" in engine.catalog.races and "d" in engine.quotes  # the current list is kept: still protected
    assert any("Market list looks incomplete" in m for m in sent)


def test_a_market_list_where_everything_settled_is_accepted(world):
    engine, api, ledger, now, _ = world
    engine.tick()  # buys D YES in Texas
    api.market_list = [MarketInfo("m1", "Will the Democratic Party win the Texas Senate?", "settled", ("d",), "YES"),
                       MarketInfo("m2", "Will the Republican Party win the Texas Senate?", "settled", ("r",), "NO"),
                       MarketInfo("m3", "Will the Democratic Party win the Ohio Senate?", "settled", ("od",), "NO"),
                       MarketInfo("m4", "Will the Republican Party win the Ohio Senate?", "settled", ("or",), "YES")]
    sent = []
    engine.telegram.send = sent.append
    now[0] += CFG.catalog_refresh_s + 1
    engine.tick()
    assert engine.catalog.races == {} and ledger.holdings == {}  # the tournament is over, not an incomplete list
    assert not any("incomplete" in m for m in sent)
    now[0] += 2 * CFG.fair_outage_alert_s
    engine.tick()
    assert not any("No fair value" in m for m in sent)  # nothing left to value: no outage alert


def test_a_list_missing_a_held_market_is_accepted_after_an_hour(world):
    engine, api, ledger, now, _ = world
    engine.tick()  # buys D YES in Texas
    set_market(api, "d", 0.60, 0.61)  # above its price stop: the position stays open throughout
    api.market_list = [MarketInfo("m3", "Will the Democratic Party win the Ohio Senate?", "open", ("od",), None),
                       MarketInfo("m4", "Will the Republican Party win the Ohio Senate?", "open", ("or",), None),
                       MarketInfo("m5", "Will the Democratic Party win the Iowa Senate?", "open", ("id",), None),
                       MarketInfo("m6", "Will the Republican Party win the Iowa Senate?", "open", ("ir",), None)]
    for _ in range(3):
        now[0] += CFG.catalog_refresh_s + 1
        engine.tick()
        assert "S-IA" not in engine.catalog.races
    now[0] += CFG.catalog_refresh_s + 1
    engine.tick()
    assert "S-IA" in engine.catalog.races and "d" in engine.quotes  # accepted; the held market is still quoted


def test_a_failing_reference_source_does_not_slow_the_other(world):
    engine, api, ledger, now, refs = world
    calls = []

    def kalshi(keys):
        calls.append(now[0])
        return refs.q

    def down(keys):
        raise ConnectionError("polymarket down")

    engine.kalshi.quotes, engine.poly.quotes = kalshi, down
    for _ in range(5):
        engine.tick()
        now[0] += CFG.ref_poll_s
    assert len(calls) == 5  # Kalshi every REF_POLL_S, although Polymarket backs off


def test_an_unchanged_book_is_not_bought_again_every_cycle(world):
    engine, api, ledger, now, _ = world
    set_market(api, "od", 0.53, 0.55, bid_qty=120)
    set_market(api, "or", 0.50, 0.52, bid_qty=120)  # bids sum to 1.03: a basket, with 120 shares on each leg's bid
    for _ in range(10):
        engine.tick()
        now[0] += CFG.sig_poll_s
    held = [h.qty for h in ledger.of("arb", "S-OH")]
    assert len(held) == 2 and max(held) <= 120  # never more sets than the book ever showed


def test_the_loss_stop_alert_comes_once_per_utc_day_and_shows_in_status(world):
    engine, api, ledger, now, _ = world
    api.market_list = list(CATALOG.market_of_exchange.values())  # catalog refreshes keep the same races
    engine.telegram = Telegram("", "", clock=engine.clock)
    sent = []
    engine.telegram.send = sent.append
    set_market(api, "od", 0.53, 0.55)
    set_market(api, "or", 0.50, 0.52)  # a basket on offer every cycle: an entry for the loss stop to refuse
    engine.tick()
    assert "LOSS-STOPPED" not in engine.status_text()
    engine.day_start_equity = 200_000.0  # equity is now half of the day's baseline
    for _ in range(4):
        now[0] += 1800
        engine.tick()
    assert sum("Daily loss stop" in m for m in sent) == 1
    assert "| LOSS-STOPPED" in engine.status_text()
    now[0] += 86_400
    engine.tick()  # a new day, a new baseline: no longer stopped
    assert "LOSS-STOPPED" not in engine.status_text()
    engine.day_start_equity = 200_000.0
    now[0] += 60
    engine.tick()
    assert sum("Daily loss stop" in m for m in sent) == 2  # the new day gets its own alert


def test_status_shows_the_kill_file(world, tmp_path):
    engine, *_ = world
    engine.cfg = replace(engine.cfg, kill_file=tmp_path / "KILL")
    assert "KILL" not in engine.status_text()
    (tmp_path / "KILL").write_text("")
    assert "| KILL" in engine.status_text()


def test_a_market_list_with_no_open_races_alerts_every_six_hours(world):
    engine, api, ledger, now, refs = world
    empty = Engine(CFG, api, Catalog.build([]), MAPPING, refs, FakeRefs({}), ledger.store, ledger,
                   PaperExecutor(ledger, engine.clock), Telegram("", "", clock=engine.clock), Control(),
                   clock=engine.clock)
    sent = []
    empty.telegram.send = sent.append
    for _ in range(3):  # now, 3 h later, 6 h later
        empty.tick()
        now[0] += 3 * 3600
    assert sum("no open races" in m for m in sent) == 2


def fresh_refs(refs, now):
    """The same reference quotes, fetched now: a test that jumps hours ahead would otherwise find them stale."""
    refs.q = {k: replace(q, fetched_at=now[0]) for k, q in refs.q.items()}


def test_an_entry_already_through_its_own_price_stop_is_not_taken(world):
    engine, api, ledger, now, _ = world
    # The reviewer's probe: fair 0.625 and a static book 0.555 / 0.56 (last 0.56). A position bought at 0.56 would
    # have its price stop at 0.575, above the bid: entry and stop alternated every cycle.
    api.q["d"] = Quote("d", "m", 0.555, 0.56, 0.56)
    api.b["d"] = Book("d", (Level(0.555, 1000),), (Level(0.56, 1000),))
    reasons = []
    for _ in range(8):
        reasons += [f.reason for f in engine.tick() if f.race == "S-TX"]
        now[0] += CFG.sig_poll_s
    assert reasons.count("conv-entry") <= 1 and "conv-stop" not in reasons
    assert reasons == []  # the exit price is already within a tick of the stop: never entered


def test_a_price_stop_blocks_new_entries_in_that_race_for_the_cooldown(world):
    engine, api, ledger, now, refs = world
    cooldown = 12 * 3600  # CONV_STOP_COOLDOWN_H
    assert [f.reason for f in engine.tick()] == ["conv-entry"]  # D YES at 0.585, fair 0.625: price stop at 0.575
    now[0] += 15
    api.q["d"] = Quote("d", "m", 0.55, 0.555, 0.55)
    api.b["d"] = Book("d", (Level(0.55, 1000),), (Level(0.555, 1000),))
    assert [f.reason for f in engine.tick()] == ["conv-stop"]
    stopped_at = now[0]
    set_market(api, "d", 0.58, 0.585)  # the same 4-point gap is back at once
    for later in (15, 6 * 3600, cooldown):
        now[0] = stopped_at + later
        fresh_refs(refs, now)
        assert engine.tick() == []
    restarted = Engine(CFG, api, CATALOG, MAPPING, refs, FakeRefs({}), ledger.store, ledger,
                       PaperExecutor(ledger, engine.clock), Telegram("", ""), Control(), clock=engine.clock)
    assert restarted.tick() == []  # the cooldown is read from the stored fills: a restart does not reset it
    now[0] = stopped_at + cooldown + 15
    fresh_refs(refs, now)
    assert [f.reason for f in restarted.tick()] == ["conv-entry"]


def test_each_cycle_saves_the_status_the_dashboard_reads(world):
    engine, api, ledger, now, refs = world
    engine.tick()
    assert json.loads(ledger.store.get_kv("status:paper")) == {"ts": now[0], "stage": "paper", "loss_stopped": False}


def test_a_status_that_cannot_be_saved_does_not_stop_the_cycle(world, monkeypatch):
    engine, api, ledger, now, refs = world
    real = ledger.store.set_kv

    def failing(key, value):
        if key.startswith("status:"):
            raise sqlite3.OperationalError("disk I/O error")
        real(key, value)

    monkeypatch.setattr(ledger.store, "set_kv", failing)
    fills = engine.tick()
    assert [f.reason for f in fills] == ["conv-entry"] and engine.last_tick == now[0]
    assert ledger.store.get_kv("status:paper") is None


def test_a_strategy_left_out_opens_nothing_but_still_exits_what_it_holds(world):
    engine, api, ledger, now, _ = world
    engine.tick()  # this file's CFG lists conv: the cheap Texas side is bought
    assert ledger.of("conv")
    engine.cfg = replace(engine.cfg, strategies="arb,fav")  # the new default: no fair-value short holds
    now[0] += 10
    set_market(api, "od", 0.53, 0.55)
    set_market(api, "or", 0.50, 0.52)  # an Ohio basket is still bought
    set_market(api, "d", 0.62, 0.63)  # and the Texas position still takes its profit
    assert sorted(f.reason for f in engine.tick()) == ["arb-entry", "arb-entry", "conv-exit"]


def test_fair_value_entries_are_off_by_default(world):
    engine, api, ledger, *_ = world
    engine.cfg = replace(engine.cfg, strategies=load_settings({"SIG_API_KEY": "k", "TOURNAMENT_SLUG": "t"}).strategies)
    assert engine.tick() == [] and ledger.holdings == {}


def test_a_race_at_its_cap_does_not_spend_the_book_reads(world):
    engine, api, ledger, now, _ = world
    engine.cfg = replace(engine.cfg, max_books_per_tick=2, strategies="arb")
    ledger.apply(Fill(0, "paper", "arb", "S-OH", "od", "no", "buy", 3300, 0.47, "arb-entry"))
    ledger.apply(Fill(0, "paper", "arb", "S-OH", "or", "no", "buy", 3300, 0.50, "arb-entry"))  # at the race cap
    set_market(api, "od", 0.53, 0.55)
    set_market(api, "or", 0.50, 0.52)  # Ohio: the best edge (bids sum 1.03), but no room
    set_market(api, "d", 0.60, 0.605)
    set_market(api, "r", 0.42, 0.425)  # Texas: bids sum 1.02
    fills = engine.tick()
    assert sorted((f.race, f.reason) for f in fills) == [("S-TX", "arb-entry")] * 2
    assert api.book_reads == 2  # Texas's two books; Ohio's were never read


def test_a_candidate_with_just_enough_room_is_still_read(world):
    engine, api, ledger, now, _ = world
    engine.cfg = replace(engine.cfg, strategies="arb")
    ledger.apply(Fill(0, "paper", "arb", "S-OH", "od", "no", "buy", 3200, 0.4925, "arb-entry"))
    ledger.apply(Fill(0, "paper", "arb", "S-OH", "or", "no", "buy", 3200, 0.50, "arb-entry"))  # 3,176: 24 left
    set_market(api, "od", 0.55, 0.56)
    set_market(api, "or", 0.50, 0.51)  # 25 sets cost 23.75 at the top of the books: they still fit
    fills = engine.tick()
    assert [(f.reason, f.qty) for f in fills] == [("arb-entry", 25)] * 2 and api.book_reads == 2


def test_no_book_is_read_for_a_fair_value_entry_with_no_room(world):
    engine, api, ledger, *_ = world
    ledger.apply(Fill(0, "paper", "conv", "S-ZZ", "zz", "yes", "buy", 80_000, 0.5, "conv-entry"))  # the whole cap
    assert engine.tick() == [] and api.book_reads == 0


FAV_CFG = replace(CFG, strategies="arb,fav")


@pytest.fixture
def fav_world():
    """Texas with a favourite: Kalshi prices the Democrat at 0.955 (one source: Polymarket is silent, so the bar is
    0.015 + an uncertainty of 0.015), and the tournament sells D YES at 0.91."""
    now = [1_000_000.0]
    clock = lambda: now[0]
    refs_k = FakeRefs({"KD": RefQuote("kalshi", "KD", 0.95, 0.96, 1e6, now[0]),
                       "KR": RefQuote("kalshi", "KR", 0.04, 0.05, 1e6, now[0])})
    api = FakeApi()
    set_market(api, "d", 0.90, 0.91)
    set_market(api, "r", 0.05, 0.06)
    set_market(api, "od", 0.50, 0.52)
    set_market(api, "or", 0.47, 0.49)
    ledger = Ledger(Store(":memory:"), "paper", 100_000.0)
    engine = Engine(FAV_CFG, api, CATALOG, MAPPING, refs_k, FakeRefs({}), ledger.store, ledger,
                    PaperExecutor(ledger, clock), Telegram("", ""), Control(), clock=clock)
    return engine, api, ledger, now, refs_k


def test_a_favourite_is_bought_and_held_while_the_tournament_falls(fav_world):
    engine, api, ledger, now, _ = fav_world
    fills = engine.tick()
    # one source: half of the 800 stake at a limit of 0.925 is 432 shares
    assert [(f.race, f.reason, f.side, f.qty, f.price) for f in fills] == [("S-TX", "fav-entry", "yes", 432, 0.91)]
    assert ledger.of("fav")[0].fair_entry == pytest.approx(0.955)
    now[0] += 10
    set_market(api, "d", 0.84, 0.85)  # 11 points under fair: a fair-value short hold would have stopped out
    assert engine.tick() == [] and ledger.of("fav")[0].qty == 432


def test_a_favourite_is_sold_once_the_tournament_pays_its_fair_value(fav_world):
    engine, api, ledger, now, _ = fav_world
    engine.tick()
    now[0] += 10
    set_market(api, "d", 0.955, 0.96)
    assert [(f.reason, f.qty, f.price) for f in engine.tick()] == [("fav-exit", 432, 0.955)]
    assert ledger.holdings == {} and ledger.cash == pytest.approx(100_000 + 432 * (0.955 - 0.91))


def test_a_favourite_is_sold_when_the_reference_drops_under_0_85(fav_world):
    engine, api, ledger, now, refs = fav_world
    engine.tick()
    now[0] += 20  # the next Kalshi read is due (every 15 s)
    refs.q = {"KD": RefQuote("kalshi", "KD", 0.83, 0.84, 1e6, now[0]),
              "KR": RefQuote("kalshi", "KR", 0.16, 0.17, 1e6, now[0])}
    assert [(f.reason, f.qty) for f in engine.tick()] == [("fav-stop", 432)]


def test_a_no_favourite_is_bought_and_sold_on_the_no_side(fav_world):
    engine, api, ledger, now, refs = fav_world
    refs.q = {"KD": RefQuote("kalshi", "KD", 0.04, 0.05, 1e6, now[0]),
              "KR": RefQuote("kalshi", "KR", 0.95, 0.96, 1e6, now[0])}
    set_market(api, "d", 0.09, 0.10)  # NO on the Democrat costs 1 - 0.09 = 0.91 against a fair 0.955
    set_market(api, "r", 0.88, 0.96)  # (bids sum 0.97: no basket)
    fills = engine.tick()
    assert [(f.reason, f.exchange_id, f.side, f.price) for f in fills] == [("fav-entry", "d", "no",
                                                                            pytest.approx(0.91))]
    now[0] += 10
    set_market(api, "d", 0.04, 0.045)  # NO now sells at 1 - 0.045 = 0.955: the fair value
    assert [(f.reason, f.side) for f in engine.tick()] == [("fav-exit", "no")]


def test_favourites_left_out_buy_nothing(fav_world):
    engine, *_ = fav_world
    engine.cfg = replace(engine.cfg, strategies="arb")
    assert engine.tick() == []


def test_a_basket_race_left_unread_is_not_given_to_a_favourite(fav_world):
    engine, api, ledger, now, _ = fav_world
    engine.cfg = replace(engine.cfg, max_books_per_tick=3)
    set_market(api, "od", 0.53, 0.55)
    set_market(api, "or", 0.52, 0.54)  # Ohio: the best basket (bids sum 1.05) takes 2 of the 3 reads
    set_market(api, "r", 0.12, 0.13)  # Texas: a basket (bids sum 1.02) and a favourite (D YES at 0.91, fair 0.955)
    fills = engine.tick()
    # one read left: not enough for Texas's basket, and Texas stays reserved for it rather than going to a favourite
    assert sorted((f.race, f.reason) for f in fills) == [("S-OH", "arb-entry")] * 2


def test_a_thin_basket_is_not_read_again_while_its_quotes_stand(fav_world):
    engine, api, ledger, now, _ = fav_world
    engine.cfg = replace(engine.cfg, max_books_per_tick=3)
    set_market(api, "od", 0.53, 0.55, bid_qty=10)
    set_market(api, "or", 0.52, 0.54, bid_qty=10)  # Ohio screens best (bids sum 1.05) but its books hold 10 shares
    set_market(api, "r", 0.12, 0.13)  # Texas: a basket (bids sum 1.02) the budget cannot also read this cycle
    assert engine.tick() == [] and api.book_reads == 2  # Ohio read, nothing to buy; Texas kept for its basket
    now[0] += 10
    fills = engine.tick()  # Ohio's quotes are unchanged: it is skipped, so Texas is read and its basket bought
    assert sorted((f.race, f.reason) for f in fills) == [("S-TX", "arb-entry")] * 2 and api.book_reads == 4


def test_a_thin_favourite_is_not_read_again_while_its_quote_stands(fav_world):
    engine, api, ledger, now, _ = fav_world
    set_market(api, "d", 0.90, 0.91, ask_qty=10)  # half of 10 shares is under the 25-share minimum
    assert engine.tick() == [] and api.book_reads == 1
    now[0] += 10
    assert engine.tick() == [] and api.book_reads == 1
    now[0] += 10
    set_market(api, "d", 0.90, 0.91, ask_qty=1000)
    set_market(api, "d", 0.895, 0.905)  # the quote moved: read again, and bought
    assert [f.reason for f in engine.tick()] == ["fav-entry"] and api.book_reads == 2


def test_expected_at_settlement_follows_the_reference(fav_world):
    engine, api, ledger, now, refs = fav_world
    engine.tick()  # 432 D YES at 0.91, fair 0.955
    now[0] += 20
    refs.q = {"KD": RefQuote("kalshi", "KD", 0.79, 0.81, 1e6, now[0]),
              "KR": RefQuote("kalshi", "KR", 0.19, 0.21, 1e6, now[0])}
    set_market(api, "d", 0.75, 0.76)  # under the stop's floor: held
    assert engine.tick() == [] and ledger.of("fav")[0].qty == 432
    line = favourites_line(ledger.snapshot(), fav_fair_now(ledger.store, "paper"))
    assert "expected at settlement -48 (at the latest fair values)" in line  # 432 x (0.80 - 0.91)


def test_a_favourite_far_too_cheap_to_be_true_is_not_bought(fav_world):
    engine, api, ledger, now, _ = fav_world
    sent = []
    engine.telegram.send = sent.append
    set_market(api, "d", 0.59, 0.60)  # 35 points under fair: a mapping mistake, far more likely than a bargain
    assert engine.tick() == [] and ledger.holdings == {} and api.book_reads == 0
    assert any("S-TX" in m and "mapping" in m for m in sent)


def test_status_shows_equity_at_sell_prices_and_at_settlement(fav_world):
    engine, api, ledger, now, _ = fav_world
    engine.tick()  # buys 432 D YES at 0.91, fair 0.955, bid 0.90
    text = engine.status_text()
    assert "equity 99,996 at sell prices" in text
    assert "at settlement 100,019 (+19 since start)" in text


def test_a_basket_is_sold_early_when_favourites_still_held_leave_baskets_short_of_their_cap(world):
    engine, api, ledger, now, _ = world
    engine.cfg = engine.risk.cfg = replace(CFG, strategies="arb", arb_cap_frac=1.0)  # favourites switched off...
    ledger.apply(Fill(now[0], "paper", "fav", "S-OH", "od", "yes", "buy", 20_000, 0.60, "fav-entry"))  # ...12,000 held
    for ex, px in (("d", 0.48), ("r", 0.49)):  # 27,000 sets at 0.97: 26,190, over 80% of the 28,000 baskets can reach
        ledger.apply(Fill(now[0], "paper", "arb", "S-TX", ex, "no", "buy", 27_000, px, "arb-entry"))
    set_market(api, "d", 0.49, 0.50)
    set_market(api, "r", 0.505, 0.51)  # not a buy (bids 0.995); selling pays 0.99 a set: over cost + half the profit
    assert "arb-exit" in {f.reason for f in engine.tick()}
