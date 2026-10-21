from dataclasses import replace

import pytest

from sigbot.config import load_settings
from sigbot.ledger import Ledger
from sigbot.ledger_types import Fill, Intent
from sigbot.paper import PaperExecutor
from sigbot.risk import RiskManager, RiskState
from sigbot.sig.models import Book, Level
from sigbot.store import Store

CFG = load_settings({"SIG_API_KEY": "k", "TOURNAMENT_SLUG": "t", "KILL_FILE": "does-not-exist.KILL",
                     "ARB_CAP_FRAC": "0.30", "NET_CAP_FRAC": "0.25"})  # the caps these tests were written for
PARTY = {"d": "D", "r": "R", "d2": "D", "r2": "R"}


def ledger(cash=100_000.0):
    return Ledger(Store(":memory:"), "paper", cash)


def state(cash=100_000.0, equity=100_000.0, start=100_000.0, paused=False):
    return RiskState(cash, equity, start, paused)


def conv(ex="d", qty=1000, limit=0.5, side="yes", race="S-TX", action="buy"):
    return Intent("conv", race, ex, side, action, qty, limit, "conv-entry" if action == "buy" else "conv-exit")


def test_exits_pass_when_paused_entries_do_not():
    rm = RiskManager(CFG, ledger(), PARTY)
    out, notes = rm.approve([conv(), conv(action="sell")], state(paused=True))
    assert [i.action for i in out] == ["sell"] and notes == ["paused: no new entries"]


def test_daily_loss_stop():
    rm = RiskManager(CFG, ledger(), PARTY)
    out, notes = rm.approve([conv()], state(equity=96_000, start=100_000))
    assert out == [] and "loss stop" in notes[0]


def test_race_cap_shrinks_order():
    rm = RiskManager(CFG, ledger(), PARTY)  # deploy cap 40k → race cap 3,200
    out, _ = rm.approve([conv(qty=10_000, limit=0.5)], state())
    assert out[0].qty == 6400


def test_cash_floor():
    rm = RiskManager(replace(CFG, cash_floor=20_000.0), ledger(), PARTY)
    out, notes = rm.approve([conv(qty=1000, limit=0.5)], state(cash=20_100))
    assert out[0].qty == 200
    out, notes = rm.approve([conv(qty=1000, limit=0.5)], state(cash=20_005))
    assert out == [] and "no room" in notes[0]


def test_net_direction_cap():
    led = ledger()
    for n, race in enumerate(["S-A", "S-B", "S-C", "S-D"]):
        led.apply(Fill(0, "paper", "conv", race, "d2", "yes", "buy", 5000, 0.48, "x"))  # 9,600 on D
    rm = RiskManager(CFG, led, PARTY)  # net cap 10,000
    out, _ = rm.approve([conv(qty=2000, limit=0.5, race="S-TX")], state())
    assert out[0].qty == 800  # only 400 more on D
    out, _ = rm.approve([conv(ex="r", qty=2000, limit=0.5, race="S-TX")], state())
    assert out[0].qty == 2000  # an R bet reduces the net: allowed in full


def test_arb_legs_scaled_together():
    rm = RiskManager(CFG, ledger(), PARTY)
    legs = [Intent("arb", "S-TX", "d", "no", "buy", 5000, 0.40, "arb-entry", "arb:S-TX"),
            Intent("arb", "S-TX", "r", "no", "buy", 5000, 0.59, "arb-entry", "arb:S-TX")]
    out, _ = rm.approve(legs, state())
    assert [i.qty for i in out] == [3232, 3232]  # race cap 3,200 / 0.99 per set


def book(ex, bids, asks):
    return Book(ex, tuple(Level(p, q) for p, q in bids), tuple(Level(p, q) for p, q in asks))


def test_paper_fills_walk_and_deplete_book():
    led = ledger(1000.0)
    ex = PaperExecutor(led, clock=lambda: 7.0)
    books = {"d": book("d", [(0.55, 100)], [(0.58, 100), (0.59, 100), (0.61, 100)])}
    fills = ex.execute([conv(qty=150, limit=0.59), conv(qty=100, limit=0.59)], books)
    assert [(f.qty, f.price) for f in fills] == [(150, pytest.approx((100 * 0.58 + 50 * 0.59) / 150)), (50, 0.59)]
    assert led.of("conv")[0].qty == 200
    assert led.cash == pytest.approx(1000 - 58 - 29.5 - 29.5)


