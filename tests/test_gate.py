from dataclasses import replace
from datetime import datetime, timezone

import pytest

from sigbot import cli, gate
from sigbot.config import ConfigError, load_settings
from sigbot.ledger import Ledger
from sigbot.ledger_types import Fill
from sigbot.sig.client import SigError
from sigbot.sig.models import Quote
from sigbot.store import Store

DAY = 86_400.0
T0 = datetime(2026, 10, 12, tzinfo=timezone.utc).timestamp()


def cfg(tmp_path, **kw):
    return replace(load_settings({"SIG_API_KEY": "k", "TOURNAMENT_SLUG": "midterms"}),
                   db_path=tmp_path / "db.sqlite", mapping_path=tmp_path / "mapping.csv", **kw)


def practise(store, days, profit=True):
    """Practice heartbeats over `days`, and one round trip that made (or lost) money."""
    store.record_equity(T0, "paper", 100_000.0, 0.0)
    store.record_equity(T0 + days * DAY, "paper", 100_000.0, 0.0)
    led = Ledger(store, "paper", 100_000.0)
    led.apply(Fill(T0 + 60, "paper", "fav", "S-TX", "d", "yes", "buy", 1000, 0.58, "fav-entry"))
    led.apply(Fill(T0 + 120, "paper", "fav", "S-TX", "d", "yes", "sell", 1000, 0.62 if profit else 0.55,
                   "fav-exit"))


def live(store, stage, began, pnl=0.0):
    """`stage` entered at `began`, and one live round trip that made `pnl`."""
    store.set_kv(f"stage:entered:{stage}", repr(began))
    if pnl:
        led = Ledger(store, "live", 99_500.0)
        led.apply(Fill(began + 60, "live", "conv", "S-TX", "d", "yes", "buy", 1000, 0.50, "conv-entry"))
        led.apply(Fill(began + 120, "live", "conv", "S-TX", "d", "yes", "sell", 1000, 0.50 + pnl / 1000, "conv-exit"))


def test_live10_opens_after_two_days_of_profitable_clean_practice(tmp_path):
    c, store = cfg(tmp_path), Store(tmp_path / "db.sqlite")
    practise(store, 1.5)
    g = gate.check("live10", store, c, T0 + 1.5 * DAY)
    assert not g.ok and "1.5 days of practice" in g.text()
    g = gate.check("live10", store, c, T0 + 2.1 * DAY)
    assert g.ok and "uncontested simulated P&L +40" in g.text()


def test_live10_stays_closed_after_a_practice_loss_or_an_error(tmp_path):
    c, store = cfg(tmp_path), Store(tmp_path / "db.sqlite")
    practise(store, 3, profit=False)
    assert not gate.check("live10", store, c, T0 + 3 * DAY).ok
    c2, store2 = cfg(tmp_path / "b"), Store(tmp_path / "b" / "db.sqlite")
    practise(store2, 3)
    store2.record_event(T0 + DAY, "warning", "cycle-error", "503")  # warnings do not close a gate
    assert gate.check("live10", store2, c2, T0 + 3 * DAY).ok
    store2.record_event(T0 + DAY, "error", "crash", "RuntimeError: bug")
    g = gate.check("live10", store2, c2, T0 + 3 * DAY)
    assert [ok for ok, _ in g.checks] == [True, True, False] and "1: crash" in g.text()


def test_live40_needs_three_clean_profitable_live10_days_and_the_gap_study(tmp_path):
    c, store = cfg(tmp_path), Store(tmp_path / "db.sqlite")
    assert "live10 has never run" in gate.check("live40", store, c, T0).text()
    live(store, "live10", T0, pnl=300.0)
    now = T0 + 3.2 * DAY
    assert not gate.check("live40", store, c, now).ok  # no closed gap episodes: the study says nothing yet
    assert not gate.check("live40", store, c, now, lambda: 0.3).ok
    g = gate.check("live40", store, c, now, lambda: 0.65)
    assert g.ok and "+300" in g.text() and "65%" in g.text()
    store.record_event(T0 + DAY, "error", "unhedged-basket", "S-OH")
    assert not gate.check("live40", store, c, now, lambda: 0.65).ok


def test_live40_stays_closed_while_live_pnl_is_negative(tmp_path):
    c, store = cfg(tmp_path), Store(tmp_path / "db.sqlite")
    live(store, "live10", T0, pnl=-100.0)
    assert not gate.check("live40", store, c, T0 + 4 * DAY, lambda: 0.9).ok


def test_live80_waits_for_election_week(tmp_path):
    c, store = cfg(tmp_path), Store(tmp_path / "db.sqlite")
    live(store, "live40", T0 + 6 * DAY, pnl=1_100.0)
    assert not gate.check("live80", store, c, T0 + 9.5 * DAY).ok  # Oct 21: not yet
    assert gate.check("live80", store, c, datetime(2026, 11, 1, 1, tzinfo=timezone.utc).timestamp()).ok


