from dataclasses import replace

import pytest

from sigbot.catalog import Leg, Race
from sigbot.config import load_settings
from sigbot.fair import FairValue
from sigbot.ledger_types import Holding
from sigbot.sig.models import Book, Level, Quote
from sigbot.strategies import convergence as conv

CFG = load_settings({"SIG_API_KEY": "k", "TOURNAMENT_SLUG": "t"})
RACE = Race("S-TX", (Leg("S-TX", "D", "m1", "d", "D title"), Leg("S-TX", "R", "m2", "r", "R title")))


def book(ex, bids, asks):
    return Book(ex, tuple(Level(p, q) for p, q in bids), tuple(Level(p, q) for p, q in asks))



FV = FairValue("S-TX", {"D": 0.62, "R": 0.38}, 0.005, ("kalshi", "poly"), 0.0, 0.0)


def test_opportunities_find_cheap_side():
    quotes = {"d": Quote("d", "m1", 0.575, 0.58, None), "r": Quote("r", "m2", 0.40, 0.42, None)}
    opps = conv.opportunities(RACE, FV, quotes, CFG)
    # D YES at 0.58 vs fair 0.62: edge 0.04 > 0.025 (its bid is a tick above the 0.57 price stop).
    # R NO at 0.60 vs 0.62: edge 0.02 < 0.025.
    assert [(o.exchange_id, o.side) for o in opps] == [("d", "yes")]
    assert opps[0].required == pytest.approx(0.025)


def test_kelly_qty():
    assert conv.kelly_qty(0.62, 0.58, 0.25, 40_000) == int(0.25 * (0.04 / 0.42) * 40_000 / 0.58)
    assert conv.kelly_qty(0.5, 0.6, 0.25, 40_000) == 0


def test_entry_intent_limited_by_book_and_bar():
    opp = conv.Opportunity("S-TX", "d", "yes", 0.58, 0.62, 0.025, 0.04)
    b = book("d", [], [(0.58, 600), (0.59, 1000), (0.60, 5000)])
    i = conv.entry_intent(opp, b, CFG)
    assert i.limit == 0.595 and i.qty == 800 and i.reason == "conv-entry"  # half of each level ≤ 0.595
    assert i.fair == 0.62
    single = replace(opp, single_source=True)
    assert conv.entry_intent(single, b, CFG).qty == 800  # the book, not Kelly, binds here
    small = book("d", [], [(0.58, 100_000)])
    assert conv.entry_intent(single, small, CFG).qty == conv.entry_intent(opp, small, CFG).qty // 2


def test_ret_is_beyond_the_bar():
    assert conv.Opportunity("S-TX", "d", "yes", 0.50, 0.60, 0.03, 0.10).ret == pytest.approx(0.14)


H = Holding("conv", "S-TX", "d", "yes", 1000, 580.0, opened_at=1000.0, fair_entry=0.62)  # avg 0.58


def q(bid, last=None):
    return Quote("d", "m1", bid, bid + 0.01, last)


def test_exit_rules():
    assert conv.exit_intent(H, 0.62, 0.01, q(0.59), CFG, 2000.0) is None  # closed 1/4 of the gap
    half = conv.exit_intent(H, 0.62, 0.01, q(0.60), CFG, 2000.0)
    assert (half.reason, half.qty, half.limit) == ("conv-half", 500, 0.60)
    full = conv.exit_intent(H, 0.62, 0.01, q(0.615), CFG, 2000.0)
    assert (full.reason, full.qty) == ("conv-exit", 1000)
    assert conv.exit_intent(replace(H, half_taken=True), 0.62, 0.01, q(0.60), CFG, 2000.0) is None
    assert conv.exit_intent(H, 0.62, 0.01, q(0.57), CFG, 2000.0) is None  # a loss, no stop hit: hold


def test_fair_stop_is_anchored_to_fair_at_entry():
    # fair 0.585 is only 0.5 pt above the 0.58 entry, but 3.5 pts below the 0.62 fair at entry: stop
    stop = conv.exit_intent(H, 0.585, 0.01, q(0.575), CFG, 2000.0)
    assert (stop.reason, stop.qty, stop.limit) == ("conv-stop", 1000, 0.555)
    assert conv.exit_intent(H, 0.595, 0.01, q(0.575), CFG, 2000.0) is None


def test_price_stop_needs_no_fair_value_but_a_confirming_last_trade():
    stop = conv.exit_intent(H, None, 0.0, q(0.55, last=0.56), CFG, 2000.0)  # bid and last under 0.57
    assert (stop.reason, stop.qty, stop.limit) == ("conv-stop", 1000, 0.54)
    assert conv.exit_intent(H, None, 0.0, q(0.55, last=0.60), CFG, 2000.0) is None  # a thin bid alone
    assert conv.exit_intent(H, None, 0.0, q(0.55), CFG, 2000.0).reason == "conv-stop"  # no last trade at all
    assert conv.exit_intent(H, None, 0.0, q(0.70), CFG, 2000.0) is None  # no fair value, no stop: hold


