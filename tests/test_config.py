from dataclasses import replace
from pathlib import Path

import pytest

from sigbot.config import ConfigError, check_dash, check_feed, load_settings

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
    s = load_settings({**BASE, "STAGE": "live40", "READ_BUDGET": "60", "CASH_FLOOR": "15000",
                       "DB_PATH": "x.db", "TELEGRAM_CHAT_ID": "42"})
    assert s.stage == "live40" and s.deploy_cap == 40_000.0 and s.live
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


def test_secrets_not_in_repr():
    s = load_settings({**BASE, "SIG_API_KEY": "SUPERSECRETKEY", "TELEGRAM_TOKEN": "123:BOTSECRET"})
    assert "SUPERSECRETKEY" not in repr(s) and "BOTSECRET" not in repr(s)
    assert s.sig_api_key == "SUPERSECRETKEY"


@pytest.mark.parametrize("name,value", [("SIG_POLL_S", "0"), ("SIG_POLL_S", "nan"), ("RACE_CAP_FRAC", "1.5"),
                                        ("FAV_CAP_FRAC", "-0.1"), ("MAX_BOOKS_PER_TICK", "-1"),
                                        ("ARB_MIN_PROFIT", "-0.005"), ("FAV_MIN_EDGE", "nan"), ("SIG_POLL_S", "inf"),
                                        ("CASH_FLOOR", "nan"), ("CASH_FLOOR", "-1"), ("READ_BUDGET", "500"),
                                        ("WRITE_BUDGET", "31")])
def test_out_of_range_values_rejected(name, value):
    with pytest.raises(ConfigError, match=name):
        load_settings({**BASE, name: value})


def test_feed_settings_and_the_shared_budget():
    s = load_settings(BASE)
    assert (s.feed_read_budget, s.feed_write_budget, s.feed_check_s, s.feed_keep_days) == (10, 2, 120.0, 14.0)
    assert s.feed_db_path == Path("data/feed.db") and s.feed_log_path == Path("data/feed.log")
    check_feed(s)  # the defaults fit beside the bot's
    check_feed(load_settings({**BASE, "READ_BUDGET": "60", "FEED_READ_BUDGET": "30"}))
    for (key, value), name in ((("FEED_READ_BUDGET", "20"), "FEED_READ_BUDGET"),  # 80 + 20 > 90
                               (("FEED_WRITE_BUDGET", "5"), "FEED_WRITE_BUDGET"),  # 25 + 5 > 28
                               (("READ_BUDGET", "90"), "FEED_READ_BUDGET"),  # the bot's own budget, raised
                               (("FEED_CHECK_S", "0"), "FEED_CHECK_S"), (("FEED_KEEP_DAYS", "0"), "FEED_KEEP_DAYS"),
                               (("FEED_READ_BUDGET", "0"), "FEED_READ_BUDGET")):
        s = load_settings({**BASE, key: value})  # a feed setting never stops the trader...
        with pytest.raises(ConfigError, match=name):
            check_feed(s)  # ...only the feed, when it starts


def test_dash_port_is_checked_only_by_the_dashboard():
    s = load_settings({**BASE, "DASH_PORT": "80"})  # the trader still starts with it
    assert s.dash_port == "80" and load_settings(BASE).dash_port == "8080"
    with pytest.raises(ConfigError, match="DASH_PORT"):
        check_dash(s)
    with pytest.raises(ConfigError, match="DASH_PORT"):
        check_dash(replace(s, dash_port=65536))
    check_dash(replace(s, dash_port=8080))


def test_a_dash_port_that_is_not_a_number_never_stops_the_trader():
    s = load_settings({**BASE, "DASH_PORT": "8o80"})  # the trader loads its settings as usual
    with pytest.raises(ConfigError, match="DASH_PORT"):
        check_dash(s)


