import sqlite3

import pytest

from sigbot.store import Store, connect_read_only


def bot_db(tmp_path):
    w = Store(tmp_path / "sigbot.db")
    w.set_kv("a", "1")
    return w


def test_a_read_only_store_refuses_writes(tmp_path):
    w = bot_db(tmp_path)
    ro = Store.read_only(tmp_path / "sigbot.db")
    assert ro.get_kv("a") == "1"
    with pytest.raises(sqlite3.OperationalError, match="readonly"):
        ro.set_kv("a", "2")
    assert w.get_kv("a") == "1"


def test_a_missing_database_is_not_created(tmp_path):
    with pytest.raises(FileNotFoundError):
        Store.read_only(tmp_path / "none.db")
    with pytest.raises(FileNotFoundError):
        connect_read_only(tmp_path / "none.db")
    assert list(tmp_path.iterdir()) == []


def test_the_change_counter_moves_when_the_bot_commits(tmp_path):
    w = bot_db(tmp_path)
    ro = Store.read_only(tmp_path / "sigbot.db")
    v = ro.data_version()
    assert ro.data_version() == v
    w.set_kv("a", "2")
    assert ro.data_version() != v and ro.get_kv("a") == "2"


def test_a_database_whose_writer_has_closed_is_still_readable(tmp_path):
    w = bot_db(tmp_path)
    w.db.close()  # the bot stopped cleanly: SQLite folded the WAL into the file and removed it
    before = (tmp_path / "sigbot.db").read_bytes()
    ro = Store.read_only(tmp_path / "sigbot.db")
    assert ro.get_kv("a") == "1"
    ro.db.close()
    assert (tmp_path / "sigbot.db").read_bytes() == before


def test_equity_series_in_time_order(tmp_path):
    w = bot_db(tmp_path)
    w.record_equity(20.0, "paper", 90.0, 15.0)
    w.record_equity(10.0, "paper", 100.0, 0.0)
    w.record_equity(15.0, "live", 5.0, 0.0)
    assert w.equity_series("paper") == [(10.0, 100.0), (20.0, 105.0)]
    assert w.equity_series("paper", since=15.0) == [(20.0, 105.0)]
