"""Market signals (Market Data → Signals): where GTA prices are likely headed over the next 12 months, read from the
figures that move ahead of prices — bond yields and interest rates, rental vacancy and unemployment first, then
supporting ones (the sales-to-new-listings ratio, rents, the cap rate spread, inflation, GDP, share prices). Prices
themselves (the GTA average and benchmark price, the new housing price index) are the benchmark: what the signals
are trying to call, shown beside them, not counted.

Every rule is plain and written out (worked out here on your computer — nothing is sent anywhere): for example
Toronto's rental vacancy under 2% (a tight market) points to rising prices, over 3.5% to softer ones. Each signal is
+1 (prices rising), 0 or −1 (prices softening), weighted — bond yields, vacancy and unemployment count most — and
the outlook is the weighted average: +0.25 or more rising, −0.25 or less softening, in between flat.

The track record replays the same rules month by month on what was known at the time (each figure after its usual
publication lag) and checks the call against what the price benchmark did over the next 12 months. Rules of thumb
for reading the market, not advice.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from . import market_data as md

GROWTH, NEUTRAL, SLOW = 1, 0, -1
WORDS = {GROWTH: "Growth", NEUTRAL: "Neutral", SLOW: "Slowing"}
CALL_LINE = 0.25
OUTCOME_LINE = 2.0                 # % in 12 months: rising / falling / flat, for the track record
HORIZON = 12                       # months ahead

RATES, VACANCY, JOBS, SUPPORT, BENCHMARK = ("Bond yields & rates", "Vacancy", "Unemployment", "Supporting",
                                            "Price benchmark")
AREAS = [RATES, VACANCY, JOBS, SUPPORT]
BENCHMARKS = ["trreb_benchmark", "trreb_avg", "nhpi_toronto"]


@dataclass
class Signal:
    name: str
    group: str                    # RATES / VACANCY / JOBS / SUPPORT; BENCHMARK isn't counted
    signal: int | None            # GROWTH / NEUTRAL / SLOW; None: not enough data
    reading: str
    why: str
    period: str = ""
    weight: float = 1.0
    key: str = ""                 # the series it reads (its tile on the dashboard)

    @property
    def word(self) -> str:
        if self.group == BENCHMARK:
            return {GROWTH: "Rising", NEUTRAL: "Flat", SLOW: "Falling"}.get(self.signal, "No data")
        return WORDS.get(self.signal, "No data")

    @property
    def counted(self) -> bool:
        return self.group != BENCHMARK and self.signal is not None


@dataclass
class Call:
    score: float | None           # −1 … +1
    signals: list[Signal]

    @property
    def direction(self) -> int | None:
        if self.score is None:
            return None
        return GROWTH if self.score >= CALL_LINE else SLOW if self.score <= -CALL_LINE else NEUTRAL

    @property
    def word(self) -> str:
        return {GROWTH: "Growth market", NEUTRAL: "Balanced market", SLOW: "Slow market"}.get(self.direction,
                                                                                         "Not enough data")

    @property
    def outlook(self) -> str:
        return {GROWTH: "Prices likely to rise", NEUTRAL: "Prices likely to hold flat",
                SLOW: "Prices likely to soften"}.get(self.direction, "Not enough data")

    @property
    def leading(self) -> list[Signal]:
        return [s for s in self.signals if s.group != BENCHMARK]

    @property
    def benchmark(self) -> list[Signal]:
        return [s for s in self.signals if s.group == BENCHMARK]

    def counts(self) -> tuple[int, int, int]:
        got = [s.signal for s in self.leading]
        return got.count(GROWTH), got.count(NEUTRAL), got.count(SLOW)


# ---- the figures, as they stand (or as they stood in a past month) ----

class Data:
    """Every series' points, optionally only those out by ``month`` (year × 12 + month − 1)."""

    def __init__(self, pf=None, month: int | None = None, everything: dict | None = None):
        self.all = everything if everything is not None else {s.key: md.points(pf, s.key) for s in md.SERIES}
        self.month = month

    def at(self, month: int) -> "Data":
        return Data(month=month, everything=self.all)

    def points(self, key: str) -> list[md.Point]:
        pts = self.all.get(key, [])
        if self.month is None:
            return pts
        s = md.BY_KEY[key]
        return [p for p in pts if md.available(s, p.period) <= self.month]

    def latest(self, key: str) -> md.Latest:
        return md.latest_of(key, self.points(key))


