"""Month-end close (Bookkeeping → Month-End Close…): a checklist for each month, then the month locked.

**The checklist.** Some items the app checks itself from the books:

* every bank transaction in the month has a category;
* each bank account has statement lines up to the end of the month (or after it);
* the ledger balances (debits = credits);
* recurring entries due in the month are posted (see recurring.py).

The rest are ticked by hand (bank balances agreed to the statements, accruals, depreciation …). A tick keeps who
ticked it and when.

**Locking.** Closing a month locks the books up to its last day: nothing dated on or before it can be added,
changed or deleted — imported, categorized, split or entered by hand — until it's reopened. The lock is kept in the
company file itself and enforced there (database triggers), so every window and import respects it.
"""

from __future__ import annotations

import getpass
from calendar import monthrange
from dataclasses import dataclass
from datetime import date, datetime

LOCKED = "PERIOD LOCKED: that date is in a closed month. Reopen it first (Bookkeeping → Month-End Close)."

_LOCK = "COALESCE((SELECT value FROM meta WHERE key='lock_date'), '')"
TRIGGERS = f"""
CREATE TRIGGER IF NOT EXISTS lock_je_ins BEFORE INSERT ON journal_entries WHEN NEW.date <= {_LOCK}
BEGIN SELECT RAISE(ABORT, '{LOCKED}'); END;
CREATE TRIGGER IF NOT EXISTS lock_je_del BEFORE DELETE ON journal_entries WHEN OLD.date <= {_LOCK}
BEGIN SELECT RAISE(ABORT, '{LOCKED}'); END;
CREATE TRIGGER IF NOT EXISTS lock_je_upd BEFORE UPDATE ON journal_entries
WHEN OLD.date <= {_LOCK} OR NEW.date <= {_LOCK}
BEGIN SELECT RAISE(ABORT, '{LOCKED}'); END;
CREATE TRIGGER IF NOT EXISTS lock_jl_ins BEFORE INSERT ON journal_lines
WHEN (SELECT date FROM journal_entries WHERE id = NEW.entry_id) <= {_LOCK}
BEGIN SELECT RAISE(ABORT, '{LOCKED}'); END;
CREATE TRIGGER IF NOT EXISTS lock_jl_del BEFORE DELETE ON journal_lines
WHEN (SELECT date FROM journal_entries WHERE id = OLD.entry_id) <= {_LOCK}
BEGIN SELECT RAISE(ABORT, '{LOCKED}'); END;
CREATE TRIGGER IF NOT EXISTS lock_jl_upd BEFORE UPDATE ON journal_lines
WHEN (SELECT date FROM journal_entries WHERE id = OLD.entry_id) <= {_LOCK}
BEGIN SELECT RAISE(ABORT, '{LOCKED}'); END;
"""

SCHEMA = """
CREATE TABLE IF NOT EXISTS close_ticks (
    month   TEXT NOT NULL,             -- 2026-10
    item    TEXT NOT NULL,
    done_by TEXT NOT NULL DEFAULT '',
    done_at TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (month, item)
);
"""

# ticked by hand
MANUAL_ITEMS = [
    "Bank and credit card balances agreed to the statements",
    "Invoices and bills for the month entered",
    "Accruals and prepaid expenses posted",
    "Depreciation and amortization posted",
    "Payroll and source deductions recorded",
    "Property manager reports entered",
    "Income statement and balance sheet reviewed",
]


def install(conn) -> None:
    """The lock triggers and the checklist table (called when a company file is opened)."""
    conn.executescript(SCHEMA + TRIGGERS)


def month_end(month: str) -> date:
    y, m = int(month[:4]), int(month[5:7])
    return date(y, m, monthrange(y, m)[1])


def lock_date(books) -> date | None:
    v = books._meta("lock_date")
    return date.fromisoformat(v) if v else None


def is_locked(books, d: date | str) -> bool:
    lk = lock_date(books)
    d = date.fromisoformat(d) if isinstance(d, str) else d
    return lk is not None and d <= lk


def _set_lock(books, d: date | None) -> None:
    with books.conn:
        if d is None:
            books.conn.execute("DELETE FROM meta WHERE key='lock_date'")
        else:
            books._set_meta("lock_date", d.isoformat())
    books._invalidate()


