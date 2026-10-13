from sigbot.ledger_types import Holding
from sigbot.report import locked_profit


def test_a_basket_locks_legs_minus_one_per_complete_set():
    legs = [Holding("arb", "S-OH", ex, "no", qty, cost) for ex, qty, cost in
            (("a", 100, 30.0), ("b", 120, 38.4), ("c", 100, 33.0))]
    sets, profit = locked_profit(legs)
    assert sets == 100 and profit == 100 * 2 - (30.0 + 38.4 + 33.0)
