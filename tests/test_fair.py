import pytest

from sigbot.config import load_settings
from sigbot.fair import capped_shares, fair_value, logit, sigmoid, source_probs
from sigbot.refs.mapping import MapRow
from sigbot.refs.models import RefQuote

CFG = load_settings({"SIG_API_KEY": "k", "TOURNAMENT_SLUG": "t"})
NOW = 1000.0
ROWS = [MapRow("S-TX", "D", "KD", "PD"), MapRow("S-TX", "R", "KR", "PR")]


def kq(key, bid, ask, depth=1e6, t=NOW):
    return RefQuote("kalshi", key, bid, ask, depth, t)


def pq(key, bid, ask, depth=1e5, t=NOW):
    return RefQuote("poly", key, bid, ask, depth, t)


def test_two_sources_agree():
    quotes = {"KD": kq("KD", 0.62, 0.63), "KR": kq("KR", 0.36, 0.37),
              "PD": pq("PD", 0.62, 0.63), "PR": pq("PR", 0.37, 0.38)}
    fv = fair_value("S-TX", ROWS, quotes, NOW, CFG)
    assert fv.sources == ("kalshi", "poly")
    assert 0.99 <= fv.probs["D"] + fv.probs["R"] <= 1.0
    assert 0.62 < fv.probs["D"] < 0.63
    assert fv.uncertainty == pytest.approx(0.005 + fv.disagreement / 2)


def test_single_source_has_extra_uncertainty():
    quotes = {"KD": kq("KD", 0.62, 0.63), "KR": kq("KR", 0.36, 0.37)}
    fv = fair_value("S-TX", ROWS, quotes, NOW, CFG)
    assert fv.sources == ("kalshi",)
    assert fv.uncertainty == pytest.approx(0.005 + 0.01)


def test_wide_spread_or_thin_source_is_dropped():
    quotes = {"KD": kq("KD", 0.55, 0.65), "KR": kq("KR", 0.36, 0.37),
              "PD": pq("PD", 0.62, 0.63, depth=10), "PR": pq("PR", 0.37, 0.38)}
    assert fair_value("S-TX", ROWS, quotes, NOW, CFG) is None


def test_stale_quotes_ignored():
    quotes = {"KD": kq("KD", 0.62, 0.63, t=NOW - 500), "KR": kq("KR", 0.36, 0.37, t=NOW - 500)}
    assert fair_value("S-TX", ROWS, quotes, NOW, CFG) is None


def test_disagreement_means_no_fair_value():
    quotes = {"KD": kq("KD", 0.62, 0.63), "KR": kq("KR", 0.36, 0.37),
              "PD": pq("PD", 0.50, 0.51), "PR": pq("PR", 0.49, 0.50)}
    assert fair_value("S-TX", ROWS, quotes, NOW, CFG) is None


def test_unlisted_candidate_blocks_normalizing():
    quotes = {"KD": kq("KD", 0.40, 0.41), "KR": kq("KR", 0.40, 0.41)}  # 19% on someone unmapped
    assert source_probs(ROWS, quotes, "kalshi", CFG) is None


def test_long_shot_without_bid_and_three_way_race():
    rows = [MapRow("S-NE", "D", "", "PD"), MapRow("S-NE", "R", "", "PR"), MapRow("S-NE", "I", "", "PI")]
    quotes = {"PD": pq("PD", None, 0.002), "PR": pq("PR", 0.71, 0.72), "PI": pq("PI", 0.28, 0.29)}
    fv = fair_value("S-NE", rows, quotes, NOW, CFG)
    assert set(fv.probs) == {"D", "R", "I"}
    assert sum(fv.probs.values()) == pytest.approx(1.0)
    assert fv.probs["R"] == pytest.approx(0.715, abs=0.002)


