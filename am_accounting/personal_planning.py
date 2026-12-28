"""Personal planning (Personal Finance → Taxes, Goals, Bills & Renewals). Worked out on this computer, kept in the
portfolio file; nothing is sent anywhere.

**Taxes** — an *estimate*, for an Ontario resident, from the rates in :data:`RATES` (2025). It isn't a return and
doesn't cover every credit; check anything you act on with your accountant.

* **This year's estimate** — your salary and bonus, fees and consulting, and dividends from your companies (Income from
  Businesses), less your RRSP contributions: federal and Ontario tax, the Ontario surtax and health premium, CPP.
* **Salary or dividend** — the same company profit paid to you as salary (the company deducts it, both sides pay CPP)
  or as a dividend (the company pays its small-business tax first): what reaches you either way, and the RRSP room
  a salary makes.
* **RRSP and TFSA room** — from what you enter off your notice of assessment, the yearly limits and what you've put in.

**Goals** — a target, a date and what you put away each month; whether it gets there at an assumed return, and the
monthly amount that would.

**Bills & renewals** — insurance, property tax, mortgage renewals, licences, subscriptions …: the next date for each
(repeating ones roll forward), and which are due within their reminder window.
"""

from __future__ import annotations

from calendar import monthrange
from dataclasses import asdict, dataclass, field
from datetime import date

from . import personal_finance as pfin

# ---- tax rates (2025, Ontario) — an estimate's inputs, in dollars ----

RATES = {
    "year": 2025,
    "federal": [(57_375, 0.145), (114_750, 0.205), (177_882, 0.26), (253_414, 0.29), (None, 0.33)],
    "federal_bpa": 16_129, "federal_bpa_min": 14_538,     # the basic amount shrinks from the 4th bracket to the 5th
    "employment_amount": 1_471,
    "ontario": [(52_886, 0.0505), (105_775, 0.0915), (150_000, 0.1116), (220_000, 0.1216), (None, 0.1316)],
    "ontario_bpa": 12_747,
    "surtax": [(5_710, 0.20), (7_307, 0.36)],               # % of Ontario tax over each threshold
    "cpp_rate": 0.0595, "cpp_ympe": 71_300, "cpp_exemption": 3_500,
    "cpp2_rate": 0.04, "cpp_yampe": 81_200,
    "nonelig_grossup": 0.15, "nonelig_fed_dtc": 0.090301, "nonelig_on_dtc": 0.029863,
    "small_business_rate": 0.122,                           # 9% federal + 3.2% Ontario, on active business income
}

RRSP_LIMITS = {2022: 29_210, 2023: 30_780, 2024: 31_560, 2025: 32_490, 2026: 33_810}
TFSA_LIMITS = {**{y: 5_000 for y in range(2009, 2013)}, 2013: 5_500, 2014: 5_500, 2015: 10_000,
               **{y: 5_500 for y in range(2016, 2019)}, **{y: 6_000 for y in range(2019, 2023)}, 2023: 6_500,
               2024: 7_000, 2025: 7_000, 2026: 7_000}


def _brackets(income: float, table) -> float:
    tax, low = 0.0, 0.0
    for top, rate in table:
        if top is None or income <= top:
            return tax + max(income - low, 0) * rate
        tax += (top - low) * rate
        low = top
    return tax


def health_premium(income: float) -> float:
    """The Ontario Health Premium."""
    steps = [(20_000, 0, 0.0, 0), (25_000, 0, 0.06, 300), (36_000, 300, 0, 300), (38_500, 300, 0.06, 450),
             (48_000, 450, 0, 450), (48_600, 450, 0.25, 600), (72_000, 600, 0, 600), (72_600, 600, 0.25, 750),
             (200_000, 750, 0, 750), (200_600, 750, 0.25, 900)]
    low = 0.0
    for top, base, rate, cap in steps:
        if income <= top:
            return 0.0 if top == 20_000 else min(base + (income - low) * rate, cap)
        low = top
    return 900.0


def cpp(salary: float) -> float:
    """One side's CPP (the employee's; the employer pays the same)."""
    r = RATES
    base = max(min(salary, r["cpp_ympe"]) - r["cpp_exemption"], 0) * r["cpp_rate"]
    second = max(min(salary, r["cpp_yampe"]) - r["cpp_ympe"], 0) * r["cpp2_rate"]
    return base + second


