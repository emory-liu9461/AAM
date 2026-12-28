"""Market data (the Market Data section at the top): the figures that move real estate — GTA housing prices, GTA
rents, interest rates and bond yields, the economy (unemployment, inflation, GDP) and markets (stocks, oil, the
dollar) — pulled from public sources now and then, and kept in the portfolio file so the dashboard works offline.

Where each comes from (public data only; nothing about you or your companies is sent — just a request for the
series):

* **Bank of Canada** (Valet API, www.bankofcanada.ca/valet) — the policy (overnight) rate, the prime rate, the
  5-year conventional mortgage rate, Government of Canada bond yields (2, 5, 10 years and long) and the US dollar in
  Canadian dollars.
* **Statistics Canada** (Web Data Service, www150.statcan.gc.ca) — the New Housing Price Index for Toronto (monthly),
  average asking rents in the Toronto CMA (quarterly), CMHC's average rents and housing starts for Toronto, the
  unemployment rate (Canada, Ontario, Toronto), inflation (CPI, Canada and Toronto) and real GDP.
* **FRED** (Federal Reserve Bank of St. Louis, fred.stlouisfed.org) — oil (WTI and Brent), the S&P 500, the US 10-year
  Treasury yield and the OECD index of Canadian share prices (Statistics Canada stopped publishing its TSX table).
* **TRREB** — the GTA resale average and benchmark price, sales and new listings. TRREB doesn't offer them as a data
  feed, so they're entered each month from its Market Watch (or imported from a CSV).
* **HouseSigma** — resale figures by GTA region (Toronto, Peel, York, Durham, Halton): median and average sold
  price, sales, new listings, days on market and the sold-to-ask ratio. HouseSigma has no data feed (and its terms
  don't allow copying its site automatically), so they're entered each month from its Market Trends page, or
  imported from a CSV.
* **Cap rates** — GTA cap rates by property type (multi-residential, industrial, office, retail). They're published
  quarterly in reports (CBRE, Altus, a broker), not as a data feed, so they're entered each quarter (or imported).

Each series is kept as one value per period ("2026-10" for a month, "2026-Q2" for a quarter, "2025" for a year).
The interest rates are daily or weekly; each month keeps its latest value.
"""

from __future__ import annotations

import csv
import json
import urllib.request
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path

BOC_URL = "https://www.bankofcanada.ca/valet/observations/{ids}/json?start_date={start}"
STATCAN_URL = "https://www150.statcan.gc.ca/t1/wds/rest/getDataFromCubePidCoordAndLatestNPeriods"
FRED_URL = "https://fred.stlouisfed.org/graph/fredgraph.csv?id={id}&cosd={start}"
TRREB_URL = "https://trreb.ca/market-data/market-watch/"
HOUSESIGMA_URL = "https://housesigma.com/"
TIMEOUT = 25

HOUSING, RENTS, RATES = "GTA housing prices", "GTA rents", "Interest rates & bond yields"
CAPS, ECONOMY, MARKETS = "Cap rates", "Economy", "Markets & commodities"
REGIONS = "GTA regions (HouseSigma)"
GROUPS = [HOUSING, REGIONS, RENTS, CAPS, RATES, ECONOMY, MARKETS]

# HouseSigma's figures, by region: (key, name) and (metric, label, unit, which way is good, decimals)
REGION_NAMES = [("toronto", "Toronto"), ("peel", "Peel"), ("york", "York"), ("durham", "Durham"),
                ("halton", "Halton")]
REGION_METRICS = [("median", "Median sold price", "$", "up", 2), ("average", "Average sold price", "$", "up", 2),
                  ("sales", "Sales", "count", "up", 2), ("listings", "New listings", "count", "", 2),
                  ("dom", "Days on market", "days", "down", 2), ("ratio", "Sold-to-ask", "%", "up", 1)]


def region_key(region: str, metric: str) -> str:
    return f"hs_{region}_{metric}"

SCHEMA = """
CREATE TABLE IF NOT EXISTS market_points (
    series   TEXT NOT NULL,
    period   TEXT NOT NULL,            -- 2026-10 / 2026-Q2 / 2025
    value    REAL NOT NULL,
    as_of    TEXT NOT NULL DEFAULT '', -- the day of the value (rates: the latest day in the month)
    source   TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (series, period)
);
"""


