import logging
from datetime import datetime, timezone

import httpx
import pytest
import respx

from sigbot.sig.api import SigApi
from sigbot.sig.client import SigClient, SigError
from sigbot.sig.models import Book, Level, Quote, RealtimeToken, _f, parse_instant, parse_version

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


def test_a_book_carries_its_engine_version():
    b = Book.from_json({"exchangeId": 7, "asOf": {"sequence": 812, "at": "2026-10-14T21:00:01.250Z"},
                        "bids": [{"price": 0.42, "quantity": 5}], "asks": []})
    at = datetime(2026, 10, 14, 21, 0, 1, 250000, tzinfo=timezone.utc).timestamp()
    assert b.exchange_id == "7" and b.as_of == (812, at) and b.bids[0] == Level(0.42, 5)


def test_a_missing_or_malformed_version_is_none():
    assert Book.from_json({"exchangeId": "7", "bids": [], "asks": []}).as_of is None
    for bad in (None, {}, {"sequence": "812", "at": "2026-10-14T21:00:00Z"}, {"sequence": 812, "at": "soon"},
                {"sequence": True, "at": "2026-10-14T21:00:00Z"}, {"sequence": 812}):
        assert parse_version(bad) is None
    assert parse_instant("2026-10-14T21:00:00") == parse_instant("2026-10-14T21:00:00Z")  # no zone means UTC
    assert parse_instant(None) is None and parse_instant("") is None and parse_instant(5) is None


@respx.mock
def test_realtime_token():
    route = respx.post(f"{BASE}/realtime/token").mock(return_value=httpx.Response(200, json={
        "token": "secret-jwt", "expiresAt": "2026-10-14T21:00:00.000Z", "supabaseUrl": "https://rt.test",
        "anonKey": "anon-jwt", "channels": {"user": "user:p-1"}}))
    t = api().realtime_token()
    assert route.call_count == 1 and t.token == "secret-jwt" and t.anon_key == "anon-jwt"
    assert t.supabase_url == "https://rt.test" and t.expires_at == parse_instant("2026-10-14T21:00:00Z")
    assert "secret-jwt" not in repr(t) and "anon-jwt" not in repr(t)


@respx.mock
def test_a_token_reply_without_a_token_raises_without_quoting_it():
    respx.post(f"{BASE}/realtime/token").mock(return_value=httpx.Response(200, json={
        "token": "", "expiresAt": None, "supabaseUrl": "https://rt.test", "anonKey": "anon-jwt"}))
    with pytest.raises(SigError) as e:
        api().realtime_token()
    assert e.value.code == "BAD_JSON" and "anonKey" in str(e.value) and "anon-jwt" not in str(e.value)


@respx.mock
def test_a_passing_failure_of_the_token_request_is_retried():
    route = respx.post(f"{BASE}/realtime/token").mock(side_effect=[
        httpx.Response(503, json={"error": {"code": "SERVICE_UNAVAILABLE", "message": "busy"}}),
        httpx.Response(200, json={"token": "t", "expiresAt": None, "supabaseUrl": "https://rt.test",
                                  "anonKey": "a"})])
    assert api().realtime_token().token == "t" and route.call_count == 2  # a repeat only mints another token
