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
