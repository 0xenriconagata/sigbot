import json

import pytest

from sigbot.refs.mapping import (MapRow, by_race, discover_kalshi, discover_poly, event_is_2026, kalshi_series_for,
                                 load_mapping, merge, party_of, poly_race_key, save_mapping)


def test_party_of():
    assert party_of("James Talarico (D)") == "D"
    assert party_of("Will the Republicans win the Texas Senate race in 2026?") == "R"
    assert party_of("Dan Osborn (I)") == "I"
    assert party_of("Person A") is None
    assert party_of("Will Republican X defeat Democrat Y?") is None


def test_kalshi_series_for():
    assert kalshi_series_for("S-TX") == ["SENATETX", "SENATETXS", "KXSENATETX", "KXSENATETXS"]
    assert kalshi_series_for("H-MI-07") == ["HOUSEMI7", "KXHOUSEMI7", "KXHOUSEMI07", "HOUSEPARTY-MI07"]
    assert kalshi_series_for("CH-HOUSE") == ["CONTROLH"]


@pytest.mark.parametrize("slug,race", [
    ("texas-senate-election-winner", "S-TX"),
    ("new-hampshire-governor-winner-2026", "G-NH"),
    ("ca-22-house-election-winner", "H-CA-22"),
    ("which-party-will-win-the-house-race-for-the-ca-27-seat", "H-CA-27"),
    ("which-party-will-win-the-senate-in-2026", "CH-SENATE"),
    ("ohio-senate-special-election-winner", "S-OH"),
    ("pa-07-house-margin-of-victory-2026", None),
    ("atlantis-senate-election-winner", None),
    ("which-party-will-win-the-senate-in-2026-2", "CH-SENATE"),
    ("which-party-will-win-the-senate-in-2026-seat-count", None),
])
def test_poly_race_key(slug, race):
    assert poly_race_key(slug) == race


class FakeKalshi:
    def series_tickers(self):
        return ["SENATETX", "KXSENATETX", "CONTROLH"]

    def open_events(self, s):
        if s == "SENATETX":
            return [{"event_ticker": "SENATETX-26", "markets": [
                        {"ticker": "SENATETX-26-D", "open_interest_fp": "100"},
                        {"ticker": "SENATETX-26-R", "open_interest_fp": "100"}]},
                    {"event_ticker": "SENATETX-28", "markets": [  # the next cycle, deeper: must be ignored
                        {"ticker": "SENATETX-28-D", "open_interest_fp": "900"},
                        {"ticker": "SENATETX-28-R", "open_interest_fp": "900"}]}]
        if s == "KXSENATETX":
            return [{"event_ticker": "KXSENATETX-26", "markets": [
                        {"ticker": "KXSENATETX-26-TAL", "yes_sub_title": "Talarico (D)", "open_interest_fp": "5"}]}]
        return []


def test_discover_kalshi_picks_deepest_2026_event():
    out = discover_kalshi(FakeKalshi(), ["S-TX", "S-OH"])
    assert out == {("S-TX", "D"): "SENATETX-26-D", ("S-TX", "R"): "SENATETX-26-R"}


def test_event_is_2026():
    assert event_is_2026({"event_ticker": "CONTROLS-2026"}) and event_is_2026({"event_ticker": "SENATETX-26"})
    assert not event_is_2026({"event_ticker": "CONTROLS-2028"}) and not event_is_2026({"event_ticker": "SENATETX-28"})
    assert not event_is_2026({})


class FakePoly:
    def midterm_events(self):
        return [{"slug": "texas-senate-election-winner", "markets": [
            {"active": True, "closed": False, "groupItemTitle": "James Talarico (D)",
             "clobTokenIds": json.dumps(["yesD", "noD"]), "outcomes": json.dumps(["Yes", "No"])},
            {"active": True, "closed": False, "groupItemTitle": "Ken Paxton (R)",
             "clobTokenIds": json.dumps(["yesR", "noR"]), "outcomes": json.dumps(["Yes", "No"])},
            {"active": False, "closed": False, "groupItemTitle": "Person A",
             "clobTokenIds": json.dumps(["a", "b"]), "outcomes": json.dumps(["Yes", "No"])}]},
            {"slug": "blue-wave-in-2026", "markets": []}]


def test_discover_poly():
    assert discover_poly(FakePoly(), ["S-TX"]) == {("S-TX", "D"): "yesD", ("S-TX", "R"): "yesR"}


def test_mapping_roundtrip_and_merge(tmp_path):
    path = tmp_path / "mapping.csv"
    existing = {("S-TX", "D"): MapRow("S-TX", "D", "OLD-D", "", "manual", "pinned"),
                ("S-TX", "R"): MapRow("S-TX", "R", "OLD-R", "", "auto", ""),
                ("S-OH", "D"): MapRow("S-OH", "D", "", "", "off", "bad source")}
    merged = merge(existing, {("S-TX", "D"): "NEW-D", ("S-TX", "R"): "NEW-R"}, {("S-TX", "R"): "tokR"})
    assert merged[("S-TX", "D")].kalshi == "OLD-D"  # manual kept
    assert merged[("S-TX", "R")] == MapRow("S-TX", "R", "NEW-R", "tokR", "auto", "")
    assert merged[("S-OH", "D")].status == "off"
    save_mapping(path, merged.values())
    assert load_mapping(path) == merged
    assert [r.party for r in by_race(merged)["S-TX"]] == ["D", "R"]
    assert not (tmp_path / "mapping.csv.tmp").exists()


def test_blank_status_reads_as_auto(tmp_path):
    path = tmp_path / "m.csv"
    path.write_text("race,party,kalshi,poly,status,note\nS-TX,D,KD,PD,,\n", encoding="utf-8")
    assert load_mapping(path)[("S-TX", "D")].status == "auto"


def test_bom_spaces_and_case_are_tolerated_and_blank_keys_dropped(tmp_path):
    path = tmp_path / "m.csv"
    path.write_text("﻿race,party,kalshi,poly,status,note\n s-tx ,d, KD ,PD, Manual ,pin\n,R,K,P,auto,\n",
                    encoding="utf-8")
    assert load_mapping(path) == {("S-TX", "D"): MapRow("S-TX", "D", "KD", "PD", "manual", "pin")}


def test_unknown_status_is_an_error(tmp_path):
    path = tmp_path / "m.csv"
    path.write_text("race,party,kalshi,poly,status,note\nS-TX,D,KD,PD,maybe,\n", encoding="utf-8")
    with pytest.raises(ValueError, match="status"):
        load_mapping(path)
