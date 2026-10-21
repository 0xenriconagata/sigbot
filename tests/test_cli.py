from dataclasses import replace

import httpx
import pytest
import respx

from sigbot import cli
from sigbot.config import ConfigError, load_settings
from sigbot.feed.store import FeedStore
from sigbot.ledger import Ledger
from sigbot.ledger_types import Fill
from sigbot.refs.defirate import SENATE_CSV
from sigbot.sig.api import SigApi
from sigbot.sig.client import SigClient, SigError
from sigbot.store import Store

BASE = "https://api.test/api/v1"


def cfg(tmp_path, **kw):
    return replace(load_settings({"SIG_API_KEY": "k", "TOURNAMENT_SLUG": "midterms"}),
                   db_path=tmp_path / "db.sqlite", mapping_path=tmp_path / "mapping.csv", **kw)


def test_report(tmp_path, capsys):
    c = cfg(tmp_path)
    led = Ledger(Store(c.db_path), "paper", c.paper_start_cash)
    led.apply(Fill(1, "paper", "conv", "S-TX", "d", "yes", "buy", 1000, 0.58, "conv-entry"))
    led.apply(Fill(2, "paper", "conv", "S-TX", "d", "yes", "sell", 500, 0.60, "conv-half"))
    assert cli.cmd_report(c) == 0
    out = capsys.readouterr().out
    assert "conv +10" in out and "conv-entry 1" in out and "(half taken)" in out


@respx.mock
def test_check(tmp_path, capsys):
    respx.get(f"{BASE}/tournaments/midterms").mock(return_value=httpx.Response(200, json={
        "id": "t-1", "slug": "midterms", "name": "Midterms", "status": "active", "endDate": "2026-11-04T17:00:00Z",
        "myBalance": 100000, "marketCount": 3}))
    respx.get(f"{BASE}/tournaments/midterms/markets").mock(return_value=httpx.Response(200, json={
        "data": [{"id": "1", "title": "Will the Democratic Party win the Texas Senate?", "status": "open",
                  "exchanges": [{"id": "11"}]},
                 {"id": "2", "title": "Will the Republican Party win the Texas Senate?", "status": "open",
                  "exchanges": [{"id": "12"}]},
                 {"id": "3", "title": "Will turnout beat 2022?", "status": "open", "exchanges": [{"id": "13"}]}],
        "pagination": {"hasMore": False, "nextCursor": None}}))
    api = SigApi(SigClient("k", BASE, http=httpx.Client(base_url=BASE), sleep=lambda s: None), "midterms")
    assert cli.cmd_check(cfg(tmp_path), api) == 0
    out = capsys.readouterr().out
    assert "Races: 1 (1 senate), 2 party markets" in out and "Will turnout beat 2022?" in out


TOURNAMENT = {"id": "t-1", "slug": "midterms", "name": "Midterms", "status": "active", "endDate": None,
              "myBalance": 100000, "marketCount": 4}
TX = [{"id": "1", "title": "Will the Democratic Party win the Texas Senate?", "status": "open",
       "exchanges": [{"id": "11"}]},
      {"id": "2", "title": "Will the Republican Party win the Texas Senate?", "status": "open",
       "exchanges": [{"id": "12"}]}]
SETTLED = [{"id": "3", "title": "Will the Democratic Party win the Ohio Senate?", "status": "settled",
            "settledWith": "NO", "exchanges": [{"id": "13"}]},
           {"id": "4", "title": "Will the Republican Party win the Ohio Senate?", "status": "settled",
            "settledWith": "YES", "exchanges": [{"id": "14"}]}]


def page(markets):
    return httpx.Response(200, json={"data": markets, "pagination": {"hasMore": False, "nextCursor": None}})


