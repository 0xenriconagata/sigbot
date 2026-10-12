import json

import httpx
import pytest
import respx

from sigbot.sig.api import OrderLeg, SigApi, iso, on_tick
from sigbot.sig.client import SigClient, SigError

BASE = "https://api.test/api/v1"
TOURNAMENT = {"id": "t-1", "slug": "midterms", "name": "Midterms", "status": "active", "endDate": None,
              "marketCount": 2, "myBalance": 99500.5}


def api() -> SigApi:
    client = SigClient("k", BASE, http=httpx.Client(base_url=BASE), sleep=lambda s: None)
    a = SigApi(client, "midterms")
    a._tournament_id = "t-1"
    return a


PLACED = {"orderId": 7, "exchangeId": "840", "open": True, "remainingQuantity": 40, "action": "buy", "side": "no",
          "price": 0.12, "quantity": 100, "terminalReasonCode": None, "quantityTraded": 60, "totalCost": 7.2,
          "fillPrice": 0.12, "all": None}


@respx.mock
def test_place_order_sends_the_documented_body_and_reads_the_canonical_reply():
    route = respx.post(f"{BASE}/orders").mock(return_value=httpx.Response(200, json=PLACED))
    r = api().place_order(OrderLeg("840", "no", "buy", 100, 0.12), "key-1", expires_at=1_791_835_215.0)
    body = json.loads(route.calls[0].request.content)
    assert body == {"idempotencyKey": "key-1", "exchangeId": "840", "side": "no", "action": "buy", "quantity": 100,
                    "price": 0.12, "tournamentId": "t-1", "expirationDate": "2026-10-12T20:00:15.000Z"}
    assert (r.order_id, r.open, r.quantity_traded, r.remaining, r.action, r.side) == ("7", True, 60, 40, "buy", "no")
    assert r.avg_price == pytest.approx(0.12)


@respx.mock
def test_a_no_op_buy_has_no_order_id_and_no_price():
    respx.post(f"{BASE}/orders").mock(return_value=httpx.Response(200, json={
        "orderId": None, "exchangeId": "840", "open": False, "quantityTraded": 0, "totalCost": 0, "fillPrice": None,
        "all": None}))
    r = api().place_order(OrderLeg("840", "yes", "buy", 30, 0.5), "key-2")
    assert r.order_id is None and r.quantity_traded == 0 and r.avg_price is None and r.action is None


@pytest.mark.parametrize("price", [0.123, 0.0, 1.0, 0.9975, -0.005])
def test_an_off_tick_or_out_of_range_price_is_refused_before_sending(price):
    with pytest.raises(ValueError):
        on_tick(price)


def test_on_tick_rounds_float_noise():
    assert on_tick(0.58 + 1e-12) == 0.58 and on_tick(0.005) == 0.005 and on_tick(0.995) == 0.995


@pytest.mark.parametrize("leg", [OrderLeg("1", "YES", "buy", 10, 0.5), OrderLeg("1", "yes", "hold", 10, 0.5),
                                 OrderLeg("1", "yes", "buy", 0, 0.5), OrderLeg("1", "yes", "buy", 2.5, 0.5)])
def test_a_malformed_leg_is_refused_before_sending(leg):
    with respx.mock(assert_all_called=False) as mock:
        route = mock.post(f"{BASE}/orders")
        with pytest.raises(ValueError):
            api().place_order(leg, "k")
        assert not route.called


@respx.mock
def test_multi_leg_orders_results_by_index():
    leg = lambda ex, qty: {"orderId": int(ex), "exchangeId": ex, "open": False, "quantityTraded": qty,
                           "totalCost": qty * 0.5, "fillPrice": 0.5, "action": "buy", "side": "no", "all": None}
    route = respx.post(f"{BASE}/orders/multi-leg").mock(return_value=httpx.Response(200, json={"results": [
        {"index": 1, "data": leg("11", 30)}, {"index": 0, "data": leg("10", 50)}]}))
    out = api().place_multi_leg([OrderLeg("10", "no", "buy", 50, 0.5), OrderLeg("11", "no", "buy", 50, 0.5)],
                                "key-3", expires_at=1_791_835_215.0)
    body = json.loads(route.calls[0].request.content)
    assert body["idempotencyKey"] == "key-3" and [l["exchangeId"] for l in body["legs"]] == ["10", "11"]
    assert all(l["expirationDate"] == "2026-10-12T20:00:15.000Z" and l["tournamentId"] == "t-1"
               for l in body["legs"])
    assert [(r.exchange_id, r.quantity_traded) for r in out] == [("10", 50), ("11", 30)]


