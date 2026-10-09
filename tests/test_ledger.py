import pytest

from sigbot.fair import FairValue
from sigbot.ledger import Ledger
from sigbot.ledger_types import Fill, direction
from sigbot.refs.models import RefQuote
from sigbot.sig.models import Quote
from sigbot.store import Store


def fill(action, qty, price, strategy="conv", race="S-TX", ex="1", side="yes", ts=1.0):
    return Fill(ts, "paper", strategy, race, ex, side, action, qty, price, "test")


def test_buy_sell_realizes_and_persists(tmp_path):
    store = Store(tmp_path / "db.sqlite")
    led = Ledger(store, "paper", 1000.0)
    assert led.apply(fill("buy", 100, 0.40)) == 0.0
    assert led.cash == pytest.approx(960.0)
    assert led.owner("S-TX") == "conv" and led.cost("S-TX") == pytest.approx(40.0)
    assert led.apply(fill("sell", 50, 0.50)) == pytest.approx(5.0)
    h = led.of("conv")[0]
    assert h.qty == 50 and h.avg == pytest.approx(0.40)

    again = Ledger(Store(tmp_path / "db.sqlite"), "paper", 1000.0)  # restart: state comes back
    assert again.cash == pytest.approx(985.0)
    assert again.of("conv")[0].qty == 50
    assert len(store.fills("paper")) == 2


def test_selling_everything_removes_holding():
    led = Ledger(Store(":memory:"), "paper", 1000.0)
    led.apply(fill("buy", 10, 0.5))
    led.apply(fill("sell", 10, 0.6))
    assert led.holdings == {} and led.owner("S-TX") is None


def test_cannot_oversell():
    led = Ledger(Store(":memory:"), "paper", 1000.0)
    with pytest.raises(ValueError):
        led.apply(fill("sell", 1, 0.5))


def test_direction_and_net():
    assert direction("D", "yes") == 1 and direction("R", "no") == 1
    assert direction("R", "yes") == -1 and direction("D", "no") == -1 and direction("I", "yes") == 0
    led = Ledger(Store(":memory:"), "paper", 10_000.0)
    led.apply(fill("buy", 100, 0.5, ex="d", side="yes"))  # +50 on D
    led.apply(fill("buy", 100, 0.3, ex="r", side="yes", race="S-OH"))  # −30
    led.apply(fill("buy", 100, 0.9, ex="x", side="no", strategy="arb", race="S-GA"))  # hedged basket: ignored
    assert led.net_direction({"d": "D", "r": "R", "x": "R"}) == pytest.approx(20.0)


def test_value_uses_exit_prices():
    led = Ledger(Store(":memory:"), "paper", 1000.0)
    led.apply(fill("buy", 100, 0.40, ex="1", side="yes"))
    led.apply(fill("buy", 100, 0.50, ex="2", side="no", race="S-OH"))
    quotes = {"1": Quote("1", "m", 0.45, 0.47, None), "2": Quote("2", "m", 0.40, 0.44, None)}
    assert led.value(quotes) == pytest.approx(100 * 0.45 + 100 * 0.56)
    assert led.value({}) == pytest.approx(40 + 50)


def test_store_history_dedupes(tmp_path):
    store = Store(tmp_path / "h.sqlite")
    q = Quote("1", "m", 0.4, 0.5, None)
    store.record_sig_quotes(1.0, [q])
    store.record_sig_quotes(2.0, [q])
    store.record_sig_quotes(3.0, [Quote("1", "m", 0.41, 0.5, None)])
    assert store.db.execute("SELECT COUNT(*) FROM sig_quotes").fetchone()[0] == 2
    store.record_ref_quotes([RefQuote("kalshi", "K", 0.6, 0.61, 10, 1.0), RefQuote("kalshi", "K", 0.6, 0.61, 10, 2.0)])
    assert store.db.execute("SELECT COUNT(*) FROM ref_quotes").fetchone()[0] == 1
    store.record_fair(5.0, [FairValue("S-TX", {"D": 0.6, "R": 0.4}, 0.01, ("kalshi",), 5.0, 0.0)])
    assert store.db.execute("SELECT COUNT(*) FROM fair_values").fetchone()[0] == 2
    store.record_equity(6.0, "paper", 900.0, 150.0)
    assert store.latest_equity("paper") == (6.0, 900.0, 1050.0)


def test_mid_marking_for_the_loss_stop():
    led = Ledger(Store(":memory:"), "paper", 1000.0)
    led.apply(fill("buy", 100, 0.50, ex="1", side="yes"))
    tight = {"1": Quote("1", "m", 0.48, 0.52, None)}
    assert led.value(tight) == pytest.approx(48.0) and led.value(tight, "mid") == pytest.approx(50.0)
    wide = {"1": Quote("1", "m", 0.30, 0.90, None)}  # says nothing about value: cost
    assert led.value(wide, "mid") == pytest.approx(50.0) and led.value(wide) == pytest.approx(30.0)


def test_half_taken_only_on_a_complete_half():
    led = Ledger(Store(":memory:"), "paper", 1000.0)
    led.apply(fill("buy", 1000, 0.50))
    led.apply(Fill(2, "paper", "conv", "S-TX", "1", "yes", "sell", 5, 0.55, "conv-half"))  # a 5-share "half"
    assert led.of("conv")[0].half_taken is False
    led.apply(Fill(3, "paper", "conv", "S-TX", "1", "yes", "sell", 497, 0.55, "conv-half"))  # 995 // 2
    assert led.of("conv")[0].half_taken is True


def test_fair_entry_is_averaged_over_buys():
    led = Ledger(Store(":memory:"), "paper", 1000.0)
    led.apply(Fill(1, "paper", "conv", "S-TX", "1", "yes", "buy", 100, 0.50, "conv-entry", fair=0.60))
    led.apply(Fill(2, "paper", "conv", "S-TX", "1", "yes", "buy", 300, 0.52, "conv-entry", fair=0.64))
    assert led.of("conv")[0].fair_entry == pytest.approx(0.63)
    led.apply(Fill(3, "paper", "conv", "S-TX", "1", "yes", "buy", 100, 0.52, "conv-entry"))  # no fair given
    assert led.of("conv")[0].fair_entry == pytest.approx(0.63)


def test_settle_pays_and_removes_the_holding(tmp_path):
    led = Ledger(Store(tmp_path / "s.sqlite"), "paper", 1000.0)
    led.apply(fill("buy", 100, 0.40, ex="1", side="no"))
    h = led.of("conv")[0]
    assert led.settle(h, 1.0, 5.0, "NO") == pytest.approx(60.0)
    assert led.holdings == {} and led.cash == pytest.approx(1000 - 40 + 100)
    assert led.store.fills("paper")[-1].reason == "settled-no"
