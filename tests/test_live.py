import math

import pytest

from sigbot.config import ConfigError, load_settings
from sigbot.ledger import Ledger
from sigbot.ledger_types import Fill, Intent, LiveOrder
from sigbot.live import LiveExecutor, placed_nothing
from sigbot.sig.client import SigError
from sigbot.sig.models import OrderFills, OrderResult
from sigbot.store import Store

CFG = load_settings({"SIG_API_KEY": "k", "TOURNAMENT_SLUG": "t", "STAGE": "live10"})


class FakeOrderApi:
    """Fills every order completely at its limit unless told otherwise; records what was sent."""

    def __init__(self):
        self.sent = []  # (kind, [legs], key, expires_at)
        self.policy = lambda leg, n: OrderResult(f"o{n}", leg.exchange_id, False, leg.qty, leg.qty * leg.price,
                                                 leg.action, leg.side)
        self.error = None
        self.fills = {}
        self.cancels = 0
        self.fill_reads = 0

    def _reply(self, legs):
        if self.error:
            raise self.error
        return [self.policy(leg, (len(self.sent) - 1) * 10 + j) for j, leg in enumerate(legs)]

    def place_order(self, leg, key, expires_at=None):
        self.sent.append(("single", [leg], key, expires_at))
        return self._reply([leg])[0]

    def place_multi_leg(self, legs, key, expires_at=None):
        self.sent.append(("multi", list(legs), key, expires_at))
        return self._reply(legs)

    def cancel_all(self):
        self.cancels += 1
        return 0

    def order_fills(self, order_id):
        self.fill_reads += 1
        return self.fills[order_id]


@pytest.fixture
def live():
    now = [1_000.0]
    api = FakeOrderApi()
    ledger = Ledger(Store(":memory:"), "live", 99_500.0)
    keys = iter(f"key-{n}" for n in range(1000))
    ex = LiveExecutor(api, ledger, CFG, clock=lambda: now[0], new_key=lambda: next(keys))
    return ex, api, ledger, now


def entry(ex="d", qty=300, limit=0.585, race="S-TX", side="yes"):
    return Intent("conv", race, ex, side, "buy", qty, limit, "conv-entry", fair=0.625)


def basket(qty=100):
    return [Intent("arb", "S-OH", "od", "no", "buy", qty, 0.48, "arb-entry", group="arb:S-OH"),
            Intent("arb", "S-OH", "or", "no", "buy", qty, 0.50, "arb-entry", group="arb:S-OH")]


def test_an_entry_becomes_one_expiring_limit_order_booked_from_the_reply(live):
    ex, api, ledger, now = live
    fills = ex.execute([entry()], {})
    kind, legs, key, expires = api.sent[0]
    assert kind == "single" and key == "key-0" and expires == now[0] + CFG.live_order_expiry_s
    assert (legs[0].exchange_id, legs[0].side, legs[0].action, legs[0].qty, legs[0].price) == \
           ("d", "yes", "buy", 300, 0.585)
    assert [(f.mode, f.reason, f.qty, f.price, f.order_id, f.fair) for f in fills] == \
           [("live", "conv-entry", 300, 0.585, "o0", 0.625)]
    assert ledger.of("conv")[0].qty == 300 and ex.busy_races() == set()


def test_a_partly_filled_order_is_kept_busy_and_its_later_fills_are_collected_after_expiry(live):
    ex, api, ledger, now = live
    api.policy = lambda leg, n: OrderResult("o1", leg.exchange_id, True, 100, 58.0, leg.action, leg.side, 200)
    fills = ex.execute([entry()], {})
    assert [f.qty for f in fills] == [100] and ex.busy_races() == {"S-TX"} and ex.busy_exchanges() == {"d"}
    assert [o.order_id for o in ex.store.pending_orders()] == ["o1"]  # a restart would still collect it
    api.fills["o1"] = OrderFills("o1", 250, 0.582)  # 150 more filled while it rested
    now[0] += CFG.live_order_expiry_s
    assert ex.collect(now[0]) == [] and api.fill_reads == 0  # not before the expiry sweep has run
    now[0] += 30
    late = ex.collect(now[0])
    assert [(f.qty, f.order_id, f.reason) for f in late] == [(150, "o1", "conv-entry")]
    assert late[0].price == pytest.approx((250 * 0.582 - 58.0) / 150)
    assert ledger.of("conv")[0].qty == 250 and ex.busy_races() == set() and ex.store.pending_orders() == []


def test_an_order_that_filled_nothing_more_is_simply_closed(live):
    ex, api, ledger, now = live
    api.policy = lambda leg, n: OrderResult("o1", leg.exchange_id, True, 100, 58.0, leg.action, leg.side, 200)
    ex.execute([entry()], {})
    api.fills["o1"] = OrderFills("o1", 100, 0.58)
    assert ex.collect(now[0] + 100) == [] and ex.busy_races() == set()


