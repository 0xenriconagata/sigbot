import pytest

from sigbot.feed import report
from sigbot.feed.store import FeedStore

T0 = 1_792_000_000.0
HEALTHY = (0.4,) * 25 + (0.6,) * 20 + (2.5,) * 5  # 50 timed book changes


def seed(st, days=2.0, up=1.0, agree=(990, 1000), lat=(0.4, 0.6, 2.5)):
    """`days` of minutes (10 messages, 3 books, 1 trade each), three pushed book changes received `lat` seconds
    after their engine version, one REST check (agreed, compared), and two subscriptions with one drop between."""
    n = int(days * 1440)
    st.db.executemany("INSERT INTO feed_minutes VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                      [(T0 + i * 60, 60.0 * up, 10, 5000, 9000, 4, 3, 1, 0, 0, 0) for i in range(n)])
    end = T0 + n * 60
    tops = [(end - 100 + i, "11", 0.4, 1, 0.45, 1, i, end - 100 + i - x, "push") for i, x in enumerate(lat)]
    st.db.executemany("INSERT INTO feed_tops VALUES (?,?,?,?,?,?,?,?,?)", tops)
    st.db.execute("INSERT INTO feed_checks VALUES (?,?,?,?,?,?)", (end, 240, agree[1], agree[0], 3, 0))
    st.event(T0, "subscribed")
    st.event(T0 + 3600, "disconnect", "heartbeat not answered")
    st.event(T0 + 3601, "subscribed")
    return end


def test_nothing_recorded_yet(tmp_path):
    assert report.text(FeedStore(tmp_path / "feed.db"), T0).startswith("No feed recorded yet")


def test_a_healthy_feed_is_ready(tmp_path):
    st = FeedStore(tmp_path / "feed.db")
    end = seed(st, lat=HEALTHY)
    out = report.text(st, end + 30, 12_300_000)
    assert "(2.0 days)" in out and "Subscribed 100.0% of that time: 2 subscriptions, 1 dropped" in out
    assert "10.0 messages a minute (busiest minute 10, largest message 9 KB); 3.0 books and 1.0 trades" in out
    assert "median 0.60 s, 95% 2.50 s, max 2.50 s over 50 book changes" in out
    assert "99.0% of 1,000 comparisons" in out and "feed.db 12.3 MB" in out
    assert out.splitlines()[-1] == "Ready for election night: YES"


def test_a_weak_feed_is_not_ready_and_says_why(tmp_path):
    st = FeedStore(tmp_path / "feed.db")
    end = seed(st, days=0.5, up=0.9, agree=(900, 1000), lat=(1.0, 4.0, 5.0))
    last = report.text(st, end).splitlines()[-1]
    assert last.startswith("Ready for election night: NOT YET - 0.5 days recorded (need 1)")
    assert "subscribed 90.0% of the time (need 99%)" in last and "95% latency 5.00 s (need <= 3 s)" in last
    assert "agreement 90.0% (need 98%)" in last


def test_clock_skew_can_make_latency_negative(tmp_path):
    st = FeedStore(tmp_path / "feed.db")
    end = seed(st, lat=(-0.5, -0.2, 0.1))
    n, median, p95, top = report.latency(st, end - 3600)
    assert n == 3 and median == pytest.approx(-0.2) and p95 == pytest.approx(0.1) == top
    assert "median -0.20 s, 95% 0.10 s" in report.text(st, end)


def test_a_feed_that_stopped_is_not_ready(tmp_path):
    st = FeedStore(tmp_path / "feed.db")
    end = seed(st, lat=HEALTHY)
    out = report.text(st, end + 20 * 3600)  # the service died 20 hours ago
    assert "last record 20.0 h ago" in out and "Subscribed 70.6% of that time" in out
    assert out.splitlines()[-1].startswith("Ready for election night: NOT YET - nothing recorded for 20.0 h")


def test_a_verdict_needs_enough_evidence(tmp_path):
    st = FeedStore(tmp_path / "feed.db")
    end = seed(st)  # three timed book changes
    assert report.text(st, end).splitlines()[-1] == (
        "Ready for election night: NOT YET - 3 book changes timed in the last 24 h (need 50)")