@respx.mock
def test_check_shows_settlement_values_a_book_and_the_smart_score(tmp_path, capsys):
    respx.get(f"{BASE}/tournaments/midterms").mock(return_value=httpx.Response(200, json=TOURNAMENT))
    respx.get(f"{BASE}/tournaments/midterms/markets", params={"status": "any"}).mock(return_value=page(TX + SETTLED))
    respx.get(f"{BASE}/tournaments/midterms/markets").mock(return_value=page(TX))
    respx.get(f"{BASE}/exchanges/11/orderbook").mock(return_value=httpx.Response(200, json={
        "exchangeId": "11", "bids": [{"price": 0.62, "quantity": 100}], "asks": [{"price": 0.63, "quantity": 50}]}))
    respx.get(f"{BASE}/tournaments/midterms/me/smart-score").mock(return_value=httpx.Response(200, json=[
        {"marketType": "global", "smartScoreDecayed": 61.5, "rank": 7}]))
    api = SigApi(SigClient("k", BASE, http=httpx.Client(base_url=BASE), sleep=lambda s: None), "midterms")
    assert cli.cmd_check(cfg(tmp_path), api) == 0
    out = capsys.readouterr().out
    assert "All markets: 2 open, 2 settled | settled with: NO, YES" in out
    assert "best bid 0.620 x 100, best ask 0.630 x 50" in out
    assert "Smart Score: " in out and "61.5" in out


@respx.mock
def test_check_keeps_going_when_one_of_its_reads_fails(tmp_path, capsys):
    respx.get(f"{BASE}/tournaments/midterms").mock(return_value=httpx.Response(200, json=TOURNAMENT))
    respx.get(f"{BASE}/tournaments/midterms/markets", params={"status": "any"}).mock(
        return_value=httpx.Response(400, json={"error": {"code": "BAD_STATUS", "message": "unknown status"}}))
    respx.get(f"{BASE}/tournaments/midterms/markets").mock(return_value=page(TX))
    respx.get(f"{BASE}/exchanges/11/orderbook").mock(return_value=httpx.Response(404, json={}))
    respx.get(f"{BASE}/tournaments/midterms/me/smart-score").mock(return_value=httpx.Response(200, json=[]))
    api = SigApi(SigClient("k", BASE, http=httpx.Client(base_url=BASE), sleep=lambda s: None), "midterms")
    assert cli.cmd_check(cfg(tmp_path), api) == 0
    out = capsys.readouterr().out
    assert "BAD_STATUS" in out and "HTTP_404" in out and "Smart Score: no snapshot yet" in out


def test_report_prints_contested_share(tmp_path, capsys):
    c = cfg(tmp_path)
    store = Store(c.db_path)
    store.record_paper_check(1.0, "d", "yes", "buy", 0.57, True, 0.5)
    store.record_paper_check(2.0, "d", "yes", "buy", 0.57, False, 1.5)
    assert cli.cmd_report(c) == 0
    assert "Contested fills: 1 of 2 (50%)" in capsys.readouterr().out


GATE_LINE = "Uncontested simulated P&L of {} (open positions at the bid; what the live10 gate counts): {}"


def fills_and_checks(store, rows):
    """rows: (fill, contested or None when the fill was never checked)."""
    led = Ledger(store, "paper", 100_000.0)
    for f, contested in rows:
        led.apply(f)
        if contested is not None:
            store.record_paper_check(f.ts + 15, f.exchange_id, f.side, f.action, f.price, contested, f.ts)


def conv_fill(ts, race, ex, action, qty, price):
    reason = "conv-entry" if action == "buy" else "conv-exit"
    return Fill(ts, "paper", "conv", race, ex, "yes", action, qty, price, reason)


def test_report_splits_round_trips_into_uncontested_and_contested(tmp_path, capsys):
    c = cfg(tmp_path, strategies="arb,fav,conv")  # the gate's line counts the strategies STRATEGIES lists
    store = Store(c.db_path)
    fills_and_checks(store, [
        (conv_fill(1, "S-TX", "d", "buy", 1000, 0.58), False),
        (conv_fill(2, "S-TX", "d", "sell", 1000, 0.60), False),  # +20, clean
        (conv_fill(3, "S-OH", "o", "buy", 100, 0.50), True),
        (conv_fill(4, "S-OH", "o", "sell", 100, 0.55), False),  # +5, but bought on a contested fill
        (conv_fill(5, "S-PA", "p", "buy", 100, 0.40), None),
        (conv_fill(6, "S-PA", "p", "sell", 100, 0.45), True),  # +5, the sale itself contested
        (conv_fill(7, "S-OH", "o", "buy", 100, 0.50), False),  # re-opened: the old contested buy no longer counts
        (conv_fill(8, "S-OH", "o", "sell", 100, 0.52), None),  # +2, clean
    ])
    store.record_paper_check(30, "zz", "yes", "sell", 0.60, True, 2)  # same fill time, another exchange: no match
    assert cli.cmd_report(c) == 0
    out = capsys.readouterr().out
    assert "Realized round trips: uncontested +22, contested +10" in out
    assert "Contested fills: 3 of 7 (43%)" in out
    assert "a fill is contested when its average price is no longer at the top of the book one cycle later" in out
    assert out.strip().splitlines()[-1] == GATE_LINE.format("arb, conv, fav", "+22")


