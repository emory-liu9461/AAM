"""Planning (Portfolio → Planning): the portfolio looked at forward, against today's market.

* **Debt & renewals** — every loan in the portfolio, when it matures, and what its payment would be if it renewed
  at today's 5-year Government of Canada bond yield plus a lender spread (the spread is a setting; 5-year fixed
  mortgages are priced off that yield). The yield comes from Market Data.
* **Valuation** — each real-estate holding's last-twelve-months NOI capitalized at the market multi-residential
  cap rate (Market Data → Cap rates), and how its value and equity move if cap rates move 25 or 50 bps.
* **Lease expiries** — every lease ending in the next 24 months (or ended, not month-to-month), with its rent
  against the market rent on the rent roll, and the rent lost to below-market leases ("loss to lease").
* **Capital plan** — building components (roof, boiler, windows, elevators, suites …): when each was last replaced,
  how long it lasts and what it costs, so the replacements fall in the years they're due. Planned replacements in
  the next twelve months show on Coming Up and the Master Cash Flow.

Everything here is worked out on this computer from the portfolio file, the company files and the market figures
already pulled; nothing is sent anywhere.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

from . import market_data as md
from . import operations as ops
from . import portfolio as pfm

DEFAULT_SPREAD = 1.50          # points over the 5-year Government of Canada yield
HORIZON_MONTHS = 24            # debt maturing / leases ending within this many months are flagged
CAP_STEPS = [-0.50, -0.25, 0.0, 0.25, 0.50]   # cap rate moves, in points


def _setting(pf, key: str, default: str = "") -> str:
    md._ready(pf)
    return md._setting(pf, key, default)


def spread(pf) -> float:
    try:
        return float(_setting(pf, "renewal_spread", str(DEFAULT_SPREAD)))
    except ValueError:
        return DEFAULT_SPREAD


def set_spread(pf, v: float) -> None:
    if not 0 <= v <= 10:
        raise ValueError("The spread is 0 to 10 points")
    md._ready(pf)
    md._set_setting(pf, "renewal_spread", f"{v:.2f}")


def _months_between(a: date, b: date) -> int:
    return (b.year - a.year) * 12 + b.month - a.month


def _active(pf) -> list[pfm.Holding]:
    return [h for h in pf.holdings() if h.status == "active"]


# ---- debt and renewals ----

@dataclass
class Renewal:
    company: str
    lender: str
    kind: str
    balance: int
    rate: float | None
    maturity: str | None
    months_left: int | None
    payment: int                   # the regular payment now
    freq: str
    renewal_rate: float | None     # today's 5-year yield + the spread
    new_payment: int | None        # the payment at the renewal rate, on the balance left at maturity
    balance_at_maturity: int | None
    terms_missing: bool = False

    @property
    def soon(self) -> bool:
        return self.months_left is not None and self.months_left <= HORIZON_MONTHS

    @property
    def change(self) -> int | None:
        """How much the payment goes up (+) or down per period on renewal."""
        return None if self.new_payment is None or not self.payment else self.new_payment - self.payment

    @property
    def annual_change(self) -> int | None:
        n = pfm.PER_YEAR.get(self.freq, 12) or 12
        return None if self.change is None else self.change * n


@dataclass
class DebtPlan:
    rows: list[Renewal]
    yield_5y: float | None
    yield_period: str
    spread: float

    @property
    def renewal_rate(self) -> float | None:
        return None if self.yield_5y is None else self.yield_5y + self.spread

    @property
    def total(self) -> int:
        return sum(r.balance for r in self.rows)

    @property
    def maturing_soon(self) -> int:
        return sum(r.balance for r in self.rows if r.soon)

    @property
    def weighted_rate(self) -> float | None:
        w = [(r.balance, r.rate) for r in self.rows if r.rate is not None and r.balance]
        tot = sum(b for b, _ in w)
        return sum(b * x for b, x in w) / tot if tot else None

    @property
    def annual_change_soon(self) -> int:
        return sum(r.annual_change or 0 for r in self.rows if r.soon)


def debt_plan(pf, today: date | None = None, *, with_books: bool = True) -> DebtPlan:
    today = today or date.today()
    y = md.latest(pf, "goc_5y")
    sp = spread(pf)
    renew = None if y.value is None else y.value + sp
    rows = []
    for h in _active(pf):
        for ln in pfm.loans(pf, h, today, with_books=with_books):
            mat = ln.maturity_date
            left = _months_between(today, date.fromisoformat(mat)) if mat else None
            bal_mat = None
            if mat:
                bal_mat = ln.scheduled_balance(date.fromisoformat(mat))
                if bal_mat is None:
                    bal_mat = ln.balance
            new = None
            if renew is not None and bal_mat and not ln.terms_missing:
                amort_left = max((ln.amortization or 300) - (ln.term_months or 0), 12) if ln.repayment != \
                    "Interest only" else 0
                new = pfm.scheduled_payment(bal_mat, renew, amort_left or 12, ln.payment_freq,
                                            ln.repayment)
            rows.append(Renewal(h.name, ln.lender, ln.kind, ln.balance, ln.rate_pct, mat, left,
                                0 if ln.terms_missing else ln.payment, ln.payment_freq, renew, new, bal_mat,
                                ln.terms_missing))
    rows.sort(key=lambda r: (r.months_left is None, r.months_left if r.months_left is not None else 0, r.company))
    return DebtPlan(rows, y.value, y.period, sp)


# ---- valuation at the market cap rate ----

@dataclass
class Value:
    company: str
    noi: int
    value_now: int | None           # the company value on file (equity + debt)
    implied_cap: float | None       # NOI ÷ value now
    debt: int
    share: float
    values: list[int] = field(default_factory=list)   # at each of CAP_STEPS around the market cap rate

    def equity(self, i: int) -> int:
        return self.values[i] - self.debt


@dataclass
class ValuationPlan:
    rows: list[Value]
    market_cap: float | None
    cap_period: str
    left_out: list[str]

    @property
    def caps(self) -> list[float | None]:
        return [None if self.market_cap is None else self.market_cap + s for s in CAP_STEPS]

    def total(self, i: int) -> int:
        return sum(r.values[i] for r in self.rows)

    def total_equity(self, i: int) -> int:
        return sum(r.equity(i) for r in self.rows)


def _real_estate(h: pfm.Holding) -> bool:
    return "real estate" in f"{h.type} {h.sector}".lower()


def valuation_plan(pf, performances, cap_rate: float | None = None) -> ValuationPlan:
    """Each real-estate holding's NOI ÷ the market cap rate (or ``cap_rate``), and ±25 / ±50 bps."""
    lt = md.latest(pf, "cap_multires")
    cap = cap_rate if cap_rate is not None else lt.value
    rows, out = [], []
    for p in performances or []:
        h = p.holding
        if h.status != "active" or not _real_estate(h):
            continue
        f = p.financials
        if f is None or getattr(f, "error", "") or not f.ebitda_ltm or f.ebitda_ltm <= 0:
            out.append(h.name)
            continue
        noi = f.ebitda_ltm
        vals = [round(noi / ((cap + s) / 100)) if cap is not None and cap + s > 0 else 0 for s in CAP_STEPS]
        cv = p.company_value
        rows.append(Value(h.name, noi, cv, noi / cv * 100 if cv else None, p.debt, p.share, vals))
    return ValuationPlan(rows, cap, lt.period if cap_rate is None else "", out)