def test_strategies_and_new_defaults():
    s = load_settings(BASE)
    assert s.enabled == {"arb", "fav"} and s.arb_cap_frac == 1.0 and s.net_cap_frac == 0.10
    assert (s.fav_cap_frac, s.fav_min_fair, s.fav_min_edge, s.fav_exit_fair, s.fav_stake_frac, s.fav_depth_frac) \
        == (0.40, 0.90, 0.015, 0.85, 0.02, 0.5)
    assert s.fav_skipped == {"AK", "AZ", "CA", "GA", "LA", "ME", "NV", "OR", "WA"}
    assert load_settings({**BASE, "STRATEGIES": " ARB, fav ,"}).enabled == {"arb", "fav"}
    assert load_settings({**BASE, "FAV_SKIP_STATES": "ca, nv"}).fav_skipped == {"CA", "NV"}
    assert load_settings({**BASE, "FAV_SKIP_STATES": ""}).fav_skipped == frozenset()  # FAV_SKIP_STATES= clears it
    assert load_settings({**BASE, "CASH_FLOOR": ""}).cash_floor == 0.0  # an empty number keeps its default


@pytest.mark.parametrize("name,value", [("STRATEGIES", "arb,yolo"), ("STRATEGIES", "arb,conv"),
                                        ("FAV_SKIP_STATES", "CA,XX"),
                                        ("FAV_EXIT_FAIR", "0.95"), ("FAV_MIN_FAIR", "1.5"),
                                        ("FAV_STAKE_FRAC", "-0.1")])
def test_bad_strategy_settings_are_refused(name, value):
    with pytest.raises(ConfigError, match=name):
        load_settings({**BASE, name: value})


@pytest.mark.parametrize("stage, arb, fav, base", [
    ("paper", 24_000, 16_000, 40_000), ("live40", 24_000, 16_000, 40_000),
    ("live80", 64_000, 16_000, 40_000), ("live100", 84_000, 16_000, 40_000)])
def test_baskets_get_what_the_favourites_cap_leaves(stage, arb, fav, base):
    s = load_settings({"SIG_API_KEY": "k", "TOURNAMENT_SLUG": "t", "STAGE": stage})
    assert (s.arb_cap, s.fav_cap, s.fav_base) == (arb, fav, base)


def test_switched_off_favourites_leave_their_room_to_baskets():
    s = load_settings({"SIG_API_KEY": "k", "TOURNAMENT_SLUG": "t", "STAGE": "live80", "STRATEGIES": "arb"})
    assert (s.fav_cap, s.arb_cap) == (0, 80_000)


def test_election_night_gap_and_exit_settings():
    s = load_settings(BASE)
    assert (s.fav_max_gap, s.fav_exit_under_fair) == (0.20, 0.0)
    for name in ("FAV_MAX_GAP", "FAV_EXIT_UNDER_FAIR"):
        with pytest.raises(ConfigError, match=name):
            load_settings({**BASE, name: "1.5"})


NIGHT = {"STAGE": "live100", "CASH_FLOOR": "0", "FAV_MIN_FAIR": "0.97", "FAV_STAKE_FRAC": "0.04",
         "FAV_SIZING_CAP": "100000", "FAV_MAX_GAP": "0.35", "FAV_EXIT_UNDER_FAIR": "0.01", "SIG_POLL_S": "5",
         "REF_POLL_S": "5", "MAX_BOOKS_PER_TICK": "3", "MAX_ORDERS_PER_TICK": "2", "NET_CAP_FRAC": "0.20",
         "DAILY_LOSS_FRAC": "0.05", "FAV_SKIP_STATES": ""}


def test_the_election_night_profile_loads():
    """deploy/election-night.env.example, as the live100 review's section 4 lists it."""
    s = load_settings({**BASE, **NIGHT})
    assert (s.fav_base, s.fav_cap, s.arb_cap, s.fav_skipped) == (100_000, 40_000, 60_000, frozenset())
    assert s.fav_base * s.fav_stake_frac == 4_000 and s.max_orders_per_tick * 60 / s.sig_poll_s <= s.write_budget


def test_fav_sizing_cap_must_be_positive():
    with pytest.raises(ConfigError, match="FAV_SIZING_CAP"):
        load_settings({"SIG_API_KEY": "k", "TOURNAMENT_SLUG": "t", "FAV_SIZING_CAP": "0"})
