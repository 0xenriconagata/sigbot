import json
from dataclasses import replace
from datetime import datetime, timezone

import pytest

from sigbot import gate
from sigbot.config import load_settings
from sigbot.dash import views
from sigbot.feed.store import FeedStore
from sigbot.ledger import Ledger
from sigbot.ledger_types import Fill
from sigbot.report import live_pnl, practice_results
from sigbot.sig.models import Quote
from sigbot.store import Store, connect_read_only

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
    assert r["days"] == [{"day": "2026-10-11", "arb": 0.0, "fav": 0.0, "conv": pytest.approx(5.0)},
                         {"day": "2026-10-12", "arb": 0.0, "fav": 0.0, "conv": pytest.approx(-5.0)}]
    assert r["realized"] == {"arb": 0.0, "fav": 0.0, "conv": pytest.approx(0.0)} and r["live"] is None
    assert r["practice"]["checked"] == 0 and r["practice"]["uncontested_pnl"] == pytest.approx(0.0)
    assert r["practice"]["strategies"] == sorted(CFG.enabled)  # the page names what the gate's figure counts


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


@pytest.mark.parametrize("age, state", [(59, "running"), (60, "running"), (61, "late"), (300, "late"),
                                        (301, "stopped")])
def test_the_bots_state_follows_its_last_cycle(age, state):
    store, _ = book()
    store.set_kv("status:paper", json.dumps({"ts": DAY1 - age, "stage": "paper", "loss_stopped": False}))
    s = views.status(store, CFG, DAY1)
    assert s["state"] == state and s["last_cycle"] == DAY1 - age and (s["running_s"], s["stopped_s"]) == (60, 300)


def test_no_cycle_recorded_is_stopped_and_flags_come_from_the_controls(tmp_path):
    store, _ = book()
    store.set_kv("status:paper", "{not json")
    store.set_kv("control:paused", "1")
    (tmp_path / "KILL").write_text("")
    s = views.status(store, replace(CFG, kill_file=tmp_path / "KILL"), DAY1)
    assert (s["state"], s["last_cycle"], s["paused"], s["stop_on"], s["kill"]) == ("stopped", None, True, False, True)
    assert s["stage"] == "paper" and s["loss_stopped"] is False


def test_the_latest_of_practice_and_live_status_wins():
    store, _ = book()
    store.set_kv("status:paper", json.dumps({"ts": DAY1 - 900, "stage": "paper", "loss_stopped": False}))
    store.set_kv("status:live", json.dumps({"ts": DAY1 - 5, "stage": "live10", "loss_stopped": True}))
    s = views.status(store, CFG, DAY1)
    assert (s["state"], s["stage"], s["loss_stopped"]) == ("running", "live10", True)


def feed_db(tmp_path, minutes=()):
    fs = FeedStore(tmp_path / "feed.db")
    with fs.db:
        fs.db.executemany("INSERT INTO feed_minutes (minute) VALUES (?)", [(m,) for m in minutes])
    return connect_read_only(tmp_path / "feed.db")


def test_a_feed_not_installed_or_never_recorded(tmp_path):
    assert views.feed_status(None, DAY1) == {"state": "not installed", "last": None, "silent_s": 600.0}
    assert views.feed_status(feed_db(tmp_path), DAY1) == {"state": "silent", "last": None, "silent_s": 600.0}


@pytest.mark.parametrize("ended_ago, state", [(600, "recording"), (601, "silent")])
def test_the_feed_is_silent_after_ten_minutes_without_a_record(tmp_path, ended_ago, state):
    conn = feed_db(tmp_path, [DAY1 - ended_ago - 60])
    assert views.feed_status(conn, DAY1) == {"state": state, "last": DAY1 - ended_ago, "silent_s": 600.0}


def test_account_value_is_the_bots_equity_formula():
    store, led = book()
    led.apply(fill(DAY1, "conv", "S-TX", "d", "yes", "buy", 1000, 0.50, "conv-entry"))
    store.record_sig_quotes(DAY1, [Quote("d", "m", 0.55, 0.57, None)])
    store.set_kv("paper:day_start_equity", repr(100_000.0))
    a = views.account(store, CFG, "paper", DAY1 + 10)
    assert a["cash"] == pytest.approx(99_500) and a["value"] == pytest.approx(99_500 + 550)  # at the bid
    assert a["start"] == 100_000 and a["change"] == pytest.approx(50)
    assert a["today"] == pytest.approx(99_500 + 560 - 100_000)  # at the mid, as the loss stop marks it
    assert a["loss_stop"] == pytest.approx(-3_000) and a["at_work"] == pytest.approx(500)
    assert (a["cap"], a["floor"], a["owner_positions"]) == (40_000, 20_000, 0)