# ---- lease expiries ----

@dataclass
class Lease:
    company: str
    unit: str
    tenant: str
    unit_type: str
    lease_end: str               # a date, or '' / MTM
    months_left: int | None      # None: month-to-month or no end date
    rent: int                    # base rent, a month
    market: int                  # market rent on the rent roll, a month
    market_source: str = "Rent roll"

    @property
    def gap(self) -> int:
        """Market − rent, a month (+ = below market)."""
        return self.market - self.rent if self.market and self.rent else 0


@dataclass
class LeasePlan:
    rows: list[Lease]                    # leases ending within the horizon, or ended
    mtm: int                             # month-to-month tenancies
    units: int
    occupied: int
    loss_to_lease: int                   # every occupied unit's (market − rent), a month, where market > rent
    by_quarter: dict[str, int] = field(default_factory=dict)   # "2027-Q1": leases ending

    @property
    def ended(self) -> list[Lease]:
        return [x for x in self.rows if x.months_left is not None and x.months_left < 0]


def _market_rent(u: ops.Unit, pf) -> tuple[int, str]:
    """The unit's market rent from the rent roll; without one, Toronto's average asking rent for its size."""
    if u.market_cents:
        return u.market_cents, "Rent roll"
    t = u.unit_type.lower()
    key = "rent_1br" if ("1" in t or "one" in t or "bach" in t or "studio" in t) else \
        "rent_2br" if ("2" in t or "two" in t or "3" in t or "three" in t) else None
    if key:
        lt = md.latest(pf, key)
        if lt.value:
            return round(lt.value * 100), "Toronto asking rent"
    return 0, ""


def lease_plan(pf, today: date | None = None) -> LeasePlan:
    today = today or date.today()
    rows, mtm, n, occ, loss = [], 0, 0, 0, 0
    by_q: dict[str, int] = {}
    for h in _active(pf):
        for u in ops.units(pf, h.id):
            n += 1
            if not u.occupied:
                continue
            occ += 1
            market, src = _market_rent(u, pf)
            if market > u.rent_cents > 0:
                loss += market - u.rent_cents
            if u.mtm or not u.lease_end.strip():
                mtm += 1 if u.mtm else 0
                continue
            try:
                end = date.fromisoformat(u.lease_end.strip()[:10])
            except ValueError:
                continue
            left = _months_between(today, end)
            if left <= HORIZON_MONTHS:
                rows.append(Lease(h.name, u.unit, u.tenant, u.unit_type, end.isoformat(), left, u.rent_cents,
                                  market, src))
                if left >= 0:
                    q = f"{end.year}-Q{(end.month - 1) // 3 + 1}"
                    by_q[q] = by_q.get(q, 0) + 1
    rows.sort(key=lambda x: (x.lease_end, x.company, x.unit))
    return LeasePlan(rows, mtm, n, occ, loss, dict(sorted(by_q.items())))


