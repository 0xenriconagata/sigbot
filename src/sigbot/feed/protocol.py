"""Supabase Realtime's wire protocol (Phoenix channels, JSON serializer vsn 1.0.0) over a websocket, as the API's
Realtime docs describe it (`POST /realtime/token`).

Sent: a private join that carries the realtime token, a heartbeat every 25 s, and a refreshed token on the joined
channel. Read: replies to those, and the channel's broadcasts. Neither the token nor the anon key (it rides in the
URL) is ever logged: errors are described by their kind, never by their text, which can quote the URL.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Optional, Protocol, Tuple
from urllib.parse import urlencode, urlsplit, urlunsplit

from websockets.sync.client import connect as _ws_connect

VSN = "1.0.0"
HEARTBEAT_TOPIC = "phoenix"
WS_SCHEMES = {"https": "wss", "http": "ws", "wss": "wss", "ws": "ws"}
MAX_MESSAGE = 4 * 1024 * 1024  # the server caps a message at 768 KiB


def ws_url(supabase_url: str, anon_key: str) -> str:
    """The realtime websocket of the server `POST /realtime/token` named (as supabase-js builds it)."""
    u = urlsplit(supabase_url.strip())
    scheme = WS_SCHEMES.get(u.scheme.lower())
    if scheme is None or not u.netloc:
        raise ValueError(f"the realtime server is not an http(s) URL: {u.scheme or '?'}://{u.netloc or '?'}")
    path = u.path.rstrip("/") + "/realtime/v1/websocket"
    return urlunsplit((scheme, u.netloc, path, urlencode({"apikey": anon_key, "vsn": VSN}), ""))


def channel_topic(channel: str) -> str:
    return f"realtime:{channel}"


def _frame(topic: str, event: str, payload: Any, ref: str, join_ref: Optional[str] = None) -> str:
    return json.dumps({"topic": topic, "event": event, "payload": payload, "ref": ref, "join_ref": join_ref})


def join(topic: str, token: str, ref: str) -> str:
    config = {"broadcast": {"ack": False, "self": False}, "presence": {"key": "", "enabled": False},
              "postgres_changes": [], "private": True}
    return _frame(topic, "phx_join", {"config": config, "access_token": token}, ref, ref)


def heartbeat(ref: str) -> str:
    return _frame(HEARTBEAT_TOPIC, "heartbeat", {}, ref)


def access_token(topic: str, token: str, ref: str, join_ref: str) -> str:
    return _frame(topic, "access_token", {"access_token": token}, ref, join_ref)


@dataclass(frozen=True)
class Msg:
    topic: str
    event: str
    payload: Any
    ref: Optional[str]


def parse(raw: Any) -> Optional[Msg]:
    """One frame, or None when it is not a Phoenix message (not JSON, or the wrong shape)."""
    try:
        d = json.loads(raw)
    except (TypeError, ValueError):
        return None
    if isinstance(d, list) and len(d) == 5:  # the vsn 2.0.0 array form: [join_ref, ref, topic, event, payload]
        d = {"ref": d[1], "topic": d[2], "event": d[3], "payload": d[4]}
    if not isinstance(d, dict) or not isinstance(d.get("topic"), str) or not isinstance(d.get("event"), str):
        return None
    ref = d.get("ref")
    return Msg(d["topic"], d["event"], d.get("payload"), None if ref is None else str(ref))


def reply_status(msg: Msg) -> Tuple[Optional[str], str]:
    """(status, reason) of a phx_reply."""
    p = msg.payload if isinstance(msg.payload, dict) else {}
    resp = p.get("response") if isinstance(p.get("response"), dict) else {}
    status = p.get("status")
    return (status if isinstance(status, str) else None), str(resp.get("reason") or "")[:200]


def broadcast(msg: Msg) -> Optional[Tuple[str, Any]]:
    """(event, payload) of a server broadcast, or None for any other message."""
    if msg.event != "broadcast" or not isinstance(msg.payload, dict):
        return None
    event = msg.payload.get("event")
    return (event, msg.payload.get("payload")) if isinstance(event, str) else None


def shape(value: Any, depth: int = 0) -> str:
    """A value's structure without its content (keys, types, list lengths): safe to log for an unexpected message."""
    if isinstance(value, dict):
        if depth >= 3:
            return "{...}"
        return "{" + ", ".join(f"{k}: {shape(v, depth + 1)}" for k, v in list(value.items())[:12]) + "}"
    if isinstance(value, list):
        return f"[{len(value)}" + (f" x {shape(value[0], depth + 1)}" if value and depth < 3 else "") + "]"
    return type(value).__name__


class Closed(Exception):
    """The connection could not be opened, or it closed or failed."""


class Conn(Protocol):
    def send(self, text: str) -> None: ...

    def recv(self, timeout: float) -> Optional[str]: ...  # None when nothing arrived in time; raises Closed

    def close(self) -> None: ...


def describe(e: BaseException) -> str:
    """An error's kind and its HTTP status or close code, never its text (it can quote the URL, and the key)."""
    out = type(e).__name__
    status = getattr(getattr(e, "response", None), "status_code", None)
    if status is not None:
        out += f" (HTTP {status})"
    rcvd = getattr(e, "rcvd", None)
    if rcvd is not None:
        out += f" (close {rcvd.code})"
    return out


class WsConn:
    """A `websockets` sync connection behind the Conn interface."""

    def __init__(self, ws: Any) -> None:
        self.ws = ws

    def send(self, text: str) -> None:
        try:
            self.ws.send(text)
        except Exception as e:  # ConnectionClosed, an OSError: the session is over either way
            raise Closed(describe(e)) from None

    def recv(self, timeout: float) -> Optional[str]:
        try:
            return self.ws.recv(timeout=timeout)
        except TimeoutError:
            return None
        except Exception as e:
            raise Closed(describe(e)) from None

    def close(self) -> None:
        try:
            self.ws.close()
        except Exception:  # noqa: BLE001 - closing a dead socket must not hide why it died
            pass


def connect(url: str) -> WsConn:
    try:  # entered, as websockets 17.1+ asks (15 and 16 return the connection itself from __enter__ too)
        ws = _ws_connect(url, open_timeout=15, close_timeout=5, max_size=MAX_MESSAGE, proxy=None).__enter__()
        return WsConn(ws)
    except Exception as e:
        raise Closed("could not connect: " + describe(e)) from None
