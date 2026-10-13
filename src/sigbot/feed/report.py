"""`sigbot feed-report`: what the realtime feed recorder has seen (data/feed.db) and whether it is ready to carry
election night (Plan 3). It reads only the recordings: no API call."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import List, Optional, Tuple

from .store import FeedStore

DAY = 86400.0
READY_DAYS = 1.0
READY_UP = 0.99
READY_P95_S = 3.0
READY_AGREE = 0.98
READY_SAMPLES = 50  # timed book changes, and comparisons, before the verdict means anything
READY_FRESH_S = 600.0  # the last recorded minute must be this recent: a stopped feed is not ready
PUSHED = "FROM feed_tops WHERE source = 'push' AND engine_at IS NOT NULL AND recv >= ?"


def _utc(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


def latency(store: FeedStore, since: float) -> Optional[Tuple[int, float, float, float]]:
    """(book changes, median, 95th percentile, max) of receipt time minus the engine's book version time since
    `since`. Our clock and the engine's can differ a little, so a value can even be negative."""
    n = store.db.execute(f"SELECT COUNT(*) {PUSHED}", (since,)).fetchone()[0]
    if not n:
        return None

    def at(q: float) -> float:
        return store.db.execute(f"SELECT recv - engine_at AS l {PUSHED} ORDER BY l LIMIT 1 OFFSET ?",
                                (since, min(n - 1, int(q * n)))).fetchone()[0]

    return n, at(0.5), at(0.95), at(1.0)


def _ago(seconds: float) -> str:
    return f"{seconds / 60:.0f} min" if seconds < 7200 else f"{seconds / 3600:.1f} h"


def text(store: FeedStore, now: float, size_bytes: int = 0) -> str:
    db = store.db
    first, last, up, msgs, peak, biggest, books, trades, gaps, too_large = db.execute(
        "SELECT MIN(minute), MAX(minute), SUM(up_s), SUM(messages), MAX(messages), MAX(max_bytes), SUM(books), "
        "SUM(trades), SUM(gaps), SUM(too_large) FROM feed_minutes").fetchone()
    if first is None:
        return "No feed recorded yet: is the sigbot-feed service running? (systemctl status sigbot-feed)"
    end = last + 60
    idle = max(0.0, now - end)  # since the last recorded minute: time the feed was not even running counts
    span = max(now, end) - first
    minutes, days, uptime = (end - first) / 60, span / DAY, (up or 0.0) / span
    kinds = dict(db.execute("SELECT kind, COUNT(*) FROM feed_events GROUP BY kind").fetchall())
    refreshed = db.execute("SELECT COUNT(*) FROM feed_events WHERE kind = 'token' AND detail = 'refreshed'"
                           ).fetchone()[0]
    compared, agreed = db.execute("SELECT COALESCE(SUM(compared), 0), COALESCE(SUM(agreed), 0) FROM feed_checks"
                                  ).fetchone()
    tops = db.execute("SELECT COUNT(*) FROM feed_tops").fetchone()[0]
    n_trades = db.execute("SELECT COUNT(*) FROM feed_trades").fetchone()[0]
    lat = latency(store, now - DAY)
    lines = [
        f"Feed recorded from {_utc(first)} to {_utc(end)} ({days:.1f} days); last record {_ago(idle)} ago",
        f"Subscribed {uptime:.1%} of that time: {kinds.get('subscribed', 0)} subscriptions, "
        f"{kinds.get('disconnect', 0) + kinds.get('error', 0)} dropped, {kinds.get('refused', 0)} refused joins, "
        f"{refreshed} token refreshes",
        f"Traffic: {msgs / minutes:.1f} messages a minute (busiest minute {peak}, largest message "
        f"{biggest / 1024:.0f} KB); {books / minutes:.1f} books and {trades / minutes:.1f} trades a minute",
        f"Revision gaps: {gaps}; batches too large to carry everything: {too_large}; trades without a sequence: "
        f"{kinds.get('no-sequence', 0)}; unexpected messages: {kinds.get('unknown', 0) + kinds.get('bad-message', 0)}",
        "Latency, book version to receipt (last 24 h): " + (
            "no pushed book changes" if lat is None else
            f"median {lat[1]:.2f} s, 95% {lat[2]:.2f} s, max {lat[3]:.2f} s over {lat[0]:,} book changes"),
        "Agreement with the REST prices (books the feed held as current for 5 s or more): " + (
            "no comparisons yet" if not compared else f"{agreed / compared:.1%} of {compared:,} comparisons"),
        f"Recorded: {tops:,} top-of-book changes, {n_trades:,} trades; feed.db {size_bytes / 1e6:.1f} MB",
    ]
    fails: List[str] = []
    if idle > READY_FRESH_S:
        fails.append(f"nothing recorded for {_ago(idle)} (is sigbot-feed running?)")
    if days < READY_DAYS:
        fails.append(f"{days:.1f} days recorded (need {READY_DAYS:.0f})")
    if uptime < READY_UP:
        fails.append(f"subscribed {uptime:.1%} of the time (need {READY_UP:.0%})")
    if lat is None or lat[0] < READY_SAMPLES:
        fails.append(f"{0 if lat is None else lat[0]} book changes timed in the last 24 h (need {READY_SAMPLES})")
    if lat is not None and lat[2] > READY_P95_S:
        fails.append(f"95% latency {lat[2]:.2f} s (need <= {READY_P95_S:.0f} s)")
    if compared < READY_SAMPLES:
        fails.append(f"{compared} comparisons with the REST prices (need {READY_SAMPLES})")
    elif agreed / compared < READY_AGREE:
        fails.append(f"agreement {agreed / compared:.1%} (need {READY_AGREE:.0%})")
    lines.append("Ready for election night: " + ("YES" if not fails else "NOT YET - " + "; ".join(fails)))
    return "\n".join(lines)
