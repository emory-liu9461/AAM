"""Portfolio → Master Cash Flow: the next twelve months of the businesses and your own money together (see
master_cash_flow.py)."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QDialog, QHBoxLayout, QHeaderView, QLabel, QPushButton,
                               QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from .. import master_cash_flow as mcf
from ..money import fmt_money
from .common import ALIGN_RIGHT, MUTED, NEGATIVE, POSITIVE, confirm, error


class MasterCashFlowPage(QWidget):
    def __init__(self, pf, performances=None, parent=None, today=None):
        super().__init__(parent)
        self.pf = pf
        self.today = today                                     # None: the real today
        self.performances = performances or (lambda: None)     # () -> the portfolio's performances (or None)
        from PySide6.QtWidgets import QTabWidget

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.views = QTabWidget()
        self.views.setDocumentMode(True)
        outer.addWidget(self.views)
        month = QWidget()
        lay = QVBoxLayout(month)
        from PySide6.QtWidgets import QComboBox, QHBoxLayout

        bar = QHBoxLayout()
        bar.addWidget(QLabel("Past months:"))
        self.past = QComboBox()
        for n in (0, 3, 6, 12):
            self.past.addItem("None" if not n else f"{n} months", n)
        self.past.setCurrentIndex(2)
        self.past.setToolTip("Show how the months before this one actually went (and this month so far)")
        self.past.currentIndexChanged.connect(lambda *_: self.fill())
        bar.addWidget(self.past)
        bar.addSpacing(16)
        from PySide6.QtWidgets import QCheckBox

        self.potential = QCheckBox("Count conditional deals once closed")
        self.potential.setChecked(True)
        self.potential.setToolTip("Each pipeline deal's own cash flow (after debt service) from the month after it "
                                  "closes. Firm deals (conditions waived) always count; this adds the ones still "
                                  "conditional — what the totals would look like if they close")
        self.potential.toggled.connect(lambda *_: self.fill())
        bar.addWidget(self.potential)
        bar.addStretch(1)
        lay.addLayout(bar)
        # the headline figures, large, in a bar like the Portfolio Summary's
        from .asset_mgmt import Card

        cards = QHBoxLayout()
        self.cards = {k: Card(t) for k, t in (("now", "Cash now"), ("net", "Net cash flow — next 12 months"),
                                              ("end", "Cash in 12 months"), ("low", "Lowest cash"),
                                              ("past", "Past months — net"))}
        for c in self.cards.values():
            cards.addWidget(c)
        lay.addLayout(cards)
        self.head = QLabel()                    # (the same in words, for reading out / copying)
        self.head.setTextFormat(Qt.TextFormat.RichText)
        self.head.setWordWrap(True)
        self.head.hide()
        lay.addWidget(self.head)
        self.table = QTableWidget()
        self.table.verticalHeader().hide()
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        lay.addWidget(self.table, 1)
        from .frozen import freeze_first_column

        freeze_first_column(self.table)
        hint = QLabel("Past months (shaded) are actual: each business's bank accounts (from its books, at our share), "
                      "deposits and costs paid on deals, and your approved statements and entries. Coming months — "
                      "Businesses: each one's projections for the year ÷ 12 (else its last 12 months' net cash flow), "
                      "at our share. Personal: your budget (Personal Finance → Budget), without Business income — the "
                      "distributions to you only move cash from the businesses to you, so they're shown below as a "
                      "memo, not counted twice. Cash starts from the businesses' books (at our share) and your bank "
                      "accounts.")
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        lay.addWidget(hint)
        self.data: mcf.MasterCashFlow | None = None
        self.views.addTab(month, "Month by Month")
        self.coming = ComingUpView(pf, on_change=self.fill)
        self.views.addTab(self.coming, "Coming Up")
        self.views.currentChanged.connect(lambda *_: self.coming.fill() if self.views.currentWidget()
                                          is self.coming else None)

    def fill(self) -> None:
        d = self.data = mcf.build(self.pf, self.performances(), past=self.past.currentData() or 0,
                                  with_potential=self.potential.isChecked(), today=self.today)
        k = d.n_actual
        heads = [lab + ("\n(to date)" if i == k - 1 else "\n(actual)" if i < k else "") for i, lab in enumerate(d.labels)]
        cols = ["", *heads] + (["Past (actual)"] if k else []) + ["Next 12 months"]
        t = self.table
        shade = t.palette().alternateBase().color().darker(104)
        t.clear()
        t.setColumnCount(len(cols))
        t.setHorizontalHeaderLabels(cols)
        rows: list[tuple] = [("head", "BUSINESSES (our share)")]
        rows += [("line", f"    {b.name}", b.by_month, b.basis) for b in d.businesses]
        rows += [("total", "Cash flow from businesses", d.business_total, "")]
        if d.planned:
            rows += [("head", "ITEMS YOU ADDED (Coming Up)")]
            rows += [("deal", f"    {x.name} ({x.stage})", x.by_month, x.note) for x in d.planned]
            rows += [("total", "Items you added", d.planned_total, "")]
        if d.deals:
            rows += [("head", "DEAL PIPELINE (deposits and cash to close)")]
            rows += [("deal", f"    {x.name} ({x.stage})", x.by_month, x.note) for x in d.deals]
            rows += [("total", "Cash for deals", d.deal_total, "")]
        if d.potential:
            counted = "firm ones always counted; the others " + ("counted too" if d.with_potential else
                                                                 "not — tick Count deals once closed")
            rows += [("head", f"DEALS ONCE CLOSED ({counted})")]
            rows += [("deal" if d.with_potential or x.firm else "memo",
                      f"    {x.name} — cash flow once closed" + (" (firm)" if x.firm else ""), x.by_month, x.note)
                     for x in d.potential]
            rows += [("total", "Cash flow from deals once closed (counted)", d.potential_total, "")]
        rows += [("head", "PERSONAL (actual, then your budget)" if k else "PERSONAL (your budget)"),
                 ("line", "    Income (not from your businesses)", d.personal_income, ""),
                 ("line", "    Spending", [-x for x in d.personal_spend], ""),
                 ("total", "Personal cash flow", d.personal_net, ""),
                 ("head", "EVERYTHING"),
                 ("in", "Cash coming in", d.cash_in, ""),
                 ("out", "Cash going out", d.cash_out, ""),
                 ("total", "Net cash flow", d.net, ""),
                 ("cash", "Cash at the end of the month", d.cash_end, ""),
                 ("memo", "Memo: distributions to you (budgeted; already in the businesses' cash)", d.distributions,
                  "")]
        t.setRowCount(len(rows))
        for r, row in enumerate(rows):
            kind, label = row[0], row[1]
            it = QTableWidgetItem(label)
            f = it.font()
            f.setBold(kind in ("head", "total", "cash"))
            it.setFont(f)
            if kind in ("head", "memo"):
                it.setForeground(MUTED)
            if len(row) > 3 and row[3]:
                it.setToolTip(row[3] if kind in ("deal", "memo") else f"From its {row[3]}")
            t.setItem(r, 0, it)
            if kind == "head":
                continue
            vals = row[2]
            totals = [] if not k else [None if kind == "cash" else sum(vals[:k])]
            totals.append(None if kind == "cash" else sum(vals[k:]))
            for c, v in enumerate([*vals, *totals]):
                cell = QTableWidgetItem("" if v is None else fmt_money(v))
                cell.setTextAlignment(ALIGN_RIGHT)
                cf = cell.font()
                cf.setBold(kind in ("total", "cash"))
                cell.setFont(cf)
                if v is not None and v < 0:
                    cell.setForeground(NEGATIVE)
                elif kind == "in" and v:
                    cell.setForeground(POSITIVE)
                elif kind == "memo":
                    cell.setForeground(MUTED)
                if c < k or (k and c == len(vals)):     # actual months (and their total): shaded
                    cell.setBackground(shade)
                t.setItem(r, 1 + c, cell)
        t.resizeColumnsToContents()
        t.setColumnWidth(0, max(t.columnWidth(0), 300))
        # a box around this month (the "to date" column; with no past months shown, there's none)
        from .personal_finance_page import _BoxColumn

        box = t.itemDelegate()
        if not isinstance(box, _BoxColumn):
            box = _BoxColumn(t, -1)
            t.setItemDelegate(box)
        box.column = k if k else -1
        if k:
            t.setColumnWidth(k, t.columnWidth(k) + 14)      # room for the box
        t.viewport().update()
        ahead = d.cash_end[k:]
        low = min(ahead) if ahead else 0
        when = d.labels[k + ahead.index(low)] if ahead else ""
        past = (f" · the past {k - 1} months and this one: net <b>{fmt_money(sum(d.net[:k]))}</b>" if k else "")
        net12, end = sum(d.net[k:]), d.cash_end[-1] if d.cash_end else 0
        self.cards["now"].set(fmt_money(d.cash_start), f"businesses {fmt_money(d.cash_start_business)} · personal "
                                                       f"{fmt_money(d.cash_start_personal)}")
        self.cards["net"].set(fmt_money(net12), f"in {fmt_money(sum(d.cash_in[k:]))} · out "
                                                f"{fmt_money(-sum(d.cash_out[k:]))}",
                              NEGATIVE if net12 < 0 else POSITIVE)
        self.cards["end"].set(fmt_money(end), d.labels[-1] if d.labels else "", NEGATIVE if end < 0 else None)
        self.cards["low"].set(fmt_money(low), when, NEGATIVE if low < 0 else None)
        self.cards["past"].set(fmt_money(sum(d.net[:k])) if k else "—",
                               f"the past {k - 1} months and this one" if k else "Past months: None",
                               (NEGATIVE if sum(d.net[:k]) < 0 else None) if k else None)
        self.head.setText(
            f"<b>Next 12 months</b> — cash now <b>{fmt_money(d.cash_start)}</b> (businesses "
            f"{fmt_money(d.cash_start_business)}, personal {fmt_money(d.cash_start_personal)}) · net cash flow "
            f"<b>{fmt_money(sum(d.net[k:]))}</b> · cash in 12 months <b>{fmt_money(d.cash_end[-1] if d.cash_end else 0)}"
            f"</b> · lowest <b>{fmt_money(low)}</b> ({when})" + past)


class AddItemDialog(QDialog):
    """An item coming up: what it is, the company, the amount (in or out) and the date."""

    def __init__(self, pf, parent=None):
        super().__init__(parent)
        from PySide6.QtCore import QDate
        from PySide6.QtWidgets import QDateEdit, QDialogButtonBox, QDoubleSpinBox, QFormLayout, QLineEdit

        self.setWindowTitle("Add an item coming up")
        self.resize(460, 0)
        form = QFormLayout(self)
        self.item = QLineEdit()
        self.item.setPlaceholderText("e.g. Construction draw, Short-term note repaid, Property tax instalment")
        form.addRow("Item:", self.item)
        self.company = QComboBox()
        self.company.setEditable(True)
        self.company.addItems([h.name for h in pf.holdings()] + ["Personal"])
        form.addRow("Company:", self.company)
        self.direction = QComboBox()
        self.direction.addItem("Money out", -1)
        self.direction.addItem("Money in", 1)
        form.addRow("", self.direction)
        self.amount = QDoubleSpinBox()
        self.amount.setRange(0, 1e11)
        self.amount.setDecimals(2)
        self.amount.setPrefix("$")
        self.amount.setGroupSeparatorShown(True)
        form.addRow("Amount:", self.amount)
        self.when = QDateEdit(QDate.currentDate().addDays(30))
        self.when.setCalendarPopup(True)
        self.when.setDisplayFormat("yyyy-MM-dd")
        form.addRow("Date:", self.when)
        self.note = QLineEdit()
        form.addRow("Note:", self.note)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        form.addRow(bb)

    def result_item(self):
        from .. import coming_up as cu

        return cu.Item(self.when.date().toString("yyyy-MM-dd"), self.item.text(), self.company.currentText(),
                       round(self.amount.value() * 100) * self.direction.currentData(), "Added", self.note.text())


ITEM_COLS = ["Date", "Item", "Company", "Amount", "From", "Note"]


class ComingUpView(QWidget):
    """Every item of money in or out coming up — item, company, amount and date — soonest first."""

    def __init__(self, pf, parent=None, on_change=None):
        super().__init__(parent)
        self.pf, self.on_change = pf, on_change
        lay = QVBoxLayout(self)
        bar = QHBoxLayout()
        bar.addWidget(QLabel("Show the next:"))
        self.months = QComboBox()
        for n in (1, 3, 6, 12):
            self.months.addItem(f"{n} month{'s' if n > 1 else ''}", n)
        self.months.setCurrentIndex(1)
        self.months.currentIndexChanged.connect(lambda *_: self.fill())
        bar.addWidget(self.months)
        self.company = QComboBox()
        self.company.currentIndexChanged.connect(lambda *_: self.fill(keep=True))
        bar.addWidget(QLabel("Company:"))
        bar.addWidget(self.company)
        bar.addStretch(1)
        for text, slot, tip in (("Add Item…", self.add_item, "Something coming up that isn't recorded anywhere "
                                                             "else — a construction draw, a note to repay …"),
                                ("Remove Item", self.remove_item, "Remove an item you added")):
            b = QPushButton(text)
            b.setToolTip(tip)
            if text.startswith("Add"):
                b.setObjectName("primary")
            b.clicked.connect(lambda *_, f=slot: f())
            bar.addWidget(b)
        lay.addLayout(bar)
        self.summary = QLabel()
        self.summary.setTextFormat(Qt.TextFormat.RichText)
        lay.addWidget(self.summary)
        self.table = QTableWidget(0, len(ITEM_COLS))
        self.table.setHorizontalHeaderLabels(ITEM_COLS)
        self.table.verticalHeader().hide()
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.horizontalHeader().setSectionResizeMode(5, QHeaderView.ResizeMode.Stretch)
        lay.addWidget(self.table, 1)
        hint = QLabel("From the deal pipeline (deposits, cash to close), loans (payments; a loan coming due), "
                      "planned distributions, open bills and invoices in each company's books, and the items you add "
                      "(which count on Month by Month too). Money out in red; each company at 100%.")
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        lay.addWidget(hint)
        self.rows: list = []
        self.all: list = []

    def fill(self, keep: bool = False) -> None:
        from .. import coming_up as cu

        if not keep:
            self.all = cu.coming_up(self.pf, months=self.months.currentData())
            want = self.company.currentData()
            self.company.blockSignals(True)
            self.company.clear()
            self.company.addItem("All", None)
            for c in sorted({x.company for x in self.all if x.company}):
                self.company.addItem(c, c)
            self.company.setCurrentIndex(max(0, self.company.findData(want)))
            self.company.blockSignals(False)
        c = self.company.currentData()
        rows = self.rows = [x for x in self.all if c is None or x.company == c]
        t = self.table
        t.setRowCount(len(rows))
        for r, x in enumerate(rows):
            vals = [x.date, x.item, x.company or "—", fmt_money(x.amount), x.source, x.note]
            for col, v in enumerate(vals):
                it = QTableWidgetItem(v)
                if col == 3:
                    it.setTextAlignment(ALIGN_RIGHT)
                    it.setForeground(NEGATIVE if x.amount < 0 else POSITIVE)
                if col in (4, 5):
                    it.setForeground(MUTED)
                t.setItem(r, col, it)
        t.resizeColumnsToContents()
        t.horizontalHeader().setSectionResizeMode(5, QHeaderView.ResizeMode.Stretch)
        out = -sum(x.amount for x in rows if x.amount < 0)
        inn = sum(x.amount for x in rows if x.amount > 0)
        self.summary.setText(f"<b>{len(rows)} item(s)</b> in the next {self.months.currentText()} · out "
                             f"<b>{fmt_money(out)}</b> · in <b>{fmt_money(inn)}</b> · net <b>{fmt_money(inn - out)}</b>")

    def add_item(self, *, run=None) -> bool:
        from .. import coming_up as cu

        dlg = AddItemDialog(self.pf, self)
        if not (run(dlg) if run is not None else dlg.exec()):
            return False
        try:
            cu.add(self.pf, dlg.result_item())
        except ValueError as e:
            error(self, "Couldn't add it", str(e))
            return False
        self.fill()
        if self.on_change:
            self.on_change()
        return True

    def remove_item(self, *, ask: bool = True) -> bool:
        from .. import coming_up as cu

        r = self.table.currentRow()
        if not (0 <= r < len(self.rows)) or self.rows[r].id is None:
            return False                                 # only the items you added
        x = self.rows[r]
        if ask and not confirm(self, "Remove", f"Remove “{x.item}” on {x.date}?"):
            return False
        cu.remove(self.pf, x.id)
        self.fill()
        if self.on_change:
            self.on_change()
        return True
