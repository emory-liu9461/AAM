"""Your personal receipts, read like the companies' Invoice Dump: drop PDFs or photos (JPG / PNG) in your Receipts
folder and each one is read (its text, or OCR for scans and photos) for the total, the date and the store.

* **Matched** to a transaction from your statements — the same amount going out, within a week of the receipt's date —
  the receipt is attached to it (📎), and a transaction not sorted yet is sorted by the store's name.
* **Not matched** (cash, or a card whose statement isn't in yet) — listed for you; *Add as Expense* puts it in your
  expenses (on the Budget) by itself, sorted by the store. When that statement comes in later, it's matched
  then instead.

The folder is your personal folder's *Receipts* to start with (subfolders included, not Archive). Each file is read
once. Everything stays on this computer.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path

from . import longpath as lpth
from . import personal as pers
from . import personal_statements as pst

EXTS = {".pdf", ".jpg", ".jpeg", ".png", ".heic", ".tif", ".tiff"}
DEFAULT_SUB = "Receipts"
WINDOW_DAYS = 7

SCHEMA = """
CREATE TABLE IF NOT EXISTS personal_receipts (
    id          INTEGER PRIMARY KEY,
    hash        TEXT NOT NULL UNIQUE,
    name        TEXT NOT NULL,             -- the file, from the receipts folder
    date        TEXT NOT NULL DEFAULT '',
    total       INTEGER NOT NULL DEFAULT 0,
    store       TEXT NOT NULL DEFAULT '',
    tx_id       INTEGER,                   -- the transaction it's attached to
    read_by     TEXT NOT NULL DEFAULT ''
);
"""


def ready(pf) -> None:
    pst.ready(pf)
    pf.conn.executescript(SCHEMA)


def folder(pf) -> Path | None:
    s = pers._setting(pf, "personal_receipts_folder")
    if s:
        return Path(s)
    base = pers._setting(pf, "personal_folder")
    return Path(base) / DEFAULT_SUB if base else None


def set_folder(pf, path: str | Path | None) -> None:
    pers._set(pf, "personal_receipts_folder", str(path) if path else "")


def receipt_files(base: Path) -> list[Path]:
    if not lpth.is_dir(base):
        return []
    out = []
    for p in lpth.walk_files(base):
        rel = p.relative_to(base)
        if any(x.lower() in ("archive", "archived") for x in rel.parts[:-1]) or p.name.startswith(("~$", ".")):
            continue
        if p.suffix.lower() in EXTS:
            out.append(p)
    return sorted(out)


@dataclass
class Receipt:
    id: int
    name: str
    date: str
    total: int
    store: str
    tx_id: int | None
    read_by: str = ""

    @property
    def matched(self) -> bool:
        return self.tx_id is not None


@dataclass
class ReadResult:
    read: int = 0
    matched: int = 0
    unmatched: int = 0
    errors: list[str] = field(default_factory=list)


def _read(path: Path):
    from .invoice_dump import extract_info, read_document

    method, text = read_document(Path(lpth.lp(path)))
    return method, extract_info(text or "")


def _taken(pf) -> set[int]:
    return {r[0] for r in pf.conn.execute("SELECT tx_id FROM personal_receipts WHERE tx_id IS NOT NULL")}


def find_match(pf, total: int, when: str, store: str = "", exclude: set[int] | None = None) -> int | None:
    """The transaction this receipt is for: money out of exactly ``total`` within a week of ``when`` (the closest
    date; a description sharing a word with the store first)."""
    if not total:
        return None
    exclude = exclude or set()
    try:
        d = date.fromisoformat(when)
        lo, hi = (d - timedelta(days=WINDOW_DAYS)).isoformat(), (d + timedelta(days=WINDOW_DAYS)).isoformat()
        rows = pf.conn.execute("SELECT id, date, description FROM personal_tx WHERE amount=? AND date BETWEEN ? AND ?",
                               (-total, lo, hi)).fetchall()
    except ValueError:
        d = None
        rows = pf.conn.execute("SELECT id, date, description FROM personal_tx WHERE amount=?", (-total,)).fetchall()
    rows = [r for r in rows if r[0] not in exclude]
    if not rows:
        return None
    words = {w for w in store.lower().split() if len(w) > 2}

    def rank(r):
        shared = bool(words & set(r[2].lower().split()))
        gap = abs((date.fromisoformat(r[1]) - d).days) if d else 0
        return (not shared, gap)

    return min(rows, key=rank)[0]


def _attach(pf, tx_id: int, store: str) -> None:
    """Sort a transaction not sorted yet by the store on its receipt."""
    r = pf.conn.execute("SELECT category FROM personal_tx WHERE id=?", (tx_id,)).fetchone()
    if r is not None and not r[0] and store:
        cat = pst.guess(pf, store, -1)
        if cat:                              # a suggestion, still yours to approve
            pst.suggest_for(pf, tx_id, cat, "receipt")


def scan(pf, base: Path | None = None, *, reader=None) -> ReadResult:
    """Read every receipt in the folder not read yet; match it to a transaction. ``reader(path)`` → (method,
    DocInfo) can stand in for reading the file (tests)."""
    ready(pf)
    base = Path(base) if base else folder(pf)
    res = ReadResult()
    if base is None:
        return res
    reader = reader or _read
    done = {r[0] for r in pf.conn.execute("SELECT hash FROM personal_receipts")}
    taken = _taken(pf)
    for p in receipt_files(base):
        try:
            h = hashlib.sha1(Path(lpth.lp(p)).read_bytes()).hexdigest()
        except OSError as e:
            res.errors.append(f"{p.name}: {e}")
            continue
        if h in done:
            continue
        try:
            method, info = reader(p)
        except Exception as e:  # noqa: BLE001 — a file we can't read: say so, keep going
            res.errors.append(f"{p.name}: {e}")
            continue
        when = info.doc_date.isoformat() if info.doc_date else ""
        total = info.total or 0
        tx = find_match(pf, total, when, info.party, taken)
        with pf.conn:
            pf.conn.execute("INSERT INTO personal_receipts(hash, name, date, total, store, tx_id, read_by) "
                            "VALUES (?,?,?,?,?,?,?)", (h, str(p.relative_to(base)), when, total, info.party, tx, method))
        if tx is not None:
            taken.add(tx)
            _attach(pf, tx, info.party)
            res.matched += 1
        else:
            res.unmatched += 1
        res.read += 1
    return res


def rematch(pf) -> int:
    """Receipts not matched yet, tried again (new statements may have come in). Returns how many matched now."""
    ready(pf)
    taken, n = _taken(pf), 0
    for r in receipts(pf, unmatched_only=True, with_cash=True):
        cash = pf.conn.execute("SELECT id FROM personal_tx WHERE source=?", (f"receipt:{r.name}",)).fetchone()
        tx = find_match(pf, r.total, r.date, r.store, taken | ({cash[0]} if cash else set()))
        if tx is None:
            continue
        with pf.conn:
            pf.conn.execute("UPDATE personal_receipts SET tx_id=? WHERE id=?", (tx, r.id))
            if cash:                         # added as an expense before its statement came in: now it's there
                pf.conn.execute("DELETE FROM personal_tx WHERE id=?", (cash[0],))
        taken.add(tx)
        _attach(pf, tx, r.store)
        n += 1
    return n


def receipts(pf, *, unmatched_only: bool = False, with_cash: bool = False) -> list[Receipt]:
    """Every receipt read; ``unmatched_only``: those with no statement transaction (``with_cash``: also those added
    as an expense by themselves)."""
    ready(pf)
    sql = "SELECT id, name, date, total, store, tx_id, read_by FROM personal_receipts"
    if unmatched_only:
        sql += " WHERE tx_id IS NULL" + (" OR tx_id IN (SELECT id FROM personal_tx WHERE source LIKE 'receipt:%')"
                                          if with_cash else "")
    return [Receipt(*r) for r in pf.conn.execute(sql + " ORDER BY date DESC, id DESC")]


def by_transaction(pf) -> dict[int, Receipt]:
    return {r.tx_id: r for r in receipts(pf) if r.tx_id is not None}


def add_as_expense(pf, receipt_id: int, *, when: str | None = None, total: int | None = None,
                   category: str | None = None) -> int:
    """A receipt with no transaction (cash): put it in your expenses. Returns the new transaction's id."""
    ready(pf)
    r = next((x for x in receipts(pf) if x.id == receipt_id), None)
    if r is None:
        raise ValueError("That receipt isn't there any more")
    when = when or r.date or date.today().isoformat()
    total = total if total is not None else r.total
    date.fromisoformat(when)
    if total <= 0:
        raise ValueError("Enter the receipt's total")
    desc = r.store or Path(r.name).stem
    if category is not None:                 # you chose it
        cat, src = category, "manual"
    else:
        cat, src = pst.suggest(pf, desc, -total)
    with pf.conn:
        tx = pf.conn.execute("INSERT INTO personal_tx(date, description, amount, category, source, dupkey, "
                             "cat_source, approved) VALUES (?,?,?,?,?,?,?,?)",
                             (when, desc, -total, cat, f"receipt:{r.name}", f"receipt|{r.id}", src,
                              int(bool(cat) and src in pst.AUTO_APPROVED))).lastrowid
        pf.conn.execute("UPDATE personal_receipts SET tx_id=?, date=?, total=? WHERE id=?", (tx, when, total, r.id))
    return tx


