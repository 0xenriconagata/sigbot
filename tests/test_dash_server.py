import hashlib
import http.client
import json
import os
import sqlite3
import threading
import time
from dataclasses import replace

import httpx
import pytest

from sigbot.config import load_settings
from sigbot.dash import server as dash_server
from sigbot.feed.store import FeedStore
from sigbot.ledger import Ledger
from sigbot.ledger_types import Fill
from sigbot.store import Store

CFG = load_settings({"SIG_API_KEY": "k", "TOURNAMENT_SLUG": "t"})
ROUTES = ("/", "/static/app.js", "/static/app.css", "/api/version", "/api/overview?mode=paper",
          "/api/overview?mode=live", "/api/trades?mode=paper", "/api/trades?mode=live", "/api/results?mode=paper",
          "/api/results?mode=live")


@pytest.fixture
def site(tmp_path):
    static = tmp_path / "static"
    static.mkdir()
    for name, text in (("index.html", "<!doctype html><title>t</title>"), ("app.js", "1;"), ("app.css", "a{}")):
        (static / name).write_text(text)
    cfg = replace(CFG, db_path=tmp_path / "sigbot.db", feed_db_path=tmp_path / "feed.db", dash_port=0,
                  kill_file=tmp_path / "KILL")
    server = dash_server.make_server(cfg, static)
    stop = threading.Event()
    t = threading.Thread(target=dash_server.serve, args=(server, stop), daemon=True)
    t.start()
    yield cfg, server.server_address[1]
    stop.set()
    t.join(5)


def get(port, path, host="localhost", method="GET"):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    c.request(method, path, headers={"Host": f"{host}:{port}"})
    r = c.getresponse()
    body = r.read()
    c.close()
    return r.status, dict(r.getheaders()), body


def answer(port, path):
    status, _, body = get(port, path)
    assert status == 200, (path, status, body)
    return json.loads(body)


def test_the_page_and_its_headers(site):
    port = site[1]
    status, headers, body = get(port, "/")
    assert status == 200 and body == b"<!doctype html><title>t</title>"
    assert headers["Content-Security-Policy"] == "default-src 'self'; frame-ancestors 'none'"
    assert headers["X-Content-Type-Options"] == "nosniff" and headers["Cache-Control"] == "no-store"
    assert headers["Referrer-Policy"] == "no-referrer" and headers["Content-Type"] == "text/html; charset=utf-8"
    assert get(port, "/static/app.js")[1]["Content-Type"] == "text/javascript; charset=utf-8"
    assert get(port, "/static/app.css")[1]["Content-Type"] == "text/css; charset=utf-8"


@pytest.mark.parametrize("host", ["evil.example", "localhost.evil.example", "", "127.0.0.2", "[::2]"])
def test_a_foreign_host_is_refused(site, host):
    port = site[1]
    assert get(port, "/", host=host)[0] == 403 and get(port, "/api/version", host=host)[0] == 403


@pytest.mark.parametrize("host", ["localhost", "127.0.0.1", "[::1]", "LOCALHOST"])
def test_local_names_are_served(site, host):
    assert get(site[1], "/api/version", host=host)[0] == 200


def test_only_get_and_known_paths(site):
    port = site[1]
    for method in ("POST", "PUT", "DELETE", "PATCH", "HEAD", "OPTIONS"):
        assert get(port, "/", method=method)[0] == 405, method
    assert get(port, "/nothing")[0] == 404 and get(port, "/static/other.js")[0] == 404
    assert get(port, "/api/nothing?mode=paper")[0] == 404
    assert get(port, "/api/overview?mode=both")[0] == 400


def test_before_the_bot_has_a_database(site):
    cfg, port = site
    assert answer(port, "/api/version") == {"bot": None, "feed": None, "live_begun": False,
                                             "now": pytest.approx(time.time(), abs=5)}
    status, _, body = get(port, "/api/overview?mode=paper")
    assert status == 503 and json.loads(body) == {"error": "no-database"}
    assert not cfg.db_path.exists()


def test_views_follow_the_bots_writes_and_never_change_its_file(site):
    cfg, port = site
    store = Store(cfg.db_path)
    led = Ledger(store, "paper", cfg.paper_start_cash)
    led.apply(Fill(1_000.0, "paper", "conv", "S-TX", "d", "yes", "buy", 100, 0.5, "conv-entry"))
    v1 = answer(port, "/api/version")
    o = answer(port, "/api/overview?mode=paper")
    assert len(o["recent"]) == 1 and o["status"]["state"] == "stopped" and o["feed"]["state"] == "not installed"
    led.apply(Fill(1_010.0, "paper", "conv", "S-TX", "d", "yes", "sell", 100, 0.6, "conv-exit"))
    assert answer(port, "/api/version")["bot"] != v1["bot"]
    assert len(answer(port, "/api/overview?mode=paper")["recent"]) == 2  # the cache followed the change
    t = answer(port, "/api/trades?mode=paper")
    assert t["total"] == 2 and t["trades"][0]["profit"] == pytest.approx(10.0)
    store.db.close()  # the bot stops: its file is final
    before = hashlib.sha256(cfg.db_path.read_bytes()).hexdigest()
    for path in ROUTES:
        assert get(port, path)[0] == 200, path
    assert hashlib.sha256(cfg.db_path.read_bytes()).hexdigest() == before


