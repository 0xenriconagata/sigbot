import pytest

from sigbot.catalog import Catalog, office, parse_title
from sigbot.sig.models import MarketInfo


@pytest.mark.parametrize("title,expected", [
    ("Will the Democratic Party win the PA-07 House race?", ("H-PA-07", "D")),
    ("Will the Republican Party win the AK-AL House race?", ("H-AK-AL", "R")),
    ("Will the Democratic Party win the Texas Senate?", ("S-TX", "D")),
    ("Will the Independent Party win the Nebraska Senate race?", ("S-NE", "I")),
    ("Will the Republican Party win the Ohio Senate special?", ("S-OH", "R")),
    ("Will the Democratic Party win the New Hampshire Governor?", ("G-NH", "D")),
    ("Will the Republican Party win the U.S. Senate?", ("CH-SENATE", "R")),
    ("will the democratic party win the U.S. House", ("CH-HOUSE", "D")),
    ("Will the Democratic Party win the Texas U.S. Senate race?", ("S-TX", "D")),
    ("Will the Republican Party win the Texas Senate seat?", ("S-TX", "R")),
    ("Will the Democratic Party win the Texas Senate race in 2026?", ("S-TX", "D")),
    ("Will the Democratic Party win the 2026 Texas Senate race?", ("S-TX", "D")),
    ("Will the Republican Party win the Texas gubernatorial race?", ("G-TX", "R")),
    ("Will the Republican Party win the Texas Governor's race?", ("G-TX", "R")),
    ("Will the Democratic Party win control of the U.S. House?", ("CH-HOUSE", "D")),
    ("Will the Democratic Party win the U.S. House of Representatives?", ("CH-HOUSE", "D")),
    ("Will the Democratic Party win the PA-07 House seat?", ("H-PA-07", "D")),
    ("Will the Democratic Party win Pennsylvania's 7th congressional district?", ("H-PA-07", "D")),
    ("Will the Democratic Party win control of the House?", ("CH-HOUSE", "D")),
    ("Will the Republican Party win Alaska's at-large House seat?", ("H-AK-AL", "R")),
    ("Will the Democratic Party win the Georgia Senate runoff?", ("S-GA", "D")),
    ("Will a Democrat win the Texas Senate race?", ("S-TX", "D")),
    ("Will the Democrats win the Texas Senate race?", ("S-TX", "D")),
    ("Will the Democratic candidate win the Texas Senate election?", ("S-TX", "D")),
    ("Will an Independent win the Nebraska Senate race?", ("S-NE", "I")),
    ("Will the Democratic Party win Pennsylvania’s 7th congressional district?", ("H-PA-07", "D")),
])
def test_parse_title(title, expected):
    assert parse_title(title) == expected


@pytest.mark.parametrize("title", ["Will turnout exceed 50%?", "Will the Democratic Party win Atlantis Senate?",
                                   "Will the Democratic Party win the Texas Senate by 5+ points?",
                                   "Will the Republican Party win 220+ House seats?",
                                   "Will the Republican Party win control of the Pennsylvania Senate?",
                                   "Will the Democratic Party win the XX-07 House race?",
                                   "Will the Democratic Party win the PA-00 House race?"])
def test_parse_title_rejects(title):
    assert parse_title(title) is None


def test_office():
    assert office("H-PA-07") == "house" and office("CH-SENATE") == "chamber" and office("G-PA") == "governor" and office("S-TX") == "senate"


def mi(i, title, exchanges=None):
    return MarketInfo(str(i), title, "open", tuple(exchanges if exchanges is not None else [str(100 + i)]), None)


def test_catalog_groups_legs_and_reports_unparsed():
    cat = Catalog.build([
        mi(1, "Will the Republican Party win the Texas Senate?"),
        mi(2, "Will the Democratic Party win the Texas Senate?"),
        mi(3, "Will turnout exceed 50%?"),
        mi(4, "Will the Democratic Party win the Texas Senate race?"),  # duplicate D leg
        mi(5, "Will the Democratic Party win the Ohio Senate?", exchanges=["a", "b"]),  # not binary
    ])
    race = cat.races["S-TX"]
    assert [l.party for l in race.legs] == ["R"]  # both D markets dropped: ambiguous
    assert set(cat.unparsed) == {"Will turnout exceed 50%?", "Will the Democratic Party win the Texas Senate?",
                                 "Will the Democratic Party win the Texas Senate race?",
                                 "Will the Democratic Party win the Ohio Senate?"}
    assert cat.by_exchange["101"].party == "R"
    assert cat.party_of_exchange() == {"101": "R"}


def test_catalog_keeps_settled_markets_for_lookup_but_not_as_races():
    settled = MarketInfo("9", "Will the Democratic Party win the Ohio Senate?", "settled", ("901",), "YES")
    cat = Catalog.build([mi(1, "Will the Republican Party win the Texas Senate?"), settled])
    assert "S-OH" not in cat.races and settled.title not in cat.unparsed
    assert cat.market_of_exchange["901"] is settled


def test_catalog_status_is_case_insensitive_and_empty_counts_as_open():
    cat = Catalog.build([MarketInfo("1", "Will the Republican Party win the Texas Senate?", "OPEN", ("101",), None),
                         MarketInfo("2", "Will the Democratic Party win the Texas Senate?", "", ("102",), None)])
    assert [l.party for l in cat.races["S-TX"].legs] == ["D", "R"]