def test_live_account_counts_your_own_positions_and_starts_at_the_first_snapshot():
    store, _ = book("live", 50_000.0)
    store.set_kv("live:external", json.dumps({"x": -200.0, "y": 0.2}))  # 200 NO on x; y is below half a share
    store.record_sig_quotes(DAY1, [Quote("x", "m", 0.30, 0.40, None)])
    store.record_equity(DAY1 - 100, "live", 50_000.0, 0.0)
    a = views.account(store, replace(CFG, stage="live10"), "live", DAY1)
    assert a["owner_positions"] == 1 and a["value"] == pytest.approx(50_000 + 200 * 0.60)  # NO sells at 1 - ask
    assert a["start"] == 50_000 and a["cap"] == 10_000 and a["today"] is None and a["loss_stop"] is None


def test_positions_list_fair_value_holdings_and_one_row_per_basket():
    store, led = book()
    led.apply(fill(DAY1, "conv", "S-TX", "d", "yes", "buy", 1000, 0.50, "conv-entry", fair=0.56))
    basket(led, DAY1 + 5)
    store.record_sig_quotes(DAY1, [Quote("d", "m", 0.55, 0.57, None)])
    rows = views.positions(store, "paper")
    assert [(r["race"], r["strategy"]) for r in rows] == [("S-OH", "arb"), ("S-TX", "conv")]
    b, c = rows
    assert (b["legs"], b["qty"], b["side"]) == (3, 100, "no") and b["pnl"] == pytest.approx(105.0)
    assert b["avg"] == pytest.approx(0.95) and b["opened_at"] == DAY1 + 5
    assert c["now"] == 0.55 and c["pnl"] == pytest.approx(50.0) and c["fair_entry"] == 0.56 and c["opened_at"] == DAY1


def test_a_position_without_a_price_shows_no_profit():
    store, led = book()
    led.apply(fill(DAY1, "conv", "S-TX", "d", "yes", "buy", 1000, 0.50, "conv-entry"))
    (row,) = views.positions(store, "paper")
    assert row["now"] is None and row["pnl"] is None


def test_strategy_totals_add_up_to_the_gates_live_profit():
    store, led = book("live", 0.0)
    led.apply(fill(DAY1, "conv", "S-TX", "d", "yes", "buy", 1000, 0.50, "conv-entry", mode="live"))
    led.apply(fill(DAY1 + 1, "conv", "S-TX", "d", "yes", "sell", 400, 0.55, "conv-half", mode="live"))
    basket(led, DAY1 + 2, mode="live")
    store.record_sig_quotes(DAY1, [Quote("d", "m", 0.52, 0.54, None)])
    s = views.overview(store, replace(CFG, stage="live10"), "live", DAY1 + 10)["strategies"]
    assert sum(v["realized"] + v["open"] for v in s.values()) == pytest.approx(live_pnl(store))
    assert s["conv"] == {"realized": pytest.approx(20.0), "open": pytest.approx(600 * 0.52 - 300)}
    assert s["arb"] == {"realized": 0.0, "open": pytest.approx(105.0)}


def test_health_counts_the_last_day_and_hides_secrets():
    store, _ = book()
    key, token = "sk-live-0123456789abcdef", "123456:telegram-token-abcdef"
    store.record_event(DAY1 - 2 * 86400, "error", "crash", "old")
    store.record_event(DAY1 - 60, "error", "crash", f"HTTPError: bad key {key} via {token}")
    store.record_event(DAY1 - 30, "warning", "cycle-error", "slow")
    store.record_event(DAY1 - 10, "info", "start", "hello")
    h = views.health(store, replace(CFG, sig_api_key=key, telegram_token=token), "paper", DAY1)
    assert (h["errors"], h["warnings"]) == (1, 1)
    assert [e["kind"] for e in h["events"]] == ["cycle-error", "crash"]  # newest first
    assert key not in json.dumps(h) and token not in json.dumps(h)
    assert h["events"][1]["message"] == "HTTPError: bad key <secret> via <secret>"
    assert h["orders"] == [] and h["gate"]["stage"] == "live10" and h["gate"]["open"] is False


