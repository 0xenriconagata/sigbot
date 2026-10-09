"""Turn the tournament's market titles into races.

Each race is listed as one binary market per party, e.g.
"Will the Democratic Party win the PA-07 House race?" → race "H-PA-07", party "D".
Race keys: S-TX (Senate), G-PA (Governor), H-PA-07 (House seat), CH-HOUSE / CH-SENATE (chambers).
The patterns accept the usual variants ("Democrats", "a Democrat", "U.S. Senate race", "Senate seat",
"gubernatorial race", "control of the U.S. House", "Pennsylvania's 7th congressional district",
"in 2026", "special", "runoff"). `sigbot check` lists any title that still does not parse, or that is ambiguous.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Dict, Iterable, List, Optional, Tuple

from .sig.models import MarketInfo

STATES = {
    "Alabama": "AL", "Alaska": "AK", "Arizona": "AZ", "Arkansas": "AR", "California": "CA", "Colorado": "CO",
    "Connecticut": "CT", "Delaware": "DE", "Florida": "FL", "Georgia": "GA", "Hawaii": "HI", "Idaho": "ID",
    "Illinois": "IL", "Indiana": "IN", "Iowa": "IA", "Kansas": "KS", "Kentucky": "KY", "Louisiana": "LA",
    "Maine": "ME", "Maryland": "MD", "Massachusetts": "MA", "Michigan": "MI", "Minnesota": "MN",
    "Mississippi": "MS", "Missouri": "MO", "Montana": "MT", "Nebraska": "NE", "Nevada": "NV",
    "New Hampshire": "NH", "New Jersey": "NJ", "New Mexico": "NM", "New York": "NY", "North Carolina": "NC",
    "North Dakota": "ND", "Ohio": "OH", "Oklahoma": "OK", "Oregon": "OR", "Pennsylvania": "PA",
    "Rhode Island": "RI", "South Carolina": "SC", "South Dakota": "SD", "Tennessee": "TN", "Texas": "TX",
    "Utah": "UT", "Vermont": "VT", "Virginia": "VA", "Washington": "WA", "West Virginia": "WV",
    "Wisconsin": "WI", "Wyoming": "WY",
}
CHAMBERS = {"U.S. House": "CH-HOUSE", "U.S. Senate": "CH-SENATE"}
PARTIES = {"democrat": "D", "republican": "R", "independent": "I", "libertarian": "L", "green": "G"}
_STATES_LOWER = {name.lower(): code for name, code in STATES.items()}
_STATE_CODES = set(STATES.values())
_TITLE = re.compile(
    r"^Will (?:the |an? )?(Democrat|Republican|Independent|Libertarian|Green)(?:ic)?(?:s| Party| candidate| nominee)?"
    r" win (control of )?(?:the )?(?:2026 )?(.+?)(?: in 2026)?\??\s*$", re.IGNORECASE)
_SUFFIX = r"(?: seat| race| election| contest| runoff| district)?(?: in 2026)?"
_HOUSE = re.compile(r"([A-Z]{2})-(\d{1,2}|AL)(?: House)?(?: seat| race| district| election)?", re.IGNORECASE)
_DISTRICT = re.compile(r"(.+?)'s (\d{1,2})(?:st|nd|rd|th) (?:congressional )?district", re.IGNORECASE)
_AT_LARGE = re.compile(r"(.+?)(?:'s)? at-large (?:House |congressional )?(?:seat|district|race)", re.IGNORECASE)
_STATEWIDE = re.compile(r"(.+?) (?:U\.S\. )?(Senate|Governor(?:'s)?|gubernatorial)(?: special)?" + _SUFFIX,
                        re.IGNORECASE)


def _state(name: str) -> Optional[str]:
    return _STATES_LOWER.get(name.strip().lower())


def parse_title(title: str) -> Optional[Tuple[str, str]]:
    """Title → (race key, party code), or None if the title is not a race market."""
    m = _TITLE.match(title.strip().replace("'", "'"))
    if not m:
        return None
    party, control, target = PARTIES[m.group(1).lower()], m.group(2), m.group(3).strip()
    chamber = re.sub(r"^U\.S\. ", "", target, flags=re.IGNORECASE)
    chamber = re.sub(r" of Representatives$", "", chamber, flags=re.IGNORECASE)
    if chamber.lower() in ("house", "senate"):
        return f"CH-{chamber.upper()}", party
    if control:  # "control of" only names a chamber; "control of the Pennsylvania Senate" is a state legislature
        return None
    h = _HOUSE.fullmatch(target)
    if h:
        state, district = h.group(1).upper(), h.group(2).upper()
        if state not in _STATE_CODES or district in ("0", "00"):
            return None
        return f"H-{state}-{district.zfill(2) if district.isdigit() else district}", party
    d = _DISTRICT.fullmatch(target)
    if d and (code := _state(d.group(1))) and int(d.group(2)) >= 1:
        return f"H-{code}-{d.group(2).zfill(2)}", party
    a = _AT_LARGE.fullmatch(target)
    if a and (code := _state(a.group(1))):
        return f"H-{code}-AL", party
    s = _STATEWIDE.fullmatch(target)
    if s and (code := _state(s.group(1))):
        return f"{s.group(2)[0].upper()}-{code}", party
    return None


def office(race_key: str) -> str:
    return {"S": "senate", "G": "governor", "H": "house", "CH": "chamber"}[race_key.split("-")[0]]


@dataclass(frozen=True)
class Leg:
    race: str
    party: str
    market_id: str
    exchange_id: str
    title: str


@dataclass(frozen=True)
class Race:
    key: str
    legs: Tuple[Leg, ...]

    def leg(self, party: str) -> Optional[Leg]:
        return next((l for l in self.legs if l.party == party), None)


class Catalog:
    def __init__(self, races: Dict[str, Race], unparsed: List[str], markets: Iterable[MarketInfo] = ()):
        self.races = races
        self.unparsed = unparsed
        self.by_exchange: Dict[str, Leg] = {l.exchange_id: l for r in races.values() for l in r.legs}
        self.market_of_exchange: Dict[str, MarketInfo] = {ex: m for m in markets for ex in m.exchange_ids}

    @classmethod
    def build(cls, markets: Iterable[MarketInfo]) -> "Catalog":
        """Races from the markets that are open for trading; every market (any status) is kept in
        `market_of_exchange`, so a settled market's outcome can be looked up for the holdings.
        Two open markets that parse to the same race and party are both left out (listed in `unparsed`), so no contract is ever chosen by page order."""
        markets = list(markets)
        candidates: Dict[Tuple[str, str], List[MarketInfo]] = {}
        unparsed: List[str] = []
        for m in markets:
            if m.status.lower() not in ("open", ""):
                continue
            parsed = parse_title(m.title)
            if parsed is None or len(m.exchange_ids) != 1:
                unparsed.append(m.title)
                continue
            candidates.setdefault(parsed, []).append(m)
        legs: Dict[str, Dict[str, Leg]] = {}
        for (key, party), ms in candidates.items():
            if len(ms) > 1:  # two markets claim the same race and party: never pick one by page order
                unparsed += [m.title for m in ms]
                continue
            legs.setdefault(key, {})[party] = Leg(key, party, ms[0].id, ms[0].exchange_ids[0], ms[0].title)
        races = {k: Race(k, tuple(sorted(v.values(), key=lambda l: l.party))) for k, v in sorted(legs.items())}
        return cls(races, unparsed, markets)

    def exchange_ids(self) -> List[str]:
        return list(self.by_exchange)

    def party_of_exchange(self) -> Dict[str, str]:
        return {ex: leg.party for ex, leg in self.by_exchange.items()}
