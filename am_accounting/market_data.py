"""Market data (the Market Data section at the top): the figures that move real estate — GTA housing prices, GTA
rents and Canadian interest rates — pulled from public sources now and then, and kept in the portfolio file so the
dashboard works offline.

Where each comes from (public data only; nothing about you or your companies is sent — just a request for the
series):

* **Bank of Canada** (Valet API, www.bankofcanada.ca/valet) — the policy (overnight) rate, the prime rate, the
  5-year conventional mortgage rate and the 5-year Government of Canada bond yield (what fixed mortgages price off).
* **Statistics Canada** (Web Data Service, www150.statcan.gc.ca) — the New Housing Price Index for Toronto (monthly),
  average asking rents in the Toronto CMA (quarterly) and CMHC's average rents for Toronto (October survey, yearly).
* **TRREB** — the GTA resale average and benchmark price, sales and new listings. TRREB doesn't offer them as a data
  feed, so they're entered each month from its Market Watch (or imported from a CSV).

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
TRREB_URL = "https://trreb.ca/market-data/market-watch/"
TIMEOUT = 25

HOUSING, RENTS, RATES = "GTA housing prices", "GTA rents", "Canadian interest rates"
GROUPS = [HOUSING, RENTS, RATES]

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
    unit: str                 # "%", "$", "index", "count"
    freq: str                 # "M", "Q", "Y"
    source: str
    fetch: tuple = ()         # ("boc", series id) / ("statcan", product id, coordinate) / () entered by hand
    note: str = ""

    @property
    def manual(self) -> bool:
        return not self.fetch


SERIES: list[Series] = [
    Series("trreb_avg", "GTA average resale price", HOUSING, "$", "M", "TRREB",
           note="All home types, TRREB Market Watch"),
    Series("trreb_benchmark", "GTA benchmark price (HPI composite)", HOUSING, "$", "M", "TRREB",
           note="MLS® Home Price Index composite benchmark, TRREB Market Watch"),
    Series("trreb_sales", "GTA home sales", HOUSING, "count", "M", "TRREB"),
    Series("trreb_listings", "GTA new listings", HOUSING, "count", "M", "TRREB"),
    Series("nhpi_toronto", "Toronto new housing price index", HOUSING, "index", "M", "Statistics Canada",
           ("statcan", 18100205, "20.1.0.0.0.0.0.0.0.0"), "Total (house and land), December 2016 = 100"),
    Series("rent_1br", "Toronto asking rent — 1 bedroom", RENTS, "$", "Q", "Statistics Canada",
           ("statcan", 46100092, "27.2.1.0.0.0.0.0.0.0"), "Average asking rent, apartments, Toronto CMA"),
    Series("rent_2br", "Toronto asking rent — 2 bedrooms", RENTS, "$", "Q", "Statistics Canada",
           ("statcan", 46100092, "27.3.1.0.0.0.0.0.0.0"), "Average asking rent, apartments, Toronto CMA"),
    Series("cmhc_1br", "Toronto average rent — 1 bedroom (CMHC)", RENTS, "$", "Y", "CMHC via Statistics Canada",
           ("statcan", 34100133, "125.4.2.0.0.0.0.0.0.0"), "Purpose-built apartments, October survey (all tenants)"),
    Series("cmhc_2br", "Toronto average rent — 2 bedrooms (CMHC)", RENTS, "$", "Y", "CMHC via Statistics Canada",
           ("statcan", 34100133, "125.4.3.0.0.0.0.0.0.0"), "Purpose-built apartments, October survey (all tenants)"),
    Series("boc_policy", "Bank of Canada policy rate", RATES, "%", "M", "Bank of Canada", ("boc", "V39079"),
           "Target for the overnight rate"),
    Series("prime", "Prime rate", RATES, "%", "M", "Bank of Canada", ("boc", "V80691311")),
    Series("mortgage_5y", "5-year conventional mortgage rate", RATES, "%", "M", "Bank of Canada",
           ("boc", "V80691335"), "Posted rate at the chartered banks"),
    Series("goc_5y", "5-year Government of Canada bond yield", RATES, "%", "M", "Bank of Canada",
           ("boc", "BD.CDN.5YR.DQ.YLD"), "What fixed-rate mortgages are priced off"),
]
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
    s = BY_KEY[key]
    pts = points(pf, key)
    if not pts:
        return Latest(s)
    last = pts[-1]
    per_year = {"M": 12, "Q": 4, "Y": 1}[s.freq]

    def at(period: str) -> float | None:            # that period, or the closest one before it (a gap in the data)
        before = [p for p in pts if p.period <= period]
        slack = 1 if s.group == RATES else 0         # rates: the month before if a month had no reading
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
        return f"{v:.2f}%"
    if s.unit == "$":
        return f"${v:,.0f}"
    if s.unit == "count":
        return f"{v:,.0f}"
    return f"{v:,.1f}"


def fmt_change(s: Series, ch: float | None) -> str:
    if ch is None:
        return "—"
    if s.unit == "%":
        bp = round(ch * 100)
        return "no change" if not bp else f"{'+' if bp > 0 else '−'}{abs(bp)} bps"
    return "no change" if abs(ch) < 0.05 else f"{'+' if ch > 0 else '−'}{abs(ch):.1f}%"


# ---- fetching (network: no database here, so it can run off the main thread) ----

def _get(url: str, body: bytes | None = None) -> object:
    req = urllib.request.Request(url, data=body, headers={"User-Agent": "Aedalus-Nexus market data",
                                                          "Content-Type": "application/json",
                                                          "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=TIMEOUT) as r:     # noqa: S310 (fixed https addresses)
        return json.loads(r.read().decode("utf-8"))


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
            pts.append(Point(_statcan_period(ref, s.freq), float(p["value"]), ref))
        out[s.key] = sorted(pts, key=lambda p: p.period)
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
        body = json.dumps([{"productId": s.fetch[1], "coordinate": s.fetch[2],
                            "latestN": {"M": 12, "Q": 4, "Y": 1}[s.freq] * YEARS_BACK} for s in sc]).encode()
        try:
            got.update(parse_statcan(get(STATCAN_URL, body), sc))
        except Exception as e:  # noqa: BLE001
            problems.append(f"Statistics Canada: {e}")
    missing = [s.label for s in boc + sc if s.key not in got]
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

def enter_month(pf, month: str, values: dict[str, float | None]) -> None:
    """``month`` as YYYY-MM; ``values`` keyed by series (TRREB ones); None or 0 leaves a figure out."""
    datetime.strptime(month, "%Y-%m")
    for k, v in values.items():
        s = BY_KEY[k]
        if not s.manual:
            raise ValueError(f"{s.label} is pulled in automatically")
        if v:
            save_points(pf, k, [Point(month, float(v), month + "-01")], "TRREB (entered)")


CSV_COLUMNS = {"average": "trreb_avg", "avg": "trreb_avg", "benchmark": "trreb_benchmark", "hpi": "trreb_benchmark",
               "sales": "trreb_sales", "listings": "trreb_listings", "new listings": "trreb_listings"}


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


def import_csv(pf, path: str | Path) -> int:
    """A CSV with a Month column and any of: Average, Benchmark, Sales, New listings. Returns the months read."""
    with open(path, newline="", encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
    if not rows:
        return 0
    cols = {c: next((k for name, k in CSV_COLUMNS.items() if name in c.lower()), None) for c in rows[0]}
    month_col = next((c for c in rows[0] if c.lower().strip() in ("month", "date", "period")), None)
    if month_col is None or not any(cols.values()):
        raise ValueError("The CSV needs a Month column and at least one of: Average, Benchmark, Sales, New listings")
    n = 0
    for r in rows:
        if not (r.get(month_col) or "").strip():
            continue
        vals = {}
        for c, k in cols.items():
            if k and c != month_col:
                v = _number(r.get(c) or "")
                if v:
                    vals[k] = v
        if vals:
            enter_month(pf, _month(r[month_col]), vals)
            n += 1
    return n
