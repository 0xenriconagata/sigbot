import threading
from dataclasses import replace

import pytest

from sigbot.catalog import Catalog
from sigbot.config import load_settings
from sigbot.engine import Engine
from sigbot.ledger import Ledger
from sigbot.ledger_types import Fill
from sigbot.live import COLLECT_GRACE_S, LiveExecutor
from sigbot.notify import Control, Telegram
from sigbot.paper import PaperExecutor
from sigbot.reconcile import Reconciler
from sigbot.refs.mapping import MapRow
from sigbot.refs.models import RefQuote
from sigbot.sig.client import SigError
from sigbot.sig.models import Book, HeldPosition, Level, MarketInfo, OrderFills, OrderResult, Quote
from sigbot.store import Store

CFG = load_settings({"SIG_API_KEY": "k", "TOURNAMENT_SLUG": "t", "STAGE": "live10", "KILL_FILE": "no.KILL",
                     "STRATEGIES": "arb,conv", "ARB_CAP_FRAC": "0.30", "NET_CAP_FRAC": "0.25"})
MARKETS = [
    MarketInfo("m1", "Will the Democratic Party win the Texas Senate?", "open", ("d",), None),
    MarketInfo("m2", "Will the Republican Party win the Texas Senate?", "open", ("r",), None),
    MarketInfo("m3", "Will the Democratic Party win the Ohio Senate?", "open", ("od",), None),
    MarketInfo("m4", "Will the Republican Party win the Ohio Senate?", "open", ("or",), None),
]
CATALOG = Catalog.build(MARKETS)
MAPPING = {"S-TX": [MapRow("S-TX", "D", "KD", "PD"), MapRow("S-TX", "R", "KR", "PR")]}


class Exchange:
    """Quotes, books, orders and positions of a fake tournament. Orders fill completely at their limit unless a
    policy says otherwise; positions follow the fills."""

    def __init__(self):
        self.q, self.b = {}, {}
        self.pos = {}
        self.cash = 99_500.0
        self.sent = []
        self.cancels = 0
        self.fills = {}
        self.position_reads = 0
        self.market_list = list(MARKETS)
        self.policy = lambda leg: (leg.qty, False)  # (shares traded at the limit, still resting)

    def quotes(self, ids):
        return {i: self.q[i] for i in ids if i in self.q}

    def book(self, ex):
        return self.b[ex]

    def markets(self, status="open"):
        return list(self.market_list)

    def smart_score(self):
        return []

    def positions(self):
        self.position_reads += 1
        return [HeldPosition(ex, "m", "t", q, 0.5, 0.5, False) for ex, q in self.pos.items()]

    def balance(self):
        return self.cash

    def _fill(self, leg):
        traded, resting = self.policy(leg)
        sign = (1 if leg.side == "yes" else -1) * (1 if leg.action == "buy" else -1)
        self.pos[leg.exchange_id] = self.pos.get(leg.exchange_id, 0) + sign * traded
        self.cash -= (1 if leg.action == "buy" else -1) * traded * leg.price
        oid = f"o{len(self.sent)}"
        self.fills.setdefault(oid, OrderFills(oid, traded, leg.price if traded else None))  # a test may say more
        return OrderResult(oid, leg.exchange_id, resting, traded, traded * leg.price, leg.action, leg.side)

    def place_order(self, leg, key, expires_at=None):
        self.sent.append(leg)
        return self._fill(leg)

    def place_multi_leg(self, legs, key, expires_at=None):
        out = []
        for leg in legs:
            self.sent.append(leg)
            out.append(self._fill(leg))
        return out

    def cancel_all(self):
        self.cancels += 1
        return 0

    def order_fills(self, order_id):
        return self.fills[order_id]


class Refs:
    def __init__(self, quotes):
        self.q = quotes

    def quotes(self, keys):
        return {k: self.q[k] for k in keys if k in self.q}


def set_market(x, ex, bid, ask, last=None):
    x.q[ex] = Quote(ex, "m", bid, ask, last)
    x.b[ex] = Book(ex, (Level(bid, 1000),), (Level(ask, 1000),))


