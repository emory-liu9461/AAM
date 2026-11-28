"""Rent Roll & Operations → Manager Reports: read a property manager's monthly report, approve the suggested lines,
and post it to the company's books (see pm_reports.py)."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QDate, Qt
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDateEdit, QDialog, QDialogButtonBox,
                               QFileDialog, QHBoxLayout, QHeaderView, QLabel, QPushButton, QTableWidget,
                               QTableWidgetItem, QVBoxLayout)

from .. import pm_reports as pmr
from ..books import Books
from ..money import fmt_money
from .common import ALIGN_RIGHT, MUTED, NEGATIVE, POSITIVE, confirm, error, info
from .operations_tab import _CompanyPage

COLS = ["Use", "Line on the report", "Amount", "Type", "Account", "Why"]
WHY = {"learned": "Like last time", "keyword": "Suggested", "": "Not recognized"}


class ReviewDialog(QDialog):
    """The report's lines with their suggested type and account — check, change, approve."""

    def __init__(self, books: Books, rep: pmr.Report, parent=None, path: str | Path | None = None):
        super().__init__(parent)
        self.books, self.rep, self.path = books, rep, path
        self.setWindowTitle(f"Property manager report — {rep.name}")
        self.resize(1000, 640)
        lay = QVBoxLayout(self)
        top = QHBoxLayout()
        top.addWidget(QLabel("Period ending:"))
        d = rep.period_end
        self.period = QDateEdit(QDate(d.year, d.month, d.day))
        self.period.setCalendarPopup(True)
        self.period.setDisplayFormat("yyyy-MM-dd")
        top.addWidget(self.period)
        top.addSpacing(16)
        top.addWidget(QLabel("Amount to use on each line:"))
        self.which = QComboBox()
        self.which.addItem("The first (this month)", 0)
        self.which.addItem("The last (e.g. year to date)", -1)
        self.which.currentIndexChanged.connect(lambda *_: self._pick_column())
        top.addWidget(self.which)
        top.addStretch(1)
        top.addWidget(QLabel(f"Read by {rep.read_by}" if rep.read_by else ""))
        lay.addLayout(top)
        self.check = QLabel()
        self.check.setTextFormat(Qt.TextFormat.RichText)
        self.check.setWordWrap(True)
        lay.addWidget(self.check)
        self.table = QTableWidget(len(rep.lines), len(COLS))
        self.table.setHorizontalHeaderLabels(COLS)
        self.table.verticalHeader().hide()
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        lay.addWidget(self.table, 1)
        self.accounts = {"income": [a for a in books.accounts(active_only=True) if a.type == "income"],
                         "expense": [a for a in books.accounts(active_only=True) if a.type == "expense"]}
        self._fill()
        hint = QLabel("Untick totals and balances. The distribution to you isn't posted itself: it's the deposit in "
                      f"the bank feed, put to “{pmr.CLEARING}” with the net of the lines — so nothing counts twice. "
                      "What you choose here is remembered for next month's report.")
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        lay.addWidget(hint)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        bb.button(QDialogButtonBox.StandardButton.Ok).setText("Approve && Post to the Books")
        bb.accepted.connect(self.approve)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self.result_info: dict | None = None

    def _fill(self) -> None:
        t = self.table
        for r, ln in enumerate(self.rep.lines):
            box = QCheckBox()
            box.setChecked(ln.use)
            box.toggled.connect(lambda on, i=r: self._set(i, use=on))
            t.setCellWidget(r, 0, box)
            t.setItem(r, 1, QTableWidgetItem(ln.label))
            amt = QTableWidgetItem(("-" if ln.negative else "") + fmt_money(ln.amount))
            amt.setTextAlignment(ALIGN_RIGHT)
            t.setItem(r, 2, amt)
            kind = QComboBox()
            for k in pmr.KINDS:
                kind.addItem(pmr.KIND_LABELS[k], k)
            kind.setCurrentIndex(max(0, kind.findData(ln.kind)))
            kind.currentIndexChanged.connect(lambda _i, i=r, b=kind: self._set(i, kind=b.currentData()))
            t.setCellWidget(r, 3, kind)
            self._account_box(r)
            why = QTableWidgetItem(WHY.get(ln.why, ln.why))
            why.setForeground(MUTED if ln.why else NEGATIVE)
            t.setItem(r, 5, why)
        t.resizeColumnToContents(0)
        t.setColumnWidth(2, 120)
        t.setColumnWidth(3, 170)
        t.setColumnWidth(4, 260)
        t.setColumnWidth(5, 120)
        self._check()

    def _account_box(self, r: int) -> None:
        ln = self.rep.lines[r]
        t = self.table
        if ln.kind not in ("income", "expense"):
            t.removeCellWidget(r, 4)
            t.setItem(r, 4, QTableWidgetItem("(the bank deposit)" if ln.kind == "distribution" else ""))
            return
        box = QComboBox()
        if ln.account_name and ln.account_id is None:
            box.addItem(f"New account: {ln.account_name}", None)
        if ln.account_id is None and not ln.account_name:
            box.addItem("— choose an account —", None)
        for a in self.accounts[ln.kind]:
            box.addItem(f"{a.code} {a.name}", a.id)
        if ln.account_id is not None:
            box.setCurrentIndex(max(0, box.findData(ln.account_id)))
        box.currentIndexChanged.connect(lambda _i, i=r, b=box: self._set(i, account=b.currentData()))
        t.setCellWidget(r, 4, box)

    def _set(self, i: int, *, use=None, kind=None, account=-1) -> None:
        ln = self.rep.lines[i]
        if use is not None:
            ln.use = use
        if kind is not None and kind != ln.kind:
            ln.kind, ln.account_id, ln.account_name = kind, None, ""
            if kind in ("income", "expense"):          # a fresh suggestion for the new type
                tmp = pmr.Line(ln.label, ln.amount, ln.negative)
                pmr.suggest(self.books, [tmp])
                if tmp.kind == kind:
                    ln.account_id, ln.account_name = tmp.account_id, tmp.account_name
            self._account_box(i)
        if account != -1:
            ln.account_id = account
            if account is not None:
                ln.account_name = ""
        self._check()

    def _pick_column(self) -> None:
        k = self.which.currentData()
        for r, ln in enumerate(self.rep.lines):
            if ln.amounts:
                ln.amount = ln.amounts[k]
                self.table.item(r, 2).setText(("-" if ln.negative else "") + fmt_money(ln.amount))
        self._check()

    def _check(self) -> None:
        r = self.rep
        inc, exp, dist, diff = r.total("income"), r.total("expense"), r.total("distribution"), r.difference
        colour = "#1e7d32" if diff == 0 else "#b3261e"
        self.check.setText(
            f"Income <b>{fmt_money(inc)}</b> − expenses <b>{fmt_money(exp)}</b> = <b>{fmt_money(inc - exp)}</b> · "
            f"distribution to you <b>{fmt_money(dist)}</b> · "
            f"<span style='color:{colour}'><b>difference {fmt_money(diff)}</b></span>"
            + ("" if diff == 0 else " — kept by the manager (a reserve, a deposit held …) or a line to check"))

    def approve(self) -> bool:
        r = self.rep
        r.period_end = self.period.date().toPython()
        missing = [ln.label for ln in r.lines if ln.use and ln.kind in ("income", "expense")
                   and ln.account_id is None and not ln.account_name]
        if missing:
            error(self, "Choose the accounts", "These lines need an account:\n" + "\n".join(missing[:8]))
            return False
        try:
            self.result_info = pmr.post(self.books, r, self.path)
        except ValueError as e:
            error(self, "Couldn't post it", str(e))
            return False
        self.accept()
        return True


