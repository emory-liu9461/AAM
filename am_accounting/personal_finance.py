"""Personal finances: a monthly budget, and the income you take from your businesses (kept in the portfolio file).

**Income from your businesses** for a year:

* from the portfolio — each holding's distributions / dividends (and, apart, capital returned: return of capital,
  loans repaid, sale proceeds) as recorded on the holding (by hand or from the holding company's books), at **your
  share**: the share set on the Net Worth page (the holding's ownership to start with) ÷ the holding's ownership;
* anything else you take from them, entered by hand: salary, management fees, bonuses, consulting …

**The budget** is a monthly amount per category (income and expenses), against what actually came in and went out
each month — from your statements (see personal_statements.py) plus what you type, except *Business income*, which is
the income from your businesses above (budgeted too, if you like).
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import date

from . import personal as pers

INCOME, EXPENSE = "Income", "Expense"
BUSINESS = "Business income"
INCOME_CATS = ["Salary / employment", BUSINESS, "Rental income (personal)", "Investment income", "Other income"]
EXPENSE_CATS = ["Housing (mortgage / rent)", "Property tax", "Utilities", "Home insurance", "Groceries", "Dining out",
                "Transportation", "Car insurance", "Phone and internet", "Health and fitness", "Childcare and education",
                "Clothing", "Entertainment", "Travel", "Gifts and donations", "Debt payments", "Income tax",
                "Savings and investments", "Other"]
INCOME_KINDS = ["Salary", "Management fee", "Dividend", "Bonus", "Consulting", "Other"]
CAPITAL_KINDS = {"return_of_capital", "loan_repaid", "proceeds"}


def _get(pf, key: str, default):
    raw = pers._setting(pf, key)
    return json.loads(raw) if raw else default


def _put(pf, key: str, value) -> None:
    pers._set(pf, key, json.dumps(value))


# ---- income from your businesses ----

@dataclass
class Received:
    """Money you took from a business, entered by hand."""
    date: str
    company: str
    kind: str = "Salary"
    amount: int = 0
    note: str = ""


def received(pf) -> list[Received]:
    return sorted((Received(**d) for d in _get(pf, "business_income", [])), key=lambda r: r.date)


def save_received(pf, rows: list[Received]) -> None:
    _put(pf, "business_income", [r.__dict__ for r in rows if r.amount or r.company])


INCOME_GROUPS = ["Real estate", "Private business", "Social media", "Consulting", "Other"]


def guess_group(name: str) -> str:
    """The broad heading a line of income goes under, from its name."""
    low = name.lower()
    for group, words in (("Real estate", ("rent", "real estate", "property", "construction", "renovation")),
                         ("Social media", ("social", "youtube", "instagram", "tiktok", "sponsor", "influenc",
                                           "creator", "content")),
                         ("Consulting", ("consult", "advis", "coaching")),
                         ("Private business", ("salary", "management fee", "bonus", "dividend", "business"))):
        if any(w in low for w in words):
            return group
    return "Other"


def holding_group(h) -> str:
    """A company's distributions: Real estate, or Private business."""
    text = f"{getattr(h, 'type', '')} {getattr(h, 'sector', '')}".lower()
    return "Real estate" if any(w in text for w in ("real estate", "multifamily", "property", "residential",
                                                     "commercial", "apartment")) else "Private business"


@dataclass
class IncomeLine:
    """A line of your own income from your businesses (Consulting, Construction, Social media …): what you expect a
    month, under a broad heading (Real estate, Private business, Social media, Consulting, Other)."""
    name: str
    projected: int = 0            # cents a month
    group: str = ""

    def __post_init__(self):
        if not self.group:
            self.group = guess_group(self.name)


DEFAULT_LINES = ["Salary", "Management fee", "Consulting"]


def income_lines(pf, year: int) -> list[IncomeLine]:
    """The year's lines — its own once set, else the latest earlier year's (projections carried over), else the
    usual ones; plus any kind you've entered income under that isn't a line yet."""
    allv = _get(pf, "business_income_lines", {})
    own = allv.get(str(year))
    if own is None:
        earlier = sorted((int(y) for y in allv if int(y) < year), reverse=True)
        own = allv[str(earlier[0])] if earlier else [{"name": n, "projected": 0} for n in DEFAULT_LINES]
    lines = [IncomeLine(**d) for d in own]
    have = {ln.name for ln in lines}
    for r in received(pf):
        if r.date.startswith(str(year)) and r.kind and r.kind not in have:
            lines.append(IncomeLine(r.kind))
            have.add(r.kind)
    return lines


def save_income_lines(pf, year: int, lines: list[IncomeLine]) -> None:
    allv = _get(pf, "business_income_lines", {})
    allv[str(year)] = [ln.__dict__ for ln in lines]
    _put(pf, "business_income_lines", allv)


