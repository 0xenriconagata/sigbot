"""HTTP client for the Super Market API (/api/v1): auth, rate limit, retries.

Retry policy (from the API docs): 429 waits Retry-After (default 60 s); 503 TX_CONFLICT /
SERVICE_UNAVAILABLE back off with jitter; 409 REQUEST_IN_FLIGHT waits 90 s; 502
ORDER_STATUS_UNKNOWN is retried with the same body (same idempotency key, so never placed
twice). Every other 4xx is raised at once: a retry would not fix it.
"""
from __future__ import annotations

import random
import time
import uuid
from typing import Any, Callable, Dict, Optional

import httpx

from .ratelimit import TokenBucket

RETRYABLE = {"RATE_LIMITED", "TX_CONFLICT", "SERVICE_UNAVAILABLE", "REQUEST_IN_FLIGHT",
             "ORDER_STATUS_UNKNOWN", "NETWORK", "BAD_JSON"}


class SigError(Exception):
    def __init__(self, status: int, code: str, message: str, retry_after: Optional[float] = None):
        super().__init__(f"{status} {code}: {message}")
        self.status = status
        self.code = code
        self.message = message
        self.retry_after = retry_after


def new_idempotency_key() -> str:
    return str(uuid.uuid4())


def _parse_error(r: httpx.Response) -> SigError:
    retry_after = None
    if r.headers.get("Retry-After"):
        try:
            retry_after = float(r.headers["Retry-After"])
        except ValueError:
            retry_after = None
    try:
        e = r.json()["error"]
        code, message = str(e.get("code", "")), str(e.get("message", ""))
    except (ValueError, KeyError, TypeError):
        code, message = "", r.text[:200]
    if not code:
        code = "SERVICE_UNAVAILABLE" if r.status_code >= 500 else f"HTTP_{r.status_code}"
    return SigError(r.status_code, code, message, retry_after)


class SigClient:
    def __init__(self, api_key: str, base_url: str, read_budget: int = 80, write_budget: int = 25,
                 http: Optional[httpx.Client] = None, sleep: Callable[[float], None] = time.sleep,
                 clock: Callable[[], float] = time.monotonic, jitter: Callable[[], float] = random.random,
                 max_attempts: int = 4):
        self.http = http or httpx.Client(base_url=base_url, timeout=20.0)
        self.headers = {"Authorization": f"Bearer {api_key}", "Accept": "application/json"}
        self.reads = TokenBucket(read_budget, clock=clock, sleep=sleep)
        self.writes = TokenBucket(write_budget, clock=clock, sleep=sleep)
        self.sleep = sleep
        self.jitter = jitter
        self.max_attempts = max_attempts

    def get(self, path: str, **params: Any) -> Any:
        return self._request("GET", path, params={k: v for k, v in params.items() if v is not None})

    def post(self, path: str, body: Dict[str, Any]) -> Any:
        return self._request("POST", path, json=body)

    def delete(self, path: str) -> Any:
        return self._request("DELETE", path)

    def _request(self, method: str, path: str, params: Optional[Dict[str, Any]] = None,
                 json: Optional[Dict[str, Any]] = None) -> Any:
        bucket = self.reads if method == "GET" else self.writes
        for attempt in range(1, self.max_attempts + 1):
            bucket.acquire()
            try:
                r = self.http.request(method, path, params=params, json=json, headers=self.headers)
            except httpx.TransportError as e:
                err = SigError(0, "NETWORK", str(e))
            else:
                if r.status_code < 300:
                    try:
                        return r.json() if r.content else None
                    except ValueError:
                        err = SigError(r.status_code, "BAD_JSON", f"response was not JSON: {r.text[:80]!r}")
                else:
                    err = _parse_error(r)
            if err.code not in RETRYABLE or attempt == self.max_attempts:
                raise err
            if err.code == "RATE_LIMITED":
                bucket.drain(err.retry_after or 60.0)  # the next acquire() waits it out
                continue
            if err.code == "REQUEST_IN_FLIGHT":
                wait = 90.0
            elif err.retry_after is not None:
                wait = err.retry_after
            else:
                wait = min(2.0 ** attempt, 30.0)
            self.sleep(wait + self.jitter() * 0.5)
        raise AssertionError("unreachable")