@respx.mock
def test_multi_leg_reply_missing_a_leg_is_an_error():
    respx.post(f"{BASE}/orders/multi-leg").mock(return_value=httpx.Response(200, json={"results": [
        {"index": 0, "data": {"orderId": 1, "exchangeId": "10", "open": False, "quantityTraded": 5, "totalCost": 2}}]}))
    with pytest.raises(SigError) as e:
        api().place_multi_leg([OrderLeg("10", "no", "buy", 5, 0.4), OrderLeg("11", "no", "buy", 5, 0.4)], "k")
    assert e.value.code == "BAD_JSON"


def test_multi_leg_takes_one_to_ten_legs():
    with pytest.raises(ValueError):
        api().place_multi_leg([OrderLeg(str(i), "no", "buy", 5, 0.4) for i in range(11)], "k")


@respx.mock
def test_cancel_all_is_scoped_to_the_tournament_and_retried_after_a_503():
    route = respx.post(f"{BASE}/orders/cancel-all").mock(side_effect=[
        httpx.Response(503, json={"error": {"code": "SERVICE_UNAVAILABLE", "message": "paused",
                                            "details": {"cancelled": 2}}}),
        httpx.Response(200, json={"cancelled": 1})])
    assert api().cancel_all() == 1
    assert route.call_count == 2 and json.loads(route.calls[0].request.content) == {"tournamentId": "t-1"}


@respx.mock
def test_order_fills_reads_the_lifetime_totals():
    respx.get(f"{BASE}/orders/7/fills").mock(return_value=httpx.Response(200, json={
        "orderId": 7, "exchangeId": "840", "tournamentId": "t-1", "data": [],
        "pagination": {"limit": 1, "hasMore": False, "nextCursor": None},
        "totalQuantityFilled": -100, "avgFillPrice": 0.125}))
    f = api().order_fills("7")
    assert (f.order_id, f.filled, f.avg_price) == ("7", 100, 0.125)  # a NO order reports a negative quantity


@respx.mock
def test_balance_reads_the_tournament():
    respx.get(f"{BASE}/tournaments/midterms").mock(return_value=httpx.Response(200, json=TOURNAMENT))
    assert api().balance() == 99500.5


@respx.mock
def test_price_history_reads_hourly_closes():
    route = respx.get(f"{BASE}/exchanges/840/price-history").mock(return_value=httpx.Response(200, json={
        "exchangeId": "840", "marketId": "1", "resolution": "1h", "from": "2026-10-01T00:00:00.000Z",
        "to": "2026-10-01T02:00:00.000Z", "coverage": {"complete": True, "projectedThroughSequence": 1},
        "candles": [{"time": "2026-10-01T00:00:00.000Z", "open": 0.5, "high": 0.5, "low": 0.5, "close": 0.5,
                     "vwap": 0.5, "volume": 10, "tradeCount": 1},
                    {"time": "2026-10-01T01:00:00.000Z", "open": None, "high": None, "low": None, "close": None,
                     "vwap": None, "volume": 0, "tradeCount": 0}]}))
    out = api().price_history("840", 1_790_812_800.0)
    params = route.calls[0].request.url.params
    assert (params["from"], params["resolution"], params["tournamentId"]) == ("2026-10-01T00:00:00.000Z", "1h", "t-1")
    assert [(c.ts, c.close) for c in out] == [(1_790_812_800.0, 0.5), (1_790_816_400.0, None)]


def test_iso_is_utc_with_milliseconds():
    assert iso(0.0) == "1970-01-01T00:00:00.000Z"
