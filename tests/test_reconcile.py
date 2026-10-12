import pytest

from sigbot.config import load_settings
from sigbot.ledger import Ledger
from sigbot.ledger_types import Fill, Intent
from sigbot.live import LiveExecutor
from sigbot.reconcile import Reconciler
from sigbot.sig.client import SigError
from sigbot.sig.models import HeldPosition, OrderResult
from sigbot.store import Store

CFG = load_settings({"SIG_API_KEY": "k", "TOURNAMENT_SLUG": "t", "STAGE": "live10"})


class FakeApi:
    def __init__(self):
        self.pos = {}  # exchange → signed quantity
        self.settled = set()
        self.cash = 99_500.0
        self.error = None
        self.policy = None

    def positions(self):
        return [HeldPosition(ex, "m", "t", q, 0.40, 0.5, ex in self.settled) for ex, q in self.pos.items()]

    def balance(self):
        return self.cash

    def place_order(self, leg, key, expires_at=None):
        if self.error:
            raise self.error
        return self.policy(leg)

    def cancel_all(self):
        return 0


@pytest.fixture
def world():
    api = FakeApi()
    store = Store(":memory:")
    ledger = Ledger(store, "live", 99_500.0)
    ex = LiveExecutor(api, ledger, CFG, clock=lambda: 1_000.0)
    return Reconciler(api, ledger, ex), api, ledger, ex


def hold(ledger, qty, ex="d", side="yes", strategy="conv", race="S-TX", price=0.58):
    ledger.apply(Fill(1.0, "live", strategy, race, ex, side, "buy", qty, price, "conv-entry"))


def test_the_first_run_takes_every_position_as_the_owners_and_syncs_cash(world):
    rec, api, ledger, _ = world
    api.pos = {"x": 850, "y": -120}
    api.cash = 99_480.25
    r = rec.run(100.0)
    assert rec.external == {"x": 850, "y": -120} and r.mismatches == [] and ledger.cash == 99_480.25
    assert Reconciler(api, ledger, world[3]).external == {"x": 850, "y": -120}  # saved in the store


def test_matching_books_change_nothing(world):
    rec, api, ledger, _ = world
    rec.run(100.0)
    hold(ledger, 300)
    api.pos = {"d": 300}
    for t in (160.0, 220.0):
        r = rec.run(t)
        assert r.mismatches == [] and r.notes == [] and ledger.of("conv")[0].qty == 300


def test_a_hand_trade_where_the_bot_holds_nothing_becomes_the_owners_after_two_sightings(world):
    rec, api, ledger, _ = world
    rec.run(100.0)
    api.pos = {"g": 400}
    assert rec.run(160.0).notes == [] and rec.external == {}  # once could be a lagging report
    r = rec.run(220.0)
    assert rec.external == {"g": 400} and "by hand" in r.notes[0] and r.mismatches == []


def test_missing_bot_shares_are_booked_and_pause_entries(world):
    rec, api, ledger, _ = world
    rec.run(100.0)
    hold(ledger, 300)
    api.pos = {"d": 450}
    assert rec.run(160.0).mismatches == []
    r = rec.run(220.0)
    assert ledger.of("conv")[0].qty == 450 and "S-TX" in r.mismatches[0]
    assert ledger.store.fills("live")[-1].reason == "reconcile"


def test_bot_shares_the_exchange_does_not_have_are_removed(world):
    rec, api, ledger, _ = world
    rec.run(100.0)
    hold(ledger, 300)
    api.pos = {"d": 100}
    rec.run(160.0)
    r = rec.run(220.0)
    assert ledger.of("conv")[0].qty == 100 and r.mismatches


def test_an_opposite_position_left_over_goes_to_the_owner(world):
    rec, api, ledger, _ = world
    rec.run(100.0)
    hold(ledger, 300)
    api.pos = {"d": -40}  # the exchange turned an oversized sell into a NO buy
    rec.run(160.0)
    r = rec.run(220.0)
    assert ledger.holdings == {} and rec.external == {"d": -40} and r.mismatches


def test_an_exchange_with_a_resting_order_is_left_alone(world):
    rec, api, ledger, ex = world
    rec.run(100.0)
    api.policy = lambda leg: OrderResult("o1", leg.exchange_id, True, 100, 58.0, leg.action, leg.side, 200)
    ex.execute([Intent("conv", "S-TX", "d", "yes", "buy", 300, 0.585, "conv-entry")], {})
    api.pos = {"d": 180}  # more filled while it rests: collect() books it after expiry
    for t in (1_005.0, 1_065.0):
        assert rec.run(t).mismatches == []
    assert ledger.of("conv")[0].qty == 100


