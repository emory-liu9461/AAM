"""Property manager reports: the monthly owner statement a property manager sends — rents collected, expenses paid,
and the one distribution to you, net of them — read and put in the property's books.

Reports aren't uniform, so nothing depends on a layout:

* **Reading** — PDF (its text, or OCR for a scan), Excel or CSV: every line with a label and an amount is a line
  of the report (the first amount on the line by default — month before year-to-date — or the last). The statement
  period's end date is the latest date found near the top (you can change it).
* **Suggesting** — each line gets a type (*income*, *expense*, *distribution* to you, or *skip* for totals and
  balances) and an account in the company's chart: first what you chose for the same wording before, else key words
  (rent, laundry, parking, management fee, repairs, hydro, water, gas, insurance, property tax, cleaning, snow,
  legal …). Lines not recognized are flagged for you to choose.
* **Checking** — income − expenses against the distribution: any difference is what the manager kept (a reserve,
  a deposit held …) or a line to look at.
* **Posting** (once you approve) — one journal entry on the period's end date: each income line to its income
  account, each expense to its expense account, and the net to *Property Manager Clearing*. The manager's deposit
  in the bank feed (the distribution's amount, around then) is put to that same account, so the money isn't
  counted twice and the clearing account shows anything the manager still holds. What you chose is remembered for
  the next report.

**The folder** — like the Invoice Dump: drop the month's report in the company's *Manager Reports* folder (beside
its Invoice Dump); new ones are read when you open the tab and listed to review. Once posted, the report is renamed
with its period ("2026-10-31 Property Manager Report – <file>") and filed in *Posted/<year>/<year-month>*; undoing
it puts it back.

Everything stays in the company file and folder on this computer.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import re
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path

from .books import Books
from .money import parse_money

CLEARING = "Property Manager Clearing"
FOLDER = "Manager Reports"
POSTED_DIR = "Posted"
EXTENSIONS = {".pdf", ".xlsx", ".xlsm", ".csv", ".txt", ".tsv", ".jpg", ".jpeg", ".png"}
KINDS = ["income", "expense", "distribution", "skip"]
KIND_LABELS = {"income": "Income", "expense": "Expense", "distribution": "Distribution to you", "skip": "Skip"}

SCHEMA = """
CREATE TABLE IF NOT EXISTS pm_reports (
    id            INTEGER PRIMARY KEY,
    hash          TEXT NOT NULL UNIQUE,
    name          TEXT NOT NULL,
    period_end    TEXT NOT NULL,
    income        INTEGER NOT NULL DEFAULT 0,
    expenses      INTEGER NOT NULL DEFAULT 0,
    distribution  INTEGER NOT NULL DEFAULT 0,
    entry_id      INTEGER,
    tx_id         INTEGER,
    posted        TEXT NOT NULL DEFAULT '',
    file          TEXT NOT NULL DEFAULT ''    -- where it was filed (in the folder), to put it back on undo
);
"""

AMOUNT_RE = re.compile(r"(?<![\d.])\(?-?[$€£]?\s?\d{1,3}(?:[,\s]?\d{3})*\.\d{2}\)?-?(?![\d])")

# words → (type, words to look for in the company's account names, the account to make if none)
RULES: list[tuple[str, tuple[str, ...], str, tuple[str, ...], str]] = [
    ("distribution", ("owner distribution", "owner disbursement", "owner draw", "distribution to owner",
                      "disbursement to owner", "net to owner", "paid to owner", "owner payment", "eft to owner",
                      "owner's draw", "distribution", "disbursement", "remittance to owner", "funds remitted"),
     "", (), ""),
    ("skip", ("total", "subtotal", "sub-total", "balance", "opening", "closing", "beginning", "ending",
              "net income", "net operating", "cash flow", "carried forward", "brought forward", "page"),
     "", (), ""),
    ("expense", ("management fee", "mgmt fee", "management", "admin fee"), "expense", ("management",),
     "Management Fees"),
    ("expense", ("leasing", "commission", "tenant placement", "lease-up"), "expense", ("leasing", "commission"),
     "Leasing Commissions"),
    ("expense", ("hydro", "electric", "water", "sewer", "gas", "enbridge", "utilit"), "expense", ("utilit",),
     "Utilities"),
    ("expense", ("insurance",), "expense", ("insurance",), "Insurance"),
    ("expense", ("property tax", "realty tax", "municipal tax", "taxes"), "expense", ("property tax", "realty"),
     "Property Taxes"),
    ("expense", ("snow", "landscap", "lawn", "grounds"), "expense", ("snow", "landscap"),
     "Landscaping & Snow Removal"),
    ("expense", ("cleaning", "janitor", "custodial"), "expense", ("cleaning", "janitor"), "Cleaning"),
    ("expense", ("garbage", "waste", "disposal", "bin "), "expense", ("waste", "garbage"), "Waste Removal"),
    ("expense", ("repair", "maintenance", "plumb", "electrical", "hvac", "furnace", "appliance", "handyman",
                 "pest", "locksmith", "painting", "elevator", "fire safety", "inspection", "turnover"),
     "expense", ("repair", "maintenance"), "Repairs & Maintenance"),
    ("expense", ("advertis", "listing", "marketing"), "expense", ("advertis", "marketing"), "Advertising & Marketing"),
    ("expense", ("legal", "lawyer", "ltb", "eviction", "accounting", "audit"), "expense", ("professional", "legal"),
     "Professional Fees"),
    ("expense", ("bank charge", "service charge", "bank fee", "wire fee"), "expense", ("bank",),
     "Bank & Merchant Fees"),
    ("expense", ("supplies", "supply"), "expense", ("suppl",), "Supplies"),
    ("expense", ("security", "alarm", "monitoring"), "expense", ("security",), "Security"),
    ("expense", ("telephone", "internet", "phone"), "expense", ("telephone", "internet"), "Telephone & Internet"),
    ("income", ("laundry",), "income", ("laundry",), "Laundry Income"),
    ("income", ("parking",), "income", ("parking",), "Parking Income"),
    ("income", ("late fee", "nsf", "application fee", "storage", "locker", "other income", "misc income"),
     "income", ("other income",), "Other Income"),
    ("income", ("recover", "reimburse", "cam ", "tax recovery"), "income", ("recover",), "Recoveries"),
    ("income", ("rent", "rental", "tenant", "unit ", "suite"), "income", ("rental", "rent"), "Rental Income"),
]


@dataclass
class Line:
    label: str
    amount: int                       # cents, as on the report (positive)
    negative: bool = False            # shown negative / in brackets on the report
    kind: str = "skip"
    account_id: int | None = None
    account_name: str = ""            # an account to make (none in the chart yet)
    why: str = ""                     # "learned" / "keyword" / "" (not recognized)
    use: bool = True
    amounts: list[int] = field(default_factory=list)   # every amount on the line


@dataclass
class Report:
    name: str
    hash: str
    period_end: date
    lines: list[Line]
    read_by: str = ""
    error: str = ""

    def total(self, kind: str) -> int:
        return sum(ln.amount for ln in self.lines if ln.use and ln.kind == kind)

    @property
    def net(self) -> int:
        return self.total("income") - self.total("expense")

    @property
    def difference(self) -> int:
        """Income − expenses − the distribution: what the manager kept (or a line to look at)."""
        return self.net - self.total("distribution")


def ensure_schema(books: Books) -> None:
    books.conn.executescript(SCHEMA)
    if "file" not in {r[1] for r in books.conn.execute("PRAGMA table_info(pm_reports)")}:
        with books.conn:
            books.conn.execute("ALTER TABLE pm_reports ADD COLUMN file TEXT NOT NULL DEFAULT ''")


# ---- the folder (like the Invoice Dump) ----

def folder(books: Books) -> Path | None:
    """The company's Manager Reports folder: the one chosen, else beside its Invoice Dump (its company folder)."""
    chosen = books._meta("pm_reports_folder")
    if chosen:
        return Path(chosen)
    from .invoice_dump import dump_root

    root = dump_root(books)
    return root.parent / FOLDER if root is not None else None