def test_off_rows_are_ignored():
    rows = [MapRow("S-TX", "D", "KD", "", "off"), MapRow("S-TX", "R", "KR", "")]
    quotes = {"KD": kq("KD", 0.62, 0.63), "KR": kq("KR", 0.36, 0.37)}
    assert fair_value("S-TX", rows, quotes, NOW, CFG) is None  # one party left: cannot normalize


def test_mids_under_one_are_not_scaled_up():
    # Kalshi: D 0.605, R 0.365 → 3% on an unlisted candidate. The tournament's D market pays only if D wins,
    # so P(D) stays 0.605, not 0.605 / 0.97 = 0.624 (phantom edge of almost a whole entry bar).
    quotes = {"KD": kq("KD", 0.60, 0.61), "KR": kq("KR", 0.36, 0.37)}
    probs, _, _ = source_probs(ROWS, quotes, "kalshi", CFG)
    assert probs == {"D": pytest.approx(0.605), "R": pytest.approx(0.365)}


def test_overround_is_scaled_down():
    quotes = {"KD": kq("KD", 0.62, 0.63), "KR": kq("KR", 0.39, 0.40)}  # mids sum to 1.02
    probs, _, _ = source_probs(ROWS, quotes, "kalshi", CFG)
    assert probs["D"] == pytest.approx(0.625 / 1.02) and probs["D"] + probs["R"] == pytest.approx(1.0)


def test_one_tick_polymarket_book_cannot_dominate_kalshi():
    quotes = {"KD": kq("KD", 0.60, 0.62), "KR": kq("KR", 0.38, 0.40),  # 2-cent spreads
              "PD": pq("PD", 0.655, 0.66), "PR": pq("PR", 0.34, 0.345)}  # half-cent spreads, 5.5 pts higher
    fv = fair_value("S-TX", ROWS, quotes, NOW, CFG)
    # 1/spread² gives Polymarket 80% (its 0.005 spread is floored at 0.01); the cap holds it to 70%
    assert fv.probs["D"] == pytest.approx(sigmoid(0.3 * logit(0.61) + 0.7 * logit(0.6575)), abs=1e-4)


def test_capped_shares():
    assert capped_shares({"a": 16.0, "b": 1.0}) == {"a": pytest.approx(0.7), "b": pytest.approx(0.3)}
    assert capped_shares({"a": 1.0, "b": 1.0}) == {"a": pytest.approx(0.5), "b": pytest.approx(0.5)}
    assert capped_shares({"a": 3.0}) == {"a": pytest.approx(1.0)}


@pytest.mark.parametrize("ask", [0.045, 0.05])
def test_long_shot_up_to_five_cents_is_usable(ask):
    rows = [MapRow("S-NE", "D", "", "PD"), MapRow("S-NE", "R", "", "PR"), MapRow("S-NE", "I", "", "PI")]
    quotes = {"PD": pq("PD", None, ask), "PR": pq("PR", 0.70, 0.71), "PI": pq("PI", 0.26, 0.27)}
    probs, widest, _ = source_probs(rows, quotes, "poly", CFG)
    assert probs["D"] == pytest.approx(ask / 2) and widest == pytest.approx(ask / 2)


def test_crossed_or_nan_quotes_are_unusable():
    crossed = {"KD": kq("KD", 0.66, 0.60), "KR": kq("KR", 0.36, 0.37)}
    assert source_probs(ROWS, crossed, "kalshi", CFG) is None
    nan = {"KD": kq("KD", float("nan"), 0.63), "KR": kq("KR", 0.36, 0.37)}
    assert source_probs(ROWS, nan, "kalshi", CFG) is None


def test_rows_of_other_races_are_ignored():
    rows = ROWS + [MapRow("S-OH", "I", "KI", "")]
    quotes = {"KD": kq("KD", 0.62, 0.63), "KR": kq("KR", 0.36, 0.37), "KI": kq("KI", 0.40, 0.41)}
    assert set(fair_value("S-TX", rows, quotes, NOW, CFG).probs) == {"D", "R"}
