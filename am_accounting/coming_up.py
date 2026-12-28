"""Coming up (Master Cash Flow → Coming Up): every item of money in or out in the next few months, one per line —
item, company, amount, date — from everywhere it's known:

* **Deals in the pipeline** — deposits and costs not paid yet, and the cash to close on the closing date.
* **Loans** — each payment (on the day of the month its schedule starts on) and a loan coming due (its balance).
* **Planned distributions** — from each company's Distributions tab (out of the company).
* **Bills and invoices** — still open in each company's books, on their due dates (overdue ones now).
* **The capital plan** — replacements due (Planning → Capital Plan; overdue ones now).
* **Items you add** — a construction draw, a short-term note, a tax instalment … (kept in the portfolio file, and
  counted on the Master Cash Flow too).

Amounts: money in positive, money out negative (each company at 100%).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from pathlib import Path

from . import portfolio as pfm

SCHEMA = """
CREATE TABLE IF NOT EXISTS cash_items (
    id       INTEGER PRIMARY KEY,
    date     TEXT NOT NULL,
    item     TEXT NOT NULL,
    company  TEXT NOT NULL DEFAULT '',
    amount   INTEGER NOT NULL,              -- cents: + in, − out
    note     TEXT NOT NULL DEFAULT ''
);
"""


@dataclass
class Item:
    date: str
    item: str
    company: str
    amount: int                     # + in, − out
    source: str = ""                # Deal / Loan / Distribution / Bill / Invoice / Added
    note: str = ""
    id: int | None = None           # an item you added


# ---- items you add ----

def _ready(pf) -> None:
    pf.conn.executescript(SCHEMA)


def added(pf) -> list[Item]:
    _ready(pf)
    return [Item(r["date"], r["item"], r["company"], r["amount"], "Added", r["note"], r["id"])
            for r in pf.conn.execute("SELECT * FROM cash_items ORDER BY date, id")]


def add(pf, it: Item) -> int:
    _ready(pf)
    date.fromisoformat(it.date)
    if not it.item.strip():
        raise ValueError("Say what it is")
    if not it.amount:
        raise ValueError("Enter the amount")
    with pf.conn:
        it.id = pf.conn.execute("INSERT INTO cash_items(date, item, company, amount, note) VALUES (?,?,?,?,?)",
                                (it.date, it.item.strip(), it.company.strip(), it.amount, it.note.strip())).lastrowid
    return it.id


def remove(pf, item_id: int) -> None:
    _ready(pf)
    with pf.conn:
        pf.conn.execute("DELETE FROM cash_items WHERE id=?", (item_id,))


# ---- everything coming up ----

def _end(today: date, months: int) -> date:
    m = today.month - 1 + months
    y, m = today.year + m // 12, m % 12 + 1
    import calendar

    return date(y, m, calendar.monthrange(y, m)[1])


def _loan_items(pf, h, today: date, end: date) -> list[Item]:
    out = []
    try:
        loans = pfm.loans(pf, h, today)
    except Exception:  # noqa: BLE001
        return out
    for ln in loans:
        who = ln.lender or ln.kind
        mat = ln.maturity_date
        pay = ln.payment
        if pay and pfm.PER_YEAR.get(ln.payment_freq, 12) == 12:
            day = date.fromisoformat(ln.start_date).day if ln.start_date else 1
            y, m = today.year, today.month
            while True:
                import calendar

                d = date(y, m, min(day, calendar.monthrange(y, m)[1]))
                if d > end or (mat and d.isoformat() > mat):
                    break
                if d >= today:
                    out.append(Item(d.isoformat(), f"{ln.kind} payment — {who}", h.name, -pay, "Loan"))
                m += 1
                if m > 12:
                    y, m = y + 1, 1
        if mat and today.isoformat() <= mat <= end.isoformat():
            bal = ln.balloon() if callable(getattr(ln, "balloon", None)) else None
            bal = bal if bal is not None else ln.balance
            if bal:
                out.append(Item(mat, f"{ln.kind} due — {who} (balance)", h.name, -bal, "Loan",
                                "the loan comes due: repay or renew"))
    return out


def _book_items(h, today: date, end: date) -> list[Item]:
    """Open bills and invoices in the company's books, due by ``end`` (overdue ones today)."""
    from . import receivables as rx
    from .books import Books

    if not h.company_path or not Path(h.company_path).exists():
        return []
    out = []
    try:
        books = Books.open(h.company_path, create=False)
    except Exception:  # noqa: BLE001
        return out
    try:
        for kind, label, sign in (("bill", "Bill", -1), ("invoice", "Invoice", 1)):
            try:
                docs = rx.documents(books, kind, status="open", as_of=today)
            except Exception:  # noqa: BLE001
                continue
            for d in docs:
                if d.balance_cents and d.due_date <= end.isoformat():
                    when = max(d.due_date, today.isoformat())
                    out.append(Item(when, f"{label} — {d.party}" + (f" #{d.number}" if d.number else ""), h.name,
                                    sign * d.balance_cents, label, "overdue" if d.due_date < today.isoformat() else ""))
    finally:
        books.close()
    return out