def test_paper_no_side_and_sells():
    led = ledger(1000.0)
    ex = PaperExecutor(led)
    books = {"d": book("d", [(0.60, 100)], [(0.62, 100)])}
    buy = ex.execute([conv(side="no", qty=50, limit=0.40)], books)
    assert (buy[0].qty, buy[0].price) == (50, 0.40)  # buy NO hits the 0.60 YES bid
    sell = ex.execute([conv(side="no", action="sell", qty=50, limit=0.38)], books)
    assert (sell[0].qty, sell[0].price) == (50, 0.38)  # sell NO lifts the 0.62 YES ask
    assert led.holdings == {}


def test_paper_basket_fills_equal_sets():
    led = ledger(10_000.0)
    books = {"d": book("d", [(0.62, 300)], []), "r": book("r", [(0.41, 100)], [])}
    legs = [Intent("arb", "S-TX", "d", "no", "buy", 200, 0.38, "arb-entry", "arb:S-TX"),
            Intent("arb", "S-TX", "r", "no", "buy", 200, 0.59, "arb-entry", "arb:S-TX")]
    fills = PaperExecutor(led).execute(legs, books)
    assert [f.qty for f in fills] == [100, 100]


def test_paper_skips_when_nothing_within_limit():
    led = ledger(1000.0)
    fills = PaperExecutor(led).execute([conv(qty=10, limit=0.50)], {"d": book("d", [], [(0.58, 100)])})
    assert fills == [] and led.holdings == {}


def test_arb_cap_and_deploy_cap():
    led = ledger()
    for n, race in enumerate(["S-A", "S-B", "S-C"]):
        led.apply(Fill(0, "paper", "arb", race, f"x{n}", "no", "buy", 7000, 0.5, "arb-entry"))  # 10,500 in baskets
    rm = RiskManager(CFG, led, PARTY)  # arb cap 12,000, race cap 3,200
    legs = [Intent("arb", "S-TX", "d", "no", "buy", 5000, 0.40, "arb-entry", "arb:S-TX"),
            Intent("arb", "S-TX", "r", "no", "buy", 5000, 0.59, "arb-entry", "arb:S-TX")]
    out, _ = rm.approve(legs, state())
    assert [i.qty for i in out] == [1515, 1515]  # 1,500 of arb room / 0.99 per set
    led2 = ledger()
    for n in range(10):
        led2.apply(Fill(0, "paper", "conv", f"S-{n}", f"y{n}", "yes", "buy", 7800, 0.5, "x"))  # 39,000 at work
    out, notes = RiskManager(CFG, led2, PARTY).approve([conv(qty=10_000, limit=0.5)], state())
    assert out[0].qty == 2000  # 1,000 left under the 40,000 deploy cap


def test_kill_file_blocks_entries(tmp_path):
    kill = tmp_path / "KILL"
    kill.write_text("")
    cfg = replace(CFG, kill_file=kill)
    out, notes = RiskManager(cfg, ledger(), PARTY).approve([conv(), conv(action="sell")], state())
    assert [i.action for i in out] == ["sell"] and notes == ["paused: no new entries"]


def test_group_dropped_when_scaled_below_min_order():
    led = ledger()
    led.apply(Fill(0, "paper", "conv", "S-TX", "d", "yes", "buy", 6380, 0.5, "x"))  # 3,190 of the 3,200 race cap
    out, notes = RiskManager(CFG, led, PARTY).approve([conv(qty=1000, limit=0.5)], state())
    assert out == [] and "no room" in notes[0]


def test_paper_basket_with_a_missing_book_fills_nothing():
    led = ledger(10_000.0)
    legs = [Intent("arb", "S-TX", "d", "no", "buy", 100, 0.38, "arb-entry", "arb:S-TX"),
            Intent("arb", "S-TX", "r", "no", "buy", 100, 0.59, "arb-entry", "arb:S-TX")]
    assert PaperExecutor(led).execute(legs, {"d": book("d", [(0.62, 300)], [])}) == []
    assert led.holdings == {}


def test_paper_fill_is_checked_one_cycle_later():
    led = ledger(1000.0)
    ex = PaperExecutor(led, clock=lambda: 1.0)
    ex.execute([conv(qty=10, limit=0.59)], {"d": book("d", [], [(0.58, 100)])})
    from sigbot.sig.models import Quote
    assert ex.check_fills({"d": Quote("d", "m", 0.55, 0.58, None)}, 2.0) == 0  # still there
    ex.execute([conv(qty=10, limit=0.59)], {"d": book("d", [], [(0.58, 100)])})
    assert ex.check_fills({"d": Quote("d", "m", 0.55, 0.60, None)}, 3.0) == 1  # gone: contested
    assert led.store.paper_checks() == (1, 2)