def yoy(d: Data, key) -> tuple[float | None, str]:
    lt = d.latest(key)
    return lt.change(lt.year_ago), lt.period


def change_over(d: Data, key, months: int) -> tuple[float | None, str]:
    """Change in points of a monthly rate over the last ``months`` (the month before, if one is missing)."""
    pts = d.points(key)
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


def _signed(v, nd=2) -> str:
    return f"{v:+.{nd}f}".replace("-", "−")


# ---- the rules ----

def signals_of(d: Data) -> list[Signal]:
    out: list[Signal] = []

    def add(name, group, weight, sig, reading, why, period="", key=""):
        out.append(Signal(name, group, sig, reading, why, md.period_label(period) if period else "", weight, key))

    # bond yields and rates: the cost of a mortgage, and where it's heading
    v, per = change_over(d, "goc_5y", 3)
    add("5-year bond yield (fixed mortgages)", RATES, 3, _band(v, -0.25, 0.25, higher_is_growth=False),
        f"{_bps(v)} over 3 months",
        "Down 25 bps or more in 3 months (cheaper fixed mortgages ahead): rising; up 25 bps or more: softening",
        per, "goc_5y")
    v, per = change_over(d, "boc_policy", 6)
    add("Bank of Canada policy rate", RATES, 2, _band(v, -0.25, 0.25, higher_is_growth=False),
        f"{_bps(v)} over 6 months", "Cut 25 bps or more in 6 months (variable rates easing): rising; raised: softening",
        per, "boc_policy")
    ten, two = d.latest("goc_10y"), d.latest("goc_2y")
    curve = ten.value - two.value if ten.value is not None and two.value is not None else None
    add("Yield curve (10-year less 2-year)", RATES, 2, _band(curve, 0.25, 0),
        "—" if curve is None else _signed(curve) + " pts" + (" (inverted)" if curve < 0 else ""),
        "Upward sloping by 0.25 pts or more: rising; inverted (below zero), a classic recession warning: softening",
        ten.period, "goc_10y")
    # vacancy: how tight the rental market is
    vac = d.latest("vacancy_toronto")
    add("Toronto rental vacancy", VACANCY, 3, _band(vac.value, 2.0, 3.5, higher_is_growth=False),
        "—" if vac.value is None else f"{vac.value:.1f}%",
        "Under 2% (a tight rental market: investors and buyers keep coming): rising; over 3.5% (soft): softening",
        vac.period, "vacancy_toronto")
    v = vac.change(vac.previous)
    add("Toronto vacancy trend", VACANCY, 2, _band(v, -0.5, 0.5, higher_is_growth=False),
        f"{_pts_txt(v)} on a year before",
        "Down 0.5 pts or more in a year (tightening): rising; up 0.5 pts or more (loosening): softening",
        vac.period)
    # unemployment: who can buy and pay the rent
    v, per = change_over(d, "unemp_toronto", 12)
    add("Toronto unemployment", JOBS, 3, _band(v, -0.3, 0.5, higher_is_growth=False),
        f"{_pts_txt(v)} on a year before",
        "Down 0.3 pts or more on a year before: rising; up 0.5 pts or more (job losses): softening", per,
        "unemp_toronto")
    v, per = change_over(d, "unemp_canada", 12)
    add("Canada unemployment", JOBS, 1, _band(v, -0.3, 0.5, higher_is_growth=False),
        f"{_pts_txt(v)} on a year before", "Down 0.3 pts or more on a year before: rising; up 0.5 pts or more: "
        "softening", per, "unemp_canada")
    # supporting
    sales, listings = d.latest("trreb_sales"), d.latest("trreb_listings")
    ratio = sales.value / listings.value * 100 if sales.value and listings.value and \
        sales.period == listings.period else None
    name, key, per = "GTA sales-to-new-listings ratio", "trreb_listings", sales.period
    if ratio is None:                                  # no TRREB month: the HouseSigma regions together
        r, m = regions_ratio(d)
        if r is not None:
            ratio, per, name, key = r, m, name + " (HouseSigma regions)", ""
    add(name, SUPPORT, 2, _band(ratio, 60, 40),
        "—" if ratio is None else f"{ratio:.0f}% (" + ("a seller's" if ratio >= 60 else "a buyer's" if ratio <= 40
                                                       else "a balanced") + " market)",
        "Above 60% (a seller's market, prices tend to follow): rising; below 40% (a buyer's market): softening",
        per, key)
    v, per = yoy(d, "rent_1br")
    add("Toronto asking rents", SUPPORT, 1, _band(v, 3, -2), f"{_pct(v)} on a year before (1 bedroom)",
        "Rents up more than 3% a year (income supports values): rising; down more than 2%: softening", per, "rent_1br")
    cap, ten = d.latest("cap_multires"), d.latest("goc_10y")
    spread = cap.value - ten.value if cap.value is not None and ten.value is not None else None
    add("Cap rate spread (multi-res over the 10-year)", SUPPORT, 1, _band(spread, 2.0, 1.0),
        "—" if spread is None else _signed(spread) + " pts",
        "2 pts or more over the 10-year (room for values to rise): rising; 1 pt or less (priced tight): softening",
        cap.period, "cap_multires")
    infl = d.latest("cpi_canada")
    add("Inflation (Canada)", SUPPORT, 1,
        None if infl.value is None else (SLOW if infl.value > 3 or infl.value < 1 else NEUTRAL),
        "—" if infl.value is None else f"{infl.value:.1f}%",
        "Inside the 1–3% band: neutral; above 3% (rates stay high) or below 1% (weak demand): softening",
        infl.period, "cpi_canada")
    v, per = yoy(d, "gdp_canada")
    add("Real GDP (Canada)", SUPPORT, 1, _band(v, 2, 0.5), f"{_pct(v)} on a year before",
        "Growing 2% a year or more: rising; under 0.5%: softening", per, "gdp_canada")
    v, per = yoy(d, "canada_shares")
    add("Canadian share prices", SUPPORT, 1, _band(v, 8, -5), f"{_pct(v)} on a year before",
        "Up 8% or more on a year before (wealth for down payments): rising; down 5% or more: softening", per,
        "canada_shares")
    # the benchmark: what prices did (not counted)
    for key, name in (("trreb_benchmark", "GTA benchmark price"), ("trreb_avg", "GTA average price"),
                      ("nhpi_toronto", "Toronto new home prices")):
        v, per = yoy(d, key)
        lt = d.latest(key)
        add(name, BENCHMARK, 0, _band(v, OUTCOME_LINE, -OUTCOME_LINE),
            "—" if lt.value is None else f"{md.fmt_value(md.BY_KEY[key], lt.value)} · {_pct(v)} on a year before",
            "What prices did — the benchmark the signals try to call, not counted", per, key)
    for region, rname in md.REGION_NAMES:              # HouseSigma's median sold price, region by region
        key = md.region_key(region, "median")
        v, per = yoy(d, key)
        lt = d.latest(key)
        if lt.value is not None:
            add(f"{rname} median price", BENCHMARK, 0, _band(v, OUTCOME_LINE, -OUTCOME_LINE),
                f"{md.fmt_value(md.BY_KEY[key], lt.value)} · {_pct(v)} on a year before",
                "What prices did in the region (HouseSigma) — not counted", per, key)
    v = d.latest("cap_multires")
    ch = v.change(v.year_ago)
    add("Multi-res cap rates", BENCHMARK, 0, _band(ch, -0.25, 0.25, higher_is_growth=False),
        f"{_bps(ch)} on a year before", "Compressing: values rising; expanding: values falling — not counted",
        v.period)
    return out


