import pytest

from sigbot.ledger import Ledger
from sigbot.ledger_types import Fill, Intent, LiveOrder
from sigbot.notify import Control, handle_command
from sigbot.store import Store


def buy(qty, price, side="yes", ex="1", strategy="conv", race="S-TX", mode="live"):
    return Fill(1.0, mode, strategy, race, ex, side, "buy", qty, price, "test")


def test_a_pending_order_survives_a_restart_until_it_is_done(tmp_path):
    store = Store(tmp_path / "db.sqlite")
    i = Intent("arb", "S-OH", "10", "no", "buy", 50, 0.48, "arb-entry", group="arb:S-OH")
    o = LiveOrder.of(i, "key-1", "7", placed_at=100.0, expires_at=115.0)
    o.booked_qty, o.booked_notional = 20, 9.6
    store.save_order(o)
    store.save_order(LiveOrder.of(i, "key-2", None, 100.0, 115.0, state="uncertain"))
    again = {o.key: o for o in Store(tmp_path / "db.sqlite").pending_orders()}
    assert again["key-1"] == o and again["key-2"].order_id is None and again["key-2"].state == "uncertain"
    o.state = "done"
    store.save_order(o)
    assert [o.key for o in store.pending_orders()] == ["key-2"]


def test_live_order_keeps_what_the_intent_asked_for():
    i = Intent("conv", "S-TX", "1", "yes", "buy", 300, 0.585, "conv-entry", fair=0.625)
    o = LiveOrder.of(i, "k", "9", 10.0, 25.0)
    assert (o.strategy, o.race, o.exchange_id, o.side, o.action, o.qty, o.limit, o.reason, o.fair) == \
           ("conv", "S-TX", "1", "yes", "buy", 300, 0.585, "conv-entry", 0.625)
    assert o.state == "open" and o.booked_qty == 0


def test_events_since_filters_by_time_and_level():
    store = Store(":memory:")
    store.record_event(10.0, "error", "crash", "boom")
    store.record_event(20.0, "warning", "cycle-error", "blip")
    store.record_event(30.0, "error", "unhedged-basket", "S-OH")
    assert [e[2] for e in store.events_since(15.0, "error")] == ["unhedged-basket"]
    assert [e[2] for e in store.events_since(0.0)] == ["crash", "cycle-error", "unhedged-basket"]


def test_equity_rows_bracket_a_stage():
    store = Store(":memory:")
    for ts, eq in ((100.0, 99_000.0), (400.0, 99_500.0), (700.0, 100_200.0)):
        store.record_equity(ts, "live", eq, 0.0)
    store.record_equity(50.0, "paper", 1.0, 0.0)
    assert store.first_equity("live")[2] == 99_000.0
    assert store.equity_since("live", 300.0)[2] == 99_500.0
    assert store.equity_since("live", 800.0) is None and store.first_equity("none") is None


def test_sync_cash_takes_the_exchange_balance_and_reports_the_drift(tmp_path):
    store = Store(tmp_path / "db.sqlite")
    led = Ledger(store, "live", 99_500.0)
    led.apply(buy(100, 0.40))
    assert led.sync_cash(99_455.5) == pytest.approx(-4.5)
    assert led.cash == 99_455.5 and Ledger(Store(tmp_path / "db.sqlite"), "live", 0.0).cash == 99_455.5


def test_mark_half_taken_persists(tmp_path):
    store = Store(tmp_path / "db.sqlite")
    led = Ledger(store, "live", 1000.0)
    led.apply(buy(100, 0.40))
    key = ("conv", "S-TX", "1", "yes")
    led.mark_half_taken(key)
    led.mark_half_taken(("conv", "S-TX", "9", "yes"))  # nothing held there: no-op
    assert Ledger(Store(tmp_path / "db.sqlite"), "live", 0.0).holdings[key].half_taken is True


def test_net_per_exchange_is_yes_minus_no():
    led = Ledger(Store(":memory:"), "live", 10_000.0)
    led.apply(buy(100, 0.40, side="yes", ex="1"))
    led.apply(buy(30, 0.50, side="no", ex="2", strategy="arb", race="S-OH"))
    led.apply(buy(30, 0.45, side="no", ex="3", strategy="arb", race="S-OH"))
    assert led.net_by_exchange() == {"1": 100, "2": -30, "3": -30}


def test_pause_and_stop_survive_a_restart_until_resumed(tmp_path):
    store = Store(tmp_path / "db.sqlite")
    c = Control(store)
    assert not c.paused and not c.stopped
    handle_command("/stop", c, str)
    again = Control(Store(tmp_path / "db.sqlite"))
    assert again.paused and again.stopped
    assert again.take_cancel() is False  # a cancel request is for the process that got it
    handle_command("/resume", again, str)
    assert not Control(Store(tmp_path / "db.sqlite")).paused


def test_control_without_a_store_still_works():
    c = Control()
    c.paused = True
    assert c.paused and not c.stopped