def test_run_refuses_a_live_stage_whose_gate_is_closed_before_any_network_call(tmp_path, capsys):
    assert cli.cmd_run(cfg(tmp_path, stage="live10")) == 2
    out = capsys.readouterr().out
    assert "Gate for live10: CLOSED" in out and "FORCE_STAGE=live10" in out


def test_a_stage_entered_once_is_not_asked_again(tmp_path, capsys):
    store = Store(tmp_path / "db.sqlite")
    assert cli.open_stage(cfg(tmp_path, stage="live10", force_stage="live10"), store, {}, None) is True
    gate.enter(store, "live10", T0)
    capsys.readouterr()
    assert cli.open_stage(cfg(tmp_path, stage="live10"), store, {}, None) is True  # entered: never asked again
    assert capsys.readouterr().out == ""


def test_paper_needs_no_gate(tmp_path):
    assert cli.open_stage(cfg(tmp_path), Store(tmp_path / "db.sqlite"), {}, None) is True


def test_gate_command_shows_the_next_stage(tmp_path, capsys):
    c = cfg(tmp_path)
    practise(Store(c.db_path), 2.5)
    assert cli.cmd_gate(c) == 0
    assert "Gate for live10" in capsys.readouterr().out
    assert cli.cmd_gate(cfg(tmp_path, stage="live80")) == 0
    assert "Gate for live80" in capsys.readouterr().out
    Store(c.db_path).set_kv("stage:entered:live80", "1")
    assert cli.cmd_gate(cfg(tmp_path, stage="live80")) == 0
    assert "last stage" in capsys.readouterr().out


def test_report_adds_live_results(tmp_path, capsys):
    c = cfg(tmp_path)
    store = Store(c.db_path)
    store.record_equity(T0, "live", 99_500.0, 0.0)
    store.record_equity(T0 + DAY, "live", 99_400.0, 250.0)
    led = Ledger(store, "live", 99_500.0)
    led.apply(Fill(T0 + 60, "live", "conv", "S-TX", "d", "yes", "buy", 500, 0.58, "conv-entry", "o1", 0.625))
    led.apply(Fill(T0 + 99, "live", "conv", "S-TX", "d", "yes", "sell", 100, 0.60, "conv-half", "o2"))
    assert cli.cmd_report(c) == 0
    out = capsys.readouterr().out
    assert "Live trading since 2026-10-12 00:00 UTC" in out and "Live equity 99,650 (began at 99,500: +150)" in out
    assert "conv +2" in out and "conv-entry 1" in out and "Error events since live trading began: 0" in out


def test_live80_from_must_be_a_date():
    with pytest.raises(ConfigError):
        load_settings({"SIG_API_KEY": "k", "TOURNAMENT_SLUG": "t", "LIVE80_FROM": "election week"})


def test_an_error_older_than_the_last_three_days_no_longer_closes_the_gate(tmp_path):
    c, store = cfg(tmp_path), Store(tmp_path / "db.sqlite")
    live(store, "live10", T0)
    store.record_event(T0 + 0.5 * DAY, "error", "reconcile-mismatch", "S-TX")
    assert not gate.check("live40", store, c, T0 + 3.2 * DAY, lambda: 0.65).ok
    assert gate.check("live40", store, c, T0 + 3.6 * DAY, lambda: 0.65).ok  # three clean days since


def test_live_pnl_counts_a_held_basket_at_its_locked_profit_not_at_the_bid(tmp_path):
    c, store = cfg(tmp_path), Store(tmp_path / "db.sqlite")
    live(store, "live10", T0)
    store.record_equity(T0 + 300, "live", 99_500.0, 0.0)
    store.record_equity(T0 + 3 * DAY, "live", 99_400.0, 0.0)  # equity marks the basket at the bid (and the owner's)
    led = Ledger(store, "live", 99_500.0)
    for ex, px in (("od", 0.47), ("or", 0.50)):
        led.apply(Fill(T0 + 60, "live", "arb", "S-OH", ex, "no", "buy", 100, px, "arb-entry"))
    g = gate.check("live40", store, c, T0 + 3.2 * DAY, lambda: 0.65)
    assert g.ok and "live P&L +3" in g.text()  # 100 sets pay 100 and cost 97


def test_an_open_fair_value_position_counts_at_its_last_recorded_bid(tmp_path):
    c, store = cfg(tmp_path), Store(tmp_path / "db.sqlite")
    live(store, "live10", T0)
    Ledger(store, "live", 99_500.0).apply(Fill(T0 + 60, "live", "conv", "S-TX", "d", "yes", "buy", 1000, 0.58,
                                               "conv-entry"))
    store.record_sig_quotes(T0 + 3 * DAY, [Quote("d", "m", 0.50, 0.52, None)])
    g = gate.check("live40", store, c, T0 + 3.2 * DAY, lambda: 0.65)
    assert not g.ok and "live P&L -80" in g.text()


