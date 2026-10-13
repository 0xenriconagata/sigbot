"""`sigbot dash`: the dashboard's web server (spec 2c §3-6).

It listens on 127.0.0.1 only and answers GET requests addressed to this machine by name (localhost, 127.0.0.1,
[::1]): a web page in the owner's browser cannot read it through DNS rebinding. It reads the bot's and the feed's
databases with SQLite's read-only mode, recomputes a view only when the bot's database changed (one computation at
a time, shared by every request), and never builds an API client.
"""
from __future__ import annotations

import json
import logging
import math
import sqlite3
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Tuple
from urllib.parse import parse_qs, urlsplit

from ..config import ConfigError, Settings, load_settings
from ..store import Store, connect_read_only
from . import views

log = logging.getLogger(__name__)

STATIC = Path(__file__).with_name("static")
FILES = {"/": ("index.html", "text/html; charset=utf-8"),
         "/static/app.js": ("app.js", "text/javascript; charset=utf-8"),
         "/static/app.css": ("app.css", "text/css; charset=utf-8")}
VIEWS: Dict[str, Callable[..., Dict[str, Any]]] = {"overview": views.overview, "trades": views.trades_view,
                                                    "results": views.results_view}
MODES = ("live", "paper")
LOCAL_NAMES = {"localhost", "127.0.0.1", "[::1]"}
HEADERS = {"Content-Security-Policy": "default-src 'self'; frame-ancestors 'none'",
           "X-Content-Type-Options": "nosniff", "Cache-Control": "no-store", "Referrer-Policy": "no-referrer"}


def host_is_local(host: Optional[str]) -> bool:
    """A Host header that names this machine (any port): what the owner's SSH tunnel sends."""
    if not host:
        return False
    host = host.strip().lower()
    name = host[: host.find("]") + 1] if host.startswith("[") else host.split(":", 1)[0]
    return name in LOCAL_NAMES


