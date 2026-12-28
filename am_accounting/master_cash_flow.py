"""Master cash flow (Portfolio → Master Cash Flow): the next twelve months of everything together — each business's
cash flow at our share, your personal income and spending, the two added up, and cash at the end of each month.

* **A business**, each month: its projections for that year ÷ 12 (revenue − Op. Ex − Non-Op. Ex − CapEx + financing
  in − financing out), else the last twelve months (EBITDA − Non-Op. Ex − the capex requirement) ÷ 12; at our share.
* **Personal**, each month: your budget for that month's year — income (without Business income) and spending.
* **Distributions to you** move cash from the businesses to you: shown as a memo line, not counted twice.
* **Deals in the pipeline** (Due Diligence and Under Contract): their deposits and pre-closing costs go out on their
  dates (Deposits & Costs; ones already paid aren't counted again), and the cash to close — the equity the deal needs
  (its Capital Stack, else its equity needed) less those deposits and costs — goes out in its closing month.
* **Cash** starts from the businesses' cash (from their books, at our share) and your bank accounts.

Worked out here from the portfolio and your budget; nothing is sent anywhere.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

from . import personal_finance as pfi
from . import portfolio as pfm

MONTH_ABBR = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


@dataclass
class Business:
    name: str
    share: float                          # our ownership (0–1)
    by_month: list[int] = field(default_factory=list)   # at our share
    basis: str = ""                       # "projections" / "last 12 months" / "no books"
    cash_in: list[int] = field(default_factory=list)    # the money coming in each month (at our share)

    @property
    def total(self) -> int:
        return sum(self.by_month)


@dataclass
class DealFlow:
    name: str
    stage: str
    by_month: list[int] = field(default_factory=list)   # money out shown negative
    note: str = ""
    firm: bool = False            # conditions waived: always in the projections

    @property
    def total(self) -> int:
        return sum(self.by_month)


@dataclass
class MasterCashFlow:
    months: list[tuple[int, int]]          # (year, month), the next twelve
    businesses: list[Business]
    personal_income: list[int]
    personal_spend: list[int]
    distributions: list[int]               # memo: business income you budgeted (moves cash, not new money)
    cash_start_business: int = 0
    cash_start_personal: int = 0
    deals: list[DealFlow] = field(default_factory=list)
    n_actual: int = 0
    planned: list[DealFlow] = field(default_factory=list)   # items you added (Coming Up → Add Item…)
    potential: list[DealFlow] = field(default_factory=list)  # pipeline deals' own cash flow once they close
    with_potential: bool = True            # count it in the totals                      # the first months are actual (past months and this month to date)

    @property
    def labels(self) -> list[str]:
        return [f"{MONTH_ABBR[m - 1]} {y}" for y, m in self.months]

    def is_actual(self, i: int) -> bool:
        return i < self.n_actual

    @property
    def forecast(self) -> slice:
        return slice(self.n_actual, len(self.months))

    @property
    def past(self) -> slice:
        return slice(0, self.n_actual)

    @property
    def business_total(self) -> list[int]:
        return [sum(b.by_month[i] for b in self.businesses) for i in range(len(self.months))]

    @property
    def deal_total(self) -> list[int]:
        return [sum(d.by_month[i] for d in self.deals) for i in range(len(self.months))]

    @property
    def potential_total(self) -> list[int]:
        """The deals' own cash flow counted: firm ones always, the others when ``with_potential``."""
        rows = [d for d in self.potential if d.firm or self.with_potential]
        return [sum(d.by_month[i] for d in rows) for i in range(len(self.months))]

    @property
    def planned_total(self) -> list[int]:
        return [sum(d.by_month[i] for d in self.planned) for i in range(len(self.months))]

    @property
    def personal_net(self) -> list[int]:
        return [a - b for a, b in zip(self.personal_income, self.personal_spend)]

    @property
    def net(self) -> list[int]:
        return [a + b + c + e + f for a, b, c, e, f in zip(self.business_total, self.personal_net, self.deal_total,
                                                           self.planned_total, self.potential_total)]

    @property
    def cash_in(self) -> list[int]:
        """The money coming in each month: the businesses' (revenue; deposits for past months), your income, and
        anything else coming in (deals once closed, items you added)."""
        out = []
        counted_pot = [d for d in self.potential if d.firm or self.with_potential]
        for i in range(len(self.months)):
            v = sum(b.cash_in[i] if i < len(b.cash_in) else max(b.by_month[i], 0) for b in self.businesses)
            v += self.personal_income[i]
            v += sum(max(r.by_month[i], 0) for r in self.deals + self.planned + counted_pot)
            out.append(v)
        return out

    @property
    def cash_out(self) -> list[int]:
        """The money going out each month (shown negative): everything coming in less the net."""
        return [n - c for n, c in zip(self.net, self.cash_in)]

    @property
    def cash_start(self) -> int:
        return self.cash_start_business + self.cash_start_personal

    @property
    def cash_end(self) -> list[int]:
        """Cash at each month's end: the past ones worked back from today's cash (today is in the last actual month),
        the coming ones forward from it."""
        net, k = self.net, self.n_actual
        out = []
        for i in range(len(self.months)):
            if i < k:
                out.append(self.cash_start - sum(net[i + 1:k]))
            else:
                out.append(self.cash_start + sum(net[k:i + 1]))
        return out