def set_folder(books: Books, path: str | Path | None) -> None:
    books._set_meta("pm_reports_folder", str(path) if path else "")


def pending(books: Books) -> list[Path]:
    """Reports dropped in the folder, waiting to be reviewed and posted (not the Posted ones)."""
    base = folder(books)
    if base is None or not base.is_dir():
        return []
    ensure_schema(books)
    done = {r[0] for r in books.conn.execute("SELECT hash FROM pm_reports")}
    out = []
    for p in sorted(base.iterdir()):
        if p.is_file() and p.suffix.lower() in EXTENSIONS and not p.name.startswith((".", "~$")):
            try:
                if hashlib.sha1(p.read_bytes()).hexdigest() in done:
                    continue
            except OSError:
                continue
            out.append(p)
    return out


def looks_like_report(text: str) -> bool:
    """A property manager's owner statement (not an invoice): an owner statement / distribution with rents and
    expenses on it."""
    low = text.lower()
    owner = any(w in low for w in ("owner statement", "owner's statement", "statement to owner", "owner distribution",
                                   "owner disbursement", "net to owner", "owner draw", "owner report"))
    rents = any(w in low for w in ("rent", "rental income", "tenant"))
    costs = any(w in low for w in ("management fee", "mgmt fee", "expenses", "repairs", "maintenance"))
    return owner and rents and costs