REPORT_COLS = ["Period ending", "Report", "Income", "Expenses", "Distribution", "Bank deposit", "Posted"]


class ManagerReportsPage(_CompanyPage):
    """The property manager's monthly reports for the company: read, approve, post; and the ones posted."""

    def __init__(self, view):
        super().__init__(view)
        lay = QVBoxLayout(self)
        bar = QHBoxLayout()
        self.folder_label = QLabel()
        self.folder_label.setWordWrap(True)
        bar.addWidget(self.folder_label, 1)
        for text, slot, tip in (("Read a Report…", self.read_report,
                                 "Pick a report from anywhere (PDF, Excel or CSV) — it's copied into the folder"),
                                ("Open Folder", self.open_folder, "Drop the month's reports here"),
                                ("Choose Folder…", self.choose_folder, "Use another folder for this company's reports")):
            b = QPushButton(text)
            b.setToolTip(tip)
            if text.startswith("Read"):
                b.setObjectName("primary")
            b.clicked.connect(lambda *_, s=slot: s())
            bar.addWidget(b)
        lay.addLayout(bar)
        from PySide6.QtWidgets import QGroupBox

        pbox = QGroupBox("To review — reports in the folder, not posted yet (double-click one)")
        pl = QVBoxLayout(pbox)
        self.pending = QTableWidget(0, 2)
        self.pending.setHorizontalHeaderLabels(["Report", "Dropped in"])
        self.pending.verticalHeader().hide()
        self.pending.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.pending.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.pending.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.pending.setMaximumHeight(170)
        self.pending.doubleClicked.connect(lambda i: self.review_pending(i.row()))
        pl.addWidget(self.pending)
        lay.addWidget(pbox)
        box = QGroupBox("Posted — filed in Posted/<year>/<year-month>")
        bl = QVBoxLayout(box)
        ub = QHBoxLayout()
        ub.addStretch(1)
        undo = QPushButton("Undo Selected")
        undo.setToolTip("Take a posted report back out of the books (its file goes back to To review)")
        undo.clicked.connect(lambda *_: self.undo_selected())
        ub.addWidget(undo)
        bl.addLayout(ub)
        self.table = QTableWidget(0, len(REPORT_COLS))
        self.table.setHorizontalHeaderLabels(REPORT_COLS)
        self.table.verticalHeader().hide()
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        bl.addWidget(self.table)
        lay.addWidget(box, 1)
        self.note = QLabel()
        self.note.setObjectName("hint")
        self.note.setWordWrap(True)
        lay.addWidget(self.note)
        self.rows: list[dict] = []
        self.waiting: list[Path] = []

    def shown(self) -> bool:
        sub = getattr(self.view, "ops_page", None)
        return sub is None or getattr(sub, "sub", None) is None or sub.sub.currentWidget() is self

    def _books(self) -> Books | None:
        p = self.perf()
        if p is None or not p.holding.company_path or not Path(p.holding.company_path).exists():
            return None
        return Books.open(p.holding.company_path, create=False)

    def fill(self) -> None:
        books = self._books()
        if books is None:
            self.rows = []
            self.table.setRowCount(0)
            self.note.setText("Link the company to its books (Financing & Cap Table → the holding) to read reports "
                              "into them.")
            return
        try:
            self.rows = pmr.posted(books)
            names = {t.id: t for t in books.transactions()} if any(r["tx_id"] for r in self.rows) else {}
            base = pmr.folder(books)
            self.waiting = pmr.pending(books)
        finally:
            books.close()
        self.folder_label.setText(
            f"Drop your property manager's monthly reports in <b>{base}</b> — they're read when you open this tab, "
            "like invoices in the Invoice Dump." if base else
            "Set up the company's folder (File → Company Folder & Auto-Save…) or Choose Folder… — then drop your "
            "property manager's monthly reports there.")
        from datetime import datetime

        u = self.pending
        u.setRowCount(len(self.waiting))
        for i, p in enumerate(self.waiting):
            u.setItem(i, 0, QTableWidgetItem(p.name))
            try:
                when = datetime.fromtimestamp(p.stat().st_mtime).strftime("%Y-%m-%d")
            except OSError:
                when = ""
            u.setItem(i, 1, QTableWidgetItem(when))
        t = self.table
        t.setRowCount(len(self.rows))
        for i, r in enumerate(self.rows):
            tx = names.get(r["tx_id"])
            vals = [r["period_end"], r["name"], fmt_money(r["income"]), fmt_money(r["expenses"]),
                    fmt_money(r["distribution"]), f"{tx.date} {fmt_money(tx.amount_cents)}" if tx else "not found yet",
                    r["posted"]]
            for c, v in enumerate(vals):
                it = QTableWidgetItem(v)
                if c in (2, 3, 4):
                    it.setTextAlignment(ALIGN_RIGHT)
                if c == 5:
                    it.setForeground(POSITIVE if tx else MUTED)
                t.setItem(i, c, it)
        t.resizeColumnsToContents()
        t.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.note.setText(f"Posted reports land in this company's books on the period's end date; the manager's "
                          f"deposit is matched in the bank feed and put to “{pmr.CLEARING}”.")

    def review_pending(self, row: int, *, run=None) -> dict | None:
        if 0 <= row < len(self.waiting):
            return self.read_report(str(self.waiting[row]), run=run)
        return None

    def open_folder(self) -> None:
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices

        books = self._books()
        if books is None:
            return
        try:
            base = pmr.folder(books)
        finally:
            books.close()
        if base is None:
            info(self, "Manager Reports", "Choose the folder first (Choose Folder…).")
            return
        base.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(base)))

    def choose_folder(self) -> None:
        books = self._books()
        if books is None:
            return
        try:
            d = QFileDialog.getExistingDirectory(self, "The folder for this company's manager reports",
                                                 str(pmr.folder(books) or Path.home()))
            if d:
                pmr.set_folder(books, d)
        finally:
            books.close()
        self.fill()

    def read_report(self, path: str | None = None, *, run=None) -> dict | None:
        if path is None:
            path, _ = QFileDialog.getOpenFileName(self, "The property manager's report", str(Path.home()),
                                                  "Reports (*.pdf *.xlsx *.xlsm *.csv *.txt);;All files (*)")
            if not path:
                return None
        books = self._books()
        if books is None:
            error(self, "No books", "Link this company to its books first.")
            return None
        try:
            path = str(pmr.bring_in(books, path))            # filed with the others (like the Invoice Dump)
            rep = pmr.read(books, path)
            if rep.error:
                error(self, "Couldn't read the report", rep.error)
                return None
            if pmr.already(books, rep) and not confirm(self, "Already posted",
                                                       "This report is already in the books. Look at it anyway?"):
                return None
            dlg = ReviewDialog(books, rep, self, path)
            ok = run(dlg) if run is not None else dlg.exec()
            res = dlg.result_info if ok else None
        finally:
            books.close()
        self.fill()
        if res and run is None:
            dep = res["deposit"]
            info(self, "Posted", f"Posted to the books ({fmt_money(res['net'])} net). "
                 + (f"The manager's deposit of {fmt_money(dep.amount_cents)} on {dep.date} was matched."
                    if dep else "The manager's deposit wasn't found in the bank feed yet — when it's imported, "
                                f"categorize it to “{pmr.CLEARING}”."))
        return res

    def undo_selected(self, *, ask: bool = True) -> bool:
        r = self.table.currentRow()
        if not (0 <= r < len(self.rows)):
            return False
        row = self.rows[r]
        if ask and not confirm(self, "Undo", f"Take the {row['period_end']} report back out of the books?"):
            return False
        books = self._books()
        if books is None:
            return False
        try:
            pmr.undo(books, row["id"])
        finally:
            books.close()
        self.fill()
        return True