def next_months(today: date, n: int = 12) -> list[tuple[int, int]]:
    """The months from next month on."""
    out = []
    for i in range(1, n + 1):
        m = today.month - 1 + i
        out.append((today.year + m // 12, m % 12 + 1))
    return out


def _business(pf, p: pfm.Performance, months: list[tuple[int, int]]) -> Business:
    share = p.holding.ownership_pct / 100
    b = Business(p.holding.name, share)
    proj = {x.year: x for x in pfm.projections(pf, p.holding.id)}
    ltm = p.net_cash_flow
    bases = set()
    for y, _m in months:
        x = proj.get(y)
        if x is not None:
            yearly = x.revenue - x.opex - x.nonop - x.capex + x.fin_in - x.fin_out
            coming_in = x.revenue + x.fin_in
            bases.add("projections")
        elif ltm is not None:
            yearly = ltm
            coming_in = p.financials.revenue_ltm if p.has_books else 0
            bases.add("last 12 months")
        else:
            yearly = coming_in = 0
        b.by_month.append(round(yearly * share / 12))
        b.cash_in.append(round(coming_in * share / 12))
    b.basis = " + ".join(sorted(bases)) or "no books"
    return b


def past_months(today: date, n: int) -> list[tuple[int, int]]:
    """The ``n`` months before this one, and this one (to date)."""
    out = []
    for i in range(n, -1, -1):
        m = today.month - 1 - i
        out.append((today.year + m // 12, m % 12 + 1))
    return out


def _bank_by_month(path: str, hist: list[tuple[int, int]], deposits: dict | None = None
                   ) -> dict[tuple[int, int], int]:
    """The change in a company's bank accounts each month (100%), from its books; ``deposits`` gets what came in."""
    import sqlite3
    from pathlib import Path

    out: dict[tuple[int, int], int] = {}
    if not path or not Path(path).exists() or not hist:
        return out
    lo, hi = f"{hist[0][0]}-{hist[0][1]:02d}-01", f"{hist[-1][0]}-{hist[-1][1]:02d}-31"
    try:
        conn = sqlite3.connect(f"file:{Path(path)}?mode=ro", uri=True)
        try:
            for d, net in conn.execute(
                    "SELECT e.date, l.debit_cents - l.credit_cents FROM journal_lines l JOIN journal_entries e "
                    "ON e.id = l.entry_id JOIN accounts a ON a.id = l.account_id WHERE a.is_bank = 1 "
                    "AND e.date BETWEEN ? AND ?", (lo, hi)):
                k = (int(d[:4]), int(d[5:7]))
                out[k] = out.get(k, 0) + net
                if deposits is not None and net > 0:
                    deposits[k] = deposits.get(k, 0) + net
        finally:
            conn.close()
    except sqlite3.Error:
        return {}
    return out


def _actuals(pf, active, hist, today):
    """What actually happened in the past months (and this month to date)."""
    from . import deal_costs as dc
    from . import deals as dl

    biz = []
    for p in active:
        dep: dict = {}
        by = _bank_by_month(p.holding.company_path, hist, dep)
        share = p.holding.ownership_pct / 100
        biz.append(([round(by.get(k, 0) * share) for k in hist], [round(dep.get(k, 0) * share) for k in hist]))
    inc, spend, dist = [], [], []
    years = {}
    for y, m in hist:
        if y not in years:
            years[y] = (pfi.budget(pf, y), pfi.business_income(pf, y).by_month())
        b, bi = years[y]
        inc.append(sum(r.months.get(m, 0) for r in b.rows if r.line.group == pfi.INCOME
                       and r.line.category != pfi.BUSINESS))
        spend.append(sum(r.months.get(m, 0) for r in b.rows if r.line.group == pfi.EXPENSE))
        dist.append(bi.get(m, 0))
    in_portfolio = {str(h.company_path) for h in pf.holdings() if h.company_path}
    deals: dict[str, tuple[str, list[int]]] = {}
    try:
        for d in dl.deals(pf):
            row = [0] * len(hist)
            for c in dc.costs(pf, d.id):
                if not c.how or not c.date or c.payer_path in in_portfolio:   # (a portfolio company's: in its cash)
                    continue
                k = (int(c.date[:4]), int(c.date[5:7]))
                if k in hist:
                    row[hist.index(k)] -= c.amount_cents
            if any(row):
                deals[d.name] = (d.stage, row)
    except Exception:  # noqa: BLE001
        pass
    return biz, inc, spend, dist, deals


def is_firm(d, today: date) -> bool:
    """Conditions waived: its firm date has come."""
    return bool(d.firm_date) and d.firm_date[:10] <= today.isoformat()


def pipeline_deals(pf, today: date) -> list:
    """The deals the projections count: under due diligence or contract, and any firm one (conditions waived)."""
    from . import deals as dl

    try:
        return [d for d in dl.deals(pf, list(dl.PIPELINE)) if d.stage in DEAL_STAGES or is_firm(d, today)]
    except Exception:  # noqa: BLE001
        return []


def potential_flows(pf, months: list[tuple[int, int]], today: date | None = None) -> list[DealFlow]:
    """Each deal in the pipeline once it closes: a month's cash flow after debt service (its underwriting; NOI when
    no financing is entered), from the month after its closing date. Firm deals (conditions waived) are marked: they
    always count."""
    from . import deals as dl

    today = today or date.today()
    out = []
    for d in pipeline_deals(pf, today):
        if not d.closing_date:
            continue
        try:
            a = dl.analyze(d, dl.underwriting(d))
            yearly, basis = (a.cash_flow, "cash flow after debt service") if a.debt_service else \
                (a.noi or d.noi_cents, "NOI (no financing entered)")
        except Exception:  # noqa: BLE001
            yearly, basis = d.noi_cents, "NOI"
        if not yearly:
            continue
        c = date.fromisoformat(d.closing_date[:10])
        start = (c.year + c.month // 12, c.month % 12 + 1)           # the month after closing
        firm = is_firm(d, today)
        row = DealFlow(d.name, "Firm" if firm else d.stage, [0] * len(months),
                       f"from {MONTH_ABBR[start[1] - 1]} {start[0]}: {basis}, {yearly / 100:,.0f} a year"
                       + (f" — firm since {d.firm_date}" if firm else ""), firm)
        for i, k in enumerate(months):
            if k >= start:
                row.by_month[i] = round(yearly / 12)
        if any(row.by_month):
            out.append(row)
    return out


def build(pf, performances: list[pfm.Performance] | None = None, today: date | None = None, *, past: int = 0,
          with_potential: bool = True) -> MasterCashFlow:
    """The next twelve months — and, with ``past``, that many months before this one and this month to date, as
    they actually were."""
    from . import personal_commentary as pc

    today = today or date.today()
    months = next_months(today)
    if performances is None:
        performances = [pfm.performance(pf, h, today) for h in pf.holdings()]
    active = [p for p in performances if p.holding.status == "active"]
    businesses = [_business(pf, p, months) for p in active]
    cash_biz = sum(round(p.financials.cash * p.holding.ownership_pct / 100) for p in active if p.has_books)
    budgets: dict[int, list[pfi.Line]] = {}
    inc, spend, dist = [], [], []
    for y, _m in months:
        lines = budgets.setdefault(y, pfi.budget_lines(pf, y))
        inc.append(sum(ln.budget for ln in lines if ln.group == pfi.INCOME and ln.category != pfi.BUSINESS))
        spend.append(sum(ln.budget for ln in lines if ln.group == pfi.EXPENSE))
        dist.append(sum(ln.budget for ln in lines if ln.category == pfi.BUSINESS))
    deals = deal_flows(pf, months, today)
    planned = planned_flows(pf, months, today)
    potential = potential_flows(pf, months, today)
    if not past:
        return MasterCashFlow(months, businesses, inc, spend, dist, cash_biz, pc.cash_now(pf), deals,
                              planned=planned, potential=potential, with_potential=with_potential)
    hist = past_months(today, past)
    a_biz, a_inc, a_spend, a_dist, a_deals = _actuals(pf, active, hist, today)
    for b, (row, came_in) in zip(businesses, a_biz):
        b.by_month = row + b.by_month
        b.cash_in = came_in + b.cash_in
    for d in deals:
        stage, row = a_deals.pop(d.name, (d.stage, [0] * len(hist)))
        d.by_month = row + d.by_month
    for name, (stage, row) in a_deals.items():   # deals with only past payments (closed, dead …)
        deals.append(DealFlow(name, stage, row + [0] * len(months), "paid"))
    for x in planned + potential:
        x.by_month = [0] * len(hist) + x.by_month
    return MasterCashFlow(hist + months, businesses, a_inc + inc, a_spend + spend, a_dist + dist, cash_biz,
                          pc.cash_now(pf), deals, len(hist), planned, potential, with_potential)


def planned_flows(pf, months: list[tuple[int, int]], today: date) -> list[DealFlow]:
    """The items you added on Coming Up, in their months (from today on)."""
    from . import coming_up as cu

    out = []
    for it in cu.added(pf):
        if it.date < today.isoformat():
            continue
        i = _slot(months, it.date)
        if i is None:
            continue
        row = DealFlow(it.item, it.company or "—", [0] * len(months), f"{it.date}{' — ' + it.note if it.note else ''}")
        row.by_month[i] = it.amount
        out.append(row)
    from . import planning

    last = months[-1] if months else (today.year, today.month)
    for it in planning.capital_coming(pf, date(last[0], last[1], 28)):
        i = _slot(months, max(it.due + "-01", today.isoformat()))
        if i is None:
            continue
        row = DealFlow(f"{it.component} (capital plan)", it.company or "—", [0] * len(months), it.due)
        row.by_month[i] = -it.cost_cents
        out.append(row)
    return out


DEAL_STAGES = ("Due Diligence", "Under Contract")


def _slot(months: list[tuple[int, int]], when: str | None) -> int | None:
    """Which of the months a date falls in: before the first → the first (due now); after the last → None."""
    if not when:
        return None
    try:
        d = date.fromisoformat(when[:10])
    except ValueError:
        return None
    key = (d.year, d.month)
    if key < months[0]:
        return 0
    return months.index(key) if key in months else None


def deal_flows(pf, months: list[tuple[int, int]], today: date) -> list[DealFlow]:
    """Each deal in due diligence or under contract: its deposits and costs on their dates and the cash to close in
    its closing month (money out, negative)."""
    from . import deal_costs as dc
    from . import deals as dl

    out = []
    for d in pipeline_deals(pf, today):
        row = DealFlow(d.name, "Firm" if is_firm(d, today) else d.stage, [0] * len(months),
                       firm=is_firm(d, today))
        notes = []
        try:
            lines = dc.costs(pf, d.id)
        except Exception:  # noqa: BLE001
            lines = []
        paid_before = 0
        for c in lines:
            if not c.amount_cents:
                continue
            if c.how:                                # already paid (in the payer's books): only reduces the cash to close
                paid_before += c.amount_cents
                continue
            i = _slot(months, c.date or (d.firm_date if c.kind == "deposit" else None) or today.isoformat())
            if i is not None:
                row.by_month[i] -= c.amount_cents
            paid_before += c.amount_cents
        if not lines and d.deposit_cents:            # a deposit on the deal itself, no lines entered
            i = _slot(months, d.firm_date or d.offer_date or today.isoformat())
            if i is not None:
                row.by_month[i] -= d.deposit_cents
            paid_before += d.deposit_cents
        equity = d.equity_cents
        try:
            if d.uw:
                equity = dl.analyze(d, dl.underwriting(d)).equity
        except Exception:  # noqa: BLE001
            pass
        to_close = max(equity - paid_before, 0)
        i = _slot(months, d.closing_date)
        if to_close and i is not None:
            row.by_month[i] -= to_close
            notes.append(f"cash to close {to_close / 100:,.0f} on {d.closing_date}")
        elif to_close and not d.closing_date:
            notes.append("no closing date yet — cash to close not placed")
        row.note = "; ".join(notes)
        if any(row.by_month) or row.note:
            out.append(row)
    return out