@dataclass
class TaxEstimate:
    employment: float = 0.0
    other: float = 0.0             # fees, consulting (self-employment CPP not counted)
    dividends: float = 0.0         # non-eligible (from a small-business company), as paid
    rrsp: float = 0.0              # RRSP deduction
    taxable: float = 0.0
    federal: float = 0.0
    ontario: float = 0.0
    surtax: float = 0.0
    health: float = 0.0
    cpp: float = 0.0

    @property
    def income(self) -> float:
        return self.employment + self.other + self.dividends

    @property
    def income_tax(self) -> float:
        return self.federal + self.ontario + self.surtax + self.health

    @property
    def total(self) -> float:
        return self.income_tax + self.cpp

    @property
    def after_tax(self) -> float:
        return self.income - self.total

    @property
    def average_rate(self) -> float | None:
        return self.total / self.income if self.income else None


def estimate(employment: float = 0, other: float = 0, dividends: float = 0, rrsp: float = 0) -> TaxEstimate:
    """Income tax (federal, Ontario, surtax, health premium) and CPP on a year's income, in dollars."""
    r = RATES
    e = TaxEstimate(employment, other, dividends, rrsp)
    grossed = dividends * (1 + r["nonelig_grossup"])
    e.cpp = cpp(employment)
    e.taxable = max(employment + other + grossed - rrsp, 0)
    lo = r["federal"][0][1]
    top3, top4 = r["federal"][2][0], r["federal"][3][0]
    bpa = r["federal_bpa"] - (r["federal_bpa"] - r["federal_bpa_min"]) * min(max(e.taxable - top3, 0) /
                                                                               (top4 - top3), 1)
    fed_credits = (bpa + min(r["employment_amount"], employment) + e.cpp) * lo
    e.federal = max(_brackets(e.taxable, r["federal"]) - fed_credits - grossed * r["nonelig_fed_dtc"], 0)
    on_lo = r["ontario"][0][1]
    on_basic = max(_brackets(e.taxable, r["ontario"]) - (r["ontario_bpa"] + e.cpp) * on_lo, 0)
    e.surtax = sum(max(on_basic - t, 0) * rate for t, rate in r["surtax"])
    e.ontario = max(on_basic - grossed * r["nonelig_on_dtc"], 0)
    e.health = health_premium(e.taxable)
    return e


@dataclass
class PayOption:
    label: str
    paid: float               # salary or dividend paid to you
    company_tax: float
    employer_cpp: float
    personal: TaxEstimate
    rrsp_room: float          # room the salary makes for next year

    @property
    def in_pocket(self) -> float:
        return self.paid - self.personal.total

    @property
    def total_tax(self) -> float:
        """Everything the profit loses on the way to you: company tax, both sides of CPP, personal tax."""
        return self.company_tax + self.employer_cpp + self.personal.total


def salary_or_dividend(profit: float, other_income: float = 0) -> tuple[PayOption, PayOption]:
    """``profit``: the company's pre-tax profit to pay you out of; ``other_income``: what else you earn (salary
    elsewhere, consulting) — the comparison is on top of it."""
    lo, hi = 0.0, profit
    for _ in range(60):                                  # salary + the employer's CPP = the profit
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if mid + cpp(mid) <= profit else (lo, mid)
    salary = lo
    base = estimate(other=other_income)
    s_tax = estimate(employment=salary, other=other_income)
    s_tax_only = _diff(s_tax, base)
    room = min(salary * 0.18, RRSP_LIMITS.get(RATES["year"] + 1, max(RRSP_LIMITS.values())))
    sal = PayOption("Salary", salary, 0.0, cpp(salary), s_tax_only, room)
    div = profit * (1 - RATES["small_business_rate"])
    d_tax_only = _diff(estimate(other=other_income, dividends=div), base)
    dv = PayOption("Dividend", div, profit - div, 0.0, d_tax_only, 0.0)
    return sal, dv


def _diff(a: TaxEstimate, b: TaxEstimate) -> TaxEstimate:
    """``a`` less ``b`` (the tax on the extra income alone)."""
    return TaxEstimate(a.employment - b.employment, a.other - b.other, a.dividends - b.dividends, a.rrsp - b.rrsp,
                       a.taxable - b.taxable, a.federal - b.federal, a.ontario - b.ontario, a.surtax - b.surtax,
                       a.health - b.health, a.cpp - b.cpp)


