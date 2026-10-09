from dataclasses import replace

import httpx
import pytest
import respx

from sigbot import cli
from sigbot.config import ConfigError, load_settings
from sigbot.ledger import Ledger
from sigbot.ledger_types import Fill
from sigbot.sig.api import SigApi
from sigbot.sig.client import SigClient
from sigbot.store import Store

BASE = "https://api.test/api/v1"


def cfg(tmp_path, **kw):
    return replace(load_settings({"SIG_API_KEY": "k", "TOURNAMENT_SLUG": "midterms"}),
                   db_path=tmp_path / "db.sqlite", mapping_path=tmp_path / "mapping.csv", **kw)


def test_run_refuses_live(tmp_path, capsys):
    assert cli.cmd_run(cfg(tmp_path, stage="live10")) == 2
    assert "not built yet" in capsys.readouterr().out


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


def test_report_prints_contested_share(tmp_path, capsys):
    c = cfg(tmp_path)
    store = Store(c.db_path)
    store.record_paper_check(1.0, "d", "yes", "buy", 0.57, True)
    store.record_paper_check(2.0, "d", "yes", "buy", 0.57, False)
    assert cli.cmd_report(c) == 0
    assert "Contested fills: 1 of 2 (50%)" in capsys.readouterr().out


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
