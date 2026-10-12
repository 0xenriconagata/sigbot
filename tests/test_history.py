import httpx
import respx

from sigbot import history
from sigbot.config import load_settings
from sigbot.refs.kalshi import BASE as KBASE, KalshiClient
from sigbot.refs.mapping import MapRow
from sigbot.sig.client import SigError
from sigbot.sig.models import Candle

CFG = load_settings({"SIG_API_KEY": "k", "TOURNAMENT_SLUG": "t"})
H = 3600.0


def kalshi_candle(end, bid, ask):
    return {"end_period_ts": end, "yes_bid": {"close_dollars": bid}, "yes_ask": {"close_dollars": ask},
            "price": {"close_dollars": None}, "volume_fp": "0"}


@respx.mock
def test_kalshi_candles_are_hourly_bid_ask_closes_with_empty_sides_as_none():
    route = respx.get(f"{KBASE}/series/SENATETX/markets/SENATETX-26-D/candlesticks").mock(
        return_value=httpx.Response(200, json={"ticker": "SENATETX-26-D", "candlesticks": [
            kalshi_candle(7200, "0.6300", "0.6400"), kalshi_candle(10800, "0.0000", "1.0000")]}))
    k = KalshiClient(http=httpx.Client(base_url=KBASE), sleep=lambda s: None)
    pts = k.candles("SENATETX-26-D", 0.0, 20_000.0)
    params = route.calls[0].request.url.params
    assert (params["start_ts"], params["end_ts"], params["period_interval"]) == ("0", "20000", "60")
    assert pts == [(7200.0, 0.63, 0.64), (10800.0, None, None)]


def test_tournament_candles_become_end_of_hour_trade_prices():
    candles = [Candle(0.0, 0.50), Candle(H, None), Candle(2 * H, 0.55)]
    assert history.sig_points(candles) == [(H, 0.50, 0.50), (3 * H, 0.55, 0.55)]


class FakeSig:
    def __init__(self, candles, fail=()):
        self.candles, self.fail = candles, set(fail)
        self.reads = []

    def price_history(self, exchange_id, start, resolution="1h", limit=1000):
        self.reads.append(exchange_id)
        if exchange_id in self.fail:
            raise SigError(404, "NOT_FOUND", "no such exchange")
        return self.candles.get(exchange_id, [])


class FakeKalshi:
    def __init__(self, points):
        self.points = points

    def candles(self, ticker, start, end, period=60):
        return self.points.get(ticker, [])


def test_a_gap_closed_by_the_tournament_moving_shows_in_the_summary():
    # Kalshi steady at 0.63; the tournament trades at 0.55, then catches up to 0.625
    sig = FakeSig({"d": [Candle(0.0, 0.55), Candle(H, 0.56), Candle(2 * H, 0.625)], "r": []})
    kal = FakeKalshi({"KD": [(H, 0.62, 0.64), (2 * H, 0.62, 0.64), (3 * H, 0.62, 0.64)]})
    mapping = {"S-TX": [MapRow("S-TX", "D", "KD", "PD"), MapRow("S-TX", "R", "KR", "PR")]}
    out = history.run(sig, kal, mapping, {"S-TX": {"D": "d", "R": "r"}}, CFG, start=0.0, now=10 * H)
    assert "1 gap episodes" in out and "did 100% of the closing" in out
    assert sig.reads == ["d", "r"]


def test_a_party_whose_history_cannot_be_read_is_skipped_and_counted():
    sig = FakeSig({}, fail={"d"})
    mapping = {"S-TX": [MapRow("S-TX", "D", "KD", "PD"), MapRow("S-TX", "R", "", "PR"),
                        MapRow("S-TX", "I", "KI", "PI", status="off")]}
    out = history.run(sig, FakeKalshi({}), mapping, {"S-TX": {"D": "d", "R": "r", "I": "i"}}, CFG, start=0.0,
                      now=H)
    assert "1 parties could not be read" in out and sig.reads == ["d"]  # R has no Kalshi ticker, I is off
