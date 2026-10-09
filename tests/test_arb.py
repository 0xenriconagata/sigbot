import pytest

from sigbot.catalog import Leg, Race
from sigbot.config import load_settings
from sigbot.ledger_types import Holding
from sigbot.sig.models import Book, Level, Quote
from sigbot.strategies import arb
from sigbot.strategies.book import tick_down, tick_up, walk, walk_sets

CFG = load_settings({"SIG_API_KEY": "k", "TOURNAMENT_SLUG": "t"})
RACE = Race("S-TX", (Leg("S-TX", "D", "m1", "d", "D title"), Leg("S-TX", "R", "m2", "r", "R title")))


def book(ex, bids, asks):
    return Book(ex, tuple(Level(p, q) for p, q in bids), tuple(Level(p, q) for p, q in asks))


def test_ticks():
    assert tick_down(0.6249) == 0.62 and tick_up(0.6201) == 0.625 and tick_down(0.625) == 0.625


def test_walk_respects_limit_depth_and_max():
    levels = [Level(0.40, 100), Level(0.41, 100), Level(0.43, 100)]
    assert walk(levels, 0.41, 1000, buy=True) == (200, pytest.approx(81.0))
    assert walk(levels, 0.41, 150, buy=True)[0] == 150
    assert walk(levels, 0.41, 1000, buy=True, depth_frac=0.5)[0] == 100
    assert walk([Level(0.6, 10), Level(0.5, 10)], 0.55, 100, buy=False)[0] == 10


def test_walk_sets_stops_when_unprofitable():
    a = [Level(0.40, 100), Level(0.45, 100)]
    b = [Level(0.50, 150)]
    sets, limits = walk_sets([a, b], lambda p: 1 - sum(p) > 0.06, 1000)
    assert sets == 100 and limits == [0.40, 0.50]


def test_walk_sets_sets_every_limit_when_first_leg_runs_out():
    # Regression: stopping as soon as leg 0 ran out left leg 1's limit at 0.0 (it could never fill).
    sets, limits = walk_sets([[Level(0.40, 100)], [Level(0.50, 300)]], lambda p: 1 - sum(p) > 0.05, 1000)
    assert sets == 100 and limits == [0.40, 0.50]


# ---- arbitrage ----

def test_arb_screen_and_size():
    quotes = {"d": Quote("d", "m1", 0.62, 0.64, None), "r": Quote("r", "m2", 0.41, 0.43, None)}
    assert arb.screen_entry(RACE, quotes, CFG) == pytest.approx(0.03)
    books = {"d": book("d", [(0.62, 400), (0.60, 400)], [(0.64, 100)]),
             "r": book("r", [(0.41, 1000)], [(0.43, 100)])}
    intents = arb.size_entry(RACE, books, CFG)
    assert [(i.exchange_id, i.side, i.action, i.qty, i.limit) for i in intents] == [
        ("d", "no", "buy", 400, 0.40), ("r", "no", "buy", 400, 0.59)]  # half of each level (ARB_DEPTH_FRAC)
    assert {i.group for i in intents} == {"arb:S-TX"}


def test_arb_screen_rejects_thin_edge():
    quotes = {"d": Quote("d", "m1", 0.60, 0.62, None), "r": Quote("r", "m2", 0.404, 0.43, None)}
    assert arb.screen_entry(RACE, quotes, CFG) is None


