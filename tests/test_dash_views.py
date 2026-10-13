from datetime import datetime, timezone

import pytest

from sigbot.config import load_settings
from sigbot.dash import views
from sigbot.ledger import Ledger
from sigbot.ledger_types import Fill
from sigbot.report import live_pnl, practice_results
from sigbot.store import Store

CFG = load_settings({"SIG_API_KEY": "k", "TOURNAMENT_SLUG": "t"})
DAY1 = datetime(2026, 10, 12, tzinfo=timezone.utc).timestamp()


def book(mode="paper", start=100_000.0):
    store = Store(":memory:")
    return store, Ledger(store, mode, start)


def fill(ts, strategy, race, ex, side, action, qty, price, reason, mode="paper", fair=None):
    return Fill(ts, mode, strategy, race, ex, side, action, qty, price, reason, None, fair)


def basket(led, ts, mode="paper"):
    for ex, px in (("a", 0.30), ("b", 0.32), ("c", 0.33)):
        led.apply(fill(ts, "arb", "S-OH", ex, "no", "buy", 100, px, "arb-entry", mode=mode))


def test_trade_profits_add_up_to_what_the_report_realized():
    store, led = book()
    led.apply(fill(DAY1 + 60, "conv", "S-TX", "d", "yes", "buy", 1000, 0.58, "conv-entry", fair=0.62))
    led.apply(fill(DAY1 + 120, "conv", "S-TX", "d", "yes", "sell", 500, 0.61, "conv-half"))
    led.apply(fill(DAY1 + 180, "conv", "S-TX", "d", "yes", "sell", 500, 0.62, "conv-exit"))
    basket(led, DAY1 + 200)
    t = views.trades_view(store, CFG, "paper", DAY1 + 300)
    assert t["total"] == 6 and [x["reason"] for x in t["trades"][:3]] == ["arb-entry"] * 3  # newest first
    sold = [x["profit"] for x in t["trades"] if x["action"] == "sell"]
    assert sum(sold) == pytest.approx(500 * 0.03 + 500 * 0.04)
    assert sum(sold) == pytest.approx(sum(practice_results(store, CFG).realized.values()))
    assert all(x["profit"] is None for x in t["trades"] if x["action"] == "buy")
    assert t["trades"][-1]["fair"] == 0.62 and t["trades"][-1]["contested"] is False
    rt = views.results_view(store, CFG, "paper", DAY1 + 300)["round_trips"]
    assert rt["count"] == 1 and rt["list"][0]["qty"] == 1000 and rt["list"][0]["profit"] == pytest.approx(35.0)
    assert rt["list"][0]["opened"] == DAY1 + 60 and rt["list"][0]["closed"] == DAY1 + 180


def test_round_trips_end_by_target_stop_time_or_settlement():
    store, led = book()
    plan = [("d", 0.60, "conv-exit"), ("e", 0.50, "conv-stop"), ("f", 0.55, "conv-time"), ("g", 1.0, "settled-yes")]
    for i, (ex, out, why) in enumerate(plan):
        led.apply(fill(DAY1 + i * 100, "conv", f"R{i}", ex, "yes", "buy", 100, 0.55, "conv-entry"))
        led.apply(fill(DAY1 + i * 100 + 50, "conv", f"R{i}", ex, "yes", "sell", 100, out, why))
    led.apply(fill(DAY1 + 900, "conv", "R9", "h", "yes", "buy", 100, 0.40, "conv-entry"))  # still open
    rt = views.results_view(store, CFG, "paper", DAY1 + 1000)["round_trips"]
    assert rt["endings"] == {"target": 1, "stop": 1, "time limit": 1, "settled": 1}
    assert (rt["count"], rt["wins"], rt["losses"], rt["win_rate"]) == (4, 2, 1, 0.5)
    assert rt["avg_win"] == pytest.approx((5 + 45) / 2) and rt["avg_loss"] == pytest.approx(-5)
    assert [t["ending"] for t in rt["list"]] == ["settled", "time limit", "stop", "target"]  # newest first


def test_profit_per_utc_day_and_strategy():
    store, led = book()
    led.apply(fill(DAY1 - 60, "conv", "S-TX", "d", "yes", "buy", 100, 0.50, "conv-entry"))
    led.apply(fill(DAY1 - 1, "conv", "S-TX", "d", "yes", "sell", 50, 0.60, "conv-half"))  # 23:59:59 the day before
    led.apply(fill(DAY1, "conv", "S-TX", "d", "yes", "sell", 50, 0.40, "conv-stop"))  # 00:00:00
    r = views.results_view(store, CFG, "paper", DAY1 + 10)
    assert r["days"] == [{"day": "2026-10-11", "arb": 0.0, "conv": pytest.approx(5.0)},
                         {"day": "2026-10-12", "arb": 0.0, "conv": pytest.approx(-5.0)}]
    assert r["realized"] == {"arb": 0.0, "conv": pytest.approx(0.0)} and r["live"] is None
    assert r["practice"]["checked"] == 0 and r["practice"]["uncontested_pnl"] == pytest.approx(0.0)


def test_held_baskets_and_live_profit_match_the_report():
    store, led = book("live", 0.0)
    basket(led, DAY1, mode="live")
    r = views.results_view(store, CFG, "live", DAY1 + 10)
    assert r["baskets"] == [{"race": "S-OH", "legs": 3, "sets": 100, "cost": pytest.approx(95.0),
                             "locked": pytest.approx(105.0), "opened_at": DAY1}]
    assert r["live"] == {"pnl": pytest.approx(live_pnl(store))} and r["practice"] is None


def test_contested_practice_trades_are_marked():
    store, led = book()
    led.apply(fill(DAY1, "conv", "S-TX", "d", "yes", "buy", 100, 0.5, "conv-entry"))
    store.record_paper_check(DAY1 + 15, "d", "yes", "buy", 0.5, True, DAY1)
    assert views.trades_view(store, CFG, "paper", DAY1 + 20)["trades"][0]["contested"] is True


def test_a_sale_the_replay_cannot_match_is_listed_without_profit():
    store, _ = book("live", 0.0)
    # books corrected by reconciliation: the sale has no recorded buy before it
    store.record_fill(fill(DAY1, "conv", "S-TX", "d", "yes", "sell", 100, 0.6, "conv-exit", mode="live"))
    t = views.trades_view(store, CFG, "live", DAY1 + 10)
    assert t["total"] == 1 and t["trades"][0]["profit"] is None
    r = views.results_view(store, CFG, "live", DAY1 + 10)
    assert r["round_trips"]["count"] == 0 and r["days"] == []
    assert r["live"] == {"error": "ValueError"}  # live_pnl replays strictly; the rest of the answer stands


def test_a_failing_section_gives_its_kind_only():
    def boom():
        raise RuntimeError("text that could quote a secret")

    assert views.section(boom) == {"error": "RuntimeError"}
    assert views.section(lambda x: x + 1, 1) == 2