def test_the_dashboards_live40_gate_is_the_one_sigbot_gate_checks():
    store, _ = book("live", 0.0)
    store.set_kv("stage:entered:live10", repr(DAY1 - 4 * 86400))
    cfg = replace(CFG, stage="live10")
    g = views.next_gate(store, cfg, DAY1)
    found = gate.check("live40", store, cfg, DAY1)
    assert g["stage"] == "live40" and g["open"] is found.ok and isinstance(g["open"], bool)
    assert g["checks"] == [{"ok": ok, "text": text} for ok, text in found.checks]


def test_a_live40_gate_whose_stage_never_ran_keeps_its_only_check():
    store, _ = book("live", 0.0)
    g = views.next_gate(store, replace(CFG, stage="live40"), DAY1)
    assert g == {"stage": "live40", "open": False, "checks": [{"ok": False, "text": "live10 has never run"}]}


def test_the_last_stage_has_no_next_gate():
    store, _ = book("live", 0.0)
    store.set_kv("stage:entered:live80", repr(DAY1))
    assert views.next_gate(store, replace(CFG, stage="live80"), DAY1) is None


def test_the_overview_has_every_part_and_the_smart_score():
    store, led = book()
    for i in range(12):
        led.apply(fill(DAY1 + i, "conv", "S-TX", "d", "yes", "buy", 10, 0.50, "conv-entry"))
    store.set_kv("smart_score", json.dumps([{"smartScoreDecayed": 0.71, "rank": 312, "totalTraders": 4120,
                                             "isElite": False}]))
    store.record_equity(DAY1, "paper", 100_000.0, 0.0)
    o = views.overview(store, CFG, "paper", DAY1 + 60)
    assert set(o) == {"account", "smart_score", "equity", "positions", "recent", "strategies", "round_trips",
                      "health"}
    assert o["smart_score"] == {"score": 0.71, "rank": 312, "total": 4120, "elite": False}
    assert o["equity"] == [(DAY1, 100_000.0)]
    assert len(o["recent"]) == 10 and o["recent"][0]["ts"] == DAY1 + 11  # the 10 newest, newest first
    assert o["round_trips"]["count"] == 0


def test_one_failing_section_leaves_the_rest_of_the_overview(monkeypatch):
    store, led = book()
    led.apply(fill(DAY1, "conv", "S-TX", "d", "yes", "buy", 1000, 0.50, "conv-entry"))

    def boom(*args):
        raise RuntimeError("boom")

    monkeypatch.setattr(views, "positions", boom)
    o = views.overview(store, CFG, "paper", DAY1 + 10)
    assert o["positions"] == {"error": "RuntimeError"}
    assert o["account"]["at_work"] == pytest.approx(500) and len(o["recent"]) == 1 and o["smart_score"] is None


def test_favourites_show_at_the_bid_and_at_what_they_should_pay():
    store, led = book("live", 0.0)
    led.apply(fill(DAY1, "fav", "S-TX", "d", "yes", "buy", 1000, 0.91, "fav-entry", mode="live", fair=0.955))
    store.record_sig_quotes(DAY1, [Quote("d", "m", 0.90, 0.91, None)])
    s = views.overview(store, replace(CFG, stage="live10"), "live", DAY1 + 10)["strategies"]
    assert s["fav"] == {"realized": 0.0, "open": pytest.approx(-10.0), "expected": pytest.approx(45.0)}
    assert sum(v["realized"] + v["open"] for v in s.values()) == pytest.approx(live_pnl(store))


def test_favourites_expected_at_settlement_uses_the_latest_fair_value():
    store, led = book("live", 0.0)
    led.apply(fill(DAY1, "fav", "S-TX", "d", "yes", "buy", 1000, 0.91, "fav-entry", mode="live", fair=0.955))
    store.set_kv("live:fav_fair", '{"d:yes": 0.80}')  # the reference fell; the stop found no bid near 0.80
    s = views.overview(store, replace(CFG, stage="live10"), "live", DAY1 + 10)["strategies"]
    assert s["fav"]["expected"] == pytest.approx(-110.0)  # 1000 x 0.80 - 910
