"""Month-End Close and Recurring Entries windows (Bookkeeping menu)."""

from __future__ import annotations

from datetime import date

from PySide6.QtCore import QDate, Qt
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDateEdit, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout,
                               QLabel, QLineEdit, QPushButton, QSpinBox, QTableWidgetItem, QVBoxLayout)

from .. import month_close as mc
from .. import recurring as rc
from ..money import fmt_money, parse_money
from .common import ALIGN_RIGHT, MUTED, NEGATIVE, POSITIVE, account_label, confirm, error, fill_account_combo, info


def _month_label(m: str) -> str:
    return date(int(m[:4]), int(m[5:7]), 1).strftime("%B %Y")


class MonthCloseDialog(QDialog):
    """Each month's checklist, and closing (locking) it."""

    def __init__(self, books, parent=None, today: date | None = None):
        super().__init__(parent)
        from .asset_mgmt import _table

        self.books, self.today = books, today or date.today()
        self.setWindowTitle(f"Month-End Close – {books.company_name}")
        self.resize(820, 560)
        lay = QVBoxLayout(self)
        row = QHBoxLayout()
        row.addWidget(QLabel("Month:"))
        self.month = QComboBox()
        for m in mc.months(books, self.today):
            self.month.addItem(_month_label(m), m)
        if self.month.count() > 1 and self.today.day < 20:      # early in a month: last month is the one to close
            self.month.setCurrentIndex(1)
        self.month.currentIndexChanged.connect(lambda *_: self.fill())
        row.addWidget(self.month)
        row.addSpacing(16)
        self.lock = QLabel()
        row.addWidget(self.lock, 1)
        lay.addLayout(row)
        self.table = _table(["", "Step", "Status", "By"], 1)
        self.table.cellClicked.connect(self._clicked)
        lay.addWidget(self.table, 1)
        hint = QLabel("The first four are checked from the books. Tick the rest when they're done. Closing a month "
                      "locks it: nothing dated in it can be added, changed or deleted until it's reopened.")
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        lay.addWidget(hint)
        bb = QHBoxLayout()
        self.close_btn = QPushButton("Close the Month")
        self.close_btn.setObjectName("primary")
        self.close_btn.clicked.connect(lambda *_: self.close_month())
        self.reopen_btn = QPushButton("Reopen")
        self.reopen_btn.clicked.connect(lambda *_: self.reopen())
        bb.addWidget(self.close_btn)
        bb.addWidget(self.reopen_btn)
        bb.addStretch(1)
        done = QPushButton("Done")
        done.clicked.connect(self.accept)
        bb.addWidget(done)
        lay.addLayout(bb)
        self.fill()

    def fill(self) -> None:
        m = self.month.currentData()
        if not m:
            return
        self.checks = mc.checklist(self.books, m)
        t = self.table
        t.setRowCount(len(self.checks))
        for r, c in enumerate(self.checks):
            mark = QTableWidgetItem("✔" if c.ok else ("✖" if c.auto else "☐"))
            mark.setForeground(POSITIVE if c.ok else (NEGATIVE if c.auto else MUTED))
            mark.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            t.setItem(r, 0, mark)
            t.setItem(r, 1, QTableWidgetItem(c.item + ("" if c.auto else "  (click to tick)")))
            t.setItem(r, 2, QTableWidgetItem(c.detail if c.auto else ("Done" if c.ok else "Not done")))
            t.setItem(r, 3, QTableWidgetItem(f"{c.done_by} {c.done_at.replace('T', ' ')}".strip()
                                             if c.ok and not c.auto else ("checked by the app" if c.auto else "")))
        t.resizeColumnToContents(0)
        lk = mc.lock_date(self.books)
        closed = mc.is_locked(self.books, mc.month_end(m))
        self.lock.setText(("<b>Closed.</b> " if closed else "") +
                          (f"The books are locked up to {lk:%b %d, %Y}." if lk else "No month is closed yet."))
        self.close_btn.setEnabled(not closed)
        self.reopen_btn.setEnabled(closed)

    def _clicked(self, row: int, _col: int) -> None:
        c = self.checks[row]
        if c.auto:
            return
        mc.tick(self.books, self.month.currentData(), c.item, not c.ok)
        self.fill()

    def close_month(self) -> None:
        m = self.month.currentData()
        left = [c.item for c in self.checks if not c.ok]
        if left and not confirm(self, "Close the Month", "Not done yet:\n\n• " + "\n• ".join(left) +
                                f"\n\nClose {_month_label(m)} anyway?"):
            return
        try:
            mc.close_month(self.books, m, force=True)
        except ValueError as e:
            error(self, "Close the Month", str(e))
            return
        self.fill()

    def reopen(self) -> None:
        m = self.month.currentData()
        if not confirm(self, "Reopen", f"Reopen {_month_label(m)}? Every month after it is reopened too."):
            return
        mc.reopen(self.books, m)
        self.fill()


