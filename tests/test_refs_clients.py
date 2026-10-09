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
        q = k.quotes(["BAD-R", "OK-D"])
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
        return httpx.Response(400, text="unknown token")
    return httpx.Response(200, json=[
        {"asset_id": token, "bids": [{"price": "0.61", "size": "100"}], "asks": [{"price": "0.63", "size": "70"}]},
        {"asset_id": "junk-" + token, "bids": [{"price": "0.61"}], "asks": []}])


@respx.mock
def test_poly_skips_a_malformed_record_and_a_failed_chunk(monkeypatch, caplog):
    monkeypatch.setattr(polymarket, "CHUNK", 1)
    respx.post(f"{CLOB}/books").mock(side_effect=poly_reply)
    p = PolyClient(gamma=httpx.Client(base_url=GAMMA), clob=httpx.Client(base_url=CLOB), clock=lambda: 5.0)
    with caplog.at_level(logging.WARNING):
        q = p.quotes(["bad2", "tok1"])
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


def kalshi_outage(request):
    ticker = request.url.params["tickers"]
    if ticker.startswith("DOWN"):
        return httpx.Response(503, text="unavailable")
    return kalshi_reply(request)


@respx.mock
def test_kalshi_stops_at_an_outage_without_retrying_price_reads(monkeypatch):
    monkeypatch.setattr(kalshi, "CHUNK", 1)
    route = respx.get(f"{KBASE}/markets").mock(side_effect=kalshi_outage)
    sleeps = []
    k = KalshiClient(http=httpx.Client(base_url=KBASE), clock=lambda: 1000.0, sleep=sleeps.append)
    with pytest.raises(httpx.HTTPStatusError):
        k.quotes(["DOWN-1", "DOWN-2", "DOWN-3"])
    assert route.call_count == 1 and sleeps == []  # one request, no back-off: the engine retries the source later


@respx.mock
def test_kalshi_keeps_the_chunks_it_got_before_an_outage(monkeypatch):
    monkeypatch.setattr(kalshi, "CHUNK", 1)
    route = respx.get(f"{KBASE}/markets").mock(side_effect=kalshi_outage)
    k = KalshiClient(http=httpx.Client(base_url=KBASE), clock=lambda: 1000.0, sleep=lambda s: None)
    q = k.quotes(["OK-D", "DOWN-R", "OK-X"])
    assert set(q) == {"OK-D"} and route.call_count == 2  # OK-X is not requested this cycle


@respx.mock
def test_kalshi_discovery_still_retries():
    route = respx.get(f"{KBASE}/series").mock(side_effect=[
        httpx.Response(503), httpx.Response(429), httpx.Response(200, json={"series": [{"ticker": "SENATETX"}]})])
    sleeps = []
    k = KalshiClient(http=httpx.Client(base_url=KBASE), clock=lambda: 1000.0, sleep=sleeps.append)
    assert k.series_tickers() == ["SENATETX"] and route.call_count == 3 and sleeps == [1.0, 2.0]


@respx.mock
def test_kalshi_discovery_gives_up_after_four_attempts():
    route = respx.get(f"{KBASE}/series").mock(return_value=httpx.Response(503))
    sleeps = []
    k = KalshiClient(http=httpx.Client(base_url=KBASE), clock=lambda: 1000.0, sleep=sleeps.append)
    with pytest.raises(httpx.HTTPStatusError):
        k.series_tickers()
    assert route.call_count == 4 and sleeps == [1.0, 2.0, 4.0]  # no wait after the last attempt


def poly_outage(request):
    token = json.loads(request.content)[0]["token_id"]
    if token.startswith("slow"):
        raise httpx.ReadTimeout("timed out", request=request)
    if token.startswith("busy"):
        return httpx.Response(429, text="slow down")
    if token.startswith("dead"):
        return httpx.Response(503, text="unavailable")
    return poly_reply(request)


@respx.mock
@pytest.mark.parametrize("down", ["slow", "busy", "dead"])
def test_poly_stops_at_a_timeout_429_or_5xx(monkeypatch, down):
    monkeypatch.setattr(polymarket, "CHUNK", 1)
    route = respx.post(f"{CLOB}/books").mock(side_effect=poly_outage)
    p = PolyClient(gamma=httpx.Client(base_url=GAMMA), clob=httpx.Client(base_url=CLOB), clock=lambda: 5.0)
    with pytest.raises(httpx.HTTPError):
        p.quotes([f"{down}1", f"{down}2", f"{down}3"])
    assert route.call_count == 1
    route.reset()
    q = p.quotes(["tok1", f"{down}2", "tok3"])
    assert set(q) == {"tok1"} and route.call_count == 2  # what came before the outage is kept
