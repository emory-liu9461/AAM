"""Recurring entries (Bookkeeping → Recurring Entries…): journal entries that repeat — monthly rent accruals,
depreciation, management fees, prepaid insurance written off — set up once and posted when they come due.

Each has a name, the lines (account, debit, credit), how often (monthly, quarterly or yearly), the day of the month,
a start and (optional) end date. **Posting** makes an ordinary journal entry for each date that has come due and
isn't posted yet; each posting is remembered, so nothing is posted twice, and a posting can be undone by deleting
its journal entry. Dates in a closed month (see month_close.py) are skipped.
"""

from __future__ import annotations

import json
from calendar import monthrange
from dataclasses import dataclass, field
from datetime import date

SCHEMA = """
CREATE TABLE IF NOT EXISTS recurring (
    id        INTEGER PRIMARY KEY,
    name      TEXT NOT NULL,
    lines     TEXT NOT NULL,             -- JSON [[account id, debit cents, credit cents], ...]
    freq      TEXT NOT NULL DEFAULT 'M' CHECK (freq IN ('M','Q','Y')),
    day       INTEGER NOT NULL DEFAULT 1, -- day of the month (past the end of a short month: its last day)
    start     TEXT NOT NULL,
    end_date  TEXT NOT NULL DEFAULT '',
    active    INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS recurring_posts (
    recurring_id INTEGER NOT NULL REFERENCES recurring(id) ON DELETE CASCADE,
    date         TEXT NOT NULL,
    entry_id     INTEGER,
    PRIMARY KEY (recurring_id, date)
);
"""

FREQUENCIES = {"M": "Monthly", "Q": "Quarterly", "Y": "Yearly"}
STEP = {"M": 1, "Q": 3, "Y": 12}


@dataclass
class Recurring:
    name: str
    lines: list[tuple[int, int, int]] = field(default_factory=list)
    freq: str = "M"
    day: int = 1
    start: str = ""
    end_date: str = ""
    active: bool = True
    id: int | None = None

    @property
    def amount(self) -> int:
        return sum(ln[1] for ln in self.lines)


def ready(books) -> None:
    books.conn.executescript(SCHEMA)


def _on(y: int, m: int, day: int) -> date:
    return date(y, m, min(day, monthrange(y, m)[1]))


def dates(r: Recurring, through: date) -> list[date]:
    """Every date the entry falls on, from its start through ``through`` (and its end date)."""
    if not r.start:
        return []
    s = date.fromisoformat(r.start)
    last = min(through, date.fromisoformat(r.end_date)) if r.end_date else through
    out, y, m, k = [], s.year, s.month, 0
    while True:
        mm = s.month - 1 + k * STEP[r.freq]
        y, m = s.year + mm // 12, mm % 12 + 1
        d = _on(y, m, r.day)
        if d > last:
            return out
        if d >= s:
            out.append(d)
        k += 1


def all_entries(books) -> list[Recurring]:
    ready(books)
    return [Recurring(r["name"], [tuple(x) for x in json.loads(r["lines"])], r["freq"], r["day"], r["start"],
                      r["end_date"], bool(r["active"]), r["id"])
            for r in books.conn.execute("SELECT * FROM recurring ORDER BY name")]


def save(books, r: Recurring) -> int:
    ready(books)
    if not r.name.strip():
        raise ValueError("Give the entry a name")
    lines = [(int(a), int(d), int(c)) for a, d, c in r.lines if d or c]
    if any(d < 0 or c < 0 or (d and c) for _a, d, c in lines):
        raise ValueError("Each line is a debit or a credit, not both, and not negative")
    if len(lines) < 2 or len({a for a, _d, _c in lines}) < 2:
        raise ValueError("An entry needs at least two lines on different accounts")
    if sum(d for _a, d, _c in lines) != sum(c for _a, _d, c in lines):
        raise ValueError("The debits and credits don't balance")
    if r.freq not in FREQUENCIES:
        raise ValueError(r.freq)
    date.fromisoformat(r.start)
    if r.end_date:
        date.fromisoformat(r.end_date)
    if not 1 <= r.day <= 31:
        raise ValueError("The day is 1 to 31")
    row = (r.name.strip(), json.dumps(lines), r.freq, r.day, r.start, r.end_date, int(r.active))
    with books.conn:
        if r.id is None:
            r.id = books.conn.execute("INSERT INTO recurring(name, lines, freq, day, start, end_date, active) "
                                      "VALUES (?,?,?,?,?,?,?)", row).lastrowid
        else:
            books.conn.execute("UPDATE recurring SET name=?, lines=?, freq=?, day=?, start=?, end_date=?, active=? "
                               "WHERE id=?", row + (r.id,))
    return r.id


def delete(books, rec_id: int) -> None:
    ready(books)
    with books.conn:
        books.conn.execute("DELETE FROM recurring WHERE id=?", (rec_id,))


def posted(books, rec_id: int) -> set[str]:
    """The dates posted (a posting whose journal entry was deleted no longer counts)."""
    ready(books)
    return {r[0] for r in books.conn.execute(
        "SELECT p.date FROM recurring_posts p JOIN journal_entries e ON e.id = p.entry_id WHERE p.recurring_id=?",
        (rec_id,))}


def due(books, through: date | None = None) -> list[tuple[Recurring, date]]:
    """(entry, date) for each posting that has come due and isn't posted yet, oldest first (closed months left
    out: they can't be posted)."""
    from . import month_close

    through = through or date.today()
    lk = month_close.lock_date(books)
    out = []
    for r in all_entries(books):
        if not r.active:
            continue
        done = posted(books, r.id)
        out += [(r, d) for d in dates(r, through) if d.isoformat() not in done and (lk is None or d > lk)]
    return sorted(out, key=lambda x: (x[1], x[0].name))


def post_due(books, through: date | None = None) -> int:
    """Post every entry that has come due. Returns how many were posted."""
    n = 0
    for r, d in due(books, through):
        eid = books.add_journal_entry(d.isoformat(), f"{r.name} (recurring)", r.lines)
        with books.conn:
            books.conn.execute("INSERT OR REPLACE INTO recurring_posts(recurring_id, date, entry_id) VALUES (?,?,?)",
                               (r.id, d.isoformat(), eid))
        n += 1
    return n


def next_date(books, r: Recurring, today: date | None = None) -> date | None:
    """The next date still to post — not posted, not in a closed month (None once it has ended)."""
    from . import month_close

    today = today or date.today()
    done = posted(books, r.id) if r.id else set()
    lk = month_close.lock_date(books)
    far = date(today.year + 2, today.month, 1)
    return next((d for d in dates(r, far) if d.isoformat() not in done and (lk is None or d > lk)), None)