def test_time_stop_after_max_hold():
    late = 1000.0 + 73 * 3600
    assert conv.exit_intent(H, 0.62, 0.01, q(0.612), CFG, 2000.0).reason == "conv-half"  # young: normal rules
    old = conv.exit_intent(H, 0.62, 0.01, q(0.612), CFG, late)
    assert (old.reason, old.qty, old.limit) == ("conv-time", 1000, 0.612)
    assert conv.exit_intent(H, 0.62, 0.01, q(0.57), CFG, late) is None  # still far from fair: keep waiting
    loss = conv.exit_intent(replace(H, cost=615.0), 0.62, 0.01, q(0.612), CFG, late)  # bought at 0.615
    assert loss.reason == "conv-time"  # exits at a small loss once within the uncertainty


def test_no_side_entry_uses_the_flipped_bid_and_the_no_ladder():
    quotes = {"d": Quote("d", "m1", 0.56, 0.60, None), "r": Quote("r", "m2", 0.42, 0.425, None)}
    opps = conv.opportunities(RACE, FV, quotes, CFG)
    # R NO costs 1 - 0.42 = 0.58 against a fair 1 - 0.38 = 0.62: edge 0.04 > 0.025 (NO bid 0.575: above the stop)
    assert [(o.exchange_id, o.side) for o in opps] == [("r", "no")]
    assert opps[0].price == pytest.approx(0.58) and opps[0].fair == pytest.approx(0.62)
    b = book("r", [(0.42, 600), (0.41, 1000), (0.40, 1000), (0.39, 5000)], [(0.425, 100)])
    i = conv.entry_intent(opps[0], b, CFG)  # NO levels 0.58, 0.59 are within 0.595; 0.60 is not
    assert (i.side, i.action, i.limit, i.qty) == ("no", "buy", 0.595, 800)
    assert i.fair == pytest.approx(0.62)


def test_no_side_exits_read_the_flipped_ask_and_last():
    h = Holding("conv", "S-TX", "r", "no", 1000, 600.0, opened_at=1000.0, fair_entry=0.62)  # avg 0.60

    def qr(ask, last=None):
        return Quote("r", "m2", round(ask - 0.01, 3), ask, last)

    half = conv.exit_intent(h, 0.62, 0.01, qr(0.39), CFG, 2000.0)  # NO bid 0.61: half the gap closed
    assert (half.side, half.reason, half.qty, half.limit) == ("no", "conv-half", 500, 0.61)
    full = conv.exit_intent(h, 0.62, 0.01, qr(0.385), CFG, 2000.0)  # NO bid 0.615: within 0.005 of fair
    assert (full.reason, full.qty, full.limit) == ("conv-exit", 1000, 0.615)
    stop = conv.exit_intent(h, None, 0.0, qr(0.45, last=0.46), CFG, 2000.0)  # NO bid 0.55, NO last 0.54
    assert (stop.side, stop.reason, stop.qty, stop.limit) == ("no", "conv-stop", 1000, 0.54)
    assert conv.exit_intent(h, None, 0.0, qr(0.45, last=0.40), CFG, 2000.0) is None  # NO last 0.60: not confirmed


def test_an_entry_within_a_tick_of_its_own_price_stop_is_skipped():
    # D YES, fair 0.62: a position bought now would stop out at a bid under 0.57, so the bid must be 0.575 or more
    assert conv.opportunities(RACE, FV, {"d": Quote("d", "m1", 0.57, 0.58, None)}, CFG) == []
    clear = conv.opportunities(RACE, FV, {"d": Quote("d", "m1", 0.575, 0.58, None)}, CFG)
    assert [(o.exchange_id, o.side) for o in clear] == [("d", "yes")]
    assert conv.opportunities(RACE, FV, {"d": Quote("d", "m1", None, 0.58, None)}, CFG) == []  # no bid to exit at
    # R NO, fair 0.62: it costs 1 - 0.42 = 0.58 but sells for 1 - 0.43 = 0.57, within a tick of its 0.57 stop
    assert conv.opportunities(RACE, FV, {"r": Quote("r", "m2", 0.42, 0.43, None)}, CFG) == []


def test_a_zero_price_quote_is_skipped_not_a_crash():
    quotes = {"d": Quote("d", "m1", 0.56, 0.0, None), "r": Quote("r", "m2", 1.0, 1.0, None)}
    assert conv.opportunities(RACE, FV, quotes, CFG) == []  # D YES at 0 and R NO at 1 - 1.0 = 0 are skipped
    assert conv.kelly_qty(0.62, 0.0, 0.25, 40_000) == 0
