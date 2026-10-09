import json
import logging

import httpx
import pytest
import respx

from sigbot.refs import kalshi, polymarket
from sigbot.refs.defirate import SENATE_CSV, senate_dem_chances
from sigbot.refs.kalshi import BASE as KBASE, KalshiClient
from sigbot.refs.polymarket import CLOB, GAMMA, PolyClient


@respx.mock
def test_kalshi_quotes_parse_dollar_strings():
    respx.get(f"{KBASE}/markets").mock(return_value=httpx.Response(200, json={"markets": [
        {"ticker": "SENATETX-26-D", "yes_bid_dollars": "0.6200", "yes_ask_dollars": "0.6300",
         "open_interest_fp": "6107922.10"},
        {"ticker": "HOUSEXX1-26-R", "yes_bid_dollars": "0.0000", "yes_ask_dollars": "1.0000", "open_interest_fp": None},
    ]}))
    k = KalshiClient(http=httpx.Client(base_url=KBASE), clock=lambda: 1000.0, sleep=lambda s: None)
    q = k.quotes(["SENATETX-26-D", "HOUSEXX1-26-R"])
    assert q["SENATETX-26-D"].bid == 0.62 and q["SENATETX-26-D"].ask == 0.63
    assert q["SENATETX-26-D"].mid == pytest.approx(0.625) and q["SENATETX-26-D"].depth > 6e6
    assert q["HOUSEXX1-26-R"].bid is None and q["HOUSEXX1-26-R"].ask is None and q["HOUSEXX1-26-R"].depth == 0


@respx.mock
def test_poly_quotes_take_best_levels():
    respx.post(f"{CLOB}/books").mock(return_value=httpx.Response(200, json=[{
        "asset_id": "tok1", "bids": [{"price": "0.61", "size": "100"}, {"price": "0.62", "size": "50"}],
        "asks": [{"price": "0.64", "size": "10"}, {"price": "0.63", "size": "70"}]}]))
    p = PolyClient(gamma=httpx.Client(base_url=GAMMA), clob=httpx.Client(base_url=CLOB), clock=lambda: 5.0)
    q = p.quotes(["tok1"])["tok1"]
    assert (q.bid, q.ask, q.depth, q.fetched_at) == (0.62, 0.63, 120.0, 5.0)


@respx.mock
def test_defirate_senate():
    respx.get(SENATE_CSV).mock(return_value=httpx.Response(200, text=(
        "state,matchup,contract_question,no_side_means,dem_chance_midpoint,dem_bid,dem_ask\n"
        "Texas,,Will a Democrat win?,Republican wins,0.625,0.62,0.63\n"
        "Atlantis,,x,y,0.5,0.4,0.6\n")))
    assert senate_dem_chances(httpx.Client()) == {"S-TX": 0.625}


def kalshi_reply(request):
    ticker = request.url.params["tickers"]
    if ticker.startswith("BAD"):
        return httpx.Response(400, json={"error": "no"})
    return httpx.Response(200, json={"markets": [
        {"ticker": ticker, "yes_bid_dollars": "0.6200", "yes_ask_dollars": "0.6300", "open_interest_fp": "100"},
        {"ticker": "JUNK-" + ticker, "yes_bid_dollars": "not a price", "yes_ask_dollars": "0.6300"}]})


@respx.mock
def test_kalshi_skips_a_malformed_record_and_a_failed_chunk(monkeypatch, caplog):
    monkeypatch.setattr(kalshi, "CHUNK", 1)
    respx.get(f"{KBASE}/markets").mock(side_effect=kalshi_reply)
    k = KalshiClient(http=httpx.Client(base_url=KBASE), clock=lambda: 1000.0, sleep=lambda s: None)
    with caplog.at_level(logging.WARNING):
        q = k.quotes(["OK-D", "BAD-R"])
    assert set(q) == {"OK-D"} and q["OK-D"].bid == 0.62
    assert "BAD-R" in caplog.text and "JUNK-OK-D" in caplog.text


@respx.mock
def test_kalshi_raises_only_when_every_chunk_failed(monkeypatch):
    monkeypatch.setattr(kalshi, "CHUNK", 1)
    respx.get(f"{KBASE}/markets").mock(side_effect=kalshi_reply)
    k = KalshiClient(http=httpx.Client(base_url=KBASE), clock=lambda: 1000.0, sleep=lambda s: None)
    with pytest.raises(httpx.HTTPStatusError):
        k.quotes(["BAD-D", "BAD-R"])
    assert k.quotes([]) == {}  # no chunk at all is not a failure


def poly_reply(request):
    token = json.loads(request.content)[0]["token_id"]
    if token.startswith("bad"):
        return httpx.Response(500, text="oops")
    return httpx.Response(200, json=[
        {"asset_id": token, "bids": [{"price": "0.61", "size": "100"}], "asks": [{"price": "0.63", "size": "70"}]},
        {"asset_id": "junk-" + token, "bids": [{"price": "0.61"}], "asks": []}])


@respx.mock
def test_poly_skips_a_malformed_record_and_a_failed_chunk(monkeypatch, caplog):
    monkeypatch.setattr(polymarket, "CHUNK", 1)
    respx.post(f"{CLOB}/books").mock(side_effect=poly_reply)
    p = PolyClient(gamma=httpx.Client(base_url=GAMMA), clob=httpx.Client(base_url=CLOB), clock=lambda: 5.0)
    with caplog.at_level(logging.WARNING):
        q = p.quotes(["tok1", "bad2"])
    assert set(q) == {"tok1"} and (q["tok1"].bid, q["tok1"].ask) == (0.61, 0.63)
    assert "bad2" in caplog.text and "junk-tok1" in caplog.text


@respx.mock
def test_poly_raises_only_when_every_chunk_failed(monkeypatch):
    monkeypatch.setattr(polymarket, "CHUNK", 1)
    respx.post(f"{CLOB}/books").mock(side_effect=poly_reply)
    p = PolyClient(gamma=httpx.Client(base_url=GAMMA), clob=httpx.Client(base_url=CLOB), clock=lambda: 5.0)
    with pytest.raises(httpx.HTTPStatusError):
        p.quotes(["bad1", "bad2"])
    assert p.quotes([]) == {}
