"""The realtime feed's view of the tournament's books (the API's Realtime docs, `POST /realtime/token`).

Each market's batches carry a revision. A revision at or below the last accepted one is a duplicate (its trades are
ignored); a `previousRevision` above it means batches were missed (a gap). A gap, a batch flagged `resyncRequired`
(too large to carry everything), a batch without a usable revision, a trade without a sequence, or a settlement
leaves the market's books that the batch did not carry in doubt ("stale"), until a newer book arrives or the REST
prices confirm them. Books apply by their engine version (`asOf`), newest wins, even from a duplicate batch; a book
held without a version gives way to any pushed one.

Only the feed's thread touches this object.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from ..sig.models import Book, MarketInfo, Quote, Version, _f, parse_instant

Top = Tuple[Optional[float], Optional[float], Optional[float], Optional[float]]  # bid, bid size, ask, ask size
SETTLE_S = 5.0  # a held book is compared with the REST prices only once it is at least this old
REST_CACHE_S = 2.0  # the REST prices can be this old (the API caches them)


def top(book: Book) -> Top:
    b = book.bids[0] if book.bids else None
    a = book.asks[0] if book.asks else None
    return (b.price if b else None, b.quantity if b else None, a.price if a else None, a.quantity if a else None)


def _prices(t: Top) -> Tuple[Optional[float], Optional[float]]:
    """A top's bid and ask, rounded off float noise, for comparing the feed with the REST prices."""
    return (None if t[0] is None else round(t[0], 4), None if t[2] is None else round(t[2], 4))


def _int(x: Any) -> Optional[int]:
    return x if isinstance(x, int) and not isinstance(x, bool) else None


@dataclass(frozen=True)
class Held:
    top: Top
    version: Optional[Version]  # None for a top read from the REST prices, which carry none
    received: float  # our clock when it arrived or was read
    source: str  # "push" or "rest"
    book: Optional[Book] = None  # the full depth, for pushed books


@dataclass(frozen=True)
class Trade:
    id: Optional[str]
    sequence: Optional[int]
    exchange_id: str
    market_id: str
    price: Optional[float]  # YES price
    quantity: Optional[float]
    executed_at: Optional[float]


@dataclass
class BatchResult:
    market_id: str
    duplicate: bool = False
    gap: bool = False
    too_large: bool = False  # resyncRequired
    unordered: bool = False  # no usable revision
    trades: List[Trade] = field(default_factory=list)
    changed: List[str] = field(default_factory=list)  # exchanges whose held book was replaced
    books: int = 0  # books the batch carried
    bad: int = 0  # books or trades that did not parse
    settled: List[str] = field(default_factory=list)  # settledWith of each marketSettled signal

    @property
    def no_sequence(self) -> bool:
        return any(t.sequence is None for t in self.trades)

    @property
    def in_doubt(self) -> bool:
        return self.gap or self.too_large or self.unordered or self.no_sequence or bool(self.settled)


@dataclass
class CheckResult:
    asked: int = 0
    compared: int = 0
    agreed: int = 0
    differed: List[Tuple[str, Top, Tuple[Optional[float], Optional[float]]]] = field(default_factory=list)
    applied: List[str] = field(default_factory=list)
    missing: int = 0


def _trade(d: Any, market_id: str) -> Optional[Trade]:
    if not isinstance(d, dict) or d.get("exchangeId") is None:
        return None
    return Trade(None if d.get("id") is None else str(d["id"]), _int(d.get("sequence")), str(d["exchangeId"]),
                 str(d.get("marketId") or market_id), _f(d.get("price")), _f(d.get("quantity")),
                 parse_instant(d.get("executedAt")))