def test_report_counts_the_profit_locked_in_held_baskets(tmp_path, capsys):
    c = cfg(tmp_path)
    store = Store(c.db_path)
    arb = lambda ts, race, ex, qty, price: Fill(ts, "paper", "arb", race, ex, "no", "buy", qty, price, "arb-entry")
    fills_and_checks(store, [
        (arb(1, "S-OH", "od", 500, 0.47), False), (arb(1, "S-OH", "or", 500, 0.50), False),  # 500 x 1 - 485
        (arb(2, "S-TX", "d", 100, 0.45), True), (arb(2, "S-TX", "r", 100, 0.52), False),  # 100 x 1 - 97
        (arb(3, "S-TX", "d", 50, 0.45), None),  # an uneven extra on one leg: its cost counts, it adds no set
    ])
    assert cli.cmd_report(c) == 0
    out = capsys.readouterr().out
    assert "Locked basket profit: uncontested +15, contested -20" in out
    assert "S-OH: 500 sets, +15 locked" in out and "S-TX: 100 sets, -20 locked (contested)" in out
    assert out.strip().splitlines()[-1] == GATE_LINE.format("arb, fav", "+15")


def test_report_says_when_no_fill_was_checked_yet(tmp_path, capsys):
    c = cfg(tmp_path, strategies="arb,fav,conv")
    store = Store(c.db_path)
    fills_and_checks(store, [(conv_fill(1, "S-TX", "d", "buy", 100, 0.58), None)])
    assert cli.cmd_report(c) == 0
    out = capsys.readouterr().out
    assert "Contested fills: none checked yet" in out and "Locked basket profit: no baskets held" in out
    assert out.strip().splitlines()[-1] == GATE_LINE.format("arb, conv, fav", "+0")