def _deal_items(pf, today: date, end: date) -> list[Item]:
    from . import deal_costs as dc
    from . import deals as dl
    from . import master_cash_flow as mcf

    out = []
    for d in mcf.pipeline_deals(pf, today):           # under due diligence or contract, and firm ones
        paid = 0
        lines = dc.costs(pf, d.id)
        for c in lines:
            if not c.amount_cents:
                continue
            paid += c.amount_cents
            if c.how:
                continue
            when = c.date or (d.firm_date if c.kind == "deposit" else None) or today.isoformat()
            when = max(when, today.isoformat())
            if when <= end.isoformat():
                out.append(Item(when, f"{'Deposit' if c.kind == 'deposit' else c.item} — {d.name}",
                                c.payer_name or "(payer not chosen)", -c.amount_cents, "Deal", c.item))
        if not lines and d.deposit_cents:
            when = max(d.firm_date or d.offer_date or today.isoformat(), today.isoformat())
            paid += d.deposit_cents
            if when <= end.isoformat():
                out.append(Item(when, f"Deposit — {d.name}", "", -d.deposit_cents, "Deal"))
        equity = d.equity_cents
        try:
            if d.uw:
                equity = dl.analyze(d, dl.underwriting(d)).equity
        except Exception:  # noqa: BLE001
            pass
        to_close = max(equity - paid, 0)
        if to_close and d.closing_date and today.isoformat() <= d.closing_date <= end.isoformat():
            out.append(Item(d.closing_date, f"Cash to close — {d.name}", d.name, -to_close, "Deal",
                            "equity at closing, less deposits and costs"))
    return out


def _distribution_items(pf, today: date, end: date) -> list[Item]:
    from . import distributions as ds

    out = []
    for h in pf.holdings():
        try:
            for p in ds.plans(pf, h.id):
                if not p.paid and today.isoformat() <= p.date <= end.isoformat():
                    out.append(Item(p.date, "Distribution (planned)" + (f" — {p.note}" if p.note else ""), h.name,
                                    -p.amount, "Distribution", "out of the company to its owners"))
        except Exception:  # noqa: BLE001
            continue
    return out


def _capital_items(pf, today: date, end: date) -> list[Item]:
    """Planned replacements on the capital plan (Planning → Capital Plan); overdue ones are due now."""
    from . import planning

    out = []
    for it in planning.capital_coming(pf, end):
        d = max(it.due + "-01", today.isoformat())
        out.append(Item(d, f"{it.component} (capital plan)", it.company, -it.cost_cents, "Capital plan", it.note))
    return out


def coming_up(pf, today: date | None = None, months: int = 3) -> list[Item]:
    """Everything in the next ``months`` (this month's rest included), soonest first."""
    today = today or date.today()
    end = _end(today, months)
    out: list[Item] = []
    active = [h for h in pf.holdings() if h.status == "active"]
    for h in active:
        out += _loan_items(pf, h, today, end)
        out += _book_items(h, today, end)
    out += _deal_items(pf, today, end)
    out += _distribution_items(pf, today, end)
    out += [x for x in added(pf) if today.isoformat() <= x.date <= end.isoformat()]
    out += _capital_items(pf, today, end)
    out.sort(key=lambda x: (x.date, x.amount))
    return out


def window_end(today: date, months: int = 3) -> date:
    return _end(today, months)

