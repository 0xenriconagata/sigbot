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


def test_disabled_without_token():
    tg = Telegram("", "", http=httpx.Client())
    assert not tg.enabled
    tg.send("nothing happens")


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