@dataclass(frozen=True)
class Series:
    key: str
    label: str
    group: str
    unit: str                 # "%", "$", "$T" (trillions), "US$", "C$", "index", "count"
    freq: str                 # "M", "Q", "Y"
    source: str
    fetch: tuple = ()         # ("boc", id) / ("statcan", product id, coordinate) / ("fred", id) / () entered by hand
    note: str = ""
    good: str = "up"          # which way is good news (the colour of a change): "up", "down" or "" (neither)
    yoy: bool = False         # shown as the change on a year before, in % (inflation from the CPI)
    decimals: int = 2         # for a % (unemployment and inflation: 1, as Statistics Canada gives them)
    scale: float = 1.0        # multiplied in when pulled, after Statistics Canada's own scale (GDP: → trillions)

    @property
    def manual(self) -> bool:
        return not self.fetch

    @property
    def daily(self) -> bool:
        """Read daily (or weekly): each month keeps its latest reading."""
        return bool(self.fetch) and self.fetch[0] in ("boc", "fred") and "monthly" not in self.fetch


SERIES: list[Series] = [
    Series("trreb_avg", "GTA average resale price", HOUSING, "$", "M", "TRREB",
           note="All home types, TRREB Market Watch"),
    Series("trreb_benchmark", "GTA benchmark price (HPI composite)", HOUSING, "$", "M", "TRREB",
           note="MLS® Home Price Index composite benchmark, TRREB Market Watch"),
    Series("trreb_sales", "GTA home sales", HOUSING, "count", "M", "TRREB"),
    Series("trreb_listings", "GTA new listings", HOUSING, "count", "M", "TRREB"),
    Series("nhpi_toronto", "Toronto new housing price index", HOUSING, "index", "M", "Statistics Canada",
           ("statcan", 18100205, "20.1.0.0.0.0.0.0.0.0"), "Total (house and land), December 2016 = 100"),
    Series("starts_toronto", "Toronto housing starts", HOUSING, "count", "M", "CMHC via Statistics Canada",
           ("statcan", 34100156, "10.1.0.0.0.0.0.0.0.0"), "All units, seasonally adjusted at annual rates", ""),
    Series("rent_1br", "Toronto asking rent — 1 bedroom", RENTS, "$", "Q", "Statistics Canada",
           ("statcan", 46100092, "27.2.1.0.0.0.0.0.0.0"), "Average asking rent, apartments, Toronto CMA"),
    Series("rent_2br", "Toronto asking rent — 2 bedrooms", RENTS, "$", "Q", "Statistics Canada",
           ("statcan", 46100092, "27.3.1.0.0.0.0.0.0.0"), "Average asking rent, apartments, Toronto CMA"),
    Series("cmhc_1br", "Toronto average rent — 1 bedroom (CMHC)", RENTS, "$", "Y", "CMHC via Statistics Canada",
           ("statcan", 34100133, "125.4.2.0.0.0.0.0.0.0"), "Purpose-built apartments, October survey (all tenants)"),
    Series("vacancy_toronto", "Toronto rental vacancy rate", RENTS, "%", "Y", "CMHC via Statistics Canada",
           ("statcan", 34100127, "23.0.0.0.0.0.0.0.0.0"), "Purpose-built apartments (6+ units), October survey",
           good="down", decimals=1),
    Series("cmhc_2br", "Toronto average rent — 2 bedrooms (CMHC)", RENTS, "$", "Y", "CMHC via Statistics Canada",
           ("statcan", 34100133, "125.4.3.0.0.0.0.0.0.0"), "Purpose-built apartments, October survey (all tenants)"),
    Series("cap_multires", "GTA multi-residential cap rate", CAPS, "%", "Q", "Entered",
           note="Apartment buildings — from a quarterly cap rate report (CBRE, Altus) or your broker", good=""),
    Series("cap_industrial", "GTA industrial cap rate", CAPS, "%", "Q", "Entered",
           note="From a quarterly cap rate report (CBRE, Altus) or your broker", good=""),
    Series("cap_office", "GTA office cap rate", CAPS, "%", "Q", "Entered",
           note="From a quarterly cap rate report (CBRE, Altus) or your broker", good=""),
    Series("cap_retail", "GTA retail cap rate", CAPS, "%", "Q", "Entered",
           note="From a quarterly cap rate report (CBRE, Altus) or your broker", good=""),
    Series("boc_policy", "Bank of Canada policy rate", RATES, "%", "M", "Bank of Canada", ("boc", "V39079"),
           "Target for the overnight rate", good="down"),
    Series("prime", "Prime rate", RATES, "%", "M", "Bank of Canada", ("boc", "V80691311"), good="down"),
    Series("mortgage_5y", "5-year conventional mortgage rate", RATES, "%", "M", "Bank of Canada",
           ("boc", "V80691335"), "Posted rate at the chartered banks", good="down"),
    Series("goc_2y", "2-year Government of Canada bond yield", RATES, "%", "M", "Bank of Canada",
           ("boc", "BD.CDN.2YR.DQ.YLD"), "Moves with where the policy rate is expected to go", good="down"),
    Series("goc_5y", "5-year Government of Canada bond yield", RATES, "%", "M", "Bank of Canada",
           ("boc", "BD.CDN.5YR.DQ.YLD"), "What fixed-rate mortgages are priced off", good="down"),
    Series("goc_10y", "10-year Government of Canada bond yield", RATES, "%", "M", "Bank of Canada",
           ("boc", "BD.CDN.10YR.DQ.YLD"), "Benchmark for commercial and long-term mortgages", good="down"),
    Series("goc_long", "Long-term Government of Canada bond yield", RATES, "%", "M", "Bank of Canada",
           ("boc", "BD.CDN.LONG.DQ.YLD"), "Over 10 years (the 30-year benchmark)", good="down"),
    Series("ust_10y", "US 10-year Treasury yield", RATES, "%", "M", "FRED (US Treasury)", ("fred", "DGS10"),
           good="down"),
    Series("unemp_canada", "Unemployment rate — Canada", ECONOMY, "%", "M", "Statistics Canada",
           ("statcan", 14100287, "1.7.1.1.1.1.0.0.0.0"), "Labour Force Survey, seasonally adjusted", good="down",
           decimals=1),
    Series("unemp_ontario", "Unemployment rate — Ontario", ECONOMY, "%", "M", "Statistics Canada",
           ("statcan", 14100287, "7.7.1.1.1.1.0.0.0.0"), "Labour Force Survey, seasonally adjusted", good="down",
           decimals=1),
    Series("unemp_toronto", "Unemployment rate — Toronto", ECONOMY, "%", "M", "Statistics Canada",
           ("statcan", 14100460, "2.5.1.1.0.0.0.0.0.0"), "Labour Force Survey, Toronto CMA, seasonally adjusted",
           good="down", decimals=1),
    Series("cpi_canada", "Inflation — Canada", ECONOMY, "%", "M", "Statistics Canada",
           ("statcan", 18100004, "2.2.0.0.0.0.0.0.0.0"), "CPI all-items, change on a year before", good="down",
           yoy=True, decimals=1),
    Series("cpi_toronto", "Inflation — Toronto", ECONOMY, "%", "M", "Statistics Canada",
           ("statcan", 18100004, "16.2.0.0.0.0.0.0.0.0"), "CPI all-items, change on a year before", good="down",
           yoy=True, decimals=1),
    Series("gdp_canada", "Real GDP — Canada", ECONOMY, "$T", "M", "Statistics Canada",
           ("statcan", 36100434, "1.1.1.1.0.0.0.0.0.0"), "All industries, chained 2017 dollars, seasonally adjusted "
           "at annual rates", scale=1e-12),
    Series("sp500", "S&P 500", MARKETS, "index", "M", "FRED (S&P Dow Jones Indices)", ("fred", "SP500"),
           "US stocks, the month's latest close"),
    Series("canada_shares", "Canadian share prices", MARKETS, "index", "M", "FRED (OECD)",
           ("fred", "SPASTT01CAM661N", "monthly"), "OECD index of Toronto Stock Exchange share prices, 2015 = 100 (monthly "
           "average)"),
    Series("wti", "Oil — WTI", MARKETS, "US$", "M", "FRED (US EIA)", ("fred", "DCOILWTICO"),
           "US$ a barrel, the month's latest price", good=""),
    Series("brent", "Oil — Brent", MARKETS, "US$", "M", "FRED (US EIA)", ("fred", "DCOILBRENTEU"),
           "US$ a barrel, the month's latest price", good=""),
    Series("usdcad", "US dollar in Canadian dollars", MARKETS, "C$", "M", "Bank of Canada", ("boc", "FXUSDCAD"),
           "Daily exchange rate, the month's latest", good=""),
]
SERIES += [Series(region_key(r, m), f"{name} — {label.lower()}", REGIONS, unit, "M", "HouseSigma",
                  note="All home types, from HouseSigma's Market Trends", good=good, decimals=dec)
           for r, name in REGION_NAMES for m, label, unit, good, dec in REGION_METRICS]