def add_received(pf, r: Received) -> None:
    date.fromisoformat(r.date)
    if r.amount <= 0:
        raise ValueError("Enter the amount")
    if not r.kind.strip():
        raise ValueError("Choose the income line")
    save_received(pf, received(pf) + [r])


def delete_received(pf, r: Received) -> None:
    rows = received(pf)
    for i, x in enumerate(rows):
        if x == r:
            del rows[i]
            break
    save_received(pf, rows)


@dataclass
class ScheduleRow:
    kind: str                     # "distribution" / "line"
    name: str
    projected: dict[int, int]     # by month
    actual: dict[int, int]        # by month
    note: str = ""                # where the figures came from
    holding_id: int | None = None
    group: str = "Other"          # the broad heading

    @property
    def projected_total(self) -> int:
        return sum(self.projected.values())

    @property
    def actual_total(self) -> int:
        return sum(self.actual.values())

    def projected_to(self, month: int) -> int:
        return sum(v for m, v in self.projected.items() if m <= month)


def income_schedule(pf, year: int) -> tuple[list[ScheduleRow], int]:
    """Projected against actual, by month: each company's distributions to you (projected = the distributions
    planned on its Distributions tab, at your share) and each of your own income lines (projected = its amount a
    month). Returns the rows and the months so far."""
    from . import distributions as ds

    rows: list[ScheduleRow] = []
    holdings = {x.id: x for x in pf.holdings()}
    for h in from_portfolio(pf, year):
        proj: dict[int, int] = {}
        try:
            for p in ds.plans(pf, h.holding_id):
                if p.date.startswith(str(year)):
                    m = int(p.date[5:7])
                    proj[m] = proj.get(m, 0) + round(p.amount * h.share_pct / 100)
        except Exception:  # noqa: BLE001
            pass
        rows.append(ScheduleRow("distribution", h.name, proj, dict(h.by_month),
                                {"recorded": "Recorded distributions", "company books": "From the company's books"}
                                .get(h.source, ""), h.holding_id, holding_group(holdings.get(h.holding_id))))
    got = [r for r in received(pf) if r.date.startswith(str(year))]
    for ln in income_lines(pf, year):
        act: dict[int, int] = {}
        for r in got:
            if r.kind == ln.name:
                m = int(r.date[5:7])
                act[m] = act.get(m, 0) + r.amount
        rows.append(ScheduleRow("line", ln.name, {m: ln.projected for m in range(1, 13)} if ln.projected else {},
                                act, group=ln.group))
    today = date.today()
    through = 12 if year < today.year else (today.month if year == today.year else 0)
    return rows, through


@dataclass
class FromHolding:
    holding_id: int
    name: str
    share_pct: float              # your share of the property
    factor: float                 # your share ÷ the holding's ownership: what of the holding's flows is yours
    distributions: int = 0        # yours, in the year
    capital: int = 0              # capital returned to you (not income)
    by_month: dict[int, int] = field(default_factory=dict)   # distributions by month
    source: str = ""              # where the distributions came from: "recorded" / "company books" / ""


def paid_from_books(company_path: str, year: int, end: date | None = None) -> dict[int, int]:
    """Distributions / dividends a company paid in the year, by month (100%): what went into its equity draw
    accounts (Dividends Paid, Member Distributions, Draws …) in its own books."""
    import sqlite3
    from pathlib import Path

    if not company_path or not Path(company_path).exists():
        return {}
    end = end or date(year, 12, 31)
    out: dict[int, int] = {}
    try:
        conn = sqlite3.connect(f"file:{Path(company_path)}?mode=ro", uri=True)
        try:
            for d, net in conn.execute(
                    "SELECT e.date, l.debit_cents - l.credit_cents FROM journal_lines l "
                    "JOIN journal_entries e ON e.id = l.entry_id JOIN accounts a ON a.id = l.account_id "
                    "WHERE a.type = 'equity' AND a.subtype = 'draw' AND e.date BETWEEN ? AND ?",
                    (f"{year}-01-01", end.isoformat())):
                if net:
                    m = int(d[5:7])
                    out[m] = out.get(m, 0) + net
        finally:
            conn.close()
    except sqlite3.Error:
        return {}
    return {m: v for m, v in out.items() if v > 0}


