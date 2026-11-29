"""Link check (a company's Checks tab): goes through the numbers on its Dashboard and pages and says where something
isn't linked — first to the accounting (the company's books), then between the tabs — with what to do and where.

Accounting first:
* the company's books linked at all;
* debt — the Dashboard, the balance sheet and the Financing table agree, and each loan is in the books;
* the rent roll's rent against the revenue in the books;
* each operating-cost line matched to an expense account;
* CapEx lines in the books (not by hand), and fixed assets in the books on the CapEx schedule;
* revenue and expenses tied to customers and vendors;
* the bank feed categorized;
* distributions recorded against those paid in the books;
* the property manager's deposits matched.

Then between the tabs: a value, the cap table, projections, the rent roll, operating costs and the deal folder.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from pathlib import Path

from . import portfolio as pfm
from .money import fmt_money

ACCOUNTING, TABS = 1, 2


@dataclass
class Finding:
    level: int                     # 1 = a link to the accounting, 2 = a link between tabs
    area: str                      # Debt, Rent roll, CapEx …
    ok: bool
    what: str
    fix: str = ""
    go: str = ""                   # where to fix it: financing, rent_roll, op_costs, capex, cv, books, distributions,
    #                                pm_reports, projections, cap_table, folder, holdings
    company: str = ""
    holding_id: int | None = None


def _differ(a: int, b: int, pct: float = 0.15) -> bool:
    return abs(a - b) > max(abs(a), abs(b)) * pct


def check(pf, p: pfm.Performance, as_of: date | None = None) -> list[Finding]:
    as_of = as_of or date.today()
    h = p.holding
    out: list[Finding] = []

    def add(level, area, ok, what, fix="", go=""):
        out.append(Finding(level, area, ok, what[:1].upper() + what[1:], fix, go, h.name, h.id))

    books_ok = bool(h.company_path) and Path(h.company_path).exists()
    add(ACCOUNTING, "Books", books_ok,
        "Linked to its company file" if books_ok else "Not linked to its company's books — its figures can't come "
                                                       "from the accounting",
        "" if books_ok else "Edit the holding and pick its company file (or turn on Pull in all operating companies)",
        "" if books_ok else "holdings")
    # ---- accounting ----
    try:
        chk = pfm.debt_check(pf, p, as_of)
        add(ACCOUNTING, "Debt", chk.ok, "Dashboard, balance sheet and Financing agree on the debt "
            f"({fmt_money(chk.financing)})" if chk.ok else "; ".join(chk.problems),
            "" if chk.ok else "Add the missing loan on Financing & Cap Table, or correct the valuation's debt",
            "financing")
        loans = pfm.loans(pf, h, as_of)
        off = [ln for ln in loans if ln.account_id is None and not ln.terms_missing] if books_ok else []
        if loans and books_ok:
            add(ACCOUNTING, "Debt", not off,
                "Every loan is in the books" if not off else
                f"{len(off)} loan(s) not in the books: " + ", ".join(ln.lender or ln.kind for ln in off),
                "" if not off else "Financing & Cap Table → select the loan → Create Account in the Books",
                "financing")
    except Exception:  # noqa: BLE001
        pass
    if books_ok and p.has_books:
        f = p.financials
        try:
            from . import operations as op

            units = op.units(pf, h.id)
            if units:
                yearly = sum(u.rent_cents + u.parking_cents + u.locker_cents for u in units if u.occupied) * 12
                if not f.revenue_ltm:
                    add(ACCOUNTING, "Rent roll", False, f"The rent roll has {fmt_money(yearly)} a year but the books "
                        "show no revenue in the last 12 months", "Import the bank statements, or post the property "
                        "manager's reports (Manager Reports)", "books")
                else:
                    ok = not _differ(yearly, f.revenue_ltm)
                    add(ACCOUNTING, "Rent roll", ok,
                        f"Rent roll {fmt_money(yearly)} a year vs revenue in the books {fmt_money(f.revenue_ltm)} "
                        f"(last 12 months)" + ("" if ok else f" — {abs(yearly - f.revenue_ltm) / max(yearly, 1):.0%} "
                                                            "apart"),
                        "" if ok else "Check the rents on the rent roll, and that all revenue is in the books",
                        "rent_roll")
        except Exception:  # noqa: BLE001
            pass
        try:
            from . import op_costs as oc

            rows = oc.lines(pf, h.id)
            if rows:
                oc.with_books(rows, h.company_path, as_of)
                loose = [ln.category for ln in rows if not ln.matched_account and not ln.book_account]
                add(ACCOUNTING, "Operating costs", not loose,
                    "Every operating-cost line is matched to an expense account" if not loose else
                    f"{len(loose)} line(s) not matched to an expense account: " + ", ".join(loose[:6]),
                    "" if not loose else "Rent Roll & Operations → Operating Costs: pick the account for each",
                    "op_costs")
        except Exception:  # noqa: BLE001
            pass
        try:
            from . import capex as cx

            lines = cx.lines(pf, h, as_of)
            by_hand = [ln.label for ln in lines if ln.manual_cents and ln.account_id is None]
            if lines:
                add(ACCOUNTING, "CapEx", not by_hand,
                    "CapEx lines come from the books" if not by_hand else
                    f"{len(by_hand)} CapEx line(s) entered by hand, not in the books: " + ", ".join(by_hand[:5]),
                    "" if not by_hand else "CapEx: create or link an account for each, so spending is posted",
                    "capex")
            rc = cx.reconcile(pf, h, as_of)
            if not rc.error and rc.unscheduled:
                add(ACCOUNTING, "CapEx", False, f"{fmt_money(rc.unscheduled)} of fixed assets in the books isn't on "
                    "the CapEx schedule", "CapEx → reconcile: add those accounts as lines", "capex")
        except Exception:  # noqa: BLE001
            pass
        try:
            from . import party_totals as pt

            a = pt.company_assignment_check(h.company_path, as_of)
            if not a.error:
                add(ACCOUNTING, "Customers & vendors", a.ok,
                    "Revenue and expenses are tied to customers and vendors" if a.ok else "; ".join(a.lines()[:3]),
                    "" if a.ok else "Customers & Vendors → Assign Names in the Books", "cv")
        except Exception:  # noqa: BLE001
            pass
        try:
            from .books import Books

            b = Books.open(h.company_path, create=False)
            try:
                n = len(b.transactions(status="uncategorized"))
            finally:
                b.close()
            add(ACCOUNTING, "Bank feed", not n, "Every bank transaction is categorized" if not n else
                f"{n} bank transaction(s) not categorized", "" if not n else "Open the books → To Categorize",
                "books")
        except Exception:  # noqa: BLE001
            pass
        try:
            from . import personal_finance as pfi

            yr = as_of.year
            recorded = sum(fl.amount_cents for fl in pf.flows(h.id) if fl.kind == "distribution"
                           and fl.date.startswith(str(yr)))
            share = h.ownership_pct / 100 or 1
            paid = round(sum(pfi.paid_from_books(h.company_path, yr, as_of).values()) * share)
            if recorded or paid:
                ok = not _differ(recorded, paid, 0.02)
                add(ACCOUNTING, "Distributions", ok,
                    f"Distributions {yr}: recorded {fmt_money(recorded)}, paid in the books {fmt_money(paid)} "
                    "(our share)", "" if ok else "Distributions: mark the paid ones, or record the payout in the "
                                                 "books (Dividends Paid / Distributions)", "distributions")
        except Exception:  # noqa: BLE001
            pass
        try:
            from . import pm_reports as pmr
            from .books import Books

            b = Books.open(h.company_path, create=False)
            try:
                waiting = [r for r in pmr.posted(b) if not r["tx_id"] and r["distribution"]]
                new = pmr.pending(b)
            finally:
                b.close()
            if waiting:
                add(ACCOUNTING, "Manager reports", False, f"{len(waiting)} posted report(s) whose deposit isn't "
                    f"matched in the bank feed", f"When the deposit is imported, categorize it to "
                    f"“{pmr.CLEARING}”", "pm_reports")
            if new:
                add(ACCOUNTING, "Manager reports", False, f"{len(new)} report(s) waiting to be reviewed and posted",
                    "Rent Roll & Operations → Manager Reports", "pm_reports")
        except Exception:  # noqa: BLE001
            pass
    # ---- between the tabs ----
    vals = pf.valuations(h.id) if h.id else []
    add(TABS, "Value", bool(vals) or p.has_books,
        "Valued" if vals else ("Valued from its books (book value) — no valuation entered" if p.has_books else
                              "No value yet"),
        "" if vals else "Distribution & Valuation → Add Valuation… (an appraisal or estimate)", "valuation")
    try:
        entered = pfm.entered_shareholders(pf, h.id)
        add(TABS, "Cap table", bool(entered), "Owners entered on the cap table" if entered else
            "No owners entered — the cap table is worked out from the ownership %",
            "" if entered else "Financing & Cap Table → add the owners", "cap_table")
    except Exception:  # noqa: BLE001
        pass
    try:
        proj = pfm.projections(pf, h.id)
        add(TABS, "Projections", bool(proj), "Projections entered" if proj else
            "No projections — the Master Cash Flow uses the last 12 months",
            "" if proj else "Projections: start from the last 12 months", "projections")
    except Exception:  # noqa: BLE001
        pass
    if "real estate" in f"{h.type} {h.sector}".lower() or h.type == "Operating company":
        try:
            from . import operations as op

            has = bool(op.units(pf, h.id))
            add(TABS, "Rent roll", has, "Rent roll entered" if has else "No rent roll — occupancy and rents "
                "can't be shown", "" if has else "Rent Roll & Operations → Rent Roll", "rent_roll")
        except Exception:  # noqa: BLE001
            pass
        try:
            from . import op_costs as oc

            has = bool(oc.lines(pf, h.id))
            add(TABS, "Operating costs", has, "Operating costs entered" if has else "No operating-cost lines",
                "" if has else "Rent Roll & Operations → Operating Costs", "op_costs")
        except Exception:  # noqa: BLE001
            pass
    try:
        from . import deals as dl

        has = any(d.holding_id == h.id for d in dl.deals(pf))
        add(TABS, "Deal folder", has, "Has its deal folder" if has else "No deal folder",
            "" if has else "Deal Folder → Choose a Folder for This Company", "folder")
    except Exception:  # noqa: BLE001
        pass
    return out


def check_all(pf, performances: list[pfm.Performance], as_of: date | None = None) -> list[Finding]:
    out = []
    for p in performances:
        if p.holding.status == "active":
            out += check(pf, p, as_of)
    return out