def test_arb_exit():
    holds = [Holding("arb", "S-TX", "d", "no", 300, 300 * 0.38), Holding("arb", "S-TX", "r", "no", 300, 300 * 0.59)]
    sets, cps = arb.held_sets(RACE, holds)
    assert sets == 300 and cps == pytest.approx(0.97)
    assert arb.exit_bar(RACE, cps, CFG) == pytest.approx(1.005)  # default: only beat holding to settlement
    bar = arb.exit_bar(RACE, cps, CFG, allow_early=True)
    assert bar == pytest.approx(0.985)  # cost + half of the locked 0.03
    quotes = {"d": Quote("d", "m1", 0.55, 0.585, None), "r": Quote("r", "m2", 0.39, 0.40, None)}
    assert arb.screen_exit(RACE, quotes, bar)  # (1-0.585) + (1-0.40) = 1.015
    assert arb.screen_exit(RACE, quotes, 1.005)  # also beats holding
    books = {"d": book("d", [], [(0.585, 1000)]), "r": book("r", [], [(0.40, 1000)])}
    intents = arb.size_exit(RACE, books, sets, bar, CFG)
    assert [(i.action, i.qty, i.limit) for i in intents] == [("sell", 300, 0.415), ("sell", 300, 0.6)]


def test_arb_uneven_holdings_are_not_a_basket():
    holds = [Holding("arb", "S-TX", "d", "no", 300, 100), Holding("arb", "S-TX", "r", "no", 200, 100)]
    assert arb.held_sets(RACE, holds) is None


def test_walk_sets_keeps_limits_current_when_legs_advance_on_different_iterations():
    # Leg 0 moves to its second level after 100 sets, leg 1 after 150: both limits must track their own level.
    a = [Level(0.40, 100), Level(0.41, 200)]
    b = [Level(0.50, 150), Level(0.52, 200)]
    sets, limits = walk_sets([a, b], lambda p: 1 - sum(p) > 0.05, 1000)
    assert sets == 300 and limits == [0.41, 0.52]


def test_held_sets_ignores_other_strategies():
    holds = [Holding("conv", "S-TX", "d", "no", 50, 20), Holding("arb", "S-TX", "d", "no", 300, 300 * 0.38),
             Holding("arb", "S-TX", "r", "no", 300, 300 * 0.59), Holding("conv", "S-TX", "r", "no", 50, 20)]
    sets, cps = arb.held_sets(RACE, holds)
    assert sets == 300 and cps == pytest.approx(0.97)


def test_size_entry_caps_sets_and_skips_missing_books():
    books = {"d": book("d", [(0.62, 10000)], [(0.64, 100)]), "r": book("r", [(0.41, 10000)], [(0.43, 100)])}
    assert [i.qty for i in arb.size_entry(RACE, books, CFG)] == [2000, 2000]  # ARB_MAX_SETS
    assert [i.qty for i in arb.size_entry(RACE, books, CFG, max_sets=5000)] == [2000, 2000]
    assert [i.qty for i in arb.size_entry(RACE, books, CFG, max_sets=300)] == [300, 300]
    assert arb.size_entry(RACE, books, CFG, max_sets=0) == []
    assert arb.size_entry(RACE, {"d": books["d"]}, CFG) == []
    assert arb.size_exit(RACE, {"d": books["d"]}, 300, 1.005, CFG) == []


def test_walk_sets_with_a_fractional_cap_stops():
    sets, _ = walk_sets([[Level(0.40, 100)], [Level(0.50, 100)]], lambda p: True, 10.5)
    assert sets == 10


def test_three_leg_basket_pays_k_minus_one():
    race = Race("S-NE", tuple(Leg("S-NE", p, f"m{p}", p.lower(), p) for p in ("D", "I", "R")))
    quotes = {"d": Quote("d", "mD", 0.50, 0.52, None), "i": Quote("i", "mI", 0.30, 0.32, None),
              "r": Quote("r", "mR", 0.22, 0.24, None)}
    assert arb.screen_entry(race, quotes, CFG) == pytest.approx(0.02)
    books = {ex: book(ex, [(q.bid, 400)], [(q.ask, 100)]) for ex, q in quotes.items()}
    intents = arb.size_entry(race, books, CFG)
    assert [(i.exchange_id, i.qty, i.limit) for i in intents] == [("d", 200, 0.5), ("i", 200, 0.7), ("r", 200, 0.78)]