@pytest.fixture
def world():
    now = [1_000_000.0]
    clock = lambda: now[0]
    x = Exchange()
    set_market(x, "d", 0.58, 0.585)  # fair 0.625: a fair-value buy
    set_market(x, "r", 0.42, 0.44)
    set_market(x, "od", 0.50, 0.52)
    set_market(x, "or", 0.47, 0.49)
    refs = Refs({"KD": RefQuote("kalshi", "KD", 0.62, 0.63, 1e6, now[0]),
                 "KR": RefQuote("kalshi", "KR", 0.37, 0.38, 1e6, now[0])})
    store = Store(":memory:")
    ledger = Ledger(store, "live", x.cash)
    ex = LiveExecutor(x, ledger, CFG, clock=clock)
    sent = []
    tg = Telegram("", "")
    tg.send = sent.append
    engine = Engine(CFG, x, CATALOG, MAPPING, refs, Refs({}), store, ledger, ex, tg, Control(store), clock=clock,
                    reconciler=Reconciler(x, ledger, ex))
    return engine, x, ledger, now, sent


def run_once(engine):
    stop = threading.Event()
    engine.run(stop, sleep=lambda s: stop.set())


def test_live_start_up_cancels_resting_orders_and_reads_the_positions_first(world):
    engine, x, ledger, now, sent = world
    x.pos = {"zz": 500}  # the owner's own position, bought by hand
    run_once(engine)
    assert x.cancels == 1 and engine.reconciler.external == {"zz": 500}
    started = [m for m in sent if m.startswith("sigbot started")]
    assert len(started) == 1 and "your positions 1" in started[0] and sent[-1] == "sigbot stopped"


def test_a_resting_order_keeps_its_race_out_of_later_cycles_until_its_fills_are_booked(world):
    engine, x, ledger, now, sent = world
    x.policy = lambda leg: (100, True)
    fills = engine.tick()
    assert [(f.reason, f.qty) for f in fills] == [("conv-entry", 100)]
    set_market(x, "d", 0.63, 0.635)  # take-profit territory, but the entry is still resting
    now[0] += 10
    assert engine.tick() == [] and len(x.sent) == 1
    x.fills["o1"] = OrderFills("o1", 180, 0.585)
    x.policy = lambda leg: (leg.qty, False)
    now[0] += CFG.live_order_expiry_s + COLLECT_GRACE_S
    fills = engine.tick()
    assert [(f.reason, f.qty) for f in fills] == [("conv-entry", 80), ("conv-exit", 180)]
    assert "LIVE fills" in sent[-1]


def test_reconciliation_runs_every_minute_and_a_mismatch_pauses_entries(world):
    engine, x, ledger, now, sent = world
    engine.tick()
    assert x.position_reads == 1
    now[0] += 30
    engine.tick()
    assert x.position_reads == 1  # not due yet
    x.pos["d"] += 50  # shares the books do not know about
    for _ in range(2):
        now[0] += CFG.reconcile_s
        engine.tick()
    assert engine.control.paused and any("did not match" in m for m in sent)
    assert [e[2] for e in engine.store.events_since(0, "error")] == ["reconcile-mismatch"]


def test_races_where_the_owner_holds_a_position_get_no_new_entries(world):
    engine, x, ledger, now, sent = world
    x.pos = {"r": 40}  # the owner holds Texas R YES
    engine._start_live()
    assert engine.tick() == [] and x.sent == []  # the Texas D buy is not taken
    assert engine.equity("mid") == pytest.approx(x.cash + 40 * 0.43)  # the owner's shares count, at the mid


def test_an_uneven_basket_is_completed_or_after_the_deadline_unwound(world):
    engine, x, ledger, now, sent = world
    set_market(x, "od", 0.53, 0.55)
    set_market(x, "or", 0.50, 0.52)  # YES bids sum 1.03: buy NO on both
    x.policy = lambda leg: (leg.qty if leg.exchange_id == "od" else leg.qty - 200, False)
    engine.tick()
    sets = {h.exchange_id: h.qty for h in ledger.of("arb")}
    assert sets["od"] - sets["or"] == 200
    x.policy = lambda leg: (leg.qty, False)
    now[0] += 10
    fills = engine.tick()  # NO on "or" at 0.50: the completed sets stay within break-even + 0.02
    assert [(f.reason, f.exchange_id, f.qty) for f in fills] == [("arb-repair", "or", 200)]
    assert len({h.qty for h in ledger.of("arb")}) == 1
    # again uneven, and this time completing it would cost too much: wait, then sell the excess
    ledger.apply(Fill(now[0], "live", "arb", "S-OH", "od", "no", "buy", 100, 0.47, "arb-entry"))
    x.pos["od"] -= 100
    set_market(x, "or", 0.19, 0.52)  # NO on "or" now 0.81: 100 of them cost 81, the budget is 80
    now[0] += 10
    assert engine.tick() == []
    now[0] += CFG.arb_repair_s
    fills = engine.tick()
    assert [(f.reason, f.exchange_id, f.qty, f.action) for f in fills] == [("arb-unwind", "od", 100, "sell")]
    assert any("still uneven" in m for m in sent)
    assert "unhedged-basket" in [e[2] for e in engine.store.events_since(0, "error")]


