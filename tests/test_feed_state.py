from sigbot.feed.state import REST_CACHE_S, SETTLE_S, FeedState
from sigbot.sig.api import iso
from sigbot.sig.models import MarketInfo, Quote

T0 = 1_792_000_000.0


def book(ex, bid, ask, seq, at=T0, qty=100):
    return {"exchangeId": int(ex), "asOf": None if seq is None else {"sequence": seq, "at": iso(at)},
            "nextExpiryAt": None, "bids": [] if bid is None else [{"price": bid, "quantity": qty}],
            "asks": [] if ask is None else [{"price": ask, "quantity": qty}]}


def batch(rev, prev, books=(), trades=(), **extra):
    return {"trades": list(trades), "books": list(books), "bookDirty": [], "marketSettled": [],
            "delivery": {"model": "best-effort-authoritative-resync", "revision": rev, "previousRevision": prev},
            **extra}


def trade(seq, ex="11", price=0.44):
    return {"id": None if seq is None else f"t{seq}", "sequence": seq, "exchangeId": ex, "marketId": "1",
            "price": price, "quantity": 10, "executedAt": iso(T0)}


def state():
    s = FeedState()
    s.set_markets([MarketInfo("1", "D", "open", ("11", "13"), None), MarketInfo("2", "R", "open", ("12",), None)])
    return s


def test_books_apply_by_version_newest_wins():
    s = state()
    r = s.on_batch("1", batch(1, 0, [book("11", 0.41, 0.44, 500)]), T0)
    assert r.changed == ["11"] and r.books == 1 and s.books["11"].top == (0.41, 100.0, 0.44, 100.0)
    assert s.books["11"].version[0] == 500 and s.books["11"].source == "push" and s.books["11"].book is not None
    r = s.on_batch("1", batch(2, 1, [book("11", 0.30, 0.50, 499)]), T0 + 1)  # an older version arriving late
    assert r.changed == [] and s.books["11"].top[0] == 0.41
    s.on_batch("1", batch(3, 2, [book("11", 0.42, 0.44, 501)]), T0 + 2)
    assert s.books["11"].top[0] == 0.42 and s.books["11"].received == T0 + 2


def test_a_duplicate_revision_still_applies_its_books_but_not_its_trades():
    s = state()
    s.on_batch("1", batch(5, 4, trades=[trade(1)]), T0)
    r = s.on_batch("1", batch(5, 4, [book("11", 0.41, 0.44, 600)], trades=[trade(1)]), T0 + 1)
    assert r.duplicate and r.trades == [] and r.changed == ["11"] and s.revisions["1"] == 5


def test_a_gap_puts_the_books_the_batch_did_not_carry_in_doubt():
    s = state()
    s.on_batch("1", batch(5, 4), T0)
    r = s.on_batch("1", batch(8, 7, [book("11", 0.41, 0.44, 700)]), T0 + 1)
    assert r.gap and r.in_doubt and s.revisions["1"] == 8 and s.stale == {"13": T0 + 1}  # 11 came whole
    assert not s.on_batch("1", batch(9, 8), T0 + 2).gap


def test_the_first_batch_of_a_market_cannot_show_a_gap():
    s = state()
    r = s.on_batch("2", batch(40, 39), T0)
    assert not r.gap and not r.in_doubt and s.revisions["2"] == 40 and s.stale == {}


def test_resync_required_in_compact_form():
    s = state()
    s.on_batch("1", batch(5, 4), T0)
    r = s.on_batch("1", {"resyncRequired": True, "delivery": {"revision": 6, "previousRevision": 5}}, T0 + 1)
    assert r.too_large and s.revisions["1"] == 6 and set(s.stale) == {"11", "13"}
    s.on_batch("1", {"resyncRequired": True, "delivery": {"revision": 4, "previousRevision": 3}}, T0 + 2)
    assert s.revisions["1"] == 6  # a revision never moves back


def test_a_trade_without_a_sequence_and_a_batch_without_a_revision_are_in_doubt():
    s = state()
    r = s.on_batch("1", batch(1, 0, trades=[trade(None)]), T0)
    assert r.no_sequence and r.trades[0].id is None and set(s.stale) == {"11", "13"}
    s2 = state()
    r = s2.on_batch("1", {"trades": [], "books": [], "delivery": {"revision": "7"}}, T0)
    assert r.unordered and "1" not in s2.revisions and set(s2.stale) == {"11", "13"}


