"""Personal Finance → Budget → Expenses: every expense line by line — from your statements, receipts and what you
typed on the Budget — with its receipt (📎), and the receipts that haven't found their transaction yet."""

from __future__ import annotations

from datetime import date
from pathlib import Path

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QDialog, QFileDialog, QGroupBox, QHBoxLayout, QHeaderView,
                               QLabel, QLineEdit, QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from .. import personal_finance as pfi
from .. import personal_receipts as prc
from .. import personal_statements as pst
from ..money import fmt_money
from .common import ALIGN_RIGHT, MUTED, NEGATIVE, error, info

MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
          "November", "December"]
COLS = ["Date", "Description", "Category", "Amount", "From", "Receipt"]
NOT_SORTED = "— not sorted —"


def _clear(t: QTableWidget) -> None:
    """Empty a table, its dropdowns too (hidden at once — they're only deleted later)."""
    for r in range(t.rowCount()):
        for c in range(t.columnCount()):
            w = t.cellWidget(r, c)
            if w is not None:
                w.hide()
    t.setRowCount(0)


class ExpensesView(QWidget):
    """``year()`` gives the year shown (the Budget's); ``on_change()`` is called when a category changes."""

    def __init__(self, pf, year, parent=None, on_change=None):
        super().__init__(parent)
        self.pf, self.year, self.on_change = pf, year, on_change
        lay = QVBoxLayout(self)
        bar = QHBoxLayout()
        bar.addWidget(QLabel("Month:"))
        self.month = QComboBox()
        self.month.addItem("All months", 0)
        for i, m in enumerate(MONTHS, 1):
            self.month.addItem(m, i)
        self.month.setCurrentIndex(date.today().month)
        bar.addWidget(self.month)
        bar.addWidget(QLabel("Category:"))
        self.category = QComboBox()
        bar.addWidget(self.category)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search store or description …")
        self.search.setClearButtonEnabled(True)
        bar.addWidget(self.search, 1)
        for w in (self.month, self.category):
            w.currentIndexChanged.connect(lambda *_: self.fill())
        self.search.textChanged.connect(lambda *_: self.fill())
        for text, slot, tip in (("Read Statements && Receipts", self.read_now,
                                 "Read new statements (Bank Accounts' folder) and receipts (the Receipts folder)"),
                                ("Receipts Folder…", self.choose_folder, "Where you put your receipts (PDF or photos)"),
                                ("Open Receipts Folder", self.open_folder, "")):
            b = QPushButton(text)
            if tip:
                b.setToolTip(tip)
            if text.startswith("Read"):
                b.setObjectName("primary")
            b.clicked.connect(lambda *_, s=slot: s())
            bar.addWidget(b)
        lay.addLayout(bar)
        self.summary = QLabel()
        lay.addWidget(self.summary)
        self.table = QTableWidget(0, len(COLS))
        self.table.setHorizontalHeaderLabels(COLS)
        self.table.verticalHeader().hide()
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.table.doubleClicked.connect(lambda i: self.open_receipt(i.row()))
        self.table.setMinimumHeight(260)
        lay.addWidget(self.table, 1)
        box = QGroupBox("Receipts not matched yet — cash, or a card whose statement isn't in yet")
        bl = QVBoxLayout(box)
        rb = QHBoxLayout()
        self.folder_label = QLabel()
        self.folder_label.setObjectName("hint")
        rb.addWidget(self.folder_label, 1)
        for text, slot in (("Add as Expense", self.add_as_expense), ("Open", self.open_unmatched)):
            b = QPushButton(text)
            b.clicked.connect(lambda *_, s=slot: s())
            rb.addWidget(b)
        bl.addLayout(rb)
        self.unmatched = QTableWidget(0, 4)
        self.unmatched.setHorizontalHeaderLabels(["Date", "Store", "Total", "File"])
        self.unmatched.verticalHeader().hide()
        self.unmatched.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.unmatched.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.unmatched.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        self.unmatched.setMaximumHeight(160)
        bl.addWidget(self.unmatched)
        lay.addWidget(box)
        self.rows: list[dict] = []
        self.loose: list[prc.Receipt] = []
        self._categories()
        self.fill()

    def _categories(self) -> None:
        want = self.category.currentData()
        self.category.blockSignals(True)
        self.category.clear()
        self.category.addItem("All expenses", None)
        self.category.addItem(NOT_SORTED, "")
        for ln in pfi.budget_lines(self.pf, self.year()):
            if ln.group == pfi.EXPENSE:
                self.category.addItem(ln.category, ln.category)
        self.category.setCurrentIndex(max(0, self.category.findData(want)))
        self.category.blockSignals(False)

    # ---- the lines ----
    def lines(self) -> list[dict]:
        """Every expense in the year: statements and receipts (money out, not transfers), and what was typed on the
        Budget (a line per category and month)."""
        yr = self.year()
        expense = {ln.category for ln in pfi.budget_lines(self.pf, yr) if ln.group == pfi.EXPENSE}
        receipts = prc.by_transaction(self.pf)
        out = []
        for x in pst.transactions(self.pf, yr):
            if not x.approved:               # waiting on To Review: an actual once approved
                continue
            if x.amount >= 0 or x.category == pst.TRANSFER or (x.category and x.category not in expense):
                continue
            r = receipts.get(x.id)
            out.append({"date": x.date, "desc": x.description, "category": x.category, "amount": -x.amount,
                        "from": "Receipt" if x.source.startswith("receipt:") else x.source, "receipt": r,
                        "tx": x.id})
        for cat, months in pfi.actuals(self.pf, yr).items():
            if cat not in expense:
                continue
            for m, v in months.items():
                if v:
                    out.append({"date": f"{yr}-{m:02d}", "desc": "Entered on the Budget", "category": cat,
                                "amount": v, "from": "Typed", "receipt": None, "tx": None})
        return sorted(out, key=lambda d: d["date"], reverse=True)

    def fill(self) -> None:
        self._categories()
        m, cat, q = self.month.currentData(), self.category.currentData(), self.search.text().lower().strip()
        rows = self.lines()
        if m:
            rows = [d for d in rows if int(d["date"][5:7]) == m]
        if cat is not None:
            rows = [d for d in rows if d["category"] == cat]
        if q:
            rows = [d for d in rows if q in d["desc"].lower() or (d["receipt"] and q in d["receipt"].store.lower())]
        self.rows = rows
        t = self.table
        _clear(t)
        t.setRowCount(len(rows))
        cats = [""] + pst.categories(self.pf, self.year())
        for r, d in enumerate(rows):
            t.setItem(r, 0, QTableWidgetItem(d["date"]))
            t.setItem(r, 1, QTableWidgetItem(d["desc"]))
            if d["tx"] is not None:
                box = QComboBox()
                for c in cats:
                    box.addItem(c or NOT_SORTED, c)
                box.setCurrentIndex(max(0, box.findData(d["category"])))
                box.activated.connect(lambda _i, tid=d["tx"], b=box: self.sort(tid, b.currentData()))
                t.setCellWidget(r, 2, box)
            else:
                t.removeCellWidget(r, 2)
                t.setItem(r, 2, QTableWidgetItem(d["category"]))
            amt = QTableWidgetItem(fmt_money(d["amount"]))
            amt.setTextAlignment(ALIGN_RIGHT)
            t.setItem(r, 3, amt)
            src = QTableWidgetItem(d["from"])
            src.setForeground(MUTED)
            t.setItem(r, 4, src)
            rec = d["receipt"]
            ri = QTableWidgetItem(f"📎 {rec.store or Path(rec.name).name}" if rec else "")
            if rec:
                ri.setToolTip(f"{rec.name} — double-click to open")
            t.setItem(r, 5, ri)
        t.resizeColumnToContents(0)
        t.setColumnWidth(2, 220)
        t.setColumnWidth(3, 120)
        t.setColumnWidth(4, 160)
        t.setColumnWidth(5, 200)
        total = sum(d["amount"] for d in rows)
        with_r = sum(1 for d in rows if d["receipt"])
        period = MONTHS[m - 1] if m else "the year"
        waiting = pst.review_count(self.pf, self.year())
        self.summary.setText(f"<b>{len(rows)} expense(s) in {period} {self.year()} · {fmt_money(total)}</b> · "
                             f"{with_r} with a receipt"
                             + (f" · <span style='color:#b3261e'>{waiting} waiting on To Review</span> (counted once "
                                "approved)" if waiting else ""))
        base = prc.folder(self.pf)
        self.folder_label.setText(f"Receipts folder: {base}" if base else
                                  "Receipts folder: not chosen yet — Receipts Folder… (or set your personal folder)")
        self.loose = prc.receipts(self.pf, unmatched_only=True)
        u = self.unmatched
        u.setRowCount(len(self.loose))
        for r, x in enumerate(self.loose):
            vals = [x.date or "—", x.store or "—", fmt_money(x.total) if x.total else "—", x.name]
            for c, v in enumerate(vals):
                it = QTableWidgetItem(v)
                if c == 2:
                    it.setTextAlignment(ALIGN_RIGHT)
                u.setItem(r, c, it)
        u.resizeColumnsToContents()
        u.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)

    # ---- actions ----
    def sort(self, tx_id: int, category: str) -> None:
        pst.set_category(self.pf, tx_id, category)
        self.fill()
        if self.on_change:
            self.on_change()

    def read_now(self) -> tuple:
        res = pst.scan(self.pf)
        rec = prc.scan(self.pf)
        late = prc.rematch(self.pf)
        self.fill()
        if self.on_change:
            self.on_change()
        bits = [f"{res.added} new transaction(s) from {res.files} statement(s)" if res.files else "No new statements",
                f"{rec.read} receipt(s) read, {rec.matched + late} matched"]
        errs = res.errors + rec.errors
        if errs:
            bits.append(f"{len(errs)} couldn't be read")
        self.summary.setToolTip("\n".join(errs))
        self.summary.setText(self.summary.text() + " · " + " · ".join(bits))
        return res, rec

    def choose_folder(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "Your receipts folder", str(prc.folder(self.pf) or Path.home()))
        if d:
            prc.set_folder(self.pf, d)
            self.read_now()

    def open_folder(self) -> None:
        base = prc.folder(self.pf)
        if base is None:
            info(self, "Receipts", "Choose your receipts folder first (Receipts Folder…).")
            return
        base.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(base)))

    def open_receipt(self, row: int) -> None:
        if 0 <= row < len(self.rows) and self.rows[row]["receipt"]:
            p = prc.path_of(self.pf, self.rows[row]["receipt"])
            if p:
                QDesktopServices.openUrl(QUrl.fromLocalFile(str(p)))

    def _loose_selected(self) -> prc.Receipt | None:
        r = self.unmatched.currentRow()
        return self.loose[r] if 0 <= r < len(self.loose) and self.unmatched.selectionModel().hasSelection() else None

    def add_as_expense(self) -> int | None:
        x = self._loose_selected()
        if x is None:
            return None
        try:
            tx = prc.add_as_expense(self.pf, x.id)
        except ValueError as e:
            error(self, "Couldn't add it", f"{e}. Open the receipt to check its date and total.")
            return None
        self.fill()
        if self.on_change:
            self.on_change()
        return tx

    def open_unmatched(self) -> None:
        x = self._loose_selected()
        p = prc.path_of(self.pf, x) if x else None
        if p:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(p)))