@dataclass
class Check:
    item: str
    ok: bool
    auto: bool                 # checked by the app (else ticked by hand)
    detail: str = ""
    done_by: str = ""
    done_at: str = ""


def _auto_checks(books, month: str) -> list[Check]:
    from . import recurring

    start, end = month[:7] + "-01", month_end(month).isoformat()
    out = []
    n = books.conn.execute("SELECT COUNT(*) FROM transactions WHERE date BETWEEN ? AND ? AND category_id IS NULL",
                           (start, end)).fetchone()[0]
    out.append(Check("Every bank transaction categorized", n == 0, True,
                     "All categorized" if n == 0 else f"{n} not categorized yet"))
    short = []
    for a in books.bank_accounts():
        if not a.active:
            continue
        last = books.conn.execute("SELECT MAX(date) FROM transactions WHERE bank_account_id=?", (a.id,)).fetchone()[0]
        if last is None:
            continue
        if date.fromisoformat(last) < month_end(month).replace(day=max(1, month_end(month).day - 6)):
            short.append(f"{a.name} (to {last})")
    out.append(Check("Statements imported to the end of the month", not short, True,
                     "Up to date" if not short else "Only up to: " + "; ".join(short)))
    ok = books.check_balanced()
    out.append(Check("The ledger balances", ok, True, "Debits equal credits" if ok else "Debits and credits differ"))
    due = [d for d in recurring.due(books, month_end(month))]
    out.append(Check("Recurring entries posted", not due, True,
                     "None due" if not due else f"{len(due)} due — post them on Recurring Entries"))
    return out


def checklist(books, month: str) -> list[Check]:
    install(books.conn)
    ticks = {r["item"]: r for r in books.conn.execute("SELECT * FROM close_ticks WHERE month=?", (month,))}
    out = _auto_checks(books, month)
    for item in MANUAL_ITEMS:
        t = ticks.get(item)
        out.append(Check(item, t is not None, False, done_by=t["done_by"] if t else "", done_at=t["done_at"] if t else ""))
    return out


def tick(books, month: str, item: str, done: bool = True, who: str | None = None) -> None:
    install(books.conn)
    with books.conn:
        if done:
            books.conn.execute("INSERT OR REPLACE INTO close_ticks(month, item, done_by, done_at) VALUES (?,?,?,?)",
                               (month, item, who if who is not None else _user(),
                                datetime.now().isoformat(timespec="minutes")))
        else:
            books.conn.execute("DELETE FROM close_ticks WHERE month=? AND item=?", (month, item))


def _user() -> str:
    try:
        return getpass.getuser()
    except Exception:  # noqa: BLE001
        return ""


def close_month(books, month: str, *, force: bool = False) -> date:
    """Lock the books up to the end of ``month``. Months are closed in order: an earlier month still open is
    closed with it. Unless ``force``, every item must be done."""
    end = month_end(month)
    lk = lock_date(books)
    if lk is not None and end <= lk:
        raise ValueError(f"{end:%B %Y} is already closed")
    if not force:
        left = [c.item for c in checklist(books, month) if not c.ok]
        if left:
            raise ValueError("Not done yet: " + "; ".join(left))
    _set_lock(books, end)
    return end


def reopen(books, month: str) -> date | None:
    """Unlock ``month`` (and every month after it): the lock goes back to the end of the month before."""
    first = date.fromisoformat(month[:7] + "-01")
    lk = lock_date(books)
    if lk is None or lk < first:
        raise ValueError(f"{first:%B %Y} isn't closed")
    prev = date.fromordinal(first.toordinal() - 1)
    first_data = books.date_range()[0]
    _set_lock(books, prev if first_data and prev.isoformat() >= first_data else None)
    return lock_date(books)


def months(books, today: date | None = None) -> list[str]:
    """The months to show: from the first month in the books to this one, newest first."""
    today = today or date.today()
    first = books.date_range()[0]
    y, m = (int(first[:4]), int(first[5:7])) if first else (today.year, today.month)
    out = []
    while (y, m) <= (today.year, today.month):
        out.append(f"{y:04d}-{m:02d}")
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out[::-1]
