import pytest

from sigbot.analyze import episodes, run, summary
from sigbot.refs.mapping import MapRow
from sigbot.store import Store


def test_episode_closed_by_the_tournament_moving():
    ref = [(0, 0.60, 0.62), (7200, 0.60, 0.62)]  # reference mid 0.61 throughout
    sig = [(0, 0.60, 0.62), (100, 0.55, 0.57), (3700, 0.58, 0.60), (3800, 0.60, 0.62)]
    eps = episodes("S-TX/D", sig, ref)
    assert len(eps) == 1
    e = eps[0]
    assert e.gap0 == pytest.approx(-0.05) and e.closed_after_h == pytest.approx((3800 - 100) / 3600)
    assert e.by_sig == pytest.approx(1.0)
    assert "1 gap episodes" in summary(eps) and "100% of the closing" in summary(eps)


def test_episode_closed_by_the_reference_moving_and_one_left_open():
    sig = [(0, 0.50, 0.52)]
    ref = [(0, 0.56, 0.58), (3600, 0.51, 0.53), (7200, 0.60, 0.62)]
    eps = episodes("x", sig, ref)
    assert [e.closed_after_h for e in eps] == [pytest.approx(1.0), None]
    assert eps[0].by_sig == pytest.approx(0.0) and eps[1].observed_h == 0.0


def test_run_reads_the_store():
    store = Store(":memory:")
    store.db.executemany("INSERT INTO sig_quotes VALUES (?,?,?,?,?)", [(0, "d", 0.50, 0.52, None), (10, "d", 0.60, 0.62, None)])
    store.db.executemany("INSERT INTO ref_quotes VALUES (?,?,?,?,?,?)", [(0, "kalshi", "KD", 0.60, 0.62, 1e6)])
    out = run(store, {"S-TX": [MapRow("S-TX", "D", "KD", "")]}, {"S-TX": {"D": "d"}})
    assert "1 gap episodes" in out
    assert "No gap episodes" in run(store, {}, {})


def test_a_tournament_moving_away_gets_no_credit_for_the_closing():
    sig = [(0, 0.49, 0.51), (3600, 0.39, 0.41)]  # tournament mid 0.50 → 0.40: away from the reference
    ref = [(0, 0.55, 0.57), (3600, 0.40, 0.42)]  # reference mid 0.56 → 0.41: it did all of the closing
    eps = episodes("x", sig, ref)
    assert eps[0].closed_after_h == pytest.approx(1.0) and eps[0].by_sig == 0.0


def test_a_gap_that_stays_open_counts_until_the_end_of_observation():
    eps = episodes("x", [(0, 0.50, 0.52)], [(0, 0.56, 0.58)], end_ts=30 * 3600)  # 6 points, never changes again
    assert eps[0].closed_after_h is None and eps[0].observed_h == pytest.approx(30.0)
    assert "closed within 24 h: 0 of 1" in summary(eps)


def test_run_measures_open_gaps_to_the_last_heartbeat():
    store = Store(":memory:")
    store.db.executemany("INSERT INTO sig_quotes VALUES (?,?,?,?,?)", [(0, "d", 0.50, 0.52, None)])
    store.db.executemany("INSERT INTO ref_quotes VALUES (?,?,?,?,?,?)", [(0, "kalshi", "KD", 0.60, 0.62, 1e6)])
    store.record_equity(30 * 3600, "paper", 1000.0, 0.0)
    out = run(store, {"S-TX": [MapRow("S-TX", "D", "KD", "")]}, {"S-TX": {"D": "d"}})
    assert "closed within 24 h: 0 of 1" in out