REGION_KEYS = [region_key(r, m) for r, _ in REGION_NAMES for m, *_ in REGION_METRICS]
BY_KEY = {s.key: s for s in SERIES}
YEARS_BACK = 6


@dataclass
class Point:
    period: str
    value: float
    as_of: str = ""


@dataclass
class Latest:
    series: Series
    period: str = ""
    value: float | None = None
    previous: float | None = None          # the period before
    year_ago: float | None = None          # the same period a year before
    as_of: str = ""

    def change(self, other: float | None) -> float | None:
        if self.value is None or other is None:
            return None
        if self.series.unit == "%":
            return self.value - other                     # percentage points
        return (self.value - other) / other * 100 if other else None


# ---- storage ----

def _ready(pf) -> None:
    pf.conn.executescript(SCHEMA)
    pf.conn.execute("CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT)")


def _setting(pf, key: str, default: str = "") -> str:
    _ready(pf)
    r = pf.conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return r[0] if r and r[0] is not None else default


def _set_setting(pf, key: str, value: str) -> None:
    _ready(pf)
    with pf.conn:
        pf.conn.execute("INSERT INTO settings(key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET "
                        "value=excluded.value", (key, value))


def points(pf, key: str) -> list[Point]:
    _ready(pf)
    return [Point(r[0], r[1], r[2]) for r in pf.conn.execute(
        "SELECT period, value, as_of FROM market_points WHERE series=? ORDER BY period", (key,))]


