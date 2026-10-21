import pytest

from sigbot.ledger_types import Holding
from sigbot.report import locked_profit, settlement_value
from sigbot.sig.models import Quote


def test_a_basket_locks_legs_minus_one_per_complete_set():
    legs = [Holding("arb", "S-OH", ex, "no", qty, cost) for ex, qty, cost in
            (("a", 100, 30.0), ("b", 120, 38.4), ("c", 100, 33.0))]
    sets, profit = locked_profit(legs)
    assert sets == 100 and profit == 100 * 2 - (30.0 + 38.4 + 33.0)


def test_settlement_value_counts_baskets_locked_favourites_at_fair_and_the_rest_at_the_bid():
    basket = [Holding("arb", "S-OH", "a", "no", 100, 40.0), Holding("arb", "S-OH", "b", "no", 100, 55.0)]
    fav = Holding("fav", "S-TX", "d", "yes", 100, 90.0, fair_entry=0.93)
    unknown = Holding("fav", "S-WY", "w", "yes", 100, 90.0)  # no fair value saved, none at entry: at the bid
    conv = Holding("conv", "S-NC", "n", "yes", 100, 50.0)
    quotes = {ex: Quote(ex, "m", bid, bid + 0.02, None) for ex, bid in (("a", 0.3), ("b", 0.6), ("d", 0.88),
                                                                        ("w", 0.85), ("n", 0.40))}
    v = settlement_value(basket + [fav, unknown, conv], quotes, {"d:yes": 0.95})
    assert v == pytest.approx(100 * 1 + 100 * 0.95 + 100 * 0.85 + 100 * 0.40)
    assert settlement_value([fav], quotes, {}) == pytest.approx(93.0)  # nothing saved: the fair value at entry
