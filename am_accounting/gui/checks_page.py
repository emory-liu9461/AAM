"""Company Pages → Checks: where the company's numbers aren't linked — to the accounting first, then between the
tabs — each with what to do and a Go button to the place to do it (see link_check.py)."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QHBoxLayout, QHeaderView, QLabel, QPushButton,
                               QTableWidget, QTableWidgetItem, QVBoxLayout)

from .. import link_check as lc
from .common import MUTED, NEGATIVE, POSITIVE
from .operations_tab import _CompanyPage

COLS = ["", "Area", "Company", "What the check found", "What to do", ""]


class ChecksPage(_CompanyPage):
    def __init__(self, view):
        super().__init__(view)
        lay = QVBoxLayout(self)
        bar = QHBoxLayout()
        self.scope = QComboBox()
        self.scope.addItem("This company", "one")
        self.scope.addItem("All companies", "all")
        self.scope.currentIndexChanged.connect(lambda *_: self.fill())
        bar.addWidget(self.scope)
        self.show_ok = QCheckBox("Show what's linked too")
        self.show_ok.toggled.connect(lambda *_: self.fill())
        bar.addWidget(self.show_ok)
        bar.addStretch(1)
        again = QPushButton("Check Again")
        again.clicked.connect(lambda *_: self.fill())
        bar.addWidget(again)
        lay.addLayout(bar)
        self.summary = QLabel()
        self.summary.setTextFormat(Qt.TextFormat.RichText)
        self.summary.setWordWrap(True)
        lay.addWidget(self.summary)
        self.table = QTableWidget(0, len(COLS))
        self.table.setHorizontalHeaderLabels(COLS)
        self.table.verticalHeader().hide()
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setWordWrap(True)
        self.table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        lay.addWidget(self.table, 1)
        hint = QLabel("Every number on the Dashboard and the company's pages should come from — or agree with — its "
                      "books first, then with the other tabs. Go takes you to the place to fix it.")
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        lay.addWidget(hint)
        self.findings: list[lc.Finding] = []

    def fill(self) -> None:
        perfs = self.view.summary.performances if self.view.summary else []
        if self.scope.currentData() == "all":
            found = lc.check_all(self.pf, perfs)
        else:
            p = self.perf()
            found = lc.check(self.pf, p) if p is not None else []
        self.findings = found
        rows = [f for f in found if self.show_ok.isChecked() or not f.ok]
        many = self.scope.currentData() == "all"
        self.table.setColumnHidden(2, not many)
        t = self.table
        for r in range(t.rowCount()):
            w = t.cellWidget(r, 5)
            if w is not None:
                w.hide()
        t.setRowCount(0)
        self.rows: list = []
        for level, title in ((lc.ACCOUNTING, "LINKS TO THE ACCOUNTING (most important)"),
                             (lc.TABS, "LINKS BETWEEN TABS")):
            group = [f for f in rows if f.level == level]
            if not group:
                continue
            r = t.rowCount()
            t.insertRow(r)
            head = QTableWidgetItem(title)
            f_ = head.font()
            f_.setBold(True)
            head.setFont(f_)
            head.setForeground(MUTED)
            t.setItem(r, 1, head)
            t.setSpan(r, 1, 1, 4)
            self.rows.append(None)
            for f in group:
                r = t.rowCount()
                t.insertRow(r)
                mark = QTableWidgetItem("✓" if f.ok else "⚠")
                mark.setForeground(POSITIVE if f.ok else NEGATIVE)
                t.setItem(r, 0, mark)
                for c, v in ((1, f.area), (2, f.company), (3, f.what), (4, f.fix)):
                    it = QTableWidgetItem(v)
                    if f.ok and c != 1:
                        it.setForeground(MUTED)
                    t.setItem(r, c, it)
                if f.go and not f.ok:
                    b = QPushButton("Go")
                    b.setToolTip("Open the place to fix it")
                    b.clicked.connect(lambda *_, x=f: self.go(x))
                    t.setCellWidget(r, 5, b)
                self.rows.append(f)
        t.resizeColumnToContents(0)
        t.setColumnWidth(1, 150)
        t.setColumnWidth(2, 200)
        t.setColumnWidth(5, 60)
        t.resizeRowsToContents()
        acc = sum(1 for f in found if not f.ok and f.level == lc.ACCOUNTING)
        tabs = sum(1 for f in found if not f.ok and f.level == lc.TABS)
        self.summary.setText(
            f"<b style='color:#1e7d32'>✓ Everything is linked.</b>" if not (acc or tabs) else
            f"<b>{acc}</b> to fix in the links to the accounting · <b>{tabs}</b> between tabs"
            + (f" — across {len({f.company for f in found if not f.ok})} compan"
               f"{'y' if len({f.company for f in found if not f.ok}) == 1 else 'ies'}" if many else ""))

    def go(self, f: lc.Finding) -> None:
        go_to = getattr(self.view, "go_to", None)
        if go_to is not None:
            go_to(f.go, f.holding_id)