def test_a_check_names_the_fill_it_checked():
    led = ledger(1000.0)
    ex = PaperExecutor(led, clock=lambda: 1.0)
    ex.execute([conv(qty=10, limit=0.59)], {"d": book("d", [], [(0.58, 100)])})
    from sigbot.sig.models import Quote
    ex.check_fills({"d": Quote("d", "m", 0.55, 0.60, None)}, 2.0)
    assert led.store.contested_fills() == {(1.0, "d", "yes", "buy")}  # the fill's own time, not the check's


def test_approvals_share_the_room_within_one_call():
    rm = RiskManager(CFG, ledger(), PARTY)  # race cap 3,200
    out, _ = rm.approve([conv(qty=5000, limit=0.5), conv(ex="d2", qty=5000, limit=0.5)], state())
    assert [i.qty for i in out] == [5000, 1400]  # 2,500 + 700


def test_exits_pass_the_loss_stop_which_trips_at_exactly_three_percent():
    rm = RiskManager(CFG, ledger(), PARTY)
    out, notes = rm.approve([conv(), conv(action="sell")], state(equity=97_000, start=100_000))
    assert [i.action for i in out] == ["sell"] and "loss stop" in notes[0]
    out, _ = rm.approve([conv()], state(equity=97_001, start=100_000))
    assert [i.action for i in out] == ["buy"]


def test_paper_never_sells_more_than_is_held():
    led = ledger(1000.0)
    ex = PaperExecutor(led, clock=lambda: 1.0)
    books = {"d": book("d", [(0.60, 1000)], [(0.62, 1000)])}
    ex.execute([conv(qty=10, limit=0.62)], books)
    fills = ex.execute([conv(action="sell", qty=40, limit=0.60), conv(action="sell", qty=40, limit=0.60)], books)
    assert [f.qty for f in fills] == [10] and led.holdings == {}


def test_booked_fills_are_still_checked_when_a_later_write_fails():
    led = ledger(1000.0)
    ex = PaperExecutor(led, clock=lambda: 1.0)
    real, calls = led.apply, []

    def flaky(f):
        calls.append(f)
        if len(calls) == 2:
            raise RuntimeError("disk full")
        real(f)

    led.apply = flaky
    books = {"d": book("d", [], [(0.50, 1000)]), "r": book("r", [], [(0.50, 1000)])}
    with pytest.raises(RuntimeError):
        ex.execute([conv(qty=100), conv(ex="r", qty=100)], books)
    assert [f.exchange_id for f in ex.pending] == ["d"]


def test_paper_never_takes_the_same_displayed_shares_twice():
    led = ledger(1000.0)
    ex = PaperExecutor(led, clock=lambda: 1.0)
    books = {"d": book("d", [], [(0.58, 100), (0.59, 100)])}
    assert [f.qty for f in ex.execute([conv(qty=60, limit=0.58)], books)] == [60]
    assert [f.qty for f in ex.execute([conv(qty=60, limit=0.58)], books)] == [40]  # the same book, one cycle later
    assert ex.execute([conv(qty=60, limit=0.58)], books) == []
    fills = ex.execute([conv(qty=60, limit=0.59)], books)
    assert [(f.qty, f.price) for f in fills] == [(60, 0.59)]  # the next level was never touched


def test_a_level_that_leaves_the_book_and_comes_back_is_fresh_liquidity():
    led = ledger(1000.0)
    ex = PaperExecutor(led, clock=lambda: 1.0)
    full = {"d": book("d", [], [(0.58, 100)])}
    assert [f.qty for f in ex.execute([conv(qty=100, limit=0.58)], full)] == [100]
    assert ex.execute([conv(qty=100, limit=0.58)], {"d": book("d", [], [(0.60, 100)])}) == []  # 0.58 traded away
    assert [f.qty for f in ex.execute([conv(qty=100, limit=0.58)], full)] == [100]  # a new order at 0.58


def test_sells_into_the_bids_are_remembered_the_same_way():
    led = ledger(1000.0)
    ex = PaperExecutor(led, clock=lambda: 1.0)
    ex.execute([conv(qty=200, limit=0.62)], {"d": book("d", [], [(0.62, 1000)])})
    books = {"d": book("d", [(0.60, 100)], [(0.62, 1000)])}
    assert [f.qty for f in ex.execute([conv(action="sell", qty=60, limit=0.60)], books)] == [60]
    assert [f.qty for f in ex.execute([conv(action="sell", qty=60, limit=0.60)], books)] == [40]
    assert led.of("conv")[0].qty == 100
    # NO trades read the opposite YES side: buying NO hits the same bids, so it finds nothing left either
    assert ex.execute([conv(side="no", qty=10, limit=0.40)], books) == []


