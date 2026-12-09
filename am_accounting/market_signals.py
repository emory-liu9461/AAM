"""Market signals (Market Data → Signals): each indicator read as pointing to a growth market, a slow market or
neither, by plain rules of thumb worked out here on your computer (nothing is sent anywhere), and an overall call:
growth, balanced or slow.

Each rule says what it looks at and where its lines are, so you can see why — for example the GTA sales-to-new-
listings ratio: above 60% a seller's market (growth), below 40% a buyer's market (slow). These are rules of thumb for
reading the market, not advice.

How much each counts: housing and rents 2, interest rates 2, the economy 1.5, markets 1. The overall call is the
weighted average of the signals (+1 growth, 0 neutral, −1 slow): +0.25 or more a growth market, −0.25 or less a slow
market, in between balanced. A signal without enough data is shown but not counted.
"""

from __future__ import annotations

from dataclasses import dataclass

from . import market_data as md

GROWTH, NEUTRAL, SLOW = 1, 0, -1
WORDS = {GROWTH: "Growth", NEUTRAL: "Neutral", SLOW: "Slowing"}
WEIGHT = {md.HOUSING: 2.0, md.RENTS: 2.0, md.RATES: 2.0, md.ECONOMY: 1.5, md.MARKETS: 1.0}
CALL_LINE = 0.25


@dataclass
class Signal:
    name: str
    group: str
    signal: int | None            # GROWTH / NEUTRAL / SLOW; None: not enough data
    reading: str                  # the figure it read, e.g. "+4.2% on a year before"
    why: str                      # the rule
    period: str = ""
    weight: float = 1.0
    key: str = ""                 # the series it reads (its tile on the dashboard)

    @property
    def word(self) -> str:
        return WORDS.get(self.signal, "No data")


@dataclass
class Call:
    score: float | None           # −1 … +1
    signals: list[Signal]

    @property
    def word(self) -> str:
        if self.score is None:
            return "Not enough data"
        if self.score >= CALL_LINE:
            return "Growth market"
        if self.score <= -CALL_LINE:
            return "Slow market"
        return "Balanced market"

    @property
    def direction(self) -> int | None:
        if self.score is None:
            return None
        return GROWTH if self.score >= CALL_LINE else SLOW if self.score <= -CALL_LINE else NEUTRAL

    def counts(self) -> tuple[int, int, int]:
        got = [s.signal for s in self.signals]
        return got.count(GROWTH), got.count(NEUTRAL), got.count(SLOW)


# ---- reading the figures ----

def _pts(pf, key):
    return md.points(pf, key)


def _at(pts, period):
    return next((p.value for p in pts if p.period == period), None)


def yoy(pf, key) -> tuple[float | None, str]:
    """% change of the latest value on the same period a year before (rates: points)."""
    lt = md.latest(pf, key)
    return lt.change(lt.year_ago), lt.period


def avg_yoy(pf, key, n: int = 3) -> tuple[float | None, str]:
    """% change of the average of the last ``n`` periods on the same ``n`` a year before (smooths noisy series)."""
    s = md.BY_KEY[key]
    pts = _pts(pf, key)
    if len(pts) < n:
        return None, ""
    last = pts[-1].period
    per_year = {"M": 12, "Q": 4, "Y": 1}[s.freq]
    now = [_at(pts, md._back(last, s.freq, k)) for k in range(n)]
    then = [_at(pts, md._back(last, s.freq, k + per_year)) for k in range(n)]
    if None in now or None in then or not sum(then):
        return None, last
    return (sum(now) / sum(then) - 1) * 100, last


def change_over(pf, key, months: int) -> tuple[float | None, str]:
    """Change in points of a rate over the last ``months`` (the closest month before, if one is missing)."""
    pts = _pts(pf, key)
    if not pts:
        return None, ""
    last = pts[-1]
    target = md._back(last.period, "M", months)
    before = [p for p in pts if p.period <= target]
    if not before or before[-1].period < md._back(target, "M", 1):
        return None, last.period
    return last.value - before[-1].value, last.period


def _band(v, up, down, *, higher_is_growth=True) -> int | None:
    if v is None:
        return None
    if higher_is_growth:
        return GROWTH if v >= up else SLOW if v <= down else NEUTRAL
    return GROWTH if v <= up else SLOW if v >= down else NEUTRAL


def _pct(v) -> str:
    return "—" if v is None else f"{'+' if v > 0 else '−' if v < 0 else ''}{abs(v):.1f}%"


def _bps(v) -> str:
    return "—" if v is None else ("no change" if round(v * 100) == 0 else
                                  f"{'+' if v > 0 else '−'}{abs(round(v * 100))} bps")


def _pts_txt(v) -> str:
    return "—" if v is None else ("no change" if round(v, 1) == 0 else f"{'+' if v > 0 else '−'}{abs(v):.1f} pts")


# ---- the rules ----