def save_points(pf, key: str, pts: list[Point], source: str = "") -> int:
    """Store (or update) values; returns how many were new or changed."""
    _ready(pf)
    n = 0
    with pf.conn:
        for p in pts:
            old = pf.conn.execute("SELECT value FROM market_points WHERE series=? AND period=?",
                                  (key, p.period)).fetchone()
            if old is not None and abs(old[0] - p.value) < 1e-9:
                continue
            pf.conn.execute("INSERT INTO market_points(series, period, value, as_of, source) VALUES (?,?,?,?,?) "
                            "ON CONFLICT(series, period) DO UPDATE SET value=excluded.value, as_of=excluded.as_of, "
                            "source=excluded.source", (key, p.period, p.value, p.as_of, source))
            n += 1
    return n


def delete_point(pf, key: str, period: str) -> None:
    _ready(pf)
    with pf.conn:
        pf.conn.execute("DELETE FROM market_points WHERE series=? AND period=?", (key, period))


def _back(period: str, freq: str, n: int) -> str:
    if freq == "Y":
        return str(int(period) - n)
    if freq == "Q":
        y, q = int(period[:4]), int(period[-1])
        k = y * 4 + q - 1 - n
        return f"{k // 4}-Q{k % 4 + 1}"
    y, m = int(period[:4]), int(period[5:7])
    k = y * 12 + m - 1 - n
    return f"{k // 12:04d}-{k % 12 + 1:02d}"


def latest(pf, key: str) -> Latest:
    return latest_of(key, points(pf, key))


def latest_of(key: str, pts: list[Point]) -> Latest:
    """The latest value of these points (already in order), with the period before and a year before."""
    s = BY_KEY[key]
    if not pts:
        return Latest(s)
    last = pts[-1]
    per_year = {"M": 12, "Q": 4, "Y": 1}[s.freq]

    def at(period: str) -> float | None:            # that period, or the closest one before it (a gap in the data)
        before = [p for p in pts if p.period <= period]
        slack = 1 if s.daily else 0                  # daily: the month before if a month had no reading
        return before[-1].value if before and before[-1].period >= _back(period, s.freq, slack) else None

    return Latest(s, last.period, last.value, at(_back(last.period, s.freq, 1)),
                  at(_back(last.period, s.freq, per_year)), last.as_of)