def from_portfolio(pf, year: int) -> list[FromHolding]:
    """Each holding's distributions and capital returned in the year, at your share: as recorded on the portfolio
    (its flows, or the holding company's books); a company with none recorded that year, but whose own books show
    distributions / dividends paid, counts those (at your share of the company) — so they're added by themselves."""
    from . import portfolio as pfm

    saved = pers.load(pf)
    end = min(date(year, 12, 31), date.today()) if year >= date.today().year else date(year, 12, 31)
    out = []
    for h in pf.holdings():
        share = saved.shares.get(h.id) or pers.my_ownership(pf, h, saved).pct     # from its cap table
        factor = share / h.ownership_pct if h.ownership_pct else 0
        row = FromHolding(h.id, h.name, share, factor)
        try:
            flows = pfm.performance(pf, h, end, with_financials=False).flows
        except Exception:  # noqa: BLE001 — a holding company's books that can't be read: nothing from them
            flows = []
        for f in flows:
            if not f.date.startswith(str(year)):
                continue
            amt = round(f.amount_cents * factor)
            if f.kind == "distribution":
                row.distributions += amt
                m = int(f.date[5:7])
                row.by_month[m] = row.by_month.get(m, 0) + amt
            elif f.kind in CAPITAL_KINDS:
                row.capital += amt
        if row.distributions:
            row.source = "recorded"
        elif h.company_path:                   # nothing recorded: what the company's own books show it paid
            paid = paid_from_books(h.company_path, year, end)
            for m, v in paid.items():
                amt = round(v * share / 100)
                if amt:
                    row.by_month[m] = row.by_month.get(m, 0) + amt
                    row.distributions += amt
            if row.distributions:
                row.source = "company books"
        if row.distributions or row.capital or h.status == "active":
            out.append(row)
    return out


@dataclass
class BusinessIncome:
    year: int
    holdings: list[FromHolding]
    entered: list[Received]

    @property
    def distributions(self) -> int:
        return sum(h.distributions for h in self.holdings)

    @property
    def capital(self) -> int:
        return sum(h.capital for h in self.holdings)

    @property
    def other(self) -> int:
        return sum(r.amount for r in self.entered)

    @property
    def total(self) -> int:
        """Income: distributions + what you entered (capital returned isn't income)."""
        return self.distributions + self.other

    def by_month(self) -> dict[int, int]:
        out = dict.fromkeys(range(1, 13), 0)
        for h in self.holdings:
            for m, v in h.by_month.items():
                out[m] += v
        for r in self.entered:
            out[int(r.date[5:7])] += r.amount
        return out

    def by_company(self) -> dict[str, int]:
        out: dict[str, int] = {}
        for h in self.holdings:
            if h.distributions:
                out[h.name] = out.get(h.name, 0) + h.distributions
        for r in self.entered:
            out[r.company or "Other"] = out.get(r.company or "Other", 0) + r.amount
        return out


def business_income(pf, year: int) -> BusinessIncome:
    return BusinessIncome(year, from_portfolio(pf, year), [r for r in received(pf) if r.date.startswith(str(year))])


# ---- the budget ----

@dataclass
class Line:
    group: str                    # Income / Expense
    category: str
    budget: int = 0               # a month


def budget_lines(pf, year: int | None = None) -> list[Line]:
    """The budget for ``year`` (its own, once it has one; otherwise the standing budget)."""
    if year is not None:
        own = _get(pf, "personal_budget_years", {}).get(str(year))
        if own is not None:
            return [Line(**r) for r in own]
    rows = _get(pf, "personal_budget", None)
    if rows is None:
        return [Line(INCOME, c) for c in INCOME_CATS] + [Line(EXPENSE, c) for c in EXPENSE_CATS]
    return [Line(**r) for r in rows]


def save_budget_lines(pf, lines: list[Line], year: int | None = None) -> None:
    if year is None:
        _put(pf, "personal_budget", [ln.__dict__ for ln in lines])
        return
    allv = _get(pf, "personal_budget_years", {})
    allv[str(year)] = [ln.__dict__ for ln in lines]
    _put(pf, "personal_budget_years", allv)


def budget_years(pf) -> list[int]:
    """Years with a budget of their own or anything entered."""
    ys = {int(y) for y in _get(pf, "personal_budget_years", {})} | {int(y) for y in _get(pf, "personal_actuals", {})}
    return sorted(ys)


def import_budget(pf, from_year: int, to_year: int, how: str = "budget") -> list[Line]:
    """Start ``to_year``'s budget from ``from_year``: its categories with its budget a month (``how="budget"``), or
    with what you actually averaged a month that year (``how="actual"``). Replaces ``to_year``'s budget."""
    lines = budget_lines(pf, from_year)
    if how == "actual":
        b = budget(pf, from_year)
        months = b.through or 12
        got = {(r.line.group, r.line.category): r.actual for r in b.rows}
        for ln in lines:
            ln.budget = round(got.get((ln.group, ln.category), 0) / months)
    save_budget_lines(pf, lines, to_year)
    return lines


def actuals(pf, year: int) -> dict[str, dict[int, int]]:
    """{category: {month: cents}} entered for the year (Business income isn't here: it comes from the businesses)."""
    raw = _get(pf, "personal_actuals", {}).get(str(year), {})
    return {c: {int(m): v for m, v in ms.items()} for c, ms in raw.items()}