def bring_in(books: Books, path: str | Path) -> Path:
    """A report picked from elsewhere: copied into the folder (so it's filed with the others). Returns its place."""
    import shutil

    src = Path(path)
    base = folder(books)
    if base is None:
        return src
    base.mkdir(parents=True, exist_ok=True)
    if src.parent.resolve() == base.resolve():
        return src
    dest = base / src.name
    n = 1
    while dest.exists():
        dest = base / f"{src.stem} ({n}){src.suffix}"
        n += 1
    shutil.copy2(src, dest)
    return dest


def _file_posted(books: Books, path: Path, period_end: date) -> str:
    """Renamed with its period and filed in Posted/<year>/<year-month>; returns where (relative to the folder)."""
    base = folder(books)
    if base is None or not path.exists():
        return ""
    try:
        path.relative_to(base)
    except ValueError:
        return ""                                   # not in the folder: left where it is
    dest_dir = base / POSTED_DIR / f"{period_end.year}" / f"{period_end:%Y-%m}"
    dest_dir.mkdir(parents=True, exist_ok=True)
    stem = path.stem if path.stem.startswith(period_end.isoformat()) else \
        f"{period_end.isoformat()} Property Manager Report – {path.stem}"
    dest = dest_dir / f"{stem}{path.suffix}"
    n = 1
    while dest.exists():
        dest = dest_dir / f"{stem} ({n}){path.suffix}"
        n += 1
    path.rename(dest)
    return dest.relative_to(base).as_posix()


def _key(label: str) -> str:
    return " ".join(re.sub(r"[^a-z ]", " ", label.lower()).split())


def _learned(books: Books) -> dict:
    raw = books._meta("pm_report_rules")
    return json.loads(raw) if raw else {}


# ---- reading ----

def _text_lines(path: Path) -> tuple[list[str], str]:
    ext = path.suffix.lower()
    if ext in (".csv", ".txt", ".tsv"):
        raw = path.read_text(encoding="utf-8", errors="replace")
        dialect = "excel-tab" if ext == ".tsv" or raw.count("\t") > raw.count(",") else "excel"
        return [" ".join(c.strip() for c in row if c.strip()) for row in csv.reader(io.StringIO(raw), dialect)], \
            "CSV"
    if ext in (".xlsx", ".xlsm"):
        from openpyxl import load_workbook

        wb = load_workbook(path, data_only=True, read_only=True)
        out = []
        for ws in wb.worksheets:
            for row in ws.iter_rows(values_only=True):
                cells = []
                for v in row:
                    if v is None:
                        continue
                    if isinstance(v, (int, float)) and not isinstance(v, bool):
                        cells.append(f"{v:,.2f}")
                    elif hasattr(v, "isoformat"):
                        cells.append(v.isoformat()[:10])
                    else:
                        cells.append(str(v).strip())
                if cells:
                    out.append(" ".join(cells))
        return out, "Excel"
    from .invoice_dump import read_document

    method, text = read_document(path)
    return (text or "").splitlines(), method


def _period_end(lines: list[str]) -> date:
    from .dates import parse_date
    from .invoice_dump import DATE_TEXT_RE

    found = []
    for ln in lines[:40]:
        for m in DATE_TEXT_RE.finditer(ln):
            d = parse_date(m.group(1).replace(",", ", ").replace("  ", " "))
            if d and 2000 <= d.year <= 2100:
                found.append(d)
    if not found:
        month = re.search(r"\b(january|february|march|april|may|june|july|august|september|october|november|"
                          r"december)\s+(\d{4})\b", " ".join(lines[:40]), re.I)
        if month:
            import calendar

            mi = ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october",
                  "november", "december"].index(month.group(1).lower()) + 1
            y = int(month.group(2))
            return date(y, mi, calendar.monthrange(y, mi)[1])
        t = date.today().replace(day=1) - timedelta(days=1)
        return t
    return max(found)


