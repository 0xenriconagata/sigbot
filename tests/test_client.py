import httpx
import pytest
import respx

from sigbot.sig.client import SigClient, SigError
from sigbot.sig.ratelimit import TokenBucket

BASE = "https://api.test/api/v1"


class FakeTime:
    def __init__(self):
        self.now = 0.0
        self.slept = []

    def clock(self):
        return self.now

    def sleep(self, s):
        self.slept.append(s)
        self.now += s


def make_client(t: FakeTime, **kw) -> SigClient:
    return SigClient("secret", BASE, http=httpx.Client(base_url=BASE), sleep=t.sleep, clock=t.clock,
                     jitter=lambda: 0.0, **kw)


def test_bucket_burst_then_waits():
    t = FakeTime()
    b = TokenBucket(60, clock=t.clock, sleep=t.sleep)  # 1 token/s, burst 12
    for _ in range(12):
        b.acquire()
    assert t.slept == []
    b.acquire()
    assert t.slept == [pytest.approx(1.0)]


def test_bucket_drain():
    t = FakeTime()
    b = TokenBucket(60, clock=t.clock, sleep=t.sleep)
    b.drain(30)
    b.acquire()
    assert sum(t.slept) == pytest.approx(31.0)


@respx.mock
def test_get_sends_key_and_drops_none_params():
    route = respx.get(f"{BASE}/markets").mock(return_value=httpx.Response(200, json={"data": []}))
    c = make_client(FakeTime())
    assert c.get("/markets", limit=5, cursor=None) == {"data": []}
    req = route.calls.last.request
    assert req.headers["Authorization"] == "Bearer secret"
    assert req.url.params.get("limit") == "5" and "cursor" not in req.url.params


@respx.mock
def test_retries_service_unavailable_then_succeeds():
    respx.get(f"{BASE}/x").mock(side_effect=[
        httpx.Response(503, json={"error": {"code": "SERVICE_UNAVAILABLE", "message": "busy"}},
                       headers={"Retry-After": "2"}),
        httpx.Response(200, json={"ok": True})])
    t = FakeTime()
    assert make_client(t).get("/x") == {"ok": True}
    assert t.slept == [2.0]


@respx.mock
def test_rate_limited_drains_bucket():
    respx.get(f"{BASE}/x").mock(side_effect=[
        httpx.Response(429, json={"error": {"code": "RATE_LIMITED", "message": "slow"}},
                       headers={"Retry-After": "60"}),
        httpx.Response(200, json={"ok": True})])
    t = FakeTime()
    assert make_client(t).get("/x") == {"ok": True}
    assert sum(t.slept) >= 60.0


@respx.mock
def test_client_error_raised_without_retry():
    route = respx.post(f"{BASE}/orders").mock(return_value=httpx.Response(
        400, json={"error": {"code": "VALIDATION_ERROR", "message": "off tick"}}))
    with pytest.raises(SigError) as e:
        make_client(FakeTime()).post("/orders", {"price": 0.333})
    assert e.value.code == "VALIDATION_ERROR" and e.value.status == 400
    assert route.call_count == 1


@respx.mock
def test_gives_up_after_max_attempts():
    route = respx.get(f"{BASE}/x").mock(return_value=httpx.Response(502, text="bad gateway"))
    with pytest.raises(SigError) as e:
        make_client(FakeTime(), max_attempts=3).get("/x")
    assert e.value.code == "SERVICE_UNAVAILABLE"
    assert route.call_count == 3


@respx.mock
def test_in_flight_waits_90s_then_retries_same_body():
    route = respx.post(f"{BASE}/orders").mock(side_effect=[
        httpx.Response(409, json={"error": {"code": "REQUEST_IN_FLIGHT", "message": "busy"}}),
        httpx.Response(200, json={"orderId": 1})])
    t = FakeTime()
    assert make_client(t).post("/orders", {"idempotencyKey": "k"}) == {"orderId": 1}
    assert t.slept == [90.0]
    assert route.calls[0].request.content == route.calls[1].request.content


@respx.mock
def test_transport_error_is_retried():
    respx.get(f"{BASE}/x").mock(side_effect=[httpx.ConnectError("boom"), httpx.Response(200, json={"ok": 1})])
    assert make_client(FakeTime()).get("/x") == {"ok": 1}


@respx.mock
def test_rate_limited_without_retry_after_waits_a_minute():
    respx.get(f"{BASE}/x").mock(side_effect=[
        httpx.Response(429, json={"error": {"code": "RATE_LIMITED", "message": "slow"}}),
        httpx.Response(200, json={"ok": 1})])
    t = FakeTime()
    make_client(t).get("/x")
    assert sum(t.slept) >= 60.0


@respx.mock
def test_redirect_is_an_error_not_a_success():
    route = respx.get(f"{BASE}/x").mock(return_value=httpx.Response(302, headers={"Location": "https://elsewhere"}))
    with pytest.raises(SigError) as e:
        make_client(FakeTime()).get("/x")
    assert e.value.code == "HTTP_302" and route.call_count == 1


@respx.mock
def test_non_json_success_body_is_retried():
    respx.get(f"{BASE}/x").mock(side_effect=[httpx.Response(200, text="<html>maintenance</html>"),
                                             httpx.Response(200, json={"ok": 1})])
    assert make_client(FakeTime()).get("/x") == {"ok": 1}