def test_a_basket_goes_out_as_one_multi_leg_order_and_each_leg_is_booked_as_it_filled(live):
    ex, api, ledger, now = live
    api.policy = lambda leg, n: OrderResult(f"o{n}", leg.exchange_id, leg.exchange_id == "or",
                                            100 if leg.exchange_id == "od" else 60,
                                            (100 if leg.exchange_id == "od" else 60) * leg.price, leg.action, leg.side)
    fills = ex.execute(basket(), {})
    assert [s[0] for s in api.sent] == ["multi"] and len(api.sent[0][1]) == 2
    assert sorted((f.exchange_id, f.qty) for f in fills) == [("od", 100), ("or", 60)]
    assert ex.busy_races() == {"S-OH"}  # the "or" leg may still fill: the engine leaves the race alone


def test_a_sell_is_capped_at_what_is_held_and_nothing_held_sends_nothing(live):
    ex, api, ledger, now = live
    ledger.apply(Fill(1.0, "live", "conv", "S-TX", "d", "yes", "buy", 100, 0.58, "conv-entry"))
    ex.execute([Intent("conv", "S-TX", "d", "yes", "sell", 150, 0.62, "conv-exit"),
                Intent("conv", "S-GA", "g", "yes", "sell", 50, 0.62, "conv-exit")], {})
    assert [(s[1][0].exchange_id, s[1][0].qty) for s in api.sent] == [("d", 100)]
    assert ledger.holdings == {}


def test_limits_are_put_on_the_tick_and_inside_the_price_range(live):
    ex, api, ledger, now = live
    ledger.apply(Fill(1.0, "live", "conv", "S-TX", "d", "yes", "buy", 100, 0.10, "conv-entry"))
    ex.execute([Intent("conv", "S-TX", "d", "yes", "sell", 100, 0.0, "conv-stop"),
                entry(ex="g", race="S-GA", limit=0.5850000001)], {})
    assert [s[1][0].price for s in api.sent] == [0.005, 0.585]


def test_at_most_max_orders_per_tick_requests_go_out_in_intent_order(live):
    ex, api, ledger, now = live
    intents = [entry(ex=f"e{n}", race=f"S-{n}") for n in range(CFG.max_orders_per_tick + 1)] + basket()
    ex.execute(intents, {})
    assert [s[1][0].exchange_id for s in api.sent] == [f"e{n}" for n in range(CFG.max_orders_per_tick)]


def test_a_sell_the_engine_turned_into_a_buy_is_not_booked_and_waits_for_reconciliation(live):
    ex, api, ledger, now = live
    ledger.apply(Fill(1.0, "live", "conv", "S-TX", "d", "yes", "buy", 100, 0.58, "conv-entry"))
    api.policy = lambda leg, n: OrderResult("o1", leg.exchange_id, False, 100, 38.0, "buy", "no")
    assert ex.execute([Intent("conv", "S-TX", "d", "yes", "sell", 100, 0.62, "conv-exit")], {}) == []
    assert ledger.of("conv")[0].qty == 100 and "turned into" in ex.problems[0]
    assert ex.busy_exchanges() == {"d"} and [o.state for o in ex.uncertain()] == ["uncertain"]


@pytest.mark.parametrize("error,placed", [(SigError(400, "VALIDATION_ERROR", "insufficient funds"), False),
                                          (SigError(403, "TERMS_NOT_ACKNOWLEDGED", "accept"), False),
                                          (SigError(429, "RATE_LIMITED", "slow"), False),
                                          (SigError(502, "ORDER_STATUS_UNKNOWN", "?"), True),
                                          (SigError(409, "REQUEST_IN_FLIGHT", "busy"), True),
                                          (SigError(0, "NETWORK", "reset"), True),
                                          (SigError(503, "SERVICE_UNAVAILABLE", "x"), True)])
def test_a_failed_placement_is_either_dropped_or_kept_uncertain(live, error, placed):
    ex, api, ledger, now = live
    api.error = error
    assert ex.execute(basket(), {}) == [] and ex.problems
    assert placed_nothing(error) is not placed
    assert ex.busy_exchanges() == ({"od", "or"} if placed else set())
    assert len(ex.uncertain()) == (2 if placed else 0)


def test_an_uncertain_order_is_resolved_by_what_the_reconciliation_found(live):
    ex, api, ledger, now = live
    api.error = SigError(502, "ORDER_STATUS_UNKNOWN", "?")
    ex.execute([entry(qty=300, limit=0.585)], {})
    o = ex.uncertain()[0]
    f = ex.resolve(o, 120, now[0] + 60)
    assert (f.qty, f.price, f.reason, f.mode) == (120, 0.585, "conv-entry", "live")  # its limit: the worst case
    assert ledger.of("conv")[0].qty == 120 and ex.busy_exchanges() == set() and ex.store.pending_orders() == []
    api.error = SigError(0, "NETWORK", "reset")
    ex.execute([entry(ex="g", race="S-GA")], {})
    assert ex.resolve(ex.uncertain()[0], 0, now[0]) is None and ex.uncertain() == []


