from dataclasses import replace

import pytest

from sigbot.catalog import Leg, Race
from sigbot.config import load_settings
from sigbot.fair import FairValue
from sigbot.ledger_types import Holding
from sigbot.sig.models import Book, Level, Quote
from sigbot.strategies import favourites as fav

CFG = load_settings({"SIG_API_KEY": "k", "TOURNAMENT_SLUG": "t"})  # practice: deploy cap 40,000
QUOTES = {"d": Quote("d", "m1", 0.90, 0.91, None), "r": Quote("r", "m2", 0.06, 0.07, None)}


def race(key="S-TX"):
    return Race(key, (Leg(key, "D", "m1", "d", "D title"), Leg(key, "R", "m2", "r", "R title")))


def fv(key="S-TX", d=0.95, r=0.04, unc=0.005, sources=("kalshi", "poly")):
    return FairValue(key, {"D": d, "R": r}, unc, sources, 0.0, 0.0)


def book(ex, bids=(), asks=()):
    return Book(ex, tuple(Level(p, q) for p, q in bids), tuple(Level(p, q) for p, q in asks))


def holding(side="yes", qty=860, avg=0.91, fair=0.95):
    return Holding("fav", "S-TX", "d", side, qty, qty * avg, opened_at=1.0, fair_entry=fair)


def test_the_cheapest_favourite_is_picked():
    p = fav.pick(race(), fv(), QUOTES, CFG)
    # D YES at 0.91 against 0.95 (4.4% at settlement) beats R NO at 0.94 against 0.96 (2.1%); the bar is 0.015 + 0.005
    assert (p.exchange_id, p.side, p.price, p.fair) == ("d", "yes", 0.91, 0.95)
    assert p.required == pytest.approx(0.02) and not p.single_source and p.ret == pytest.approx(0.04 / 0.91)


def test_no_pick_without_a_favourite_or_beyond_the_uncertainty():
    assert fav.pick(race(), fv(d=0.88, r=0.11), QUOTES, CFG) is None  # nothing at 0.90 or more
    assert fav.pick(race(), fv(unc=0.03), QUOTES, CFG) is None  # the bar becomes 0.045: D's 0.04 is not enough


def test_a_no_favourite_reads_the_no_prices():
    quotes = {"d": Quote("d", "m1", 0.07, 0.08, None), "r": Quote("r", "m2", 0.94, 0.955, None)}
    p = fav.pick(race(), fv(d=0.04, r=0.95), quotes, CFG)
    assert (p.exchange_id, p.side, p.price, p.fair) == ("d", "no", pytest.approx(0.93), pytest.approx(0.96))
    h = holding(side="no", avg=0.93, fair=0.96)
    i = fav.exit_intent(h, 0.96, Quote("d", "m1", 0.03, 0.04, None), CFG)  # NO sells at 1 - 0.04 = 0.96
    assert (i.reason, i.side, i.qty, i.limit) == ("fav-exit", "no", 860, pytest.approx(0.96))
    assert fav.exit_intent(h, 0.96, Quote("d", "m1", 0.03, 0.05, None), CFG) is None  # 0.95: not the fair value yet


def test_never_a_chamber_or_a_skipped_state():
    assert fav.eligible("H-PA-07", CFG) and fav.eligible("S-TX", CFG) and fav.eligible("G-NY", CFG)
    assert not fav.eligible("H-CA-22", CFG) and not fav.eligible("S-GA", CFG) and not fav.eligible("CH-HOUSE", CFG)
    assert fav.pick(race("S-AK"), fv("S-AK"), QUOTES, CFG) is None
    assert fav.eligible("S-GA", replace(CFG, fav_skip_states="CA"))


