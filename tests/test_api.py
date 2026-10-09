import logging

import httpx
import pytest
import respx

from sigbot.sig.api import SigApi
from sigbot.sig.client import SigClient, SigError
from sigbot.sig.models import Book, Level, Quote, _f

BASE = "https://api.test/api/v1"
TOURNAMENT = {"id": "t-1", "slug": "midterms", "name": "Midterms", "status": "active", "endDate": None,
              "initialBalance": 100000, "currencyName": "SUSQies", "memberCount": 5, "marketCount": 2,
              "myBalance": 99500.5, "isPendingEnrolment": False}


def api() -> SigApi:
    client = SigClient("k", BASE, http=httpx.Client(base_url=BASE), sleep=lambda s: None)
    return SigApi(client, "midterms")


@respx.mock
def test_tournament():
    respx.get(f"{BASE}/tournaments/midterms").mock(return_value=httpx.Response(200, json=TOURNAMENT))
    a = api()
    t = a.tournament()
    assert t.id == "t-1" and t.my_balance == 99500.5 and t.market_count == 2
    assert a.tournament_id == "t-1"


@respx.mock
def test_markets_paginates():
    m = lambda i: {"id": str(i), "title": f"T{i}", "status": "open", "settledWith": None,
                   "exchanges": [{"id": str(100 + i), "option": "YES"}]}
    respx.get(f"{BASE}/tournaments/midterms/markets", params={"cursor": "c2"}).mock(
        return_value=httpx.Response(200, json={"data": [m(2)], "pagination": {"hasMore": False, "nextCursor": None}}))
    respx.get(f"{BASE}/tournaments/midterms/markets").mock(
        return_value=httpx.Response(200, json={"data": [m(1)], "pagination": {"hasMore": True, "nextCursor": "c2"}}))
    out = api().markets()
    assert [x.id for x in out] == ["1", "2"]
    assert out[0].exchange_ids == ("101",)


@respx.mock
def test_quotes_chunks_and_parses():
    respx.get(f"{BASE}/tournaments/midterms").mock(return_value=httpx.Response(200, json=TOURNAMENT))
    route = respx.get(f"{BASE}/exchanges/prices").mock(side_effect=lambda req: httpx.Response(200, json={
        "data": [{"exchangeId": i, "marketId": "m" + i, "option": "YES", "latestPrice": 0.5, "bestBid": 0.49,
                  "bestAsk": None, "spread": None} for i in req.url.params["ids"].split(",")],
        "missingIds": []}))
    q = api().quotes([str(i) for i in range(150)])
    assert route.call_count == 2
    assert route.calls[0].request.url.params["tournamentId"] == "t-1"
    assert q["149"].bid == 0.49 and q["149"].ask is None


def test_book_ladders():
    b = Book.from_json({"exchangeId": "7", "bids": [{"price": 0.40, "quantity": 10}, {"price": 0.42, "quantity": 5}],
                        "asks": [{"price": 0.47, "quantity": 3}, {"price": 0.45, "quantity": 8}]})
    assert b.bids[0] == Level(0.42, 5) and b.asks[0] == Level(0.45, 8)
    assert b.ladder("yes", "buy")[0] == Level(0.45, 8)
    assert b.ladder("yes", "sell")[0] == Level(0.42, 5)
    assert b.ladder("no", "buy")[0] == Level(0.58, 5)    # hit the best YES bid
    assert b.ladder("no", "sell")[0] == Level(0.55, 8)   # lift the best YES ask


def test_quote_prices():
    q = Quote("7", "m", 0.40, 0.45, 0.42)
    assert q.entry_price("yes") == 0.45 and q.exit_price("yes") == 0.40
    assert q.entry_price("no") == 0.6 and q.exit_price("no") == 0.55
    assert Quote("7", "m", None, None, None).entry_price("no") is None


def test_side_and_action_are_validated():
    b = Book("7", (Level(0.40, 10),), (Level(0.45, 8),))
    with pytest.raises(ValueError, match="side"):
        b.ladder("YES", "buy")
    with pytest.raises(ValueError, match="action"):
        b.ladder("yes", "By")
    with pytest.raises(ValueError, match="side"):
        Quote("7", "m", 0.40, 0.45, None).entry_price("NO")
    with pytest.raises(ValueError, match="side"):
        Quote("7", "m", 0.40, 0.45, None).exit_price("No")


@respx.mock
def test_markets_stops_on_a_repeated_cursor():
    page = {"data": [{"id": "1", "title": "T", "status": "open", "exchanges": [{"id": "11"}]}],
            "pagination": {"hasMore": True, "nextCursor": "c1"}}
    respx.get(f"{BASE}/tournaments/midterms/markets").mock(return_value=httpx.Response(200, json=page))
    with pytest.raises(SigError) as e:
        api().markets()
    assert e.value.code == "BAD_PAGINATION"


def test_f_turns_missing_bad_and_non_finite_numbers_into_none():
    assert _f(None) is None and _f("0.5") == 0.5 and _f(0.25) == 0.25
    assert _f("nan") is None and _f(float("inf")) is None and _f("-Infinity") is None
    assert _f("lots") is None and _f({}) is None


@respx.mock
def test_quotes_reject_a_reply_that_is_not_an_object():
    respx.get(f"{BASE}/tournaments/midterms").mock(return_value=httpx.Response(200, json=TOURNAMENT))
    respx.get(f"{BASE}/exchanges/prices").mock(return_value=httpx.Response(200, json=[{"exchangeId": "1"}]))
    with pytest.raises(SigError) as e:
        api().quotes(["1"])
    assert e.value.code == "BAD_JSON" and e.value.status == 0


@respx.mock
def test_quotes_skip_malformed_records(caplog):
    respx.get(f"{BASE}/tournaments/midterms").mock(return_value=httpx.Response(200, json=TOURNAMENT))
    respx.get(f"{BASE}/exchanges/prices").mock(return_value=httpx.Response(200, json={"data": [
        {"exchangeId": "1", "marketId": "m1", "bestBid": 0.49, "bestAsk": 0.51, "latestPrice": 0.5},
        {"exchangeId": "2", "marketId": "m2", "bestBid": None, "bestAsk": "0.6", "latestPrice": None},
        {"marketId": "m3", "bestBid": 0.4},  # no exchange id
        {"exchangeId": "4", "bestBid": 0.4},  # no market id
        {"exchangeId": "5", "marketId": "m5", "bestBid": "lots", "bestAsk": 0.6},
        {"exchangeId": "6", "marketId": "m6", "bestBid": "NaN", "bestAsk": 0.6},
        "junk"], "missingIds": []}))
    with caplog.at_level(logging.WARNING):
        q = api().quotes([str(i) for i in range(1, 7)])
    assert set(q) == {"1", "2"} and q["2"].bid is None and q["2"].ask == 0.6
    assert caplog.text.count("price record skipped") == 5
