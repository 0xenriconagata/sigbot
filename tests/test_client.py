import httpx
import pytest
import respx

from sigbot.sig.client import KEY_PROBLEMS, SigClient, SigError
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
    b = TokenBucket(60, clock=t.clock, sleep=t.sleep)  # 1 token/s, burst 6
    for _ in range(6):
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


@pytest.mark.parametrize("per_minute,limit", [(80, 88), (25, 27)])
def test_bucket_never_exceeds_budget_plus_burst_in_any_minute(per_minute, limit):
    t = FakeTime()
    b = TokenBucket(per_minute, clock=t.clock, sleep=t.sleep)
    times = []
    for _ in range(400):
        b.acquire()
        times.append(t.now)
    assert max(sum(1 for x in times if s <= x < s + 60) for s in times) <= limit


@respx.mock
def test_error_field_that_is_not_an_object():
    respx.get(f"{BASE}/x").mock(side_effect=[httpx.Response(500, json={"error": "nope"}),
                                             httpx.Response(200, json={"ok": 1})])
    assert make_client(FakeTime()).get("/x") == {"ok": 1}  # code-less 5xx: retried
    respx.get(f"{BASE}/y").mock(return_value=httpx.Response(401, json={"error": None}))
    with pytest.raises(SigError) as e:
        make_client(FakeTime()).get("/y")
    assert e.value.code == "HTTP_401"


@respx.mock
def test_429_without_json_body_still_waits():
    respx.get(f"{BASE}/x").mock(side_effect=[httpx.Response(429, text="slow down"),
                                             httpx.Response(200, json={"ok": 1})])
    t = FakeTime()
    assert make_client(t).get("/x") == {"ok": 1}
    assert sum(t.slept) >= 60.0


@respx.mock
def test_429_on_the_last_attempt_still_drains():
    respx.get(f"{BASE}/x").mock(return_value=httpx.Response(
        429, json={"error": {"code": "RATE_LIMITED", "message": "slow"}}, headers={"Retry-After": "30"}))
    c = make_client(FakeTime(), max_attempts=1)
    with pytest.raises(SigError):
        c.get("/x")
    assert c.reads.available() < 0


@respx.mock
def test_post_without_idempotency_key_is_not_retried_after_an_ambiguous_failure():
    route = respx.post(f"{BASE}/realtime/token").mock(side_effect=[httpx.ConnectError("boom"),
                                                                   httpx.Response(200, json={"token": "t"})])
    with pytest.raises(SigError) as e:
        make_client(FakeTime()).post("/realtime/token", {})
    assert e.value.code == "NETWORK" and route.call_count == 1


@respx.mock
def test_order_status_unknown_is_retried_with_the_same_key():
    route = respx.post(f"{BASE}/orders").mock(side_effect=[
        httpx.Response(502, json={"error": {"code": "ORDER_STATUS_UNKNOWN", "message": "?"}}),
        httpx.Response(200, json={"orderId": 7})])
    assert make_client(FakeTime()).post("/orders", {"idempotencyKey": "k1"}) == {"orderId": 7}
    assert route.call_count == 2 and route.calls[0].request.content == route.calls[1].request.content


@respx.mock
def test_retry_after_zero_is_honoured_and_huge_values_are_clamped():
    respx.get(f"{BASE}/x").mock(side_effect=[
        httpx.Response(503, json={"error": {"code": "SERVICE_UNAVAILABLE", "message": "busy"}},
                       headers={"Retry-After": "0"}),
        httpx.Response(503, json={"error": {"code": "SERVICE_UNAVAILABLE", "message": "busy"}},
                       headers={"Retry-After": "99999"}),
        httpx.Response(200, json={"ok": 1})])
    t = FakeTime()
    assert make_client(t).get("/x") == {"ok": 1}
    assert t.slept == [0.0, 300.0]


def test_key_problems_are_shared_by_the_commands():
    from sigbot import cli
    assert cli.KEY_PROBLEMS is KEY_PROBLEMS and {"API_KEY_REVOKED", "INSUFFICIENT_SCOPES"} <= KEY_PROBLEMS
