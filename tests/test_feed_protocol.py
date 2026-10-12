import json
import threading

import pytest
from websockets.sync.server import serve

from sigbot.feed import protocol


def test_ws_url_follows_supabase_js():
    assert protocol.ws_url("https://rt.example.com", "anon") == \
        "wss://rt.example.com/realtime/v1/websocket?apikey=anon&vsn=1.0.0"
    assert protocol.ws_url("http://localhost:54321/base/", "a b") == \
        "ws://localhost:54321/base/realtime/v1/websocket?apikey=a+b&vsn=1.0.0"
    with pytest.raises(ValueError):
        protocol.ws_url("rt.example.com", "anon")


def test_join_is_private_and_carries_the_token():
    d = json.loads(protocol.join("realtime:tournament:t-1:markets", "tok", "1"))
    assert d["topic"] == "realtime:tournament:t-1:markets" and d["event"] == "phx_join"
    assert d["ref"] == d["join_ref"] == "1"
    assert d["payload"]["access_token"] == "tok" and d["payload"]["config"]["private"] is True


def test_heartbeat_and_token_refresh_frames():
    hb = json.loads(protocol.heartbeat("7"))
    assert (hb["topic"], hb["event"], hb["payload"], hb["ref"]) == ("phoenix", "heartbeat", {}, "7")
    at = json.loads(protocol.access_token("realtime:x", "new", "8", "1"))
    assert at["event"] == "access_token" and at["payload"] == {"access_token": "new"} and at["join_ref"] == "1"


def test_parse_reads_both_serializer_forms_and_rejects_the_rest():
    m = protocol.parse('{"topic": "realtime:x", "event": "phx_reply", "payload": {"status": "ok"}, "ref": 3}')
    assert m == protocol.Msg("realtime:x", "phx_reply", {"status": "ok"}, "3")
    array_form = protocol.parse('["1", "2", "realtime:x", "broadcast", {}]')
    assert array_form == protocol.Msg("realtime:x", "broadcast", {}, "2")
    for bad in ("not json", "[1, 2]", '{"topic": 5, "event": "x"}', b"\xff", None):
        assert protocol.parse(bad) is None


def test_broadcasts_and_replies_unwrap():
    m = protocol.Msg("realtime:x", "broadcast",
                     {"type": "broadcast", "event": "markets_batch", "payload": {"markets": []}}, None)
    assert protocol.broadcast(m) == ("markets_batch", {"markets": []})
    assert protocol.broadcast(protocol.Msg("realtime:x", "presence_state", {}, None)) is None
    r = protocol.Msg("realtime:x", "phx_reply", {"status": "error", "response": {"reason": "Unauthorized: no"}}, "1")
    assert protocol.reply_status(r) == ("error", "Unauthorized: no")
    assert protocol.reply_status(protocol.Msg("realtime:x", "phx_reply", "junk", "1")) == (None, "")


def test_shape_shows_structure_not_content():
    s = protocol.shape({"token": "secret", "markets": [{"marketId": "9"}], "n": 3})
    assert s == "{token: str, markets: [1 x {marketId: str}], n: int}" and "secret" not in s


def test_errors_are_described_without_their_text():
    class E(Exception):
        pass
    e = E("wss://rt/realtime/v1/websocket?apikey=SECRET")
    assert protocol.describe(e) == "E"


def test_a_real_websocket_round_trip():
    seen = {}

    def handler(ws):
        seen["path"] = ws.request.path
        join = json.loads(ws.recv())
        ws.send(json.dumps({"topic": join["topic"], "event": "phx_reply", "ref": join["ref"],
                            "payload": {"status": "ok", "response": {}}}))
        ws.send(json.dumps({"topic": join["topic"], "event": "broadcast", "ref": None,
                            "payload": {"type": "broadcast", "event": "markets_batch",
                                        "payload": {"markets": []}}}))
        seen["heartbeat"] = json.loads(ws.recv())["event"]

    with serve(handler, "127.0.0.1", 0) as server:
        port = (getattr(server, "sock", None) or server.socket).getsockname()[1]  # `socket` became `sock` in 17.0
        threading.Thread(target=server.serve_forever, daemon=True).start()
        conn = protocol.connect(protocol.ws_url(f"http://127.0.0.1:{port}", "anon"))
        try:
            conn.send(protocol.join("realtime:t", "tok", "1"))
            assert protocol.reply_status(protocol.parse(conn.recv(5))) == ("ok", "")
            assert protocol.broadcast(protocol.parse(conn.recv(5)))[0] == "markets_batch"
            assert conn.recv(0.05) is None  # nothing more: a timeout, not an error
            conn.send(protocol.heartbeat("2"))
            with pytest.raises(protocol.Closed):  # the server's handler returns, closing the socket
                while True:
                    conn.recv(5)
        finally:
            conn.close()
    assert seen == {"path": "/realtime/v1/websocket?apikey=anon&vsn=1.0.0", "heartbeat": "heartbeat"}


def test_a_failed_connection_is_closed_without_the_url():
    with pytest.raises(protocol.Closed) as e:
        protocol.connect("ws://127.0.0.1:9/realtime/v1/websocket?apikey=SECRET&vsn=1.0.0")
    assert "SECRET" not in str(e.value) and str(e.value).startswith("could not connect")