def _amount(tok: str) -> tuple[int, bool] | None:
    neg = tok.strip().startswith("(") or tok.strip().startswith("-") or tok.strip().endswith("-")
    v = parse_money(tok.replace(" ", "").strip("()-").replace("$", ""))
    return (abs(v), neg) if v is not None else None


def parse_lines(raw: list[str]) -> list[Line]:
    """Every line with words and an amount."""
    from .invoice_dump import DATE_TEXT_RE

    out = []
    for ln in raw:
        found = [a for a in (_amount(m.group(0)) for m in AMOUNT_RE.finditer(ln)) if a is not None]
        if not found:
            continue
        label = DATE_TEXT_RE.sub(" ", AMOUNT_RE.sub(" ", ln))
        label = " ".join(re.sub(r"[$|:]+", " ", label).split()).strip(" -–")
        if len(re.findall(r"[A-Za-z]", label)) < 3:
            continue
        out.append(Line(label, found[0][0], found[0][1], amounts=[a for a, _n in found]))
    return out


def suggest(books: Books, lines: list[Line]) -> None:
    """A type and an account for each line: what you chose before for the same wording, else key words."""
    learned = _learned(books)
    accts = books.accounts(active_only=True)

    def find(type_: str, words: tuple[str, ...]):
        for w in words:
            a = next((a for a in accts if a.type == type_ and w in a.name.lower()), None)
            if a is not None:
                return a
        return None

    for ln in lines:
        prev = learned.get(_key(ln.label))
        if prev:
            ln.kind, ln.account_id, ln.why = prev["kind"], prev.get("account_id"), "learned"
            ln.use = ln.kind != "skip"
            continue
        low = " " + ln.label.lower() + " "
        hit = None
        for kind, words, type_, acct_words, make in RULES:
            if any(w in low for w in words):
                hit = (kind, type_, acct_words, make)
                break
        if hit is None:                                # not recognized: yours to choose (a guess from its sign)
            ln.kind, ln.why = ("expense" if ln.negative else "income"), ""
            continue
        kind, type_, acct_words, make = hit
        ln.kind, ln.why = kind, "keyword"
        if kind in ("income", "expense"):
            a = find(type_, acct_words)
            if a is not None:
                ln.account_id = a.id
            else:
                ln.account_name = make                   # made when you post, unless you pick another
        ln.use = kind != "skip"


def read(books: Books, path: str | Path) -> Report:
    path = Path(path)
    ensure_schema(books)
    data = path.read_bytes()
    h = hashlib.sha1(data).hexdigest()
    try:
        raw, method = _text_lines(path)
    except Exception as e:  # noqa: BLE001 — say so; nothing to post
        return Report(path.name, h, date.today(), [], error=f"Couldn't read it: {e}")
    lines = parse_lines(raw)
    suggest(books, lines)
    rep = Report(path.name, h, _period_end(raw), lines, method)
    if not lines:
        rep.error = "No lines with amounts found — is this the monthly owner statement?"
    return rep


# ---- posting ----

def posted(books: Books) -> list[dict]:
    ensure_schema(books)
    return [dict(r) for r in books.conn.execute("SELECT * FROM pm_reports ORDER BY period_end DESC, id DESC")]


def already(books: Books, rep: Report) -> bool:
    ensure_schema(books)
    return books.conn.execute("SELECT 1 FROM pm_reports WHERE hash=?", (rep.hash,)).fetchone() is not None


def _free_code(books: Books, start: int) -> str:
    used = {a.code for a in books.accounts()}
    c = start
    while str(c) in used:
        c += 1
    return str(c)


def clearing_account(books: Books) -> int:
    a = next((a for a in books.accounts() if a.name == CLEARING), None)
    if a is not None:
        return a.id
    return books.add_account(_free_code(books, 1290), CLEARING, "asset", "current").id


