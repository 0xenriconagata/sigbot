"""DeFi Rate's Senate race table (Kalshi/Polymarket average), used only as a cross-check.

Data: https://defirate.com/odds/2026-midterms/ (CSV, licensed for reuse with credit to DeFi Rate).
Download it a few times a day at most; their robots.txt disallows the /api/ path, so use the CSV.
"""
from __future__ import annotations

import csv
import io
from typing import Dict, Optional

import httpx

from ..catalog import STATES

SENATE_CSV = "https://defirate.com/odds/2026-midterms/data/midterms-senate-races.csv"


def senate_dem_chances(http: Optional[httpx.Client] = None) -> Dict[str, float]:
    """Race key (S-TX) → DeFi Rate's P(Democrat wins)."""
    client = http or httpx.Client(timeout=20.0, headers={"User-Agent": "sigbot (personal research)"})
    r = client.get(SENATE_CSV)
    r.raise_for_status()
    out: Dict[str, float] = {}
    for row in csv.DictReader(io.StringIO(r.text)):
        code = STATES.get((row.get("state") or "").strip())
        value = (row.get("dem_chance_midpoint") or "").strip()
        if code and value:
            out[f"S-{code}"] = float(value)
    return out
