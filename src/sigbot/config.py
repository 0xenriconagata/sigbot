"""Settings from the environment (.env). One frozen object is passed everywhere."""
from __future__ import annotations

import math
import os
from dataclasses import MISSING, dataclass, field, fields
from datetime import date
from pathlib import Path
from typing import Mapping, Optional

from dotenv import dotenv_values

from .catalog import STATES

# Most SUSQies the bot may have at work (open cost basis) in each stage.
STAGE_CAPS = {"paper": 40_000.0, "live10": 10_000.0, "live40": 40_000.0, "live80": 80_000.0}
# Strategies that can open positions: baskets, favourites held to settlement, fair-value short holds.
STRATEGY_NAMES = frozenset({"arb", "fav", "conv"})


class ConfigError(ValueError):
    pass


@dataclass(frozen=True)
class Settings:
    sig_api_key: str = field(repr=False)
    tournament_slug: str
    sig_base_url: str = "https://www.thesuper.market/api/v1"
    stage: str = "paper"
    force_stage: str = ""  # a live stage to start although its gate is closed (see gate.py): the owner's call
    live80_from: str = "2026-11-01"  # live80 is for election week
    # API budget per minute (the account limit is 100 reads + 30 writes, shared by all keys)
    read_budget: int = 80
    write_budget: int = 25
    # the realtime feed recorder (`sigbot feed`, its own service): its share of the account's budget, its files
    feed_read_budget: int = 10
    feed_write_budget: int = 2
    feed_db_path: Path = Path("data/feed.db")
    feed_log_path: Path = Path("data/feed.log")
    feed_check_s: float = 120.0  # compare the feed's books with the REST prices this often
    feed_keep_days: float = 14.0  # recordings older than this are deleted
    # the dashboard (`sigbot dash`, its own service): its port, on 127.0.0.1 only. Kept as text: only check_dash
    # reads it as a number, so no DASH_PORT value can stop the trader
    dash_port: str = "8080"
    db_path: Path = Path("data/sigbot.db")
    mapping_path: Path = Path("data/mapping.csv")
    log_path: Path = Path("data/sigbot.log")
    kill_file: Path = Path("data/KILL")
    telegram_token: str = field(default="", repr=False)
    telegram_chat_id: str = ""
    # polling
    sig_poll_s: float = 15.0
    ref_poll_s: float = 15.0
    ref_max_age_s: float = 120.0
    max_books_per_tick: int = 6
    catalog_refresh_s: float = 900.0
    fair_outage_alert_s: float = 1800.0
    # risk
    cash_floor: float = 20_000.0
    race_cap_frac: float = 0.08
    # baskets are riskless: they get the deploy cap the favourites' cap leaves (Plan 2e); this is only a ceiling
    arb_cap_frac: float = 1.0
    net_cap_frac: float = 0.10
    daily_loss_frac: float = 0.03
    min_order_qty: int = 25
    paper_start_cash: float = 100_000.0
    # which strategies may open new positions (arb, fav, conv); whatever any strategy holds is always managed
    strategies: str = "arb,fav"
    # live trading: orders take what the book shows; a remainder rests LIVE_ORDER_EXPIRY_S, then expires
    live_order_expiry_s: float = 15.0
    max_orders_per_tick: int = 5  # order requests per cycle (the account allows 30 writes a minute)
    reconcile_s: float = 60.0  # live: compare the exchange's positions and balance with the books this often
    # arbitrage (NO baskets)
    arb_min_profit: float = 0.005
    arb_max_sets: int = 2000
    arb_depth_frac: float = 0.5
    # early exit (before settlement) only when baskets use this share of their cap, and only for this
    # share of the locked-in profit; otherwise baskets are held to settlement
    arb_capital_bound_frac: float = 0.8
    arb_early_share: float = 0.5
    # live: a basket whose legs filled unevenly is completed within ARB_REPAIR_S if the completed sets cost at
    # most break-even + ARB_REPAIR_SLACK each; otherwise the excess is sold
    arb_repair_s: float = 120.0
    arb_repair_slack: float = 0.02
    # convergence (fair-value trades, short holds)
    conv_min_edge: float = 0.02
    conv_unc_mult: float = 1.0
    conv_kelly: float = 0.25
    conv_take_half_at: float = 0.5
    conv_exit_band: float = 0.005
    conv_stop: float = 0.03  # fair value falls this far below the fair value at entry
    conv_price_stop: float = 0.05  # the tournament's own bid falls this far below the fair value at entry
    conv_max_hold_h: float = 72.0  # time stop: after this, exit at the bid once it is within the uncertainty
    conv_stop_cooldown_h: float = 12.0  # no new entry in a race this long after a stop there (0 = no cooldown)
    conv_stop_confirm_s: float = 120.0  # a price stop the last trade does not confirm: the bid must stay down this long
    conv_depth_frac: float = 0.5
    # favourites held to settlement (strategies/favourites.py): a side whose fair value is >= FAV_MIN_FAIR, bought at
    # least FAV_MIN_EDGE + its uncertainty under it; FAV_STAKE_FRAC of the deploy cap per race (half with one source),
    # FAV_CAP_FRAC of it in all; sold when the tournament bids the fair value or the fair value falls under
    # FAV_EXIT_FAIR. Never a chamber race or a state on FAV_SKIP_STATES (slow counts, runoffs: maybe unresolved
    # when the tournament ends)
    fav_cap_frac: float = 0.40
    fav_sizing_cap: float = 40_000.0  # favourites are sized from min(deploy cap, this): above it only baskets grow
    fav_min_fair: float = 0.90
    fav_min_edge: float = 0.015
    fav_exit_fair: float = 0.85
    fav_stake_frac: float = 0.02
    fav_depth_frac: float = 0.5
    fav_skip_states: str = "AK,AZ,CA,GA,LA,ME,NV,OR,WA"
    # reference prices (Kalshi, Polymarket)
    ref_max_spread: float = 0.04
    ref_max_other: float = 0.05
    ref_max_disagree: float = 0.08
    kalshi_min_oi: float = 2_000.0
    poly_min_depth: float = 500.0

    @property
    def deploy_cap(self) -> float:
        return STAGE_CAPS[self.stage]

    @property
    def fav_base(self) -> float:
        """What favourites are sized from: their cap and stakes never grow past what practice tested."""
        return min(self.deploy_cap, self.fav_sizing_cap)

    @property
    def fav_cap(self) -> float:
        """Most the favourites may cost in all (0 when STRATEGIES leaves them out: their room goes to baskets)."""
        return self.fav_base * self.fav_cap_frac if "fav" in self.enabled else 0.0

    @property
    def arb_cap(self) -> float:
        """Most the baskets may cost in all: what the favourites' cap leaves, at most ARB_CAP_FRAC of the cap."""
        return min(self.deploy_cap * self.arb_cap_frac, self.deploy_cap - self.fav_cap)

    @property
    def live(self) -> bool:
        return self.stage != "paper"

    @property
    def enabled(self) -> frozenset:
        """The strategies STRATEGIES lets open new positions."""
        return frozenset(x.strip().lower() for x in self.strategies.split(",") if x.strip())

    @property
    def fav_skipped(self) -> frozenset:
        """State codes where no favourite is bought (FAV_SKIP_STATES)."""
        return frozenset(x.strip().upper() for x in self.fav_skip_states.split(",") if x.strip())