def signals(pf) -> list[Signal]:
    out: list[Signal] = []

    def add(name, group, sig, reading, why, period="", key=""):
        out.append(Signal(name, group, sig, reading, why, md.period_label(period) if period else "", WEIGHT[group],
                          key))

    # housing
    v, per = yoy(pf, "trreb_avg")
    add("GTA average price", md.HOUSING, _band(v, 3, -3), f"{_pct(v)} on a year before",
        "Rising more than 3% a year: growth; falling more than 3%: slow", per, "trreb_avg")
    sales, listings = md.latest(pf, "trreb_sales"), md.latest(pf, "trreb_listings")
    ratio = None
    if sales.value and listings.value and sales.period == listings.period:
        ratio = sales.value / listings.value * 100
    add("GTA sales-to-new-listings ratio", md.HOUSING, _band(ratio, 60, 40),
        "—" if ratio is None else f"{ratio:.0f}% (" + ("a seller's" if ratio >= 60 else "a buyer's" if ratio <= 40
                                                       else "a balanced") + " market)",
        "Above 60%: a seller's market (growth); below 40%: a buyer's market (slow)", sales.period, "trreb_listings")
    v, per = yoy(pf, "trreb_sales")
    add("GTA home sales", md.HOUSING, _band(v, 10, -10), f"{_pct(v)} on a year before",
        "Up more than 10% on a year before: growth; down more than 10%: slow", per, "trreb_sales")
    v, per = yoy(pf, "nhpi_toronto")
    add("Toronto new home prices", md.HOUSING, _band(v, 2, -2), f"{_pct(v)} on a year before",
        "New housing price index up more than 2% a year: growth; down more than 2%: slow", per, "nhpi_toronto")
    v, per = avg_yoy(pf, "starts_toronto", 6)
    add("Toronto housing starts", md.HOUSING, _band(v, 10, -10), f"{_pct(v)} (last 6 months on a year before)",
        "Builders starting 10% more than a year before: growth; 10% fewer: slow", per, "starts_toronto")
    # rents
    v, per = yoy(pf, "rent_1br")
    add("Toronto asking rents (1 bedroom)", md.RENTS, _band(v, 3, -2), f"{_pct(v)} on a year before",
        "Asking rents up more than 3% a year: growth; down more than 2%: slow", per, "rent_1br")
    v, per = yoy(pf, "rent_2br")
    add("Toronto asking rents (2 bedrooms)", md.RENTS, _band(v, 3, -2), f"{_pct(v)} on a year before",
        "Asking rents up more than 3% a year: growth; down more than 2%: slow", per, "rent_2br")
    v, per = yoy(pf, "cmhc_2br")
    add("Toronto average rents (CMHC)", md.RENTS, _band(v, 4, 1), f"{_pct(v)} on a year before",
        "All tenants' rents up more than 4% a year: growth; under 1%: slow", per, "cmhc_2br")
    # rates
    v, per = change_over(pf, "boc_policy", 6)
    add("Bank of Canada policy rate", md.RATES, _band(v, -0.25, 0.25, higher_is_growth=False),
        f"{_bps(v)} over 6 months", "Cut by 25 bps or more in 6 months (easing): growth; raised: slow", per, "boc_policy")
    v, per = change_over(pf, "goc_5y", 3)
    add("5-year bond yield (fixed mortgages)", md.RATES, _band(v, -0.25, 0.25, higher_is_growth=False),
        f"{_bps(v)} over 3 months",
        "Down 25 bps or more in 3 months (cheaper fixed mortgages): growth; up 25 bps or more: slow", per, "goc_5y")
    ten, two = md.latest(pf, "goc_10y"), md.latest(pf, "goc_2y")
    curve = ten.value - two.value if ten.value is not None and two.value is not None else None
    add("Yield curve (10-year less 2-year)", md.RATES, _band(curve, 0.25, 0),
        "—" if curve is None else f"{curve:+.2f}".replace("-", "−") + " pts" + (" (inverted)" if curve < 0 else ""),
        "Upward sloping by 0.25 pts or more: growth; inverted (below zero), a classic recession warning: slow",
        ten.period, "goc_10y")
    # economy
    v, per = change_over(pf, "unemp_toronto", 12)
    add("Toronto unemployment", md.ECONOMY, _band(v, -0.3, 0.5, higher_is_growth=False),
        f"{_pts_txt(v)} on a year before",
        "Down 0.3 pts or more on a year before: growth; up 0.5 pts or more: slow", per, "unemp_toronto")
    v, per = change_over(pf, "unemp_canada", 12)
    add("Canada unemployment", md.ECONOMY, _band(v, -0.3, 0.5, higher_is_growth=False),
        f"{_pts_txt(v)} on a year before",
        "Down 0.3 pts or more on a year before: growth; up 0.5 pts or more: slow", per, "unemp_canada")
    infl = md.latest(pf, "cpi_canada")
    sig = None if infl.value is None else (SLOW if infl.value > 3 or infl.value < 1 else NEUTRAL)
    add("Inflation (Canada)", md.ECONOMY, sig, "—" if infl.value is None else f"{infl.value:.1f}%",
        "Inside the Bank of Canada's 1–3% band: neutral; above 3% (rates stay high) or below 1% (weak demand): slow",
        infl.period, "cpi_canada")
    v, per = yoy(pf, "gdp_canada")
    add("Real GDP (Canada)", md.ECONOMY, _band(v, 2, 0.5), f"{_pct(v)} on a year before",
        "Growing 2% a year or more: growth; under 0.5%: slow", per, "gdp_canada")
    # markets
    v, per = yoy(pf, "canada_shares")
    add("Canadian share prices", md.MARKETS, _band(v, 8, -5), f"{_pct(v)} on a year before",
        "Up 8% or more on a year before (more wealth, more confidence): growth; down 5% or more: slow", per, "canada_shares")
    v, per = yoy(pf, "sp500")
    add("S&P 500", md.MARKETS, _band(v, 8, -5), f"{_pct(v)} on a year before",
        "Up 8% or more on a year before: growth; down 5% or more: slow", per, "sp500")
    return out


def call(pf, sigs: list[Signal] | None = None) -> Call:
    sigs = signals(pf) if sigs is None else sigs
    counted = [s for s in sigs if s.signal is not None]
    if not counted:
        return Call(None, sigs)
    return Call(sum(s.signal * s.weight for s in counted) / sum(s.weight for s in counted), sigs)


def by_group(sigs: list[Signal]) -> dict[str, Call]:
    return {g: call(None, [s for s in sigs if s.group == g]) for g in md.GROUPS}