SALARY_KINDS = ("salary", "bonus")
DIVIDEND_KINDS = ("dividend",)


def income_for_tax(pf, year: int) -> dict[str, float]:
    """This year's income from your businesses, by how it's taxed (in dollars): employment (salary, bonus),
    dividends (entered as Dividend, plus distributions from the portfolio) and other (fees, consulting …).
    Capital returned isn't income."""
    bi = pfin.business_income(pf, year)
    out = {"employment": 0.0, "dividends": bi.distributions / 100, "other": 0.0}
    for r in bi.entered:
        k = r.kind.lower()
        key = "employment" if any(w in k for w in SALARY_KINDS) else "dividends" if any(
            w in k for w in DIVIDEND_KINDS) else "other"
        out[key] += r.amount / 100
    return out


# ---- RRSP and TFSA room ----

@dataclass
class RoomInputs:
    rrsp_carryforward: float = 0.0     # unused room carried forward (notice of assessment)
    earned_income_last_year: float = 0.0
    pension_adjustment: float = 0.0
    rrsp_contributed: float = 0.0      # contributions this year (and in the first 60 days of next)
    birth_year: int = 0
    tfsa_contributed: float = 0.0      # all contributions, ever
    tfsa_withdrawn: float = 0.0        # all withdrawals before this year (they come back as room)
    tfsa_room_override: float | None = None   # the room CRA says you had on January 1 (if entered: used instead)


def room_inputs(pf) -> RoomInputs:
    return RoomInputs(**pfin._get(pf, "plan_room", {}))


def save_room_inputs(pf, r: RoomInputs) -> None:
    pfin._put(pf, "plan_room", asdict(r))


def rrsp_room(r: RoomInputs, year: int) -> tuple[float, float]:
    """(this year's new room, room left): 18% of last year's earned income up to the year's limit, less the pension
    adjustment, plus what's carried forward, less what you've contributed."""
    limit = RRSP_LIMITS.get(year, max(RRSP_LIMITS.values()))
    new = max(min(r.earned_income_last_year * 0.18, limit) - r.pension_adjustment, 0)
    return new, r.rrsp_carryforward + new - r.rrsp_contributed


def tfsa_room(r: RoomInputs, year: int) -> tuple[float, float]:
    """(the limits added up since you turned 18 (or 2009), room left now)."""
    if r.tfsa_room_override is not None:
        return 0.0, r.tfsa_room_override
    first = max(2009, r.birth_year + 18) if r.birth_year else 2009
    cum = sum(v for y, v in TFSA_LIMITS.items() if first <= y <= year)
    if year > max(TFSA_LIMITS):
        cum += TFSA_LIMITS[max(TFSA_LIMITS)] * (year - max(TFSA_LIMITS))
    return cum, cum - r.tfsa_contributed + r.tfsa_withdrawn


# ---- goals ----

@dataclass
class Goal:
    name: str
    target: int = 0                # cents
    by: str = ""                   # YYYY-MM
    saved: int = 0                 # cents put away so far (if no account is linked)
    monthly: int = 0               # cents put away each month from now
    return_pct: float = 4.0        # assumed yearly return
    account: str = ""              # a bank or investment account (Personal Finance) whose balance is what's saved
    note: str = ""
    id: int = 0


@dataclass
class GoalStatus:
    goal: Goal
    saved: int
    months: int
    projected: int
    needed_monthly: int            # to reach the target by the date

    @property
    def on_track(self) -> bool:
        return self.projected >= self.goal.target

    @property
    def progress(self) -> float:
        return min(self.saved / self.goal.target, 1.0) if self.goal.target else 0.0


def goals(pf) -> list[Goal]:
    return [Goal(**d) for d in pfin._get(pf, "plan_goals", [])]


def save_goals(pf, rows: list[Goal]) -> None:
    for i, g in enumerate(rows, 1):
        g.id = i
    pfin._put(pf, "plan_goals", [asdict(g) for g in rows])


def account_balances(pf) -> dict[str, int]:
    """Your bank and investment accounts' balances, by name (what you owe on a card or line is negative)."""
    from . import personal_accounts as pacc

    a = pacc.load(pf)
    out = {b.name: (-b.balance if b.owed else b.balance) for b in a.banks}
    out.update({i.name: i.market_value for i in a.investments})
    return out