REVIEW_COLS = ["Date", "Description", "Amount", "Category", "Why", "Receipt"]


class ReviewView(QWidget):
    """Everything read from statements and receipts that isn't approved yet: the ones not recognized (choose their
    budget item) and the ones only suggested (check and approve) — as the accounting side's To Categorize."""

    def __init__(self, pf, year, parent=None, on_change=None):
        super().__init__(parent)
        self.pf, self.year, self.on_change = pf, year, on_change
        lay = QVBoxLayout(self)
        bar = QHBoxLayout()
        self.which = QComboBox()
        self.which.addItem("Everything to review", "all")
        self.which.addItem("Not recognized — choose a budget item", "unsorted")
        self.which.addItem("Suggested — check and approve", "suggested")
        self.which.currentIndexChanged.connect(lambda *_: self.fill())
        bar.addWidget(self.which)
        self.all_years = QComboBox()
        self.all_years.addItem("This year", False)
        self.all_years.addItem("All years", True)
        self.all_years.currentIndexChanged.connect(lambda *_: self.fill())
        bar.addWidget(self.all_years)
        bar.addStretch(1)
        for text, slot, tip in (("Approve Selected", self.approve_selected,
                                 "Approve the suggested budget items of the lines selected"),
                                ("Approve All Suggested", self.approve_all,
                                 "Approve every suggested line shown (the ones not recognized stay for you to choose)")):
            b = QPushButton(text)
            b.setToolTip(tip)
            if text == "Approve Selected":
                b.setObjectName("primary")
            b.clicked.connect(lambda *_, s=slot: s())
            bar.addWidget(b)
        lay.addLayout(bar)
        self.summary = QLabel()
        self.summary.setWordWrap(True)
        lay.addWidget(self.summary)
        self.table = QTableWidget(0, len(REVIEW_COLS))
        self.table.setHorizontalHeaderLabels(REVIEW_COLS)
        self.table.verticalHeader().hide()
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        lay.addWidget(self.table, 1)
        hint = QLabel("Choosing a budget item approves the line — and every other line from the same store follows, "
                      "now and next time. A line moves to the Budget's actuals (and Expenses — line by line) once it's "
                      "approved; until then it waits here.")
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        lay.addWidget(hint)
        self.txs: list[pst.Tx] = []
        self.fill()

    def fill(self) -> None:
        which = self.which.currentData()
        year = None if self.all_years.currentData() else self.year()
        txs = pst.transactions(self.pf, year, to_review=True)
        if which == "unsorted":
            txs = [x for x in txs if not x.category]
        elif which == "suggested":
            txs = [x for x in txs if x.category]
        self.txs = txs
        receipts = prc.by_transaction(self.pf)
        cats = [""] + pst.categories(self.pf, self.year())
        t = self.table
        _clear(t)
        t.setRowCount(len(txs))
        for r, x in enumerate(txs):
            t.setItem(r, 0, QTableWidgetItem(x.date))
            t.setItem(r, 1, QTableWidgetItem(x.description))
            amt = QTableWidgetItem(fmt_money(x.amount))
            amt.setTextAlignment(ALIGN_RIGHT)
            t.setItem(r, 2, amt)
            box = QComboBox()
            for c in list(dict.fromkeys(cats + ([x.category] if x.category else []))):
                box.addItem(c or "— choose a budget item —", c)
            box.setCurrentIndex(max(0, box.findData(x.category)))
            box.activated.connect(lambda _i, tid=x.id, b=box: self.choose(tid, b.currentData()))
            t.setCellWidget(r, 3, box)
            why = QTableWidgetItem(x.why if x.category else "Not recognized")
            why.setForeground(MUTED if x.category else NEGATIVE)
            t.setItem(r, 4, why)
            rec = receipts.get(x.id)
            t.setItem(r, 5, QTableWidgetItem(f"📎 {rec.store or Path(rec.name).name}" if rec else ""))
        t.resizeColumnToContents(0)
        t.setColumnWidth(2, 110)
        t.setColumnWidth(3, 240)
        t.setColumnWidth(4, 130)
        t.setColumnWidth(5, 160)
        n_un = sum(1 for x in txs if not x.category)
        self.summary.setText(f"<b>{len(txs)} to review</b> — {n_un} not recognized (choose a budget item), "
                             f"{len(txs) - n_un} suggested (check and approve)" if txs else
                             "<b>Nothing to review</b> — every line is categorized and approved.")

    def _changed(self) -> None:
        self.fill()
        if self.on_change:
            self.on_change()

    def choose(self, tx_id: int, category: str) -> None:
        pst.set_category(self.pf, tx_id, category)
        self._changed()

    def approve_selected(self) -> int:
        rows = {i.row() for i in self.table.selectionModel().selectedRows()}
        n = pst.approve(self.pf, [self.txs[r].id for r in rows if 0 <= r < len(self.txs)])
        self._changed()
        return n

    def approve_all(self) -> int:
        n = pst.approve(self.pf, [x.id for x in self.txs if x.category])
        self._changed()
        return n