class FeedState:
    def __init__(self) -> None:
        self.revisions: Dict[str, int] = {}  # last accepted revision per market
        self.books: Dict[str, Held] = {}  # per exchange
        self.stale: Dict[str, float] = {}  # exchange -> since when its book is in doubt
        self.exchanges: Dict[str, Tuple[str, ...]] = {}  # market -> its exchanges (catalog, then pushes)

    def set_markets(self, markets: Iterable[MarketInfo]) -> None:
        """The tournament's open markets (replacing the last list; pushes add to it)."""
        self.exchanges = {m.id: tuple(m.exchange_ids) for m in markets}

    def _note(self, market_id: str, exchange_id: str) -> None:
        if exchange_id not in self.exchanges.get(market_id, ()):
            self.exchanges[market_id] = self.exchanges.get(market_id, ()) + (exchange_id,)

    def known(self) -> List[str]:
        """Every exchange the feed knows of: the catalog's, then held and doubted ones."""
        out = dict.fromkeys(ex for exs in self.exchanges.values() for ex in exs)
        out.update(dict.fromkeys(self.books))
        out.update(dict.fromkeys(self.stale))
        return list(out)

    def fresh(self, exchange_id: str) -> bool:
        return exchange_id in self.books and exchange_id not in self.stale

    def mark_stale(self, exchange_ids: Iterable[str], now: float) -> None:
        for ex in exchange_ids:
            self.stale[ex] = now  # the latest doubt counts: a REST read must postdate it

    def mark_all_stale(self, now: float) -> None:
        """After a (re)subscription or a token refresh nothing held can be trusted until checked."""
        self.mark_stale(self.known(), now)

    def due(self, now: float, delay: float) -> List[str]:
        """Exchanges in doubt for at least `delay` (the REST prices have caught up with the doubt), oldest first."""
        return [ex for ex, since in sorted(self.stale.items(), key=lambda kv: kv[1]) if since <= now - delay]

    def _push(self, book: Book, now: float) -> bool:
        held = self.books.get(book.exchange_id)
        if held is not None and held.version is not None and (book.as_of is None or book.as_of <= held.version):
            return False
        self.books[book.exchange_id] = Held(top(book), book.as_of, now, "push", book)
        self.stale.pop(book.exchange_id, None)  # a pushed book is the whole current book
        return True

    def on_batch(self, market_id: str, batch: Dict[str, Any], now: float) -> BatchResult:
        r = BatchResult(market_id)
        carried = set()
        for d in batch.get("books") or []:
            try:
                book = Book.from_json(d)
            except (AttributeError, KeyError, TypeError, ValueError):
                r.bad += 1
                continue
            r.books += 1
            carried.add(book.exchange_id)
            self._note(market_id, book.exchange_id)
            if self._push(book, now):
                r.changed.append(book.exchange_id)
        delivery = batch.get("delivery") if isinstance(batch.get("delivery"), dict) else {}
        rev, prev = _int(delivery.get("revision")), _int(delivery.get("previousRevision"))
        last = self.revisions.get(market_id)
        if rev is None:
            r.unordered = True
        elif batch.get("resyncRequired"):
            r.too_large = True
            if last is None or rev > last:
                self.revisions[market_id] = rev
        elif last is not None and rev <= last:
            r.duplicate = True
            return r
        else:
            self.revisions[market_id] = rev
            r.gap = last is not None and (prev is None or prev > last)
        for d in batch.get("trades") or []:
            t = _trade(d, market_id)
            if t is None:
                r.bad += 1
                continue
            r.trades.append(t)
            self._note(t.market_id, t.exchange_id)
        for d in batch.get("marketSettled") or []:
            if isinstance(d, dict):
                r.settled.append(str(d.get("settledWith")))
        if r.in_doubt:
            self.mark_stale([ex for ex in self.exchanges.get(market_id, ()) if ex not in carried], now)
        return r

    def on_prices(self, asked: Sequence[str], quotes: Dict[str, Quote], requested_at: float,
                  now: float) -> CheckResult:
        """Compare the held books with REST prices read from `requested_at`, and take the REST price where the
        feed's is wrong or missing. A book pushed while the read was under way is newer than it: left alone."""
        c = CheckResult(asked=len(asked))
        for ex in asked:
            q = quotes.get(ex)
            if q is None:  # closed or settled: REST has nothing to say about it
                c.missing += 1
                self.books.pop(ex, None)
                self.stale.pop(ex, None)
                continue
            rest = _prices((q.bid, None, q.ask, None))
            held = self.books.get(ex)
            if held is not None and ex not in self.stale and held.received <= requested_at - SETTLE_S:
                c.compared += 1
                if _prices(held.top) == rest:
                    c.agreed += 1
                else:
                    c.differed.append((ex, held.top, rest))
            if held is None or held.received <= requested_at - REST_CACHE_S:
                if held is None or _prices(held.top) != rest:
                    self.books[ex] = Held((q.bid, None, q.ask, None), None, now, "rest")
                    c.applied.append(ex)
                if self.stale.get(ex, float("inf")) <= requested_at - REST_CACHE_S:
                    del self.stale[ex]
        return c