def regions_ratio(d: Data) -> tuple[float | None, str]:
    """Sales over new listings across the HouseSigma regions, in the latest month that has both for any region."""
    months: dict[str, list[float]] = {}
    for region, _ in md.REGION_NAMES:
        sales = {p.period: p.value for p in d.points(md.region_key(region, "sales"))}
        for p in d.points(md.region_key(region, "listings")):
            if p.value and sales.get(p.period):
                months.setdefault(p.period, [0.0, 0.0])
                months[p.period][0] += sales[p.period]
                months[p.period][1] += p.value
    if not months:
        return None, ""
    m = max(months)
    return months[m][0] / months[m][1] * 100, m


def score_of(sigs: list[Signal]) -> float | None:
    counted = [s for s in sigs if s.counted]
    if not counted or not sum(s.weight for s in counted):
        return None
    return sum(s.signal * s.weight for s in counted) / sum(s.weight for s in counted)


def call(pf, sigs: list[Signal] | None = None) -> Call:
    sigs = signals_of(Data(pf)) if sigs is None else sigs
    return Call(score_of(sigs), sigs)


def by_area(sigs: list[Signal]) -> dict[str, Call]:
    return {a: Call(score_of([s for s in sigs if s.group == a]), [s for s in sigs if s.group == a]) for a in AREAS}


