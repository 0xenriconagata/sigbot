from dataclasses import replace

from sigbot.feed.state import CheckResult, Held, Trade
from sigbot.feed.store import MIN_FREE_BYTES, FeedStore, Minute

T0 = 1_792_000_000.0
DAY = 86400.0
H = Held((0.41, 100.0, 0.44, 200.0), (500, T0), T0, "push")
TR = Trade("t1", 9, "11", "1", 0.44, 10.0, T0 - 1)


def store(tmp_path, free=10 ** 12):
    return FeedStore(tmp_path / "feed.db", free_bytes=lambda: free)


def test_tops_are_recorded_only_when_they_change(tmp_path):
    st = store(tmp_path)
    assert st.record(T0, [("11", H)], []) == 1
    assert st.record(T0 + 1, [("11", replace(H, version=(501, T0 + 1), received=T0 + 1))], []) == 0  # same top
    assert st.record(T0 + 2, [("11", replace(H, top=(0.42, 100.0, 0.44, 200.0), received=T0 + 2))], []) == 1
    assert st.record(T0 + 3, [("12", Held((0.55, None, 0.60, None), None, T0 + 3, "rest"))], []) == 1
    rows = st.db.execute("SELECT recv, exchange_id, bid, bid_qty, seq, engine_at, source FROM feed_tops").fetchall()
    assert rows == [(T0, "11", 0.41, 100.0, 500, T0, "push"), (T0 + 2, "11", 0.42, 100.0, 500, T0, "push"),
                    (T0 + 3, "12", 0.55, None, None, None, "rest")]


def test_trades_events_minutes_and_checks(tmp_path):
    st = store(tmp_path)
    assert st.record(T0, [], [TR]) == 1
    st.event(T0, "gap", "market 1")
    st.minute(Minute(T0, up_s=60.0, messages=3, bytes=900, max_bytes=500))
    st.check(T0, CheckResult(asked=2, compared=1, agreed=1, applied=["12"], missing=0))
    assert st.db.execute("SELECT recv, trade_id, seq, exchange_id, market_id, price, qty, executed_at "
                         "FROM feed_trades").fetchall() == [(T0, "t1", 9, "11", "1", 0.44, 10.0, T0 - 1)]
    assert st.db.execute("SELECT * FROM feed_events").fetchall() == [(T0, "gap", "market 1")]
    assert st.db.execute("SELECT minute, up_s, messages, max_bytes FROM feed_minutes").fetchall() == [
        (T0, 60.0, 3, 500)]
    assert st.db.execute("SELECT * FROM feed_checks").fetchall() == [(T0, 2, 1, 1, 1, 0)]


def test_old_rows_are_pruned(tmp_path):
    st = store(tmp_path)
    old = T0 - 15 * DAY
    for ts in (old, T0):
        st.record(ts, [(f"x{ts}", replace(H, received=ts))], [TR])
        st.event(ts, "subscribed")
        st.minute(Minute(ts, messages=1))
        st.check(ts, CheckResult(asked=1))
    assert st.prune(T0 - 14 * DAY) == 5
    for table in ("feed_tops", "feed_trades", "feed_events", "feed_minutes", "feed_checks"):
        assert st.db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 1


def test_recording_pauses_when_the_disk_is_nearly_full(tmp_path):
    free = [10 ** 12]
    st = FeedStore(tmp_path / "feed.db", free_bytes=lambda: free[0])
    free[0] = MIN_FREE_BYTES - 1
    assert st.check_disk() is False and st.record(T0, [("11", H)], [TR]) == 0
    st.event(T0, "disconnect", "x")  # events and counters go on
    assert st.db.execute("SELECT COUNT(*) FROM feed_events").fetchone()[0] == 1
    free[0] = 10 ** 12
    assert st.check_disk() is True and st.record(T0, [("11", H)], [TR]) == 2