class RecurringEditor(QDialog):
    def __init__(self, books, rec: rc.Recurring | None = None, parent=None):
        super().__init__(parent)
        from .asset_mgmt import _table

        self.books = books
        self.rec = rec or rc.Recurring("", start=date.today().replace(day=1).isoformat())
        self.setWindowTitle("Recurring Entry")
        self.resize(640, 460)
        lay = QVBoxLayout(self)
        form = QFormLayout()
        self.name = QLineEdit(self.rec.name)
        self.name.setPlaceholderText("e.g. Depreciation – building")
        form.addRow("Name", self.name)
        self.freq = QComboBox()
        for k, v in rc.FREQUENCIES.items():
            self.freq.addItem(v, k)
        self.freq.setCurrentIndex(self.freq.findData(self.rec.freq))
        form.addRow("How often", self.freq)
        self.day = QSpinBox()
        self.day.setRange(1, 31)
        self.day.setValue(self.rec.day)
        self.day.setToolTip("31 = the last day of each month")
        form.addRow("Day of the month", self.day)
        self.start = QDateEdit(QDate.fromString(self.rec.start, "yyyy-MM-dd"))
        self.start.setCalendarPopup(True)
        self.start.setDisplayFormat("yyyy-MM-dd")
        form.addRow("Starts", self.start)
        er = QHBoxLayout()
        self.has_end = QCheckBox("Ends")
        self.end = QDateEdit(QDate.fromString(self.rec.end_date, "yyyy-MM-dd") if self.rec.end_date
                             else QDate.currentDate().addYears(1))
        self.end.setCalendarPopup(True)
        self.end.setDisplayFormat("yyyy-MM-dd")
        self.has_end.setChecked(bool(self.rec.end_date))
        er.addWidget(self.has_end)
        er.addWidget(self.end, 1)
        form.addRow("", er)
        self.active = QCheckBox("Active")
        self.active.setChecked(self.rec.active)
        form.addRow("", self.active)
        lay.addLayout(form)
        self.lines = _table(["Account", "Debit", "Credit"], 0)
        self.lines.setEditTriggers(self.lines.EditTrigger.AllEditTriggers)
        lay.addWidget(self.lines, 1)
        add = QPushButton("Add Line")
        add.clicked.connect(lambda *_: self._add_line())
        lay.addWidget(add, 0, Qt.AlignmentFlag.AlignLeft)
        for a, d, c in self.rec.lines or [(None, 0, 0), (None, 0, 0)]:
            self._add_line(a, d, c)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(self.save)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def _add_line(self, acct=None, debit=0, credit=0) -> None:
        r = self.lines.rowCount()
        self.lines.insertRow(r)
        combo = QComboBox()
        fill_account_combo(combo, self.books, include_none="— account —")
        if acct is not None:
            combo.setCurrentIndex(max(combo.findData(acct), 0))
        self.lines.setCellWidget(r, 0, combo)
        for c, v in ((1, debit), (2, credit)):
            it = QTableWidgetItem(fmt_money(v, parens=False, symbol="") if v else "")
            it.setTextAlignment(ALIGN_RIGHT)
            self.lines.setItem(r, c, it)

    def save(self) -> None:
        lines = []
        for r in range(self.lines.rowCount()):
            acct = self.lines.cellWidget(r, 0).currentData()
            d = parse_money((self.lines.item(r, 1) or QTableWidgetItem("")).text()) or 0
            c = parse_money((self.lines.item(r, 2) or QTableWidgetItem("")).text()) or 0
            if acct is not None and (d or c):
                lines.append((acct, d, c))
        self.rec.name = self.name.text()
        self.rec.lines = lines
        self.rec.freq = self.freq.currentData()
        self.rec.day = self.day.value()
        self.rec.start = self.start.date().toString("yyyy-MM-dd")
        self.rec.end_date = self.end.date().toString("yyyy-MM-dd") if self.has_end.isChecked() else ""
        self.rec.active = self.active.isChecked()
        try:
            rc.save(self.books, self.rec)
        except ValueError as e:
            error(self, "Recurring Entry", str(e))
            return
        self.accept()