class ManualEntryDialog(QDialog):
    """Date, amount, store / company, budget item and (if you have one) the receipt."""

    def __init__(self, pf, year: int, parent=None):
        super().__init__(parent)
        from PySide6.QtCore import QDate
        from PySide6.QtWidgets import QDateEdit, QDialogButtonBox, QDoubleSpinBox, QFormLayout

        self.pf = pf
        self.setWindowTitle("Manual Entry")
        self.resize(520, 0)
        form = QFormLayout(self)
        self.when = QDateEdit(QDate.currentDate())
        self.when.setCalendarPopup(True)
        self.when.setDisplayFormat("yyyy-MM-dd")
        form.addRow("Date:", self.when)
        self.amount = QDoubleSpinBox()
        self.amount.setRange(0, 1e9)
        self.amount.setDecimals(2)
        self.amount.setPrefix("$")
        self.amount.setGroupSeparatorShown(True)
        form.addRow("Amount:", self.amount)
        self.store = QLineEdit()
        self.store.setPlaceholderText("e.g. Farmers Market, Joe's Plumbing")
        form.addRow("Store / company:", self.store)
        self.category = QComboBox()
        lines = pfi.budget_lines(pf, year)
        for ln in lines:
            if ln.group == pfi.EXPENSE:
                self.category.addItem(ln.category, ln.category)
        self.category.insertSeparator(self.category.count())
        for ln in lines:
            if ln.group == pfi.INCOME and ln.category != pfi.BUSINESS:
                self.category.addItem(f"{ln.category} (money in)", ln.category)
        self.store.editingFinished.connect(self._suggest)
        form.addRow("Budget item:", self.category)
        row = QHBoxLayout()
        self.receipt = QLineEdit()
        self.receipt.setPlaceholderText("Optional — a PDF or photo of the receipt")
        row.addWidget(self.receipt, 1)
        pick = QPushButton("Choose…")
        pick.clicked.connect(self._choose)
        row.addWidget(pick)
        form.addRow("Receipt:", row)
        note = QLabel("Saved as an actual at once (it's yours). A receipt is copied into your Receipts folder and "
                      "attached.")
        note.setObjectName("hint")
        note.setWordWrap(True)
        form.addRow(note)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.save)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)
        self.tx_id: int | None = None

    def _suggest(self) -> None:
        cat = pst.guess(self.pf, self.store.text(), -1)
        if cat:
            i = self.category.findData(cat)
            if i >= 0:
                self.category.setCurrentIndex(i)

    def _choose(self) -> None:
        f, _ = QFileDialog.getOpenFileName(self, "The receipt", str(Path.home()),
                                           "Receipts (*.pdf *.jpg *.jpeg *.png *.heic);;All files (*)")
        if f:
            self.receipt.setText(f)

    def save(self) -> bool:
        try:
            self.tx_id = prc.add_manual(self.pf, self.when.date().toString("yyyy-MM-dd"),
                                        round(self.amount.value() * 100), self.store.text(),
                                        self.category.currentData() or "", self.receipt.text().strip() or None)
        except (ValueError, OSError) as e:
            error(self, "Couldn't save", str(e))
            return False
        self.accept()
        return True