def period_label(period: str) -> str:
    if len(period) == 7 and period[4] == "-" and period[5:].isdigit():
        return date(int(period[:4]), int(period[5:]), 1).strftime("%b %Y")
    if "-Q" in period:
        return f"Q{period[-1]} {period[:4]}"
    return period


def fmt_value(s: Series, v: float | None) -> str:
    if v is None:
        return "—"
    if s.unit == "%":
        return f"{v:.{s.decimals}f}%"
    if s.unit == "$":
        return f"${v:,.0f}"
    if s.unit == "$T":
        return f"${v:,.2f}T"
    if s.unit == "US$":
        return f"US${v:,.2f}"
    if s.unit == "C$":
        return f"C${v:,.4f}"
    if s.unit == "count":
        return f"{v:,.0f}"
    if s.unit == "days":
        return f"{v:,.0f} days"
    return f"{v:,.1f}"


def fmt_change(s: Series, ch: float | None) -> str:
    if ch is None:
        return "—"
    if s.unit == "%" and s.decimals == 1:           # unemployment, inflation: percentage points
        pts = round(ch, 1)
        return "no change" if not pts else f"{'+' if pts > 0 else '−'}{abs(pts):.1f} pts"
    if s.unit == "%":                               # rates and yields: basis points
        bp = round(ch * 100)
        return "no change" if not bp else f"{'+' if bp > 0 else '−'}{abs(bp)} bps"
    return "no change" if abs(ch) < 0.05 else f"{'+' if ch > 0 else '−'}{abs(ch):.1f}%"


# ---- fetching (network: no database here, so it can run off the main thread) ----

def _get(url: str, body: bytes | None = None) -> object:
    """JSON from the Bank of Canada and Statistics Canada; the CSV text from FRED."""
    fred = "fredgraph.csv" in url
    # FRED stalls on a custom User-Agent; it answers Python's own at once
    headers = {} if fred else {"User-Agent": "Aedalus-Nexus market data", "Content-Type": "application/json",
                               "Accept": "application/json"}
    req = urllib.request.Request(url, data=body, headers=headers)
    with urllib.request.urlopen(req, timeout=TIMEOUT) as r:     # noqa: S310 (fixed https addresses)
        text = r.read().decode("utf-8")
    return text if fred else json.loads(text)


def parse_fred(text: str, sid: str) -> list[Point]:
    """FRED's CSV (date, value; blank or "." on holidays) as the latest value in each month."""
    lines = [ln.strip() for ln in str(text).splitlines() if ln.strip()]
    if not lines or "," not in lines[0] or sid not in lines[0]:
        raise ValueError("unexpected reply")
    months: dict[str, Point] = {}
    for ln in lines[1:]:
        d, _, v = ln.partition(",")
        try:
            months[d[:7]] = Point(d[:7], float(v), d)
        except ValueError:
            continue
    return sorted(months.values(), key=lambda p: p.period)


def parse_boc(data: dict, ids: list[str]) -> dict[str, list[Point]]:
    """The latest value in each month, for each series."""
    out: dict[str, dict[str, Point]] = {i: {} for i in ids}
    for ob in data.get("observations", []):
        d = ob.get("d", "")
        for i in ids:
            v = (ob.get(i) or {}).get("v")
            if v in (None, ""):
                continue
            try:
                out[i][d[:7]] = Point(d[:7], float(v), d)       # later days overwrite earlier ones
            except ValueError:
                continue
    return {i: sorted(m.values(), key=lambda p: p.period) for i, m in out.items()}


def _statcan_period(ref: str, freq: str) -> str:
    y, m = int(ref[:4]), int(ref[5:7])
    if freq == "Y":
        return str(y)
    if freq == "Q":
        return f"{y}-Q{(m - 1) // 3 + 1}"
    return f"{y:04d}-{m:02d}"


def _coord(c: str) -> tuple:
    parts = [x for x in str(c).split(".")]
    while parts and parts[-1] in ("0", ""):
        parts.pop()
    return tuple(parts)


