import logging

import httpx
import respx

from sigbot.notify import API, CommandListener, Control, Telegram, handle_command


def test_commands():
    c = Control()
    assert handle_command("/status", c, lambda: "all good") == "all good"
    assert "Paused" in handle_command("/pause", c, str) and c.paused
    assert "Resumed" in handle_command("/resume@sigbot", c, str) and not c.paused
    assert "Stopped" in handle_command("/stop", c, str) and c.stopped and c.paused
    assert c.take_cancel() is True and c.take_cancel() is False  # handed over exactly once
    assert handle_command("hello", c, str).startswith("Commands")


@respx.mock
def test_alert_is_rate_limited():
    route = respx.post(f"{API}/botTOKEN/sendMessage").mock(return_value=httpx.Response(200, json={"ok": True}))
    now = [0.0]
    tg = Telegram("TOKEN", "42", http=httpx.Client(), clock=lambda: now[0])
    tg.alert("error", "boom")
    tg.alert("error", "boom again")
    now[0] = 601
    tg.alert("error", "boom later")
    assert route.call_count == 2
    assert route.calls[0].request.content and b'"chat_id":"42"' in route.calls[0].request.content.replace(b" ", b"")


@respx.mock
def test_disabled_without_token():
    route = respx.route(host="api.telegram.org").mock(return_value=httpx.Response(200, json={}))
    tg = Telegram("", "", http=httpx.Client())
    assert not tg.enabled
    tg.send("nothing happens")
    assert not route.called  # send() swallows errors, so only a matching route can prove nothing was sent


@respx.mock
def test_listener_obeys_only_its_chat():
    respx.get(f"{API}/botTOKEN/getUpdates").mock(return_value=httpx.Response(200, json={"result": [
        {"update_id": 5, "message": {"chat": {"id": 999}, "text": "/pause"}},
        {"update_id": 6, "message": {"chat": {"id": 42}, "text": "/status"}}]}))
    sent = respx.post(f"{API}/botTOKEN/sendMessage").mock(return_value=httpx.Response(200, json={"ok": True}))
    control = Control()
    listener = CommandListener(Telegram("TOKEN", "42", http=httpx.Client()), control, lambda: "status text")
    listener.step()
    assert listener.offset == 7
    assert not control.paused  # the stranger's /pause was ignored
    assert sent.call_count == 1 and b"status text" in sent.calls[0].request.content


def test_token_is_redacted_from_error_text():
    tg = Telegram("123:SECRET", "42", http=httpx.Client())
    assert "SECRET" not in tg.redact("HTTP 404 for url https://api.telegram.org/bot123:SECRET/getUpdates")


@respx.mock
def test_a_failing_command_does_not_drop_the_next_one():
    respx.get(f"{API}/botTOKEN/getUpdates").mock(return_value=httpx.Response(200, json={"result": [
        {"update_id": 1, "message": {"chat": {"id": 42}, "text": "/status"}},
        {"update_id": 2, "message": {"chat": {"id": 42}, "text": "/stop"}}]}))
    sent = respx.post(f"{API}/botTOKEN/sendMessage").mock(return_value=httpx.Response(200, json={"ok": True}))
    control = Control()

    def broken_status():
        raise RuntimeError("dictionary changed size during iteration")

    listener = CommandListener(Telegram("TOKEN", "42", http=httpx.Client()), control, broken_status)
    listener.step()
    assert control.stopped and listener.offset == 3  # the /stop after the failure still landed
    assert b"Command failed" in sent.calls[0].request.content


@respx.mock
def test_the_token_never_reaches_the_httpx_request_log(caplog):
    respx.post(f"{API}/bot456:LOGSECRET/sendMessage").mock(return_value=httpx.Response(200, json={"ok": True}))
    respx.get(f"{API}/bot456:LOGSECRET/getUpdates").mock(return_value=httpx.Response(200, json={"result": [
        {"update_id": 1, "message": {"chat": None, "text": "/stop"}}]}))
    tg = Telegram("456:LOGSECRET", "42", http=httpx.Client())
    with caplog.at_level(logging.INFO, logger="httpx"):
        tg.send("hello")
        assert tg.poll(0) == ([("None", "/stop")], 2)  # a malformed update is skipped over, not a crash
    assert "HTTP Request" in caplog.text and "LOGSECRET" not in caplog.text