def test_paper_rejects_a_side_that_is_not_lower_case():
    ex = PaperExecutor(ledger(1000.0))
    with pytest.raises(ValueError):
        ex.execute([conv(side="YES")], {"d": book("d", [(0.50, 100)], [(0.50, 100)])})


def test_room_is_what_approve_would_allow():
    led = ledger()
    led.apply(Fill(0, "paper", "arb", "S-OH", "od", "no", "buy", 3300, 0.47, "arb-entry"))
    led.apply(Fill(0, "paper", "arb", "S-OH", "or", "no", "buy", 3300, 0.50, "arb-entry"))  # 3,201: the race cap
    rm = RiskManager(CFG, led, PARTY)
    assert rm.room("arb", "S-OH", 100_000.0) < 0  # a basket race already at its cap: nothing more
    assert rm.room("arb", "S-TX", 100_000.0) == pytest.approx(3200)  # 8% of the 40,000 deploy cap
    assert rm.room("conv", "S-TX", 500.0) == pytest.approx(500)  # no cash floor by default: all cash may be used
    floored = RiskManager(replace(CFG, cash_floor=20_000.0), led, PARTY)
    assert floored.room("conv", "S-TX", 20_500.0) == pytest.approx(500)  # a CASH_FLOOR of 20,000 binds


def test_room_counts_the_net_direction_only_for_a_named_side():
    led = ledger()
    for race in ["S-A", "S-B", "S-C", "S-D"]:
        led.apply(Fill(0, "paper", "conv", race, "d2", "yes", "buy", 5000, 0.48, "x"))  # 9,600 on D
    rm = RiskManager(CFG, led, PARTY)  # net cap 10,000 (pinned in CFG)
    assert rm.room("conv", "S-TX", 100_000.0, "d", "yes") == pytest.approx(400)
    assert rm.room("conv", "S-TX", 100_000.0, "r", "yes") == pytest.approx(3200)  # an R bet: the race cap binds
    assert rm.room("conv", "S-TX", 100_000.0) == pytest.approx(3200)  # no side named: the net cap is left out


def test_favourites_have_their_own_cap():
    led = ledger()
    for n in range(8):
        led.apply(Fill(0, "paper", "fav", f"S-{n}", f"f{n}", "yes", "buy", 2104, 0.95, "fav-entry"))  # 15,990.4
    rm = RiskManager(CFG, led, PARTY)  # favourites: 40% of 40,000 = 16,000
    assert rm.room("fav", "S-TX", 100_000.0) == pytest.approx(9.6)
    assert rm.room("arb", "S-TX", 100_000.0) == pytest.approx(3200)  # baskets have their own cap
    out, notes = rm.approve([Intent("fav", "S-TX", "d", "yes", "buy", 1000, 0.95, "fav-entry")], state())
    assert out == [] and "no room" in notes[0]  # 9.6 buys 10 shares: under the 25-share minimum


def test_the_net_cap_shrinks_a_favourite():
    led = ledger()
    for race in ["S-A", "S-B", "S-C", "S-D"]:
        led.apply(Fill(0, "paper", "fav", race, "d2", "yes", "buy", 2500, 0.96, "fav-entry"))  # 9,600 on D
    rm = RiskManager(CFG, led, PARTY)  # net cap 10,000 (pinned in CFG)
    out, _ = rm.approve([Intent("fav", "S-TX", "d", "yes", "buy", 1000, 0.95, "fav-entry")], state())
    assert out[0].qty == 421  # 400 more on D at 0.95
    out, _ = rm.approve([Intent("fav", "S-TX", "d", "no", "buy", 1000, 0.95, "fav-entry")], state())
    assert out[0].qty == 1000  # NO on the Democrat is an R bet: it reduces the net


def test_live80_baskets_get_64k_and_favourites_stay_at_16k():
    cfg = load_settings({"SIG_API_KEY": "k", "TOURNAMENT_SLUG": "t", "STAGE": "live80",
                         "KILL_FILE": "does-not-exist.KILL"})  # defaults: arb,fav
    led = ledger()
    for n in range(10):  # 60,000 in baskets, 6,000 a race (the race cap is 6,400)
        led.apply(Fill(0, "paper", "arb", f"S-A{n}", f"a{n}", "no", "buy", 12_000, 0.5, "arb-entry"))
    rm = RiskManager(cfg, led, PARTY)
    assert rm.room("arb", "S-NEW", 100_000.0) == pytest.approx(4_000)  # 64,000 - 60,000
    for n in range(20):  # 16,000 in favourites
        led.apply(Fill(0, "paper", "fav", f"S-F{n}", f"f{n}", "yes", "buy", 1000, 0.8, "fav-entry"))
    assert rm.room("fav", "S-NEW", 100_000.0, "d", "yes") <= 0