def test_a_bad_mapping_row_is_a_config_error_not_a_crash(tmp_path):
    c = cfg(tmp_path)
    c.mapping_path.write_text("race,party,kalshi,poly,status,note\nS-TX,D,KXSENATETX-26-D,,manaul,\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="manaul"):
        cli.cmd_analyze(c)  # raises before any network call


def test_run_and_map_reject_a_bad_mapping_before_any_network_call(tmp_path):
    c = cfg(tmp_path)
    c.mapping_path.write_text("race,party,kalshi,poly,status,note\nS-TX,D,KXSENATETX-26-D,,manaul,\n", encoding="utf-8")
    with respx.mock:  # nothing is mocked: any request would raise instead of the ConfigError
        for command in (cli.cmd_run, cli.cmd_map):
            with pytest.raises(ConfigError, match="manaul"):
                command(c)


def test_an_api_error_is_one_line_and_exit_1_without_the_key(tmp_path, monkeypatch, capsys):
    c = cfg(tmp_path, sig_api_key="SUPERSECRETKEY", sig_base_url=BASE)
    monkeypatch.setattr(cli, "load_settings", lambda: c)  # never reads a .env
    with respx.mock:
        respx.get(f"{BASE}/tournaments/midterms").mock(return_value=httpx.Response(403, json={
            "error": {"code": "TERMS_NOT_ACCEPTED", "message": "Accept the current Terms first"}}))
        assert cli.main(["check"]) == 1
    out = capsys.readouterr().out
    assert out.strip() == "API error: 403 TERMS_NOT_ACCEPTED: Accept the current Terms first"
    assert "SUPERSECRETKEY" not in out and "Bearer" not in out


def test_a_network_error_is_one_line_and_exit_1(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(cli, "load_settings", lambda: cfg(tmp_path))  # no mapping.csv: only DeFi Rate is read
    with respx.mock:
        respx.get(SENATE_CSV).mock(return_value=httpx.Response(503, text="down"))
        assert cli.main(["verify-map"]) == 1
    out = capsys.readouterr().out.strip()
    assert out.startswith("Network error: HTTPStatusError: ") and "503" in out and "\n" not in out


def test_feed_report_without_recordings(tmp_path, capsys):
    c = cfg(tmp_path, feed_db_path=tmp_path / "feed.db")
    assert cli.cmd_feed_report(c) == 0 and "No feed recorded yet" in capsys.readouterr().out
    assert not (tmp_path / "feed.db").exists()  # the report never creates the database


def test_feed_report_reads_the_recordings(tmp_path, capsys):
    c = cfg(tmp_path, feed_db_path=tmp_path / "feed.db")
    st = FeedStore(c.feed_db_path)
    st.db.execute("INSERT INTO feed_minutes VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                  (1.8e9, 60.0, 5, 10, 10, 1, 1, 0, 0, 0, 0))
    st.db.commit()
    assert cli.cmd_feed_report(c) == 0
    assert "Ready for election night: NOT YET" in capsys.readouterr().out


def test_feed_runs_on_its_own_budget_and_stops_for_a_key_problem(tmp_path, monkeypatch, capsys):
    seen = {}

    class FakeFeed:
        def __init__(self, cfg, api, state, store, **kw):
            seen["api"] = api

        def run(self, stop):
            raise SigError(401, "API_KEY_REVOKED", "revoked")

    monkeypatch.setattr(cli, "FeedClient", FakeFeed)
    monkeypatch.setattr(cli, "setup_logging", lambda path: None)
    c = cfg(tmp_path, feed_db_path=tmp_path / "feed.db")
    assert cli.cmd_feed(c) == 2  # the owner must act: systemd does not restart it
    assert "API_KEY_REVOKED" in capsys.readouterr().out
    client = seen["api"].client
    assert round(client.reads.rate * 60) == c.feed_read_budget == 10 and round(client.writes.rate * 60) == 2


def test_feed_does_not_start_with_budgets_that_do_not_fit(tmp_path, monkeypatch):
    def started(*args, **kw):
        raise AssertionError("the feed started")  # and would have gone to the network

    monkeypatch.setattr(cli, "setup_logging", lambda path: None)
    monkeypatch.setattr(cli, "FeedClient", started)
    with pytest.raises(ConfigError, match="FEED_READ_BUDGET"):  # main() turns it into exit 2
        cli.cmd_feed(cfg(tmp_path, read_budget=90, feed_db_path=tmp_path / "feed.db"))
    assert not (tmp_path / "feed.db").exists()


def test_dash_does_not_start_with_a_bad_port(tmp_path, monkeypatch):
    def listened(*args, **kw):
        raise AssertionError("the dashboard listened")

    monkeypatch.setattr(cli.dash_server, "make_server", listened)
    with pytest.raises(ConfigError, match="DASH_PORT"):  # main() turns it into exit 2
        cli.cmd_dash(cfg(tmp_path, dash_port=80))


def test_dash_says_when_its_port_is_taken(tmp_path, monkeypatch, capsys):
    def taken(*args, **kw):
        raise OSError(98, "Address already in use")

    monkeypatch.setattr(cli.dash_server, "make_server", taken)
    assert cli.cmd_dash(cfg(tmp_path)) == 1
    assert "could not listen on 127.0.0.1:8080" in capsys.readouterr().out


def test_report_shows_the_favourites_and_what_they_should_pay(tmp_path, capsys):
    c = cfg(tmp_path)
    led = Ledger(Store(c.db_path), "paper", c.paper_start_cash)
    led.apply(Fill(1, "paper", "fav", "S-TX", "d", "yes", "buy", 1000, 0.91, "fav-entry", None, 0.955))
    led.apply(Fill(2, "paper", "fav", "G-NY", "n", "no", "buy", 500, 0.90, "fav-entry", None, 0.94))
    assert cli.cmd_report(c) == 0
    out = capsys.readouterr().out
    assert "Favourites held to settlement: 2 races, cost 1,360, expected at settlement +65" in out