def _account_for(books: Books, ln: Line) -> int:
    if ln.account_id is not None:
        return ln.account_id
    if not ln.account_name:
        raise ValueError(f"Choose an account for “{ln.label}”")
    a = next((a for a in books.accounts() if a.name.lower() == ln.account_name.lower()), None)
    if a is not None:
        return a.id
    type_ = "income" if ln.kind == "income" else "expense"
    a = books.add_account(_free_code(books, 4300 if type_ == "income" else 6300), ln.account_name, type_)
    return a.id


def match_deposit(books: Books, amount: int, period_end: date, exclude: set[int] | None = None):
    """The manager's deposit in the bank feed: exactly the distribution, from a few days before the period's end to
    about six weeks after."""
    if amount <= 0:
        return None
    exclude = exclude or set()
    lo, hi = (period_end - timedelta(days=5)).isoformat(), (period_end + timedelta(days=45)).isoformat()
    cands = [t for t in books.transactions(start=lo, end=hi) if t.amount_cents == amount and t.id not in exclude]
    cands.sort(key=lambda t: (t.category_id is not None, abs((date.fromisoformat(t.date) - period_end).days)))
    return cands[0] if cands else None


def post(books: Books, rep: Report, path: str | Path | None = None) -> dict:
    """The approved report into the books (see the module's notes) — and, from the folder, the file renamed and filed
    in Posted. Returns what was done."""
    ensure_schema(books)
    if already(books, rep):
        raise ValueError("This report is already in the books")
    use = [ln for ln in rep.lines if ln.use and ln.kind in ("income", "expense")]
    if not use:
        raise ValueError("Nothing to post — mark the income and expense lines")
    clearing = clearing_account(books)
    entry = []
    for ln in use:
        acct = _account_for(books, ln)
        ln.account_id = acct
        if ln.kind == "income":
            entry.append((acct, 0, ln.amount) if not ln.negative else (acct, ln.amount, 0))
        else:
            entry.append((acct, ln.amount, 0))             # (shown in brackets or not, an expense is paid out)
    net = sum(c - d for _a, d, c in entry)                 # credits (income) − debits (expenses)
    if net > 0:
        entry.append((clearing, net, 0))
    elif net < 0:
        entry.append((clearing, 0, -net))
    end = rep.period_end.isoformat()
    entry_id = books.add_journal_entry(end, f"Property manager report — {rep.name} (to {end})", entry)
    dist = rep.total("distribution")
    taken = {r["tx_id"] for r in posted(books) if r["tx_id"]}
    tx = match_deposit(books, dist, rep.period_end, taken)
    if tx is not None:
        books.set_category(tx.id, clearing, source="manual")
    filed = _file_posted(books, Path(path), rep.period_end) if path else ""
    with books.conn:
        books.conn.execute("INSERT INTO pm_reports(hash, name, period_end, income, expenses, distribution, entry_id, "
                           "tx_id, posted, file) VALUES (?,?,?,?,?,?,?,?,?,?)",
                           (rep.hash, rep.name, end, rep.total("income"), rep.total("expense"), dist, entry_id,
                            tx.id if tx else None, date.today().isoformat(), filed))
    learned = _learned(books)                              # remembered for next time
    for ln in rep.lines:
        learned[_key(ln.label)] = {"kind": ln.kind if ln.use else "skip",
                                   "account_id": ln.account_id if ln.kind in ("income", "expense") else None}
    books._set_meta("pm_report_rules", json.dumps(learned))
    return {"entry_id": entry_id, "deposit": tx, "net": net, "distribution": dist, "filed": filed}


def undo(books: Books, report_id: int) -> None:
    """Take a posted report back out of the books (its entry, and its deposit back to uncategorized)."""
    ensure_schema(books)
    r = books.conn.execute("SELECT * FROM pm_reports WHERE id=?", (report_id,)).fetchone()
    if r is None:
        return
    if r["entry_id"]:
        books.delete_journal_entry(r["entry_id"])
    if r["tx_id"]:
        try:
            books.set_category(r["tx_id"], None)
        except Exception:  # noqa: BLE001
            pass
    base = folder(books)
    if r["file"] and base is not None and (base / r["file"]).exists():     # the file back with the ones to review
        src = base / r["file"]
        dest = base / r["name"]
        n = 1
        while dest.exists():
            dest = base / f"{Path(r['name']).stem} ({n}){Path(r['name']).suffix}"
            n += 1
        src.rename(dest)
    with books.conn:
        books.conn.execute("DELETE FROM pm_reports WHERE id=?", (report_id,))