def test_a_failed_cancel_is_retried_next_cycle(world):
    engine, x, ledger, now, sent = world
    calls = []

    def flaky():
        calls.append(1)
        if len(calls) == 1:
            raise SigError(503, "SERVICE_UNAVAILABLE", "paused")
        return 0
    x.cancel_all = flaky
    engine.control.request_cancel()
    engine.tick()
    now[0] += 10
    engine.tick()
    now[0] += 10
    engine.tick()
    assert len(calls) == 2


def test_order_problems_are_reported_and_recorded(world):
    engine, x, ledger, now, sent = world

    def rejected(leg, key, expires_at=None):
        raise SigError(400, "VALIDATION_ERROR", "insufficient funds")
    x.place_order = rejected
    engine.tick()
    assert any(m.startswith("Order problems") and "insufficient funds" in m for m in sent)
    assert [e[2] for e in engine.store.events_since(0, "warning")] == ["order-problem"]


def test_a_crash_is_recorded_as_an_event(world):
    engine, x, ledger, now, sent = world

    def broken(ids):
        raise RuntimeError("bug")
    x.quotes = broken
    with pytest.raises(RuntimeError):
        run_once(engine)
    assert [e[2] for e in engine.store.events_since(0, "error")] == ["crash"]


def test_a_price_stop_with_an_old_last_trade_fires_once_the_bid_stays_down():
    now = [1_000_000.0]
    x = Exchange()
    set_market(x, "d", 0.58, 0.585, last=0.60)
    set_market(x, "r", 0.42, 0.44)
    ledger = Ledger(Store(":memory:"), "paper", 100_000.0)
    refs = Refs({"KD": RefQuote("kalshi", "KD", 0.62, 0.63, 1e6, now[0]),
                 "KR": RefQuote("kalshi", "KR", 0.37, 0.38, 1e6, now[0])})
    engine = Engine(CFG, x, CATALOG, MAPPING, refs, Refs({}), ledger.store, ledger,
                    PaperExecutor(ledger, lambda: now[0]), Telegram("", ""), Control(), clock=lambda: now[0])
    engine.tick()  # buys D YES, price stop at ~0.575
    refs.q = {}  # no fair value from now on: only the price stop can act
    set_market(x, "d", 0.55, 0.56, last=0.60)  # the bid fell; the last trade is old and still above the stop
    for step in (200, 60):
        now[0] += step
        assert engine.tick() == []
    now[0] += CFG.conv_stop_confirm_s
    assert [f.reason for f in engine.tick()] == ["conv-stop"]


def test_a_held_market_that_settled_out_of_sight_is_paid_out_not_taken_for_a_mismatch(world):
    engine, x, ledger, now, sent = world
    engine.tick()  # buys Texas D YES
    x.pos.pop("d")  # its position is gone: the market settled
    x.market_list[0] = MarketInfo("m1", "Will the Democratic Party win the Texas Senate?", "settled", ("d",), "YES")
    for _ in range(2):
        now[0] += CFG.reconcile_s
        engine.tick()
    assert ledger.of("conv") == [] and not engine.control.paused
    assert any(m.startswith("Settled YES") for m in sent) and engine.store.events_since(0, "error") == []


def test_a_problem_repeating_every_cycle_is_messaged_once_per_five_minutes(world):
    engine, x, ledger, now, sent = world

    def rejected(leg, key, expires_at=None):
        raise SigError(400, "VALIDATION_ERROR", "insufficient funds")
    x.place_order = rejected
    for _ in range(3):
        engine.tick()
        now[0] += CFG.sig_poll_s
    assert sum(m.startswith("Order problems") for m in sent) == 1
    assert len(engine.store.events_since(0, "warning")) == 3  # every one is still recorded


def test_no_entries_until_the_positions_have_been_read(world):
    engine, x, ledger, now, sent = world
    x.pos = {"d": 500}  # the owner's own Texas D shares
    real = x.positions

    def no_valuation():
        raise SigError(409, "CONFLICT", "no valuation yet")
    x.positions = no_valuation
    run_once(engine)  # the start-up reconciliation fails
    assert x.sent == [] and ledger.holdings == {}  # nothing is bought while the owner's positions are unknown
    x.positions = real
    now[0] += CFG.reconcile_s
    engine.tick()
    assert engine.reconciler.external == {"d": 500} and x.sent == []  # Texas is the owner's race: left alone