def test_force_stage_overrides_only_the_stage_it_names(tmp_path):
    store = Store(tmp_path / "db.sqlite")
    assert cli.open_stage(cfg(tmp_path, stage="live40", force_stage="live10"), store, {}, None) is False
    assert cli.open_stage(cfg(tmp_path, stage="live10", force_stage="live10"), store, {}, None) is True


def test_force_stage_must_name_a_live_stage():
    with pytest.raises(ConfigError):
        load_settings({"SIG_API_KEY": "k", "TOURNAMENT_SLUG": "t", "FORCE_STAGE": "1"})


class FakeLiveApi:
    def __init__(self, cancel_error=None):
        self.cancel_error = cancel_error

    def markets(self, status="open"):
        return []

    def cancel_all(self):
        if self.cancel_error:
            raise self.cancel_error
        return 0

    def balance(self):
        raise RuntimeError("stop here: the scope check passed")


class FakeTelegram:
    sent = []

    def __init__(self, token, chat_id):
        pass

    def send(self, text):
        FakeTelegram.sent.append(text)


def start_live(tmp_path, monkeypatch, api):
    c = cfg(tmp_path, stage="live10", force_stage="live10")
    monkeypatch.setattr(cli, "make_api", lambda cfg: api)
    monkeypatch.setattr(cli, "setup_logging", lambda path: None)
    monkeypatch.setattr(cli, "Telegram", FakeTelegram)
    FakeTelegram.sent = []
    return c


def test_a_live_stage_is_entered_only_once_the_key_may_trade(tmp_path, monkeypatch):
    c = start_live(tmp_path, monkeypatch, FakeLiveApi(SigError(403, "INSUFFICIENT_SCOPES", "trade scope required")))
    assert cli.cmd_run(c) == 2  # the owner must act: systemd does not restart it
    assert gate.entered(Store(c.db_path), "live10") is None and "trade" in FakeTelegram.sent[0]
    c = start_live(tmp_path, monkeypatch, FakeLiveApi())
    with pytest.raises(RuntimeError, match="scope check passed"):
        cli.cmd_run(c)
    assert gate.entered(Store(c.db_path), "live10") is not None


def test_a_passing_auth_failure_at_live_start_is_left_to_the_restart(tmp_path, monkeypatch):
    c = start_live(tmp_path, monkeypatch, FakeLiveApi(SigError(401, "UNAUTHORIZED", "upstream auth failed")))
    with pytest.raises(SigError):  # exit 1: systemd starts it again
        cli.cmd_run(c)


def test_the_live10_gate_leaves_out_strategies_that_are_switched_off(tmp_path):
    c, store = cfg(tmp_path), Store(tmp_path / "db.sqlite")  # STRATEGIES defaults to arb,fav
    practise(store, 3)  # fav +40
    led = Ledger(store, "paper", 100_000.0)
    led.apply(Fill(T0 + 200, "paper", "conv", "S-OH", "od", "yes", "buy", 1000, 0.50, "conv-entry"))
    led.apply(Fill(T0 + 300, "paper", "conv", "S-OH", "od", "yes", "sell", 1000, 0.45, "conv-stop"))  # -50
    assert "uncontested simulated P&L +40" in gate.check("live10", store, c, T0 + 3 * DAY).text()
    on = replace(c, strategies="arb,fav,conv")
    assert "uncontested simulated P&L -10" in gate.check("live10", store, on, T0 + 3 * DAY).text()


def test_an_open_favourite_counts_at_its_last_bid_and_at_cost_without_one(tmp_path):
    c, store = cfg(tmp_path), Store(tmp_path / "db.sqlite")
    practise(store, 3)
    Ledger(store, "paper", 100_000.0).apply(
        Fill(T0 + 200, "paper", "fav", "S-WY", "w", "yes", "buy", 1000, 0.90, "fav-entry", fair=0.95))
    assert "P&L +40" in gate.check("live10", store, c, T0 + 3 * DAY).text()  # no quote yet: at cost
    store.record_sig_quotes(T0 + 400, [Quote("w", "m", 0.88, 0.90, None)])
    assert "P&L +20" in gate.check("live10", store, c, T0 + 3 * DAY).text()  # 1000 x (0.88 - 0.90)


def test_a_contested_favourite_buy_is_left_out_of_the_gate(tmp_path):
    c, store = cfg(tmp_path), Store(tmp_path / "db.sqlite")
    practise(store, 3)
    Ledger(store, "paper", 100_000.0).apply(
        Fill(T0 + 200, "paper", "fav", "S-WY", "w", "yes", "buy", 1000, 0.90, "fav-entry", fair=0.95))
    store.record_sig_quotes(T0 + 400, [Quote("w", "m", 0.80, 0.82, None)])
    store.record_paper_check(T0 + 215, "w", "yes", "buy", 0.90, True, T0 + 200)
    assert "P&L +40" in gate.check("live10", store, c, T0 + 3 * DAY).text()
