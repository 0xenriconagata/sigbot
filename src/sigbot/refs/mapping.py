"""Which Kalshi ticker and Polymarket token price each (race, party): data/mapping.csv.

`sigbot map` discovers rows automatically (status "auto"). Edit a row and set status "manual" to
pin it (discovery never overwrites manual rows), or "off" to ignore that party's reference prices.
"""
from __future__ import annotations

import csv
import json
import os
import re
from dataclasses import asdict, dataclass, fields
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

from ..catalog import STATES
from .kalshi import KalshiClient
from .polymarket import PolyClient

Key = Tuple[str, str]  # (race, party)
_SLUG_STATES = {name.lower().replace(" ", "-"): code for name, code in STATES.items()}


@dataclass(frozen=True)
class MapRow:
    race: str
    party: str
    kalshi: str = ""
    poly: str = ""
    status: str = "auto"  # auto | manual | off
    note: str = ""


COLUMNS = [f.name for f in fields(MapRow)]

STATUSES = ("auto", "manual", "off")


def load_mapping(path: Path) -> Dict[Key, MapRow]:
    """Rows keyed by (race, party). Tolerates Excel's byte-order mark and stray spaces or case. A blank status
    means auto; an unknown one is an error, because a mistyped "manual" must never let discovery overwrite a pin."""
    if not path.exists():
        return {}
    out: Dict[Key, MapRow] = {}
    with path.open(newline="", encoding="utf-8-sig") as fh:
        for r in csv.DictReader(fh):
            v = {c: (r.get(c) or "").strip() for c in COLUMNS}
            v["race"], v["party"] = v["race"].upper(), v["party"].upper()
            v["status"] = v["status"].lower() or "auto"
            if not v["race"] or not v["party"]:
                continue
            if v["status"] not in STATUSES:
                raise ValueError(f"{path}: row {v['race']}/{v['party']} has status {v['status']!r}; "
                                 f"use auto, manual or off")
            out[(v["race"], v["party"])] = MapRow(**v)
    return out


