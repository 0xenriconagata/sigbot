"""Telegram: alerts to your phone, and a few commands to control the bot remotely.

Only messages from TELEGRAM_CHAT_ID are obeyed. Without a token the bot just logs.
Commands: /status  /pause (no new entries; exits go on)  /resume  /stop (pause + pull resting orders)
/pause and /stop are saved in the store, so a restart (a crash, a reboot, an update) keeps them until /resume.
"""
from __future__ import annotations

import logging
import threading
import time
from typing import Callable, Dict, List, Optional, Tuple

import httpx

log = logging.getLogger(__name__)
API = "https://api.telegram.org"


class Control:
    """Flags set from Telegram (another thread) and read by the engine. With a store, `paused` and `stopped`
    survive a restart; a cancel request is for the running process only (live start-up cancels everything anyway)."""

    def __init__(self, store=None) -> None:
        self._store = store
        self._paused = store is not None and store.get_kv("control:paused") == "1"
        self._stopped = store is not None and store.get_kv("control:stopped") == "1"
        self._cancel_requested = False
        self._lock = threading.Lock()

    def _save(self, name: str, value: bool) -> None:
        if self._store is not None:
            self._store.set_kv(f"control:{name}", "1" if value else "0")

    @property
    def paused(self) -> bool:
        return self._paused

    @paused.setter
    def paused(self, value: bool) -> None:
        self._paused = bool(value)
        self._save("paused", self._paused)

    @property
    def stopped(self) -> bool:
        return self._stopped

    @stopped.setter
    def stopped(self, value: bool) -> None:
        self._stopped = bool(value)
        self._save("stopped", self._stopped)

    def request_cancel(self) -> None:
        with self._lock:
            self._cancel_requested = True

    def take_cancel(self) -> bool:
        """True once per request; a request landing during the hand-over is never lost."""
        with self._lock:
            requested, self._cancel_requested = self._cancel_requested, False
        return requested


class _RedactToken(logging.Filter):
    """httpx logs every request URL at INFO, and the URL holds the bot token."""

    def __init__(self, token: str):
        super().__init__()
        self.token = token

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            text = record.getMessage()
        except Exception:  # a malformed record is the handler's to report, never the caller's
            return True
        if self.token in text:
            record.msg, record.args = text.replace(self.token, "<token>"), ()
        return True


class Telegram:
    def __init__(self, token: str, chat_id: str, http: Optional[httpx.Client] = None,
                 clock: Callable[[], float] = time.time):
        self.token = token
        self.chat_id = str(chat_id)
        self.enabled = bool(token and chat_id)
        self.http = http or httpx.Client(timeout=35.0)  # long-poll
        self.send_http = http or httpx.Client(timeout=5.0)  # a slow Telegram must not stall a trading cycle
        self.clock = clock
        self._last_alert: Dict[str, float] = {}
        httpx_log = logging.getLogger("httpx")
        if token and not any(isinstance(f, _RedactToken) and f.token == token for f in httpx_log.filters):
            httpx_log.addFilter(_RedactToken(token))

    def redact(self, text: str) -> str:
        """httpx error messages embed the URL, which holds the bot token: never let it reach a log."""
        return text.replace(self.token, "<token>") if self.token else text

    def send(self, text: str) -> None:
        log.info("notify: %s", text)
        if not self.enabled:
            return
        try:
            r = self.send_http.post(f"{API}/bot{self.token}/sendMessage",
                                    json={"chat_id": self.chat_id, "text": text[:4000]})
            if r.status_code >= 400:
                log.warning("telegram send failed: HTTP %s", r.status_code)
        except Exception as e:  # an alert must never break a trading cycle
            log.warning("telegram send failed: %s", self.redact(str(e)))

    def alert(self, kind: str, text: str, every: float = 600.0) -> None:
        """Send at most one alert of each kind per `every` seconds."""
        now = self.clock()
        if now - self._last_alert.get(kind, -1e18) < every:
            return
        self._last_alert[kind] = now
        self.send(text)

    def poll(self, offset: int, timeout: int = 25) -> Tuple[List[Tuple[str, str]], int]:
        """New (chat id, text) messages and the next offset."""
        r = self.http.get(f"{API}/bot{self.token}/getUpdates", params={"offset": offset, "timeout": timeout})
        r.raise_for_status()
        out = []
        for u in r.json().get("result") or []:
            offset = max(offset, int(u["update_id"]) + 1)
            msg = u.get("message") or {}
            if msg.get("text"):
                out.append((str((msg.get("chat") or {}).get("id")), str(msg["text"])))
        return out, offset


def handle_command(text: str, control: Control, status: Callable[[], str]) -> str:
    cmd = text.strip().split()[0].lower().split("@")[0] if text.strip() else ""
    if cmd == "/status":
        return status()
    if cmd == "/pause":
        control.paused = True
        return "Paused: no new entries. Exits continue. /resume to restart."
    if cmd == "/resume":
        control.paused = control.stopped = False
        return "Resumed."
    if cmd == "/stop":
        control.paused = control.stopped = True
        control.request_cancel()
        return "Stopped: no new entries, resting orders pulled. /resume to restart."
    return "Commands: /status /pause /resume /stop"


class CommandListener(threading.Thread):
    def __init__(self, tg: Telegram, control: Control, status: Callable[[], str],
                 sleep: Callable[[float], None] = time.sleep):
        super().__init__(daemon=True, name="telegram")
        self.tg, self.control, self.status, self.sleep = tg, control, status, sleep
        self.offset = 0

    def step(self) -> None:
        messages, self.offset = self.tg.poll(self.offset)
        for chat, text in messages:
            if chat != self.tg.chat_id:
                log.warning("ignored telegram message from chat %s", chat)
                continue
            try:
                reply = handle_command(text, self.control, self.status)
            except Exception as e:  # one failing command must not drop the ones after it (a /stop)
                log.warning("telegram command failed: %s: %s", type(e).__name__, self.tg.redact(str(e)))
                reply = "Command failed; see the log."
            self.tg.send(reply)

    def run(self) -> None:
        while self.tg.enabled:
            try:
                self.step()
            except Exception as e:  # keep listening whatever happens
                log.warning("telegram poll failed: %s: %s", type(e).__name__, self.tg.redact(str(e)))
                self.sleep(5)