def _fv(pv: float, pmt: float, rate_m: float, n: int) -> float:
    if n <= 0:
        return pv
    if rate_m == 0:
        return pv + pmt * n
    g = (1 + rate_m) ** n
    return pv * g + pmt * (g - 1) / rate_m


def goal_status(pf, g: Goal, today: date | None = None, balances: dict[str, int] | None = None) -> GoalStatus:
    today = today or date.today()
    saved = g.saved
    if g.account:
        saved = (balances if balances is not None else account_balances(pf)).get(g.account, g.saved)
    months = 0
    if g.by:
        y, m = int(g.by[:4]), int(g.by[5:7])
        months = max((y - today.year) * 12 + m - today.month, 0)
    r = g.return_pct / 100 / 12
    proj = round(_fv(saved, g.monthly, r, months))
    if months <= 0:
        need = max(g.target - saved, 0)
    else:
        gap = g.target - _fv(saved, 0, r, months)
        factor = months if r == 0 else ((1 + r) ** months - 1) / r
        need = max(round(gap / factor), 0)
    return GoalStatus(g, saved, months, proj, need)


# ---- bills and renewals ----

BILL_KINDS = ["Insurance", "Property tax", "Mortgage renewal", "Utilities", "Subscription", "Licence / registration",
              "Tax instalment", "Membership", "Other"]
REPEATS = {"once": "Once", "monthly": "Monthly", "quarterly": "Quarterly", "yearly": "Yearly"}
STEP = {"monthly": 1, "quarterly": 3, "yearly": 12}


@dataclass
class Bill:
    name: str
    kind: str = "Other"
    amount: int = 0                # cents (0: not known)
    due: str = ""                  # the first (or only) date, YYYY-MM-DD
    repeats: str = "yearly"
    remind_days: int = 14
    note: str = ""
    paid_through: str = ""         # the last date marked paid (a repeating bill moves to its next date)
    id: int = 0


@dataclass
class Upcoming:
    bill: Bill
    when: date
    days: int

    @property
    def due_soon(self) -> bool:
        return self.days <= self.bill.remind_days

    @property
    def overdue(self) -> bool:
        return self.days < 0


def bills(pf) -> list[Bill]:
    return [Bill(**d) for d in pfin._get(pf, "plan_bills", [])]


def save_bills(pf, rows: list[Bill]) -> None:
    for b in rows:
        if not b.name.strip():
            raise ValueError("Each bill needs a name")
        date.fromisoformat(b.due)
        if b.repeats not in REPEATS:
            raise ValueError(b.repeats)
    for i, b in enumerate(rows, 1):
        b.id = i
    pfin._put(pf, "plan_bills", [asdict(b) for b in rows])


def _add_months(d: date, n: int, day: int) -> date:
    mm = d.month - 1 + n
    y, m = d.year + mm // 12, mm % 12 + 1
    return date(y, m, min(day, monthrange(y, m)[1]))


def next_date(b: Bill, today: date | None = None) -> date | None:
    """The next date not marked paid (an unpaid one in the past stays: it's overdue). None: a one-off, paid."""
    first = date.fromisoformat(b.due)
    paid = date.fromisoformat(b.paid_through) if b.paid_through else None
    if b.repeats == "once":
        return None if paid and paid >= first else first
    k, d = 0, first
    while paid and d <= paid:
        k += 1
        d = _add_months(first, k * STEP[b.repeats], first.day)
    return d


def mark_paid(pf, bill_id: int, today: date | None = None) -> None:
    rows = bills(pf)
    for b in rows:
        if b.id == bill_id:
            nd = next_date(b, today)
            if nd is not None:
                b.paid_through = nd.isoformat()
    save_bills(pf, rows)


def upcoming(pf, today: date | None = None, days: int = 90) -> list[Upcoming]:
    """Bills due within ``days`` (and any overdue), soonest first."""
    today = today or date.today()
    out = []
    for b in bills(pf):
        nd = next_date(b, today)
        if nd is None:
            continue
        left = (nd - today).days
        if left <= days:
            out.append(Upcoming(b, nd, left))
    return sorted(out, key=lambda u: u.when)


def reminders(pf, today: date | None = None) -> list[Upcoming]:
    """What's due within its reminder window, or overdue."""
    return [u for u in upcoming(pf, today, 366) if u.due_soon]
