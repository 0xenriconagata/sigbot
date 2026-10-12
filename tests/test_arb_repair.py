import pytest

from sigbot.catalog import Leg, Race
from sigbot.config import load_settings
from sigbot.ledger import Ledger
from sigbot.ledger_types import Holding, Intent
from sigbot.risk import RiskManager, RiskState
from sigbot.sig.models import Book, Level
from sigbot.store import Store
from sigbot.strategies import arb

CFG = load_settings({"SIG_API_KEY": "k", "TOURNAMENT_SLUG": "t", "STAGE": "live10"})
RACE = Race("S-OH", (Leg("S-OH", "D", "m1", "od", "D"), Leg("S-OH", "R", "m2", "or", "R")))
THREE = Race("S-NE", (Leg("S-NE", "D", "m1", "a", "D"), Leg("S-NE", "R", "m2", "b", "R"),
                      Leg("S-NE", "I", "m3", "c", "I")))


def no_leg(ex, qty, avg, race="S-OH"):
    return Holding("arb", race, ex, "no", qty, qty * avg)


def book(ex, yes_bid, bid_qty=1000, yes_ask=None, ask_qty=1000):
    """NO is bought from the YES bids and sold into the YES asks."""
    return Book(ex, (Level(yes_bid, bid_qty),), (Level(yes_ask, ask_qty),) if yes_ask else ())


def test_uneven_is_any_difference_between_the_legs_including_a_missing_one():
    assert not arb.uneven(RACE, [no_leg("od", 100, 0.48), no_leg("or", 100, 0.50)])
    assert arb.uneven(RACE, [no_leg("od", 100, 0.48), no_leg("or", 60, 0.50)])
    assert arb.uneven(RACE, [no_leg("od", 100, 0.48)])
    assert not arb.uneven(RACE, [])
    assert not arb.uneven(RACE, [Holding("conv", "S-OH", "od", "yes", 100, 50.0)])


def test_the_short_leg_is_bought_when_the_completed_sets_stay_within_break_even_plus_slack():
    held = [no_leg("od", 100, 0.48), no_leg("or", 60, 0.50)]
    # budget: 100 sets x (1 + 0.02) - (48 + 30) = 24 for 40 NO on "or"; its NO costs 1 - 0.50 = 0.50: 20
    out = arb.repair_intents(RACE, held, {"od": book("od", 0.52), "or": book("or", 0.50)}, CFG, give_up=False)
    assert [(i.exchange_id, i.side, i.action, i.qty, i.limit, i.reason, i.group) for i in out] == \
           [("or", "no", "buy", 40, 0.5, "arb-repair", "repair:S-OH")]


def test_a_repair_too_dear_or_too_thin_waits():
    held = [no_leg("od", 100, 0.48), no_leg("or", 60, 0.50)]
    dear = {"od": book("od", 0.52), "or": book("or", 0.39)}  # NO at 0.61: 24.4 for 40 > 24
    thin = {"od": book("od", 0.52), "or": book("or", 0.50, bid_qty=30)}
    assert arb.repair_intents(RACE, held, dear, CFG, give_up=False) == []
    assert arb.repair_intents(RACE, held, thin, CFG, give_up=False) == []


def test_a_missing_leg_of_a_three_way_race_is_bought():
    held = [no_leg("a", 50, 0.60, "S-NE"), no_leg("b", 50, 0.55, "S-NE")]
    books = {"a": book("a", 0.40), "b": book("b", 0.45), "c": book("c", 0.15)}  # NO on "c" at 0.85
    out = arb.repair_intents(THREE, held, books, CFG, give_up=False)  # budget 50 x 2.02 - 57.5 = 43.5 >= 42.5
    assert [(i.exchange_id, i.qty, i.limit) for i in out] == [("c", 50, 0.85)]


def test_after_the_deadline_the_excess_is_sold_into_the_book():
    held = [no_leg("od", 100, 0.48), no_leg("or", 60, 0.50)]
    books = {"od": book("od", 0.52, yes_ask=0.55, ask_qty=30), "or": book("or", 0.50, yes_ask=0.53)}
    out = arb.repair_intents(RACE, held, books, CFG, give_up=True)
    # 40 excess NO on "od"; its NO bid is 1 - 0.55 = 0.45, but only 30 there: sell what the book takes now
    assert [(i.exchange_id, i.action, i.qty, i.limit, i.reason) for i in out] == \
           [("od", "sell", 30, 0.45, "arb-unwind")]


def test_repairs_pass_risk_even_when_paused_but_unwinds_are_ordinary_exits():
    repair = Intent("arb", "S-OH", "or", "no", "buy", 40, 0.5, "arb-repair", group="repair:S-OH")
    assert repair.is_entry is False
    risk = RiskManager(CFG, Ledger(Store(":memory:"), "live", 99_500.0), {})
    approved, notes = risk.approve([repair], RiskState(99_500.0, 99_500.0, 99_500.0, paused=True))
    assert approved == [repair]


@pytest.mark.parametrize("give_up", [False, True])
def test_no_book_no_repair(give_up):
    held = [no_leg("od", 100, 0.48), no_leg("or", 60, 0.50)]
    assert arb.repair_intents(RACE, held, {"od": book("od", 0.52)}, CFG, give_up) == []


def test_the_excess_is_sold_only_near_the_top_of_the_book():
    held = [no_leg("od", 300, 0.48), no_leg("or", 100, 0.50)]
    books = {"od": Book("od", (Level(0.52, 1000),), (Level(0.55, 20), Level(0.555, 30), Level(0.95, 1000))),
             "or": book("or", 0.50, yes_ask=0.53)}
    out = arb.repair_intents(RACE, held, books, CFG, give_up=True)
    # NO bids 0.45 x20, 0.445 x30, then 0.05: only what is within a cent of the top is sold now
    assert [(i.exchange_id, i.qty) for i in out] == [("od", 50)] and out[0].limit == pytest.approx(0.445)