def test_an_uncertain_order_is_resolved_from_the_position(world):
    rec, api, ledger, ex = world
    rec.run(100.0)
    api.error = SigError(502, "ORDER_STATUS_UNKNOWN", "?")
    ex.execute([Intent("conv", "S-TX", "d", "yes", "buy", 300, 0.585, "conv-entry")], {})
    api.pos = {"d": 300}
    assert rec.run(1_005.0).notes == []  # not ripe: the order might still be resting
    rec.run(1_030.0)
    r = rec.run(1_090.0)
    assert ledger.of("conv")[0].qty == 300 and ledger.of("conv")[0].avg == 0.585
    assert r.mismatches == [] and ex.uncertain() == [] and "went through" in r.notes[0]


def test_an_uncertain_order_that_never_traded_is_dropped(world):
    rec, api, ledger, ex = world
    rec.run(100.0)
    api.error = SigError(0, "NETWORK", "reset")
    ex.execute([Intent("conv", "S-TX", "d", "yes", "buy", 300, 0.585, "conv-entry")], {})
    rec.run(1_030.0)
    rec.run(1_090.0)
    assert ex.uncertain() == [] and ledger.holdings == {} and ex.busy_exchanges() == set()


def test_settled_and_closed_markets_are_left_to_the_settlement(world):
    rec, api, ledger, _ = world
    api.pos = {"x": 850}
    rec.run(100.0)
    hold(ledger, 300)
    hold(ledger, 200, ex="c", race="S-GA")
    api.pos = {"x": 850, "d": 0, "c": 0}
    api.settled = {"x", "d"}
    for t in (160.0, 220.0):
        assert rec.run(t, closed={"c"}).mismatches == []
    assert rec.external == {} and len(ledger.of("conv")) == 2  # x settled: no longer the owner's


def test_unreadable_positions_raise_for_the_engine_to_report(world):
    rec, api, ledger, _ = world

    def conflict():
        raise SigError(409, "CONFLICT", "no valuation yet")
    api.positions = conflict
    with pytest.raises(SigError):
        rec.run(100.0)


def test_a_difference_seen_only_once_is_left_alone(world):
    rec, api, ledger, _ = world
    rec.run(100.0)
    hold(ledger, 300)
    api.pos = {"d": 450}  # a report briefly out of step with the fills
    rec.run(160.0)
    api.pos = {"d": 300}
    assert rec.run(220.0).mismatches == [] and ledger.of("conv")[0].qty == 300


def test_a_vanished_position_is_first_taken_for_a_settled_market(world):
    rec, api, ledger, _ = world
    rec.run(100.0)
    hold(ledger, 300)
    api.pos = {}  # the row is gone, not flagged settled
    rec.run(160.0)
    r = rec.run(220.0)
    assert r.refresh_catalog and r.mismatches == [] and ledger.of("conv")[0].qty == 300
    rec.run(280.0)
    r = rec.run(340.0)  # the market list did not settle it: now it is a mismatch
    assert r.mismatches and ledger.holdings == {}


def test_cash_is_not_synced_while_an_order_is_still_to_account_for(world):
    rec, api, ledger, ex = world
    rec.run(100.0)
    api.policy = lambda leg: OrderResult("o1", leg.exchange_id, True, 100, 58.0, leg.action, leg.side, 200)
    ex.execute([Intent("conv", "S-TX", "d", "yes", "buy", 300, 0.585, "conv-entry")], {})
    cash = ledger.cash
    api.cash = cash - 80 * 0.585  # 80 more filled while it rests: the balance shows them before the books do
    rec.run(1_005.0)
    assert ledger.cash == cash  # collect() books those 80 shortly: syncing now would count them twice
    ex.drop(next(iter(ex.orders.values())))
    rec.run(1_065.0)
    assert ledger.cash == api.cash


def test_a_settled_bot_position_asks_for_the_market_list_and_holds_the_cash_sync(world):
    rec, api, ledger, _ = world
    rec.run(100.0)
    hold(ledger, 300)
    api.pos = {"d": 300}
    api.settled = {"d"}
    api.cash += 300.0  # the payout is in the balance; the books still hold the shares
    cash = ledger.cash
    r = rec.run(160.0)
    assert r.refresh_catalog and ledger.cash == cash  # the market list books the payout, once
    assert not rec.run(220.0).refresh_catalog and ledger.cash == cash  # asked once; the regular refresh follows


def test_an_uncertain_order_on_a_market_that_closed_is_dropped(world):
    rec, api, ledger, ex = world
    rec.run(100.0)
    api.error = SigError(502, "ORDER_STATUS_UNKNOWN", "?")
    ex.execute([Intent("conv", "S-TX", "d", "yes", "buy", 300, 0.585, "conv-entry")], {})
    rec.run(1_030.0, closed={"d"})
    assert ex.uncertain() == [] and ex.busy_races() == set()  # its race is not blocked for good