def finite(value: Any) -> Any:
    """JSON the page can parse: NaN and infinities become null."""
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, dict):
        return {k: finite(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [finite(v) for v in value]
    return value


def _stamp(path: Path) -> Optional[Tuple[int, int]]:
    try:
        st = path.stat()
    except OSError:
        return None
    return st.st_mtime_ns, st.st_size


def settings_from_env(cfg: Settings, path: Path = Path(".env")) -> Callable[[], Settings]:
    """The settings, read again whenever .env changes (a new key, token or stage), so the page follows the bot
    without a restart and keeps blanking the current secrets. A .env that does not load keeps the last good ones."""
    state: Dict[str, Any] = {"stamp": _stamp(path), "cfg": cfg}

    def current() -> Settings:
        stamp = _stamp(path)
        if stamp != state["stamp"]:
            state["stamp"] = stamp
            try:
                state["cfg"] = load_settings(env_file=str(path))
            except ConfigError as e:
                log.warning("dashboard: .env changed but does not load (%s); keeping the last settings",
                            type(e).__name__)
        return state["cfg"]

    return current


class NoDatabase(Exception):
    """The bot has not created its database yet."""


class Dash:
    """The databases, opened read only on first use, and the views cached per change of the bot's database."""

    def __init__(self, cfg: Settings, clock: Callable[[], float] = time.time,
                 settings: Optional[Callable[[], Settings]] = None):
        self.cfg, self.clock = cfg, clock
        self.settings = settings or (lambda: cfg)
        self.lock = threading.Lock()
        self.store: Optional[Store] = None
        self.feed: Optional[sqlite3.Connection] = None
        self.cache: Dict[Tuple[str, str], Dict[str, Any]] = {}
        self.cached_at: Optional[int] = None
        self.live_begun, self.begun_at = False, None

    def _refresh(self) -> None:
        """New settings (see settings_from_env) drop the cached views: they hold the stage and the secrets."""
        cfg = self.settings()
        if cfg is not self.cfg:
            self.cfg, self.cache, self.cached_at = cfg, {}, None

    def _bot(self) -> Optional[Store]:
        if self.store is None and Path(self.cfg.db_path).is_file():
            self.store = Store.read_only(self.cfg.db_path)
        return self.store

    def _feed(self) -> Optional[sqlite3.Connection]:
        if self.feed is None and Path(self.cfg.feed_db_path).is_file():
            self.feed = connect_read_only(self.cfg.feed_db_path)
        return self.feed

    def version(self) -> Dict[str, Any]:
        with self.lock:
            self._refresh()
            store, feed = self._bot(), self._feed()
            bot = store.data_version() if store else None
            if store is not None and bot != self.begun_at:
                self.live_begun, self.begun_at = store.first_equity("live") is not None, bot
            return {"bot": bot, "feed": int(feed.execute("PRAGMA data_version").fetchone()[0]) if feed else None,
                    "live_begun": bool(store is not None and self.live_begun), "now": self.clock()}

    def view(self, name: str, mode: str) -> Dict[str, Any]:
        with self.lock:
            self._refresh()
            store = self._bot()
            if store is None:
                raise NoDatabase()
            v = store.data_version()
            if v != self.cached_at:
                self.cache, self.cached_at = {}, v
            if (name, mode) not in self.cache:
                self.cache[(name, mode)] = VIEWS[name](store, self.cfg, mode, self.clock())
            now = self.clock()
            return {**self.cache[(name, mode)], "now": now,
                    "status": views.section(views.status, store, self.cfg, now),
                    "feed": views.section(views.feed_status, self._feed(), now)}


def make_handler(dash: Dash, static: Path):
    class Handler(BaseHTTPRequestHandler):
        server_version = "sigbot-dash"
        sys_version = ""

        def log_message(self, fmt: str, *args: Any) -> None:  # a line per request would bury the useful ones
            pass

        def _send(self, code: int, body: bytes, ctype: str) -> None:
            self.send_response(code)
            for k, v in HEADERS.items():
                self.send_header(k, v)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _json(self, code: int, value: Any) -> None:
            self._send(code, json.dumps(finite(value), allow_nan=False).encode(), "application/json")

        def _api(self, fn: Callable[[], Dict[str, Any]]) -> None:
            try:
                self._json(200, fn())
            except NoDatabase:
                self._json(503, {"error": "no-database"})
            except sqlite3.OperationalError as e:  # busy or locked: the page keeps its numbers and asks again
                log.warning("database busy: %s", type(e).__name__)
                self._json(503, {"error": "busy"})
            except Exception as e:  # noqa: BLE001 - the kind reaches the page; the server's log has the rest
                log.exception("dashboard view failed")
                self._json(500, {"error": type(e).__name__})

        def do_GET(self) -> None:  # noqa: N802 - the name http.server calls
            if not host_is_local(self.headers.get("Host")):
                self._send(403, b"Forbidden", "text/plain; charset=utf-8")
                return
            url = urlsplit(self.path)
            if url.path in FILES:
                name, ctype = FILES[url.path]
                try:
                    body = (static / name).read_bytes()
                except OSError:
                    self._send(500, b"The page's files are missing: reinstall sigbot.", "text/plain; charset=utf-8")
                    return
                self._send(200, body, ctype)
            elif url.path == "/api/version":
                self._api(dash.version)
            elif url.path.startswith("/api/") and url.path[len("/api/"):] in VIEWS:
                mode = (parse_qs(url.query).get("mode") or ["paper"])[0]
                if mode not in MODES:
                    self._json(400, {"error": "mode must be live or paper"})
                    return
                self._api(lambda: dash.view(url.path[len("/api/"):], mode))
            else:
                self._send(404, b"Not found", "text/plain; charset=utf-8")

        def _refuse(self) -> None:
            self._send(405, b"Method not allowed", "text/plain; charset=utf-8")

        do_POST = do_PUT = do_DELETE = do_PATCH = do_HEAD = do_OPTIONS = _refuse  # noqa: N815

    return Handler


def make_server(cfg: Settings, static: Path = STATIC, clock: Callable[[], float] = time.time,
                settings: Optional[Callable[[], Settings]] = None) -> ThreadingHTTPServer:
    """Listening on 127.0.0.1:DASH_PORT (raises OSError when the port is taken). Port 0 picks a free one (tests).
    `settings`: where to read the current settings from (settings_from_env); `cfg` throughout without it."""
    server = ThreadingHTTPServer(("127.0.0.1", int(cfg.dash_port)), make_handler(Dash(cfg, clock, settings), static))
    server.daemon_threads = True
    return server


def serve(server: ThreadingHTTPServer, stop: threading.Event) -> None:
    """Answer requests until `stop` is set."""
    threading.Thread(target=lambda: (stop.wait(), server.shutdown()), daemon=True, name="dash-stop").start()
    try:
        server.serve_forever(poll_interval=0.5)
    finally:
        server.server_close()