def test_entries_pause_while_the_positions_cannot_be_read(world):
    engine, x, ledger, now, sent = world
    set_market(x, "d", 0.55, 0.62)  # no edge yet (no fair-value buy, no basket)
    engine.tick()
    real = x.positions

    def down():
        raise SigError(503, "SERVICE_UNAVAILABLE", "reporting")
    x.positions = down
    for _ in range(6):
        now[0] += CFG.reconcile_s
        engine.tick()
    set_market(x, "d", 0.58, 0.585)  # a fair-value buy, but the books have gone unchecked for 6 minutes
    now[0] += CFG.reconcile_s
    engine.kalshi.q = {k: replace(q, fetched_at=now[0]) for k, q in engine.kalshi.q.items()}
    assert engine.tick() == [] and any("new entries paused" in m for m in sent)
    x.positions = real
    now[0] += CFG.reconcile_s
    engine.kalshi.q = {k: replace(q, fetched_at=now[0]) for k, q in engine.kalshi.q.items()}
    assert [f.reason for f in engine.tick()] == ["conv-entry"]


def test_fills_the_report_showed_late_are_found_before_anything_is_called_a_mismatch(world):
    engine, x, ledger, now, sent = world
    x.policy = lambda leg: (100, True)
    engine.tick()  # Texas D: 100 at placement, the rest rests
    x.policy = lambda leg: (leg.qty, False)
    x.pos["d"] += 80  # 80 more filled while it rested
    x.cash -= 80 * 0.585
    x.fills["o1"] = OrderFills("o1", 100, 0.585)  # the fills report has not caught up when the order is collected
    now[0] += 30
    engine.tick()
    x.fills["o1"] = OrderFills("o1", 180, 0.585)  # now it has
    for _ in range(3):
        now[0] += 30
        engine.tick()
    assert not engine.control.paused and engine.store.events_since(0, "error") == []
    assert ledger.of("conv")[0].qty == 180 and any("S-TX conv-entry: buy 80 YES" in m for m in sent)


def test_a_basket_exit_that_fills_unevenly_finishes_selling_instead_of_buying_back(world):
    engine, x, ledger, now, sent = world
    for ex, px in (("od", 0.47), ("or", 0.50)):
        ledger.apply(Fill(now[0], "live", "arb", "S-OH", ex, "no", "buy", 100, px, "arb-entry"))
    x.pos = {"od": -100, "or": -100}
    set_market(x, "od", 0.485, 0.49)
    set_market(x, "or", 0.48, 0.49)  # NO bids 0.51 + 0.51: worth selling now
    x.policy = lambda leg: (leg.qty if leg.exchange_id == "od" else 40, False)
    engine.tick()  # the exit sells 100 sets' worth on "od" but only 40 on "or"
    x.policy = lambda leg: (leg.qty, False)
    now[0] += 15
    fills = engine.tick()
    assert [(f.reason, f.exchange_id, f.action, f.qty) for f in fills] == [("arb-unwind", "or", "sell", 60)]
    assert engine.store.events_since(0, "error") == []


def test_a_market_listed_after_a_basket_was_bought_leaves_the_basket_alone(world):
    engine, x, ledger, now, sent = world
    for ex, px in (("od", 0.47), ("or", 0.50)):
        ledger.apply(Fill(now[0] - 7200, "live", "arb", "S-OH", ex, "no", "buy", 100, px, "arb-entry"))
    x.pos = {"od": -100, "or": -100}
    x.market_list.append(MarketInfo("m5", "Will an Independent candidate win the Ohio Senate?", "open", ("oi",), None))
    engine._refresh_catalog(now[0])
    assert len(engine.catalog.races["S-OH"].legs) == 3
    x.q["oi"] = Quote("oi", "m5", 0.01, 0.03, None)
    x.b["oi"] = Book("oi", (Level(0.01, 30),), (Level(0.03, 1000),))  # a thin new book: no completing it
    for _ in range(2):
        engine.tick()
        now[0] += CFG.arb_repair_s
    assert {(h.exchange_id, h.qty) for h in ledger.of("arb")} == {("od", 100), ("or", 100)}
    assert engine.store.events_since(0, "error") == []


def test_live_status_before_the_first_heartbeat_has_no_since_start(world):
    engine = world[0]
    text = engine.status_text()  # no live equity recorded yet: the start is unknown
    assert "at settlement " in text and "since start" not in text