def test_a_no_op_buy_books_nothing(live):
    ex, api, ledger, now = live
    api.policy = lambda leg, n: OrderResult(None, leg.exchange_id, False, 0, 0.0)
    assert ex.execute([entry()], {}) == [] and ledger.holdings == {} and ex.busy_races() == set()


def test_a_half_exit_that_fills_in_pieces_still_counts_as_the_half(live):
    ex, api, ledger, now = live
    ledger.apply(Fill(1.0, "live", "conv", "S-TX", "d", "yes", "buy", 100, 0.58, "conv-entry"))
    api.policy = lambda leg, n: OrderResult("o1", leg.exchange_id, True, 30, 18.3, leg.action, leg.side, 20)
    ex.execute([Intent("conv", "S-TX", "d", "yes", "sell", 50, 0.61, "conv-half")], {})
    assert ledger.of("conv")[0].half_taken is False
    api.fills["o1"] = OrderFills("o1", 50, 0.61)
    ex.collect(now[0] + 100)
    h = ledger.of("conv")[0]
    assert h.qty == 50 and h.half_taken is True


def test_start_cancels_everything_and_collects_what_the_last_run_left_open(tmp_path):
    store = Store(tmp_path / "db.sqlite")
    ledger = Ledger(store, "live", 99_500.0)
    i = entry()
    o = LiveOrder.of(i, "old-key", "o9", placed_at=10.0, expires_at=25.0)
    o.booked_qty, o.booked_notional = 100, 58.0
    ledger.apply(Fill(10.0, "live", "conv", "S-TX", "d", "yes", "buy", 100, 0.58, "conv-entry", "o9", 0.625))
    store.save_order(o)
    api = FakeOrderApi()
    api.fills["o9"] = OrderFills("o9", 160, 0.581)
    ex = LiveExecutor(api, ledger, CFG, clock=lambda: 30.0)
    assert ex.busy_races() == {"S-TX"}  # known at once, before start() runs
    late = ex.start()
    assert api.cancels == 1 and [f.qty for f in late] == [60] and ledger.of("conv")[0].qty == 160
    assert ex.busy_races() == set()


def test_a_failed_late_fill_read_is_retried_next_cycle(live):
    ex, api, ledger, now = live
    api.policy = lambda leg, n: OrderResult("o1", leg.exchange_id, True, 100, 58.0, leg.action, leg.side, 200)
    ex.execute([entry()], {})

    def down(order_id):
        raise SigError(503, "SERVICE_UNAVAILABLE", "reporting")
    api.order_fills = down
    assert ex.collect(now[0] + 100) == [] and ex.busy_races() == {"S-TX"}
    api.order_fills = lambda order_id: OrderFills("o1", 120, 0.58)
    assert [f.qty for f in ex.collect(now[0] + 120)] == [20]


def test_collect_with_infinite_time_takes_every_open_order(live):
    ex, api, ledger, now = live
    api.policy = lambda leg, n: OrderResult("o1", leg.exchange_id, True, 100, 58.0, leg.action, leg.side, 200)
    ex.execute([entry()], {})
    api.fills["o1"] = OrderFills("o1", 100, 0.58)
    ex.collect(math.inf)
    assert ex.busy_races() == set()


def test_the_order_cap_must_fit_the_write_budget():
    with pytest.raises(ConfigError):  # 8 orders every 15 s is 32 a minute: over WRITE_BUDGET=25
        load_settings({"SIG_API_KEY": "k", "TOURNAMENT_SLUG": "t", "MAX_ORDERS_PER_TICK": "8"})


def test_an_order_is_on_record_before_it_is_sent(live):
    ex, api, ledger, now = live
    seen = []
    send = api.place_order

    def spy(leg, key, expires_at=None):
        seen.append([(o.state, o.exchange_id) for o in ex.store.pending_orders()])
        return send(leg, key, expires_at)
    api.place_order = spy
    ex.execute([entry()], {})
    assert seen == [[("uncertain", "d")]]  # had the process died here, the reconciliation would still know
    assert ex.store.pending_orders() == [] and ex.busy_exchanges() == set()


def test_a_fills_report_behind_the_placement_reply_books_nothing_twice(live):
    ex, api, ledger, now = live
    api.policy = lambda leg, n: OrderResult("o1", leg.exchange_id, True, 100, 58.5, leg.action, leg.side, 200)
    ex.execute([entry()], {})
    api.fills["o1"] = OrderFills("o1", 60, 0.585)  # the report lags even the placement reply
    assert ex.collect(now[0] + 100) == []
    api.fills["o1"] = OrderFills("o1", 180, 0.585)  # caught up: the reconciliation reads it again
    assert [f.qty for f in ex.recheck("d", 0.0)] == [80] and ledger.of("conv")[0].qty == 180
    assert ex.recheck("d", 0.0) == []
