from pathlib import Path

import pytest

from sigbot.config import ConfigError, load_settings

BASE = {"SIG_API_KEY": "k", "TOURNAMENT_SLUG": "midterms"}


def test_defaults():
    s = load_settings(BASE)
    assert s.stage == "paper"
    assert s.deploy_cap == 40_000.0
    assert s.live is False
    assert s.read_budget == 80
    assert s.sig_poll_s == 15.0 and s.kill_file == Path("data/KILL")
    assert s.db_path == Path("data/sigbot.db")


def test_overrides_are_typed():
    s = load_settings({**BASE, "STAGE": "live10", "READ_BUDGET": "60", "CASH_FLOOR": "15000",
                       "DB_PATH": "x.db", "TELEGRAM_CHAT_ID": "42"})
    assert s.stage == "live10" and s.deploy_cap == 10_000.0 and s.live
    assert s.read_budget == 60 and isinstance(s.read_budget, int)
    assert s.cash_floor == 15_000.0
    assert s.db_path == Path("x.db")
    assert s.telegram_chat_id == "42"


def test_missing_key():
    with pytest.raises(ConfigError, match="SIG_API_KEY"):
        load_settings({"TOURNAMENT_SLUG": "m"})


def test_bad_stage():
    with pytest.raises(ConfigError, match="STAGE"):
        load_settings({**BASE, "STAGE": "yolo"})


def test_bad_number():
    with pytest.raises(ConfigError, match="READ_BUDGET"):
        load_settings({**BASE, "READ_BUDGET": "lots"})


@pytest.mark.parametrize("name,value", [("SIG_POLL_S", "0"), ("SIG_POLL_S", "nan"), ("RACE_CAP_FRAC", "1.5"),
                                        ("CONV_KELLY", "-0.1"), ("MAX_BOOKS_PER_TICK", "-1")])
def test_out_of_range_values_rejected(name, value):
    with pytest.raises(ConfigError, match=name):
        load_settings({**BASE, name: value})