def link(pf, receipt_id: int, tx_id: int | None) -> None:
    """Attach a receipt to a transaction by hand (None takes it off)."""
    ready(pf)
    with pf.conn:
        if tx_id:                            # one receipt to a transaction
            pf.conn.execute("UPDATE personal_receipts SET tx_id=NULL WHERE tx_id=?", (tx_id,))
        pf.conn.execute("UPDATE personal_receipts SET tx_id=? WHERE id=?", (tx_id, receipt_id))


def path_of(pf, r: Receipt) -> Path | None:
    base = folder(pf)
    return base / r.name if base else None


def add_manual(pf, when: str, amount: int, store: str, category: str, receipt: str | Path | None = None,
               *, income: bool | None = None) -> int:
    """A purchase (or money in) you enter yourself — date, amount, store or company, budget item and, if you have
    one, its receipt (copied into your Receipts folder and attached). Approved, so it's an actual at once. Returns
    the transaction's id."""
    import shutil

    ready(pf)
    date.fromisoformat(when)
    if amount <= 0:
        raise ValueError("Enter the amount")
    if not store.strip():
        raise ValueError("Enter the store or company")
    if not category:
        raise ValueError("Choose the budget item")
    from . import personal_finance as pfi

    if income is None:
        income = category in pfi.INCOME_CATS or any(
            ln.category == category and ln.group == pfi.INCOME for ln in pfi.budget_lines(pf, int(when[:4])))
    signed = amount if income else -amount
    with pf.conn:
        tx = pf.conn.execute("INSERT INTO personal_tx(date, description, amount, category, source, dupkey, "
                             "cat_source, approved) VALUES (?,?,?,?,?,?,?,1)",
                             (when, store.strip(), signed, category, "Manual entry", "", "manual")).lastrowid
        pf.conn.execute("UPDATE personal_tx SET dupkey=? WHERE id=?", (f"manual|{tx}", tx))
    if receipt:
        src = Path(receipt)
        base = folder(pf)
        name = str(src)
        if base is not None:                 # kept with your other receipts
            lpth.mkdir(base)
            dest = base / f"{when} {store.strip()} {src.name}".replace("/", "-")
            if not lpth.exists(dest):
                shutil.copy2(lpth.lp(src), lpth.lp(dest))
            name = dest.name
            src = dest
        h = hashlib.sha1(Path(lpth.lp(src)).read_bytes()).hexdigest()
        with pf.conn:
            pf.conn.execute("INSERT OR IGNORE INTO personal_receipts(hash, name, date, total, store, tx_id, read_by) "
                            "VALUES (?,?,?,?,?,?,?)", (h, name, when, amount, store.strip(), tx, "entered"))
            pf.conn.execute("UPDATE personal_receipts SET tx_id=? WHERE hash=?", (tx, h))
    return tx