def parse_statcan(data: list, wanted: list[Series]) -> dict[str, list[Point]]:
    by = {(s.fetch[1], _coord(s.fetch[2])): s for s in wanted}
    out: dict[str, list[Point]] = {}
    for x in data or []:
        if x.get("status") != "SUCCESS":
            continue
        o = x.get("object") or {}
        s = by.get((o.get("productId"), _coord(o.get("coordinate", ""))))
        if s is None:
            continue
        pts = []
        for p in o.get("vectorDataPoint") or []:
            if p.get("value") is None:
                continue
            ref = p.get("refPer", "")
            unit = 10 ** int(p.get("scalarFactorCode") or 0)      # 3 = thousands, 6 = millions …
            pts.append(Point(_statcan_period(ref, s.freq), float(p["value"]) * unit * s.scale, ref))
        pts.sort(key=lambda p: p.period)
        if s.yoy:                                   # an index → its change on the same period a year before
            index = {p.period: p.value for p in pts}
            per_year = {"M": 12, "Q": 4, "Y": 1}[s.freq]
            pts = [Point(p.period, round((p.value / index[b] - 1) * 100, 2), p.as_of) for p in pts
                   if index.get(b := _back(p.period, s.freq, per_year))]
        out[s.key] = pts
    return out


def fetch_all(today: date | None = None, get=_get) -> tuple[dict[str, list[Point]], list[str]]:
    """Every fetched series: ({key: points}, problems). No database here."""
    today = today or date.today()
    got: dict[str, list[Point]] = {}
    problems: list[str] = []
    boc = [s for s in SERIES if s.fetch and s.fetch[0] == "boc"]
    if boc:
        ids = [s.fetch[1] for s in boc]
        start = date(today.year - YEARS_BACK, 1, 1).isoformat()
        try:
            parsed = parse_boc(get(BOC_URL.format(ids=",".join(ids), start=start)), ids)
            for s in boc:
                if parsed.get(s.fetch[1]):
                    got[s.key] = parsed[s.fetch[1]]
        except Exception as e:  # noqa: BLE001
            problems.append(f"Bank of Canada: {e}")
    sc = [s for s in SERIES if s.fetch and s.fetch[0] == "statcan"]
    if sc:
        per_year = {"M": 12, "Q": 4, "Y": 1}
        body = json.dumps([{"productId": s.fetch[1], "coordinate": s.fetch[2],
                            "latestN": per_year[s.freq] * (YEARS_BACK + (1 if s.yoy else 0))} for s in sc]).encode()
        try:
            got.update(parse_statcan(get(STATCAN_URL, body), sc))
        except Exception as e:  # noqa: BLE001
            problems.append(f"Statistics Canada: {e}")
    fred = [s for s in SERIES if s.fetch and s.fetch[0] == "fred"]
    start = date(today.year - YEARS_BACK, 1, 1).isoformat()
    down = []
    for s in fred:
        for attempt in range(2):                    # FRED now and then answers with a busy page: once more
            try:
                pts = parse_fred(get(FRED_URL.format(id=s.fetch[1], start=start)), s.fetch[1])
                if pts:
                    got[s.key] = pts
                break
            except OSError as e:                    # can't reach it: don't wait on every series in turn
                if attempt:
                    down.append(f"couldn't reach it ({e})")
            except Exception as e:  # noqa: BLE001
                if attempt:
                    down.append(f"{s.label} ({e})")
        if down and down[-1].startswith("couldn't reach"):
            break
    if down:
        problems.append("FRED: " + "; ".join(down))
    missing = [s.label for s in boc + sc + fred if s.key not in got]
    if missing and not problems:
        problems.append("No figures came back for: " + ", ".join(missing))
    return got, problems


def store(pf, got: dict[str, list[Point]], when: datetime | None = None) -> int:
    n = sum(save_points(pf, k, pts, BY_KEY[k].source) for k, pts in got.items() if k in BY_KEY)
    if got:
        _set_setting(pf, "market_last_update", (when or datetime.now()).isoformat(timespec="minutes"))
    return n