def load_settings(env: Optional[Mapping[str, str]] = None, env_file: str = ".env") -> Settings:
    """Read every Settings field from NAME_IN_UPPER_CASE. `env` replaces the environment (tests)."""
    values = {**dotenv_values(env_file), **os.environ} if env is None else dict(env)
    kwargs = {}
    for f in fields(Settings):
        raw = values.get(f.name.upper())
        if raw is None or raw == "":
            continue
        default = f.default
        try:
            if default is MISSING or isinstance(default, str):
                kwargs[f.name] = raw
            elif isinstance(default, Path):
                kwargs[f.name] = Path(raw)
            elif isinstance(default, int):
                kwargs[f.name] = int(raw)
            else:
                kwargs[f.name] = float(raw)
        except ValueError as e:
            raise ConfigError(f"{f.name.upper()}={raw!r} is not a valid value: {e}") from e
    for required in ("sig_api_key", "tournament_slug"):
        if not kwargs.get(required):
            raise ConfigError(f"{required.upper()} is missing: set it in .env")
    settings = Settings(**kwargs)
    if settings.stage not in STAGE_CAPS:
        raise ConfigError(f"STAGE must be one of {sorted(STAGE_CAPS)}, not {settings.stage!r}")
    _validate(settings)
    return settings


def _validate(s: Settings) -> None:
    # Check all float fields are finite
    for f in fields(s):
        v = getattr(s, f.name)
        if isinstance(v, float) and not math.isfinite(v):
            raise ConfigError(f"{f.name.upper()} must be a finite number, not {v!r}")

    positive = ("read_budget", "write_budget", "sig_poll_s", "ref_poll_s", "ref_max_age_s", "min_order_qty",
                "paper_start_cash", "arb_max_sets", "kalshi_min_oi", "poly_min_depth", "catalog_refresh_s",
                "fair_outage_alert_s", "conv_max_hold_h", "arb_min_profit", "conv_min_edge", "conv_stop",
                "live_order_expiry_s", "max_orders_per_tick", "arb_repair_s", "reconcile_s", "conv_stop_confirm_s",
                "fav_sizing_cap")
    non_negative = ("conv_exit_band", "conv_unc_mult", "cash_floor", "max_books_per_tick", "conv_stop_cooldown_h")
    fractions = ("race_cap_frac", "arb_cap_frac", "net_cap_frac", "daily_loss_frac", "arb_depth_frac",
                 "arb_capital_bound_frac", "arb_early_share", "conv_kelly", "conv_take_half_at", "conv_depth_frac",
                 "conv_price_stop", "ref_max_spread", "ref_max_other", "ref_max_disagree", "arb_repair_slack",
                 "fav_cap_frac", "fav_min_fair", "fav_min_edge", "fav_exit_fair", "fav_stake_frac", "fav_depth_frac")

    for name in positive:
        v = getattr(s, name)
        if not v > 0:  # also rejects NaN
            raise ConfigError(f"{name.upper()} must be greater than 0, not {v!r}")

    for name in non_negative:
        v = getattr(s, name)
        if not v >= 0:  # also rejects NaN
            raise ConfigError(f"{name.upper()} cannot be negative, not {v!r}")

    for name in fractions:
        v = getattr(s, name)
        if not 0 <= v <= 1:
            raise ConfigError(f"{name.upper()} must be between 0 and 1, not {v!r}")

    # Budget ceiling checks (account per-minute limits)
    try:
        date.fromisoformat(s.live80_from)
    except ValueError as e:
        raise ConfigError(f"LIVE80_FROM must be a date like 2026-11-01, not {s.live80_from!r}") from e
    if s.force_stage not in ("", "0", "live10", "live40", "live80"):
        raise ConfigError(f"FORCE_STAGE names the one live stage to start although its gate is closed (live10, live40 "
                          f"or live80), not {s.force_stage!r}")
    if s.max_orders_per_tick * 60 / s.sig_poll_s > s.write_budget:
        raise ConfigError(f"MAX_ORDERS_PER_TICK={s.max_orders_per_tick} every {s.sig_poll_s:g} s exceeds "
                          f"WRITE_BUDGET={s.write_budget} a minute")
    if s.read_budget > 100 or s.write_budget > 30:
        raise ConfigError(f"READ_BUDGET must be <= 100 and WRITE_BUDGET <= 30 (the account's per-minute limits), not {s.read_budget}/{s.write_budget}")
    unknown = s.enabled - STRATEGY_NAMES
    if unknown:
        raise ConfigError(f"STRATEGIES lists {', '.join(sorted(unknown))}: the strategies are arb, fav and conv")
    states = s.fav_skipped - set(STATES.values())
    if states:
        raise ConfigError(f"FAV_SKIP_STATES lists {', '.join(sorted(states))}: use two-letter state codes like CA")
    if not s.fav_exit_fair < s.fav_min_fair:
        raise ConfigError(f"FAV_EXIT_FAIR ({s.fav_exit_fair}) must be below FAV_MIN_FAIR ({s.fav_min_fair}): a "
                          "favourite would be sold the moment it is bought")