class RecurringDialog(QDialog):
    """The recurring entries, what's due, and posting them."""

    def __init__(self, books, parent=None, today: date | None = None):
        super().__init__(parent)
        from .asset_mgmt import _table

        self.books, self.today = books, today or date.today()
        self.setWindowTitle(f"Recurring Entries – {books.company_name}")
        self.resize(900, 520)
        lay = QVBoxLayout(self)
        self.due_label = QLabel()
        self.due_label.setTextFormat(Qt.TextFormat.RichText)
        lay.addWidget(self.due_label)
        self.table = _table(["Name", "How often", "Amount", "Accounts", "Next date", "Status"], 3)
        self.table.cellDoubleClicked.connect(lambda r, _c: self.edit(r))
        lay.addWidget(self.table, 1)
        bb = QHBoxLayout()
        for text, slot in (("New…", lambda: self.edit(None)), ("Edit…", lambda: self.edit(self.table.currentRow())),
                           ("Delete", self.delete)):
            b = QPushButton(text)
            b.clicked.connect(lambda *_, s=slot: s())
            bb.addWidget(b)
        bb.addStretch(1)
        self.post_btn = QPushButton("Post What's Due")
        self.post_btn.setObjectName("primary")
        self.post_btn.clicked.connect(lambda *_: self.post())
        bb.addWidget(self.post_btn)
        done = QPushButton("Done")
        done.clicked.connect(self.accept)
        bb.addWidget(done)
        lay.addLayout(bb)
        self.fill()

    def fill(self) -> None:
        self.recs = rc.all_entries(self.books)
        due = rc.due(self.books, self.today)
        t = self.table
        t.setRowCount(len(self.recs))
        for r, x in enumerate(self.recs):
            nd = rc.next_date(self.books, x, self.today)
            accts = ", ".join(account_label(self.books, a) for a, _d, _c in x.lines[:3])
            vals = [x.name, rc.FREQUENCIES[x.freq], fmt_money(x.amount), accts,
                    nd.isoformat() if nd else "ended", "Active" if x.active else "Paused"]
            for c, v in enumerate(vals):
                it = QTableWidgetItem(v)
                if c == 2:
                    it.setTextAlignment(ALIGN_RIGHT)
                t.setItem(r, c, it)
        self.post_btn.setEnabled(bool(due))
        self.due_label.setText(f"<b>{len(due)} posting{'s' if len(due) != 1 else ''} due</b> up to "
                               f"{self.today:%b %d, %Y}." if due else "Nothing due — everything is posted.")

    def edit(self, row: int | None) -> None:
        rec = None if row is None or row < 0 or row >= len(self.recs) else self.recs[row]
        if row is not None and rec is None:
            return
        if RecurringEditor(self.books, rec, self).exec():
            self.fill()

    def delete(self) -> None:
        r = self.table.currentRow()
        if r < 0 or not confirm(self, "Delete", f"Delete “{self.recs[r].name}”? Entries already posted stay."):
            return
        rc.delete(self.books, self.recs[r].id)
        self.fill()

    def post(self) -> None:
        try:
            n = rc.post_due(self.books, self.today)
        except Exception as e:  # noqa: BLE001
            error(self, "Post What's Due", str(e))
            self.fill()
            return
        info(self, "Post What's Due", f"{n} entr{'ies' if n != 1 else 'y'} posted.")
        self.fill()