def prices_now(c: Call) -> Signal | None:
    """The price benchmark that has data: TRREB's benchmark price, else its average price, else the new housing
    price index."""
    return next((s for s in c.benchmark if s.key in BENCHMARKS and s.signal is not None), None)


# ---- the track record ----

@dataclass
class Record:
    month: str                    # YYYY-MM the call was made
    score: float
    future: float                 # % change of the benchmark over the next 12 months

    @property
    def called(self) -> int:
        return GROWTH if self.score >= CALL_LINE else SLOW if self.score <= -CALL_LINE else NEUTRAL

    @property
    def happened(self) -> int:
        return GROWTH if self.future >= OUTCOME_LINE else SLOW if self.future <= -OUTCOME_LINE else NEUTRAL


@dataclass
class TrackRecord:
    benchmark: str = ""           # the series' key
    records: list[Record] = field(default_factory=list)

    @property
    def hit_rate(self) -> float | None:
        return sum(r.called == r.happened for r in self.records) / len(self.records) if self.records else None

    @property
    def correlation(self) -> float | None:
        n = len(self.records)
        if n < 6:
            return None
        xs, ys = [r.score for r in self.records], [r.future for r in self.records]
        mx, my = sum(xs) / n, sum(ys) / n
        sx = sum((x - mx) ** 2 for x in xs) ** 0.5
        sy = sum((y - my) ** 2 for y in ys) ** 0.5
        return sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / (sx * sy) if sx and sy else None


def _month_key(k: int) -> str:
    return f"{k // 12:04d}-{k % 12 + 1:02d}"


def track_record(pf=None, data: Data | None = None, min_points: int = 36) -> TrackRecord:
    """Each past month: the signals on what was known then, against the benchmark's change over the next 12 months.
    The benchmark is TRREB's benchmark or average price when at least three years of them are entered, else the new
    housing price index."""
    d = data or Data(pf)
    key = next((k for k in BENCHMARKS if len(d.all.get(k, [])) >= min_points), "nhpi_toronto")
    prices = {p.period: p.value for p in d.all.get(key, [])}
    if not prices:
        return TrackRecord(key)
    out = []
    for m in sorted(prices):
        k = int(m[:4]) * 12 + int(m[5:]) - 1
        later = prices.get(_month_key(k + HORIZON))
        if later is None or not prices[m]:
            continue
        sc = score_of(signals_of(d.at(k)))           # what was known in that month
        if sc is None:
            continue
        out.append(Record(m, sc, (later / prices[m] - 1) * 100))
    return TrackRecord(key, out)


# ---- your own properties ----

@dataclass
class PortfolioCap:
    rate: float | None            # NOI ÷ property value, in %
    noi: int = 0                  # cents, last 12 months, at 100%
    value: int = 0                # cents: equity value + debt, at 100%
    count: int = 0                # properties counted
    left_out: list[str] = None    # real-estate holdings without the figures


def portfolio_cap(performances) -> PortfolioCap:
    """Your real-estate holdings' cap rate: last 12 months' NOI (revenue less operating costs, from the books) over
    the properties' value (equity value plus debt), each at 100%. A property without NOI or a value is left out."""
    noi = value = n = 0
    out: list[str] = []
    for p in performances or []:
        h = p.holding
        if h.status != "active" or "real estate" not in f"{h.type} {h.sector}".lower():
            continue
        f = p.financials
        if f is None or not f.revenue_ltm or not p.company_value:
            out.append(h.name)
            continue
        noi += f.ebitda_ltm
        value += p.company_value
        n += 1
    return PortfolioCap(noi / value * 100 if value else None, noi, value, n, out)