def check_feed(s: Settings) -> None:
    """The feed recorder's own settings, checked when `sigbot feed` starts and never for the trader: a FEED_* value
    or a budget that leaves the feed no room stops the feed, not the bot."""
    for name in ("feed_read_budget", "feed_write_budget", "feed_check_s", "feed_keep_days"):
        v = getattr(s, name)
        if not v > 0:  # also rejects NaN
            raise ConfigError(f"{name.upper()} must be greater than 0, not {v!r}")
    if s.read_budget + s.feed_read_budget > 90 or s.write_budget + s.feed_write_budget > 28:
        raise ConfigError(f"READ_BUDGET + FEED_READ_BUDGET ({s.read_budget} + {s.feed_read_budget}) must stay within "
                          f"90 and WRITE_BUDGET + FEED_WRITE_BUDGET ({s.write_budget} + {s.feed_write_budget}) within "
                          "28: the bot and the feed share the account's 100 reads and 30 writes a minute with your "
                          "commands")


def check_dash(s: Settings) -> None:
    """The dashboard's own setting, checked when `sigbot dash` starts and never for the trader."""
    try:
        port = int(s.dash_port)
    except (TypeError, ValueError):
        port = 0
    if not 1024 <= port <= 65535:
        raise ConfigError(f"DASH_PORT must be a whole number between 1024 and 65535, not {s.dash_port!r}")