def test_the_entry_buys_the_stake_up_to_the_bar_and_half_with_one_source():
    p = fav.pick(race(), fv(), QUOTES, CFG)
    b = book("d", asks=[(0.91, 600), (0.93, 4000), (0.935, 4000)])
    i = fav.entry_intent(p, b, CFG)
    # the bar: tick_down(0.95 - 0.02) = 0.93; the stake: 2% of 40,000 = 800, so 860 shares at most
    assert (i.strategy, i.reason, i.side, i.limit, i.fair) == ("fav", "fav-entry", "yes", 0.93, 0.95)
    assert i.qty == 860  # 300 at 0.91 (half the level), 560 at 0.93, nothing at 0.935
    one = fav.pick(race(), fv(sources=("kalshi",)), QUOTES, CFG)
    assert one.single_source and fav.entry_intent(one, b, CFG).qty == 430  # one source: half the stake


def test_a_top_up_buys_only_what_the_stake_still_leaves():
    p = fav.pick(race(), fv(), QUOTES, CFG)
    b = book("d", asks=[(0.91, 600), (0.93, 4000)])
    assert fav.entry_intent(p, b, CFG, held_cost=600).qty == 215  # 200 left of the 800 stake, at the 0.93 bar
    assert fav.entry_intent(p, b, CFG, held_cost=790) is None  # 10 left: under the 25-share minimum


def test_a_thin_book_buys_nothing():
    p = fav.pick(race(), fv(), QUOTES, CFG)
    assert fav.entry_intent(p, book("d", asks=[(0.91, 40)]), CFG) is None  # half of 40 is under the 25 minimum


def test_exits_take_the_fair_value_or_follow_the_reference_down():
    h = holding()
    paid = fav.exit_intent(h, 0.95, Quote("d", "m1", 0.95, 0.955, None), CFG)
    assert (paid.strategy, paid.reason, paid.action, paid.qty, paid.limit) == ("fav", "fav-exit", "sell", 860, 0.95)
    stop = fav.exit_intent(h, 0.84, Quote("d", "m1", 0.88, 0.89, None), CFG)
    assert (stop.reason, stop.qty, stop.limit) == ("fav-stop", 860, pytest.approx(0.87))


def test_an_exit_may_give_up_a_little_under_fair_when_asked():
    h = holding()
    q = Quote("d", "m1", 0.985, 0.99, None)
    assert fav.exit_intent(h, 0.995, q, CFG) is None  # by default only the fair value itself is taken
    night = fav.exit_intent(h, 0.995, q, replace(CFG, fav_exit_under_fair=0.01))
    assert (night.reason, night.qty, night.limit) == ("fav-exit", 860, 0.985)
    assert fav.exit_intent(h, 0.995, Quote("d", "m1", 0.98, 0.99, None), replace(CFG, fav_exit_under_fair=0.01)) is None


def test_no_price_stop_and_nothing_without_a_fair_value():
    h = holding()
    assert fav.exit_intent(h, 0.95, Quote("d", "m1", 0.80, 0.81, None), CFG) is None  # the tournament fell: hold
    assert fav.exit_intent(h, None, Quote("d", "m1", 0.97, 0.98, None), CFG) is None  # no fair value: hold
    assert fav.exit_intent(h, 0.95, None, CFG) is None


def test_a_stop_never_sells_far_under_the_fair_value():
    h = holding()
    # the reference fell to 0.82 and the tournament's bids were pulled: by the reference, holding is worth more
    assert fav.exit_intent(h, 0.82, Quote("d", "m1", 0.55, 0.80, None), CFG) is None
    stop = fav.exit_intent(h, 0.82, Quote("d", "m1", 0.81, 0.83, None), CFG)
    assert (stop.reason, stop.limit) == ("fav-stop", pytest.approx(0.805))  # down to fair - FAV_MIN_EDGE at most


def test_live80_stakes_stay_at_2_percent_of_40k():
    p = fav.pick(race(), fv(), QUOTES, replace(CFG, stage="live80"))
    b = book("d", asks=[(0.91, 600), (0.93, 4000), (0.935, 4000)])
    assert fav.entry_intent(p, b, replace(CFG, stage="live80")).qty == 860  # 800, not 2% of 80,000