def set_actual(pf, year: int, category: str, month: int, cents: int | None) -> None:
    allv = _get(pf, "personal_actuals", {})
    yr = allv.setdefault(str(year), {})
    cat = yr.setdefault(category, {})
    if cents:
        cat[str(month)] = cents
    else:
        cat.pop(str(month), None)
    _put(pf, "personal_actuals", allv)


@dataclass
class BudgetRow:
    line: Line
    months: dict[int, int]        # actual by month (statements + typed)
    auto: bool = False            # Business income: from the businesses
    statements: dict[int, int] = field(default_factory=dict)   # the part from your statements

    @property
    def actual(self) -> int:
        return sum(self.months.values())

    def budget_to(self, month: int) -> int:
        return self.line.budget * month


@dataclass
class Budget:
    year: int
    rows: list[BudgetRow]
    through: int                  # months of the year so far (for year-to-date)

    def total(self, group: str, month: int | None = None) -> int:
        rs = [r for r in self.rows if r.line.group == group]
        return sum(r.months.get(month, 0) for r in rs) if month else sum(r.actual for r in rs)

    def budget_total(self, group: str) -> int:
        return sum(r.line.budget for r in self.rows if r.line.group == group)

    def net(self, month: int | None = None) -> int:
        return self.total(INCOME, month) - self.total(EXPENSE, month)


def budget(pf, year: int) -> Budget:
    from . import personal_statements as pst

    lines = budget_lines(pf, year)
    acts = actuals(pf, year)
    stm = pst.monthly(pf, year)
    biz = business_income(pf, year).by_month()
    rows = []
    for ln in lines:
        if ln.category == BUSINESS:
            rows.append(BudgetRow(ln, {m: v for m, v in biz.items() if v}, auto=True))
        else:
            typed, st = acts.get(ln.category, {}), stm.get(ln.category, {})
            both = {m: typed.get(m, 0) + st.get(m, 0) for m in set(typed) | set(st)}
            rows.append(BudgetRow(ln, {m: v for m, v in both.items() if v}, statements=st))
    today = date.today()
    through = 12 if year < today.year else (today.month if year == today.year else 0)
    return Budget(year, rows, through)


# ---- projected (the budget) against actual, for this week, month and year ----

@dataclass
class Period:
    name: str                     # This week / This month / This year
    start: date
    end: date
    income_proj: int = 0
    income: int = 0
    spend_proj: int = 0
    spend: int = 0
    cash_start: int | None = None  # cash at the start (the snapshot at or before it)
    cash_now: int = 0

    @property
    def saved_proj(self) -> int:
        return self.income_proj - self.spend_proj

    @property
    def saved(self) -> int:
        return self.income - self.spend

    @property
    def cash_proj(self) -> int | None:
        """Where cash should end up: the start, plus what the budget says you'd save."""
        return None if self.cash_start is None else self.cash_start + self.saved_proj


def periods(pf, today: date | None = None) -> list[Period]:
    """This week (Monday on), this month and this year: the budget (a week is 12/52 of a month; the year is the
    whole year's budget) against what's come in and gone out so far, and your cash."""
    from datetime import timedelta

    from . import personal as pers
    from . import personal_accounts as pacc
    from . import personal_statements as pst

    today = today or date.today()
    b = budget(pf, today.year)
    inc_m, exp_m = b.budget_total(INCOME), b.budget_total(EXPENSE)
    week_start = today - timedelta(days=today.weekday())
    month_start = today.replace(day=1)
    year_start = today.replace(month=1, day=1)
    out = [Period("This week", week_start, today, round(inc_m * 12 / 52), 0, round(exp_m * 12 / 52)),
           Period("This month", month_start, today, inc_m, b.total(INCOME, today.month), exp_m,
                  b.total(EXPENSE, today.month)),
           Period("This year", year_start, today, inc_m * 12, b.total(INCOME), exp_m * 12, b.total(EXPENSE))]
    # the week: from your statements (typed actuals are by month) and what you entered from your businesses
    income_cats = set(INCOME_CATS)
    for t in pst.transactions(pf, today.year):
        if week_start.isoformat() <= t.date <= today.isoformat() and t.category not in ("", pst.TRANSFER) \
                and t.approved:                  # approved: an actual
            if t.category in income_cats:
                out[0].income += t.amount
            else:
                out[0].spend += -t.amount
    out[0].income += sum(r.amount for r in received(pf) if week_start.isoformat() <= r.date <= today.isoformat())
    cash_now = sum(e.amount for e in pacc.entries(pf)[0] if e.kind in pers.CASH_KINDS)
    hist = pers.history(pf)
    for p in out:
        p.cash_now = cash_now
        before = [h for h in hist if h.date <= p.start.isoformat()]
        p.cash_start = before[-1].cash if before else None
    return out