def refresh(pf, today: date | None = None, get=_get) -> tuple[int, list[str]]:
    """Fetch and store in one go (on the main thread)."""
    got, problems = fetch_all(today, get)
    return store(pf, got), problems


# ---- how often ----

FREQUENCIES = {"daily": timedelta(days=1), "weekly": timedelta(days=7), "off": None}


def frequency(pf) -> str:
    f = _setting(pf, "market_refresh", "daily")
    return f if f in FREQUENCIES else "daily"


def set_frequency(pf, f: str) -> None:
    if f not in FREQUENCIES:
        raise ValueError(f)
    _set_setting(pf, "market_refresh", f)


def last_update(pf) -> datetime | None:
    v = _setting(pf, "market_last_update")
    try:
        return datetime.fromisoformat(v) if v else None
    except ValueError:
        return None


def due(pf, now: datetime | None = None) -> bool:
    every = FREQUENCIES[frequency(pf)]
    if every is None:
        return False
    last = last_update(pf)
    return last is None or (now or datetime.now()) - last >= every


# ---- TRREB figures, entered by hand or from a CSV ----

TRREB_KEYS = ["trreb_avg", "trreb_benchmark", "trreb_sales", "trreb_listings"]
CAP_KEYS = ["cap_multires", "cap_industrial", "cap_office", "cap_retail"]


def enter_month(pf, month: str, values: dict[str, float | None]) -> None:
    """``month`` as YYYY-MM; ``values`` keyed by series (TRREB ones); None or 0 leaves a figure out."""
    datetime.strptime(month, "%Y-%m")
    for k, v in values.items():
        s = BY_KEY[k]
        if not s.manual or s.freq != "M":
            raise ValueError(f"{s.label} isn't entered by the month")
        if v:
            if s.unit == "%" and not 0 < float(v) < 200:
                raise ValueError(f"{s.label}: {v} doesn't look like a % (enter it as e.g. 98.5)")
            save_points(pf, k, [Point(month, float(v), month + "-01")], f"{s.source} (entered)")


def enter_quarter(pf, quarter: str, values: dict[str, float | None]) -> None:
    """``quarter`` as YYYY-Qn; ``values`` (cap rates, in %) keyed by series; None or 0 leaves a figure out."""
    if len(quarter) != 7 or quarter[4:6] != "-Q" or quarter[6] not in "1234" or not quarter[:4].isdigit():
        raise ValueError(f"Not a quarter: {quarter!r}")
    for k, v in values.items():
        s = BY_KEY[k]
        if not s.manual or s.freq != "Q":
            raise ValueError(f"{s.label} isn't entered by the quarter")
        if v:
            if not 0 < float(v) < 30:
                raise ValueError(f"{s.label}: {v} doesn't look like a cap rate (enter it as a %, e.g. 4.25)")
            m = (int(quarter[-1]) - 1) * 3 + 1
            save_points(pf, k, [Point(quarter, float(v), f"{quarter[:4]}-{m:02d}-01")], "Entered")


CSV_COLUMNS = {"average": "trreb_avg", "avg": "trreb_avg", "benchmark": "trreb_benchmark", "hpi": "trreb_benchmark",
               "sales": "trreb_sales", "listings": "trreb_listings", "new listings": "trreb_listings",
               "multi": "cap_multires", "apartment": "cap_multires", "industrial": "cap_industrial",
               "office": "cap_office", "retail": "cap_retail"}


def _quarter(text: str) -> str:
    t = text.strip().upper().replace(" ", "").replace("-", "")
    for a, b in ((t[:4], t[4:]), (t[2:], t[:2])):          # 2026Q3 / Q32026
        if a.isdigit() and len(a) == 4 and len(b) == 2 and b[0] == "Q" and b[1] in "1234":
            return f"{a}-{b}"
    m = _month(text)
    return f"{m[:4]}-Q{(int(m[5:]) - 1) // 3 + 1}"


def _month(text: str) -> str:
    t = text.strip()
    for fmt in ("%Y-%m", "%Y-%m-%d", "%b %Y", "%B %Y", "%m/%Y", "%Y/%m"):
        try:
            return datetime.strptime(t, fmt).strftime("%Y-%m")
        except ValueError:
            continue
    raise ValueError(f"Not a month: {text!r}")