def test_live_begun_follows_the_first_live_snapshot(site):
    cfg, port = site
    store = Store(cfg.db_path)
    assert answer(port, "/api/version")["live_begun"] is False
    store.record_equity(1_000.0, "live", 99_500.0, 0.0)
    assert answer(port, "/api/version")["live_begun"] is True


def test_the_feeds_counter_and_line(site):
    cfg, port = site
    Store(cfg.db_path).set_kv("a", "1")
    fs = FeedStore(cfg.feed_db_path)
    with fs.db:
        fs.db.execute("INSERT INTO feed_minutes (minute) VALUES (?)", (time.time() - 120,))
    assert isinstance(answer(port, "/api/version")["feed"], int)
    assert answer(port, "/api/overview?mode=paper")["feed"]["state"] == "recording"


def test_no_route_goes_to_the_network(site, monkeypatch):
    cfg, port = site
    Ledger(Store(cfg.db_path), "paper", cfg.paper_start_cash)

    def offline(*args, **kw):
        raise AssertionError("the dashboard went to the network")

    monkeypatch.setattr(httpx.Client, "send", offline)
    monkeypatch.setattr(httpx.AsyncClient, "send", offline)
    for path in ROUTES:
        assert get(port, path)[0] == 200, path


@pytest.mark.parametrize("error, status, kind", [(RuntimeError("secret text"), 500, "RuntimeError"),
                                                 (sqlite3.OperationalError("database is locked"), 503, "busy")])
def test_a_failing_view_answers_with_its_kind_only(site, monkeypatch, error, status, kind):
    cfg, port = site
    Store(cfg.db_path).set_kv("a", "1")

    def boom(*args):
        raise error

    monkeypatch.setitem(dash_server.VIEWS, "results", boom)
    got, _, body = get(port, "/api/results?mode=paper")
    assert got == status and json.loads(body) == {"error": kind}


def test_numbers_json_cannot_carry_become_null():
    assert dash_server.finite({"a": [float("nan"), 1.0, (float("inf"), 2)], "b": "x"}) == \
        {"a": [None, 1.0, [None, 2]], "b": "x"}


@pytest.mark.parametrize("host, ok", [("localhost:8080", True), ("127.0.0.1", True), ("[::1]:8080", True),
                                      ("LocalHost:1", True), (None, False), ("localhost@evil.example", False),
                                      ("evil.example:8080", False)])
def test_host_names(host, ok):
    assert dash_server.host_is_local(host) is ok


def test_settings_follow_the_env_file(tmp_path):
    env = tmp_path / ".env"
    env.write_text("SIG_API_KEY=old-key-0123456789\nTOURNAMENT_SLUG=t\n")
    base = load_settings(env_file=str(env))
    current = dash_server.settings_from_env(base, env)
    assert current() is base
    env.write_text("SIG_API_KEY=new-key-0123456789\nTOURNAMENT_SLUG=t\nSTAGE=live10\n")
    st = env.stat()
    os.utime(env, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000_000))
    assert (current().stage, current().sig_api_key) == ("live10", "new-key-0123456789")
    env.write_text("SIG_API_KEY=new-key-0123456789\nTOURNAMENT_SLUG=t\nSTAGE=bogus\n")
    os.utime(env, ns=(st.st_atime_ns, st.st_mtime_ns + 10_000_000_000))
    assert current().stage == "live10"  # a .env that does not load keeps the last good settings


def test_the_page_follows_new_settings_without_a_restart(tmp_path):
    secret = "new-telegram-token-0123456789"
    cfg = replace(CFG, db_path=tmp_path / "sigbot.db", feed_db_path=tmp_path / "feed.db", dash_port=0,
                  kill_file=tmp_path / "KILL")
    Store(cfg.db_path).record_event(time.time() - 5, "error", "crash", f"HTTPError: /bot{secret}/getUpdates")
    now = [cfg]
    server = dash_server.make_server(cfg, tmp_path, settings=lambda: now[0])
    stop = threading.Event()
    t = threading.Thread(target=dash_server.serve, args=(server, stop), daemon=True)
    t.start()
    try:
        port = server.server_address[1]
        first = answer(port, "/api/overview?mode=paper")["health"]
        assert first["gate"]["stage"] == "live10"
        now[0] = replace(cfg, telegram_token=secret, stage="live10")  # the owner rotated the token, went live
        again = answer(port, "/api/overview?mode=paper")["health"]  # the bot's database did not change
        assert secret not in json.dumps(again) and again["gate"]["stage"] == "live10"
        assert again["events"][0]["message"] == "HTTPError: /bot<secret>/getUpdates"
    finally:
        stop.set()
        t.join(5)