def test_unparseable_items_are_counted_not_raised():
    s = state()
    r = s.on_batch("1", batch(1, 0, books=[{"exchangeId": 11, "bids": [{"price": "x"}]}, "junk"],
                              trades=["junk", {"price": 1}]), T0)
    assert r.bad == 4 and r.books == 0 and r.trades == [] and s.books == {}


def test_a_pushed_book_without_a_version_replaces_only_an_unversioned_one():
    s = state()
    s.on_batch("1", batch(1, 0, [book("11", 0.41, 0.44, None)]), T0)
    assert s.books["11"].version is None and s.books["11"].top[0] == 0.41
    s.on_batch("1", batch(2, 1, [book("11", 0.42, 0.44, 5)]), T0 + 1)
    s.on_batch("1", batch(3, 2, [book("11", 0.30, 0.44, None)]), T0 + 2)
    assert s.books["11"].top[0] == 0.42


def test_pushes_name_markets_the_catalog_did_not():
    s = state()
    s.on_batch("3", batch(1, 0, [book("31", 0.20, 0.25, 9)]), T0)
    assert s.exchanges["3"] == ("31",) and "31" in s.known()
    s.on_batch("3", batch(5, 4), T0 + 1)
    assert s.stale == {"31": T0 + 1}


def test_a_settled_market_puts_its_books_in_doubt():
    s = state()
    r = s.on_batch("2", batch(1, 0, marketSettled=[{"marketId": "2", "settledWith": "YES"}]), T0)
    assert r.settled == ["YES"] and s.stale == {"12": T0}


def test_rest_prices_fill_in_and_settle_doubts():
    s = state()
    s.mark_all_stale(T0)
    q = {"11": Quote("11", "1", 0.40, 0.45, None), "12": Quote("12", "2", 0.55, 0.60, None)}
    c = s.on_prices(["11", "12", "13"], q, T0 + REST_CACHE_S, T0 + 3)
    assert c.asked == 3 and c.applied == ["11", "12"] and c.missing == 1 and c.compared == 0 and s.stale == {}
    assert s.books["11"].top == (0.40, None, 0.45, None) and s.books["11"].source == "rest" and s.fresh("11")
    assert "13" not in s.books


def test_a_doubt_newer_than_the_rest_read_stays():
    s = state()
    s.mark_stale(["11"], T0 + 1)
    s.on_prices(["11"], {"11": Quote("11", "1", 0.40, 0.45, None)}, T0 + 2, T0 + 3)  # REST may predate the doubt
    assert "11" in s.stale and not s.fresh("11")


def test_the_check_compares_only_books_held_as_current():
    s = state()
    s.on_batch("1", batch(1, 0, [book("11", 0.41, 0.44, 500)]), T0)
    s.on_batch("2", batch(1, 0, [book("12", 0.55, 0.60, 900)]), T0)
    s.mark_stale(["12"], T0)
    q = {"11": Quote("11", "1", 0.40, 0.45, None), "12": Quote("12", "2", 0.50, 0.60, None)}
    c = s.on_prices(["11", "12"], q, T0 + SETTLE_S, T0 + 6)
    assert (c.compared, c.agreed) == (1, 0) and c.differed == [("11", (0.41, 100.0, 0.44, 100.0), (0.40, 0.45))]
    assert c.applied == ["11", "12"] and s.books["11"].version is None and s.stale == {}


def test_matching_prices_keep_the_pushed_book():
    s = state()
    s.on_batch("1", batch(1, 0, [book("11", 0.40, 0.45, 500)]), T0)
    c = s.on_prices(["11"], {"11": Quote("11", "1", 0.40, 0.45, None)}, T0 + SETTLE_S, T0 + 6)
    assert (c.compared, c.agreed, c.applied) == (1, 1, []) and s.books["11"].version[0] == 500


def test_a_book_pushed_during_the_rest_read_is_kept():
    s = state()
    s.on_batch("1", batch(1, 0, [book("11", 0.41, 0.44, 500)]), T0 + 10)
    c = s.on_prices(["11"], {"11": Quote("11", "1", 0.40, 0.45, None)}, T0 + 9, T0 + 11)
    assert c.compared == 0 and c.applied == [] and s.books["11"].top[0] == 0.41


def test_due_waits_for_the_rest_cache_and_orders_by_age():
    s = state()
    s.mark_stale(["13"], T0 + 2)
    s.mark_stale(["11"], T0)
    assert s.due(T0 + 4, 3.0) == ["11"] and s.due(T0 + 5, 3.0) == ["11", "13"]