# ---- capital plan ----

SCHEMA = """
CREATE TABLE IF NOT EXISTS capital_items (
    id            INTEGER PRIMARY KEY,
    holding_id    INTEGER NOT NULL,
    component     TEXT NOT NULL,
    last_replaced INTEGER,                 -- year
    life_years    INTEGER NOT NULL DEFAULT 0,
    cost_cents    INTEGER NOT NULL DEFAULT 0,
    planned       TEXT NOT NULL DEFAULT '',  -- YYYY-MM, when set by hand (else last replaced + life)
    note          TEXT NOT NULL DEFAULT ''
);
"""

# typical useful lives (years) to start from
TYPICAL_LIFE = {"Roof": 20, "Boiler": 25, "Windows": 30, "Elevator modernization": 25, "Parking garage repairs": 15,
                "Balconies and railings": 30, "Make-up air unit": 20, "Domestic hot water tanks": 12,
                "Fire alarm panel": 20, "Suite renovations": 15, "Common area refresh": 10, "Paving": 20,
                "Exterior caulking": 15, "Laundry equipment": 10, "Security / intercom": 12}


@dataclass
class CapitalItem:
    holding_id: int
    component: str
    last_replaced: int | None = None
    life_years: int = 0
    cost_cents: int = 0
    planned: str = ""
    note: str = ""
    id: int | None = None
    company: str = ""

    @property
    def due(self) -> str:
        """When it's due: YYYY-MM as planned, else the year it was last replaced + its life (as January)."""
        if self.planned:
            return self.planned
        if self.last_replaced and self.life_years:
            return f"{self.last_replaced + self.life_years:04d}-01"
        return ""

    @property
    def due_year(self) -> int | None:
        return int(self.due[:4]) if self.due else None


def ready(pf) -> None:
    pf.conn.executescript(SCHEMA)


def capital_items(pf, holding_id: int | None = None) -> list[CapitalItem]:
    ready(pf)
    names = {h.id: h.name for h in pf.holdings()}
    sql, args = "SELECT * FROM capital_items", ()
    if holding_id is not None:
        sql, args = sql + " WHERE holding_id=?", (holding_id,)
    out = [CapitalItem(r["holding_id"], r["component"], r["last_replaced"], r["life_years"], r["cost_cents"],
                       r["planned"], r["note"], r["id"], names.get(r["holding_id"], ""))
           for r in pf.conn.execute(sql, args)]
    out.sort(key=lambda x: (x.due or "9999", x.company, x.component))
    return out


def save_capital_item(pf, it: CapitalItem) -> int:
    ready(pf)
    if not it.component.strip():
        raise ValueError("Name the component (roof, boiler …)")
    if it.planned:
        date.fromisoformat(it.planned + "-01")
    if it.cost_cents < 0 or it.life_years < 0:
        raise ValueError("The cost and life can't be negative")
    row = (it.holding_id, it.component.strip(), it.last_replaced, it.life_years, it.cost_cents, it.planned, it.note)
    with pf.conn:
        if it.id is None:
            it.id = pf.conn.execute("INSERT INTO capital_items(holding_id, component, last_replaced, life_years, "
                                    "cost_cents, planned, note) VALUES (?,?,?,?,?,?,?)", row).lastrowid
        else:
            pf.conn.execute("UPDATE capital_items SET holding_id=?, component=?, last_replaced=?, life_years=?, "
                            "cost_cents=?, planned=?, note=? WHERE id=?", row + (it.id,))
    return it.id


def delete_capital_item(pf, item_id: int) -> None:
    ready(pf)
    with pf.conn:
        pf.conn.execute("DELETE FROM capital_items WHERE id=?", (item_id,))


def capital_by_year(pf, today: date | None = None, years: int = 10) -> tuple[list[int], dict[str, list[int]], int]:
    """(years, {company: cost in each year}, overdue cost) for the next ``years`` years; anything due before this
    year is overdue (counted apart)."""
    today = today or date.today()
    ys = list(range(today.year, today.year + years))
    rows: dict[str, list[int]] = {}
    overdue = 0
    for it in capital_items(pf):
        y = it.due_year
        if y is None or not it.cost_cents:
            continue
        if y < today.year:
            overdue += it.cost_cents
            continue
        if y in ys:
            rows.setdefault(it.company or "—", [0] * len(ys))[ys.index(y)] += it.cost_cents
    return ys, rows, overdue


def capital_coming(pf, end: date) -> list[CapitalItem]:
    """Replacements with a cost due by ``end`` (overdue ones included: they're due now)."""
    return [it for it in capital_items(pf) if it.due and it.cost_cents and it.due + "-01" <= end.isoformat()]