def _number(text: str) -> float | None:
    t = text.replace("$", "").replace(",", "").strip()
    return float(t) if t else None


# HouseSigma's columns (with a Region column); checked in order, so "average" isn't read as the median
REGION_COLUMNS = [("median", "median"), ("average", "average"), ("avg", "average"), ("days", "dom"),
                  ("dom", "dom"), ("ratio", "ratio"), ("ask", "ratio"), ("listings", "listings"),
                  ("sales", "sales"), ("sold", "sales")]


def _region(text: str) -> str:
    t = text.strip().lower()
    for key, name in REGION_NAMES:
        if t == key or t.startswith(name.lower()) or t == f"{key} region":
            return key
    raise ValueError(f"Not a GTA region: {text!r} (use Toronto, Peel, York, Durham or Halton)")


def _import_regions(pf, rows: list[dict], month_col: str, region_col: str) -> int:
    cols = {c: next((m for name, m in REGION_COLUMNS if name in c.lower()), None)
            for c in rows[0] if c not in (month_col, region_col)}
    if not any(cols.values()):
        raise ValueError("The CSV needs at least one of: Median, Average, Sales, New listings, Days on market, "
                         "Sold-to-ask")
    n = 0
    for r in rows:
        if not (r.get(month_col) or "").strip() or not (r.get(region_col) or "").strip():
            continue
        reg = _region(r[region_col])
        vals = {}
        for c, m in cols.items():
            if m:
                v = _number((r.get(c) or "").replace("%", ""))
                if v:
                    vals[region_key(reg, m)] = v
        if vals:
            enter_month(pf, _month(r[month_col]), vals)
            n += 1
    return n


def import_csv(pf, path: str | Path) -> int:
    """A CSV with a Month (or Quarter) column and any of: Average, Benchmark, Sales, New listings (TRREB, by the
    month) or Multi-residential, Industrial, Office, Retail (cap rates in %, by the quarter). With a Region column
    too, it's HouseSigma's figures by region: Median, Average, Sales, New listings, Days on market, Sold-to-ask.
    Returns the rows read."""
    with open(path, newline="", encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
    if not rows:
        return 0
    region_col = next((c for c in rows[0] if c.lower().strip() in ("region", "area", "city")), None)
    month_col = next((c for c in rows[0] if c.lower().strip() in ("month", "date", "period")), None)
    if region_col:
        if month_col is None:
            raise ValueError("The CSV needs a Month column beside its Region column")
        return _import_regions(pf, rows, month_col, region_col)
    cols = {c: next((k for name, k in CSV_COLUMNS.items() if name in c.lower()), None) for c in rows[0]}
    month_col = next((c for c in rows[0] if c.lower().strip() in ("month", "date", "period", "quarter")), None)
    if month_col is None or not any(cols.values()):
        raise ValueError("The CSV needs a Month (or Quarter) column and at least one of: Average, Benchmark, Sales, "
                         "New listings, or the cap rates Multi-residential, Industrial, Office, Retail")
    n = 0
    for r in rows:
        if not (r.get(month_col) or "").strip():
            continue
        vals = {}
        for c, k in cols.items():
            if k and c != month_col:
                v = _number((r.get(c) or "").replace("%", ""))
                if v:
                    vals[k] = v
        monthly = {k: v for k, v in vals.items() if BY_KEY[k].freq == "M"}
        quarterly = {k: v for k, v in vals.items() if BY_KEY[k].freq == "Q"}
        if monthly:
            enter_month(pf, _month(r[month_col]), monthly)
        if quarterly:
            enter_quarter(pf, _quarter(r[month_col]), quarterly)
        if vals:
            n += 1
    return n


def available(s: Series, period: str) -> int:
    """The month (year × 12 + month − 1) a figure for ``period`` is out — roughly, after its usual publication lag —
    so the track record only uses what was known at the time."""
    y = int(period[:4])
    if s.freq == "Y":                                    # CMHC's October survey: out in January
        return (y + 1) * 12
    if s.freq == "Q":
        end = y * 12 + int(period[-1]) * 3 - 1
        return end + (1 if s.manual else 2)
    m = y * 12 + int(period[5:7]) - 1
    if s.daily:
        return m
    return m + (2 if s.key == "gdp_canada" else 1)