def save_mapping(path: Path, rows: Iterable[MapRow]) -> None:
    """Write through a temporary file, so a crash mid-write never loses hand-edited rows."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with tmp.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=COLUMNS)
        w.writeheader()
        for r in sorted(rows, key=lambda r: (r.race, r.party)):
            w.writerow(asdict(r))
    os.replace(tmp, path)


def by_race(mapping: Dict[Key, MapRow]) -> Dict[str, List[MapRow]]:
    out: Dict[str, List[MapRow]] = {}
    for (race, _), row in sorted(mapping.items()):
        out.setdefault(race, []).append(row)
    return out


def merge(existing: Dict[Key, MapRow], kalshi: Dict[Key, str], poly: Dict[Key, str]) -> Dict[Key, MapRow]:
    """Manual and off rows stay as they are; every other row is rebuilt from discovery."""
    out = {k: r for k, r in existing.items() if r.status in ("manual", "off")}
    for key in set(kalshi) | set(poly):
        if key not in out:
            out[key] = MapRow(key[0], key[1], kalshi.get(key, ""), poly.get(key, ""), "auto", "")
    return out


_PARTY_PATTERNS = (("D", r"\(D\)|\bDemocrat"), ("R", r"\(R\)|\bRepublican"), ("I", r"\(I\)|\bIndependent"))


def party_of(text: str) -> Optional[str]:
    """The one party a text names, or None when it names none or several (never guess between two)."""
    found = {code for code, pattern in _PARTY_PATTERNS if re.search(pattern, text, re.IGNORECASE)}
    return found.pop() if len(found) == 1 else None


# ---- Kalshi ----

def kalshi_series_for(race: str) -> List[str]:
    parts = race.split("-")
    if race == "CH-HOUSE":
        return ["CONTROLH"]
    if race == "CH-SENATE":
        return ["CONTROLS"]
    if parts[0] == "S":
        st = parts[1]
        return [f"SENATE{st}", f"SENATE{st}S", f"KXSENATE{st}", f"KXSENATE{st}S"]
    if parts[0] == "G":
        st = parts[1]
        return [f"GOVPARTY{st}", f"KXGOVPARTY{st}", f"KXGOV{st}"]
    if parts[0] == "H":
        st, d = parts[1], parts[2]
        n = str(int(d)) if d.isdigit() else d
        return list(dict.fromkeys([f"HOUSE{st}{n}", f"KXHOUSE{st}{n}", f"KXHOUSE{st}{d}", f"HOUSEPARTY-{st}{d}"]))
    return []


def kalshi_party(market: Dict[str, Any]) -> Optional[str]:
    suffix = str(market.get("ticker", "")).rsplit("-", 1)[-1]
    if suffix in ("D", "R", "I"):
        return suffix
    return party_of(str(market.get("yes_sub_title") or ""))


def _oi(event: Dict[str, Any]) -> float:
    return sum(float(m.get("open_interest_fp") or 0) for m in event.get("markets") or [])


_EVENT_2026 = re.compile(r"(?:^|-)(?:26|2026)(?:-|$)")


def event_is_2026(event: Dict[str, Any]) -> bool:
    """A series holds every cycle (CONTROLS-2026 and CONTROLS-2028): keep only the 2026 event."""
    return bool(_EVENT_2026.search(str(event.get("event_ticker", ""))))


def discover_kalshi(client: KalshiClient, races: Iterable[str]) -> Dict[Key, str]:
    known = set(client.series_tickers())
    out: Dict[Key, str] = {}
    for race in races:
        events = [e for s in kalshi_series_for(race) if s in known for e in client.open_events(s) if event_is_2026(e)]
        if not events:
            continue
        best = max(events, key=_oi)
        for m in best.get("markets") or []:
            party = kalshi_party(m)
            if party and (race, party) not in out:
                out[(race, party)] = m["ticker"]
    return out


# ---- Polymarket ----

def poly_race_key(slug: str) -> Optional[str]:
    if re.fullmatch(r"which-party-will-win-the-senate-in-2026(?:-\d+)?", slug):
        return "CH-SENATE"
    if re.fullmatch(r"which-party-will-win-the-house-in-2026(?:-\d+)?", slug):
        return "CH-HOUSE"
    m = (re.fullmatch(r"([a-z]{2})-(\d{1,2}|al)-house-election-winner(?:-\d+)?", slug)
         or re.fullmatch(r"which-party-will-win-the-house-race-for-the-([a-z]{2})-(\d{1,2}|al)-seat(?:-\d+)?", slug))
    if m:
        d = m.group(2).upper()
        return f"H-{m.group(1).upper()}-{d.zfill(2) if d.isdigit() else d}"
    m = re.fullmatch(r"([a-z-]+?)-(senate|governor)-(?:special-)?(?:election-)?winner(?:-2026)?(?:-\d+)?", slug)
    if m and m.group(1) in _SLUG_STATES:
        return f"{m.group(2)[0].upper()}-{_SLUG_STATES[m.group(1)]}"
    return None


def discover_poly(client: PolyClient, races: Iterable[str]) -> Dict[Key, str]:
    wanted = set(races)
    out: Dict[Key, str] = {}
    for event in client.midterm_events():
        race = poly_race_key(str(event.get("slug", "")))
        if race not in wanted:
            continue
        for m in event.get("markets") or []:
            if not m.get("active") or m.get("closed"):
                continue
            party = party_of(str(m.get("groupItemTitle") or "")) or party_of(str(m.get("question") or ""))
            tokens = json.loads(m.get("clobTokenIds") or "[]")
            outcomes = json.loads(m.get("outcomes") or "[]")
            if party and tokens and outcomes[:1] == ["Yes"]:
                out.setdefault((race, party), str(tokens[0]))
    return out
