"""Company Pages → Distributions: the company's cash, the reserve to keep, what's available, distributions planned
(with the cash left after each) and paid (see distributions.py)."""

from __future__ import annotations

from datetime import date

from PySide6.QtCore import QDate, Qt
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QDateEdit, QDialog, QDialogButtonBox, QDoubleSpinBox,
                               QFormLayout, QGroupBox, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QPushButton,
                               QTableWidget, QTableWidgetItem, QVBoxLayout)

from .. import distributions as ds
from .. import portfolio as pfm
from ..money import fmt_money
from .common import ALIGN_RIGHT, MUTED, NEGATIVE, POSITIVE, confirm, error
from .operations_tab import _CompanyPage

VAL_COLS = ["Date", "Company value", "Debt", "Equity value (100%)", "Method", "Note"]
PLAN_COLS = ["Date", "Amount (100%)", "Our share", "Cash before", "Cash after", "Status", "Note"]


def _money(v: float = 0) -> QDoubleSpinBox:
    b = QDoubleSpinBox()
    b.setRange(0, 1e12)
    b.setDecimals(2)
    b.setGroupSeparatorShown(True)
    b.setPrefix("$")
    b.setValue(v)
    return b


class PlanDialog(QDialog):
    def __init__(self, plan: ds.Planned | None = None, parent=None, suggest: int = 0):
        super().__init__(parent)
        self.plan = plan or ds.Planned(date.today().isoformat(), suggest)
        self.setWindowTitle("Planned distribution")
        form = QFormLayout(self)
        self.when = QDateEdit(QDate.fromString(self.plan.date, "yyyy-MM-dd"))
        self.when.setCalendarPopup(True)
        self.when.setDisplayFormat("yyyy-MM-dd")
        form.addRow("Date:", self.when)
        self.amount = _money(self.plan.amount / 100)
        self.amount.setToolTip("The whole distribution (100%) — each owner gets their share from the cap table")
        form.addRow("Amount (100%):", self.amount)
        self.note = QLineEdit(self.plan.note)
        self.note.setPlaceholderText("e.g. Q1 distribution, refinance proceeds …")
        form.addRow("Note:", self.note)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def result_plan(self) -> ds.Planned:
        p = self.plan
        p.date = self.when.date().toString("yyyy-MM-dd")
        p.amount = round(self.amount.value() * 100)
        p.note = self.note.text()
        return p


class DistributionsPage(_CompanyPage):
    def __init__(self, view):
        super().__init__(view)
        from .asset_mgmt import Card

        lay = QVBoxLayout(self)
        cards = QHBoxLayout()
        self.cards = {k: Card(t, small=True) for k, t in (
            ("cash", "Cash on hand"), ("reserve", "Reserve to keep"), ("available", "Available to distribute"),
            ("ncf", "Net cash flow a month"), ("planned", "Planned ahead"))}
        for c in self.cards.values():
            cards.addWidget(c)
        lay.addLayout(cards)
        rbox = QGroupBox("Reserve — what the company keeps before anything is paid out")
        rl = QHBoxLayout(rbox)
        self.reserve_kind = QComboBox()
        self.reserve_kind.addItem("A set amount", "amount")
        self.reserve_kind.addItem("Months of expenses", "months")
        self.reserve_kind.addItem("% of operating costs + financing payments", "pct")
        rl.addWidget(self.reserve_kind)
        self.reserve_amount = _money()
        rl.addWidget(self.reserve_amount)
        self.reserve_months = QDoubleSpinBox()
        self.reserve_months.setRange(0, 60)
        self.reserve_months.setDecimals(1)
        self.reserve_months.setSuffix(" months")
        rl.addWidget(self.reserve_months)
        self.reserve_pct = QDoubleSpinBox()
        self.reserve_pct.setRange(0, 500)
        self.reserve_pct.setDecimals(1)
        self.reserve_pct.setSuffix(" %")
        self.reserve_pct.setToolTip("Keep this % of a year's operating costs and loan payments (interest and "
                                    "principal) as a float")
        rl.addWidget(self.reserve_pct)
        self.reserve_note = QLabel()
        self.reserve_note.setObjectName("hint")
        rl.addWidget(self.reserve_note)
        rl.addStretch(1)
        for w in (self.reserve_amount, self.reserve_months, self.reserve_pct):
            w.editingFinished.connect(self._save_reserve)
        self.reserve_kind.currentIndexChanged.connect(lambda *_: self._save_reserve())
        lay.addWidget(rbox)
        pbox = QGroupBox("Planned and paid distributions")
        pl = QVBoxLayout(pbox)
        head = QHBoxLayout()
        head.addStretch(1)
        for text, slot, tip in (("Suggest Distributions…", self.suggest,
                                 "What could be paid at each quarter-end over the next year without the projected cash "
                                 "going below the reserve"),
                                ("Plan a Distribution…", self.add, "A distribution to pay on a date"),
                                ("Edit…", self.edit, "Change the selected one"),
                                ("Mark Paid", self.toggle_paid,
                                 "Paid: recorded on the holding at our share — in the returns and your personal income "
                                 "(click again to undo)"),
                                ("Remove", self.remove, "Take the selected one off")):
            b = QPushButton(text)
            b.setToolTip(tip)
            if text.startswith("Suggest"):
                b.setObjectName("primary")
            b.clicked.connect(lambda *_, s=slot: s())
            head.addWidget(b)
        pl.addLayout(head)
        self.table = QTableWidget(0, len(PLAN_COLS))
        self.table.setHorizontalHeaderLabels(PLAN_COLS)
        self.table.verticalHeader().hide()
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.horizontalHeader().setSectionResizeMode(len(PLAN_COLS) - 1, QHeaderView.ResizeMode.Stretch)
        self.table.doubleClicked.connect(lambda *_: self.edit())
        pl.addWidget(self.table)
        self.split = QLabel()
        self.split.setObjectName("hint")
        self.split.setWordWrap(True)
        pl.addWidget(self.split)
        self.table.itemSelectionChanged.connect(self._show_split)
        lay.addWidget(pbox, 1)
        hbox = QGroupBox("Paid out — the last 12 months, from the company's books (Dividends Paid / Distributions)")
        hl = QVBoxLayout(hbox)
        self.history = QTableWidget(1, 0)
        self.history.verticalHeader().hide()
        self.history.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.history.setMaximumHeight(80)
        hl.addWidget(self.history)
        lay.addWidget(hbox)
        # the company's value: entered here (the Dashboard only shows it)
        vbox = QGroupBox("Valuation — what the company is worth (the Dashboard's Value comes from here)")
        vl = QVBoxLayout(vbox)
        vh = QHBoxLayout()
        self.value_line = QLabel()
        self.value_line.setTextFormat(Qt.TextFormat.RichText)
        self.value_line.setWordWrap(True)
        vh.addWidget(self.value_line, 1)
        for text, slot, tip in (("Add Valuation…", self.add_valuation, "An appraisal, broker opinion or estimate"),
                                ("Delete Valuation", self.delete_valuation, "Remove the selected valuation")):
            b = QPushButton(text)
            b.setToolTip(tip)
            b.clicked.connect(lambda *_, s_=slot: s_())
            vh.addWidget(b)
        vl.addLayout(vh)
        self.valuations = QTableWidget(0, len(VAL_COLS))
        self.valuations.setHorizontalHeaderLabels(VAL_COLS)
        self.valuations.verticalHeader().hide()
        self.valuations.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.valuations.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.valuations.horizontalHeader().setSectionResizeMode(len(VAL_COLS) - 1, QHeaderView.ResizeMode.Stretch)
        self.valuations.setMaximumHeight(150)
        vl.addWidget(self.valuations)
        lay.addWidget(vbox)
        self.note = QLabel()
        self.note.setObjectName("hint")
        self.note.setWordWrap(True)
        lay.addWidget(self.note)
        self.pos: ds.Position | None = None

    # ---- filling ----
    def fill(self) -> None:
        p = self.perf()
        if p is None:
            self.note.setText("No company picked.")
            return
        h = p.holding
        r = ds.reserve(self.pf, h.id)
        boxes = (self.reserve_kind, self.reserve_amount, self.reserve_months, self.reserve_pct)
        for w in boxes:
            w.blockSignals(True)
        # the kind saved — or, with no amount yet, the one just picked (so picking it sticks while you type)
        kind = "pct" if r.pct else "months" if r.months else "amount" if r.amount else self.reserve_kind.currentData()
        self.reserve_kind.setCurrentIndex(max(0, self.reserve_kind.findData(kind)))
        self.reserve_amount.setValue(r.amount / 100)
        self.reserve_months.setValue(r.months)
        self.reserve_pct.setValue(r.pct)
        for w in boxes:
            w.blockSignals(False)
        self._reserve_fields()
        pos = self.pos = ds.position(self.pf, p)
        self.cards["cash"].set(fmt_money(pos.cash) if pos.has_books else "—",
                               "from its books" if pos.has_books else "link its books")
        self.cards["reserve"].set(fmt_money(pos.reserve), pos.reserve_basis)
        self.reserve_note.setText(f"of {fmt_money(pos.operating_costs + pos.debt_service)} a year (operating costs "
                                  f"{fmt_money(pos.operating_costs)} + financing {fmt_money(pos.debt_service)})"
                                  if r.pct else "")
        self.cards["available"].set(fmt_money(pos.available), "cash − reserve",
                                    POSITIVE if pos.available > 0 else None)
        self.cards["ncf"].set(fmt_money(pos.monthly_ncf), pos.ncf_basis or "no books or projections",
                              NEGATIVE if pos.monthly_ncf < 0 else None)
        self.cards["planned"].set(fmt_money(pos.planned_ahead),
                                  f"{sum(1 for x in pos.rows if not x.plan.paid)} planned")
        t = self.table
        t.setRowCount(len(pos.rows))
        for i, row in enumerate(pos.rows):
            pl = row.plan
            vals = [pl.date, fmt_money(pl.amount), fmt_money(row.ours),
                    "" if pl.paid else fmt_money(row.cash_before), "" if pl.paid else fmt_money(row.cash_after),
                    "Paid" if pl.paid else ("Planned" if row.ok else "Planned — below the reserve"), pl.note]
            for c, v in enumerate(vals):
                it = QTableWidgetItem(v)
                if c in (1, 2, 3, 4):
                    it.setTextAlignment(ALIGN_RIGHT)
                if pl.paid:
                    it.setForeground(MUTED)
                elif not row.ok and c in (4, 5):
                    it.setForeground(NEGATIVE)
                t.setItem(i, c, it)
        t.resizeColumnsToContents()
        t.horizontalHeader().setSectionResizeMode(len(PLAN_COLS) - 1, QHeaderView.ResizeMode.Stretch)
        hist = self.history
        months = sorted(pos.paid_by_month)
        hist.setColumnCount(max(len(months), 1))
        hist.setHorizontalHeaderLabels([date.fromisoformat(m + "-01").strftime("%b %Y") for m in months] or [""])
        for c, m in enumerate(months):
            it = QTableWidgetItem(fmt_money(pos.paid_by_month[m]))
            it.setTextAlignment(ALIGN_RIGHT)
            hist.setItem(0, c, it)
        if not months:
            hist.setItem(0, 0, QTableWidgetItem("Nothing paid out in the last 12 months"))
        hist.resizeColumnsToContents()
        self.note.setText(f"{h.name}: cash before / after = cash now + its net cash flow a month until then − the "
                          "distributions planned up to it. Mark one paid and it's recorded on the holding at our "
                          f"share ({h.ownership_pct:g}%) — in the portfolio's returns and your personal income.")
        self._show_split()
        self._fill_valuations(p)

    def _fill_valuations(self, p) -> None:
        h = p.holding
        vals = self.pf.valuations(h.id)
        t = self.valuations
        t.setRowCount(len(vals))
        self._vals = list(reversed(vals))                 # newest first
        for r, v in enumerate(self._vals):
            cv, debt, eq, _from_loans = pfm.valuation_figures(self.pf, h, v)
            vals_ = [v.date, fmt_money(cv) if cv is not None else "—", fmt_money(debt) if debt else "—",
                     fmt_money(eq), v.method, v.note]
            for c, x in enumerate(vals_):
                it = QTableWidgetItem(x)
                if c in (1, 2, 3):
                    it.setTextAlignment(ALIGN_RIGHT)
                t.setItem(r, c, it)
        t.resizeColumnsToContents()
        t.horizontalHeader().setSectionResizeMode(len(VAL_COLS) - 1, QHeaderView.ResizeMode.Stretch)
        cv = fmt_money(p.company_value) if p.company_value is not None else "no value yet"
        self.value_line.setText(
            f"Value <b>{cv}</b> · debt <b>{fmt_money(p.debt)}</b> (Financing & Cap Table) · equity "
            f"<b>{fmt_money(p.value_100) if p.value_100 is not None else '—'}</b> · our NAV ({h.ownership_pct:g}%) "
            f"<b>{fmt_money(p.nav)}</b>" + (f" — {p.value_method}, {p.value_date}" if p.value_date else ""))

    def add_valuation(self, *, run=None) -> bool:
        from .asset_mgmt import ValuationDialog

        p = self.perf()
        if p is None:
            return False
        dlg = ValuationDialog(self.pf, p.holding, self)
        if not (run(dlg) if run is not None else dlg.exec()):
            return False
        self.view.refresh() if hasattr(self.view, "refresh") else self.fill()
        return True

    def delete_valuation(self, *, ask: bool = True) -> bool:
        r = self.valuations.currentRow()
        vals = getattr(self, "_vals", [])
        if not (0 <= r < len(vals)):
            return False
        v = vals[r]
        if ask and not confirm(self, "Delete valuation", f"Delete the {v.date} valuation?"):
            return False
        self.pf.delete_valuation(v.id)
        self.view.refresh() if hasattr(self.view, "refresh") else self.fill()
        return True

    def _reserve_fields(self) -> None:
        kind = self.reserve_kind.currentData()
        self.reserve_months.setVisible(kind == "months")
        self.reserve_amount.setVisible(kind == "amount")
        self.reserve_pct.setVisible(kind == "pct")
        self.reserve_note.setVisible(kind == "pct")

    def _save_reserve(self) -> None:
        p = self.perf()
        if p is None:
            return
        kind = self.reserve_kind.currentData()
        ds.set_reserve(self.pf, p.holding.id, ds.Reserve(
            round(self.reserve_amount.value() * 100) if kind == "amount" else 0,
            self.reserve_months.value() if kind == "months" else 0.0,
            self.reserve_pct.value() if kind == "pct" else 0.0))
        self.fill()

    def _selected(self) -> ds.Planned | None:
        r = self.table.currentRow()
        if not self.pos or not (0 <= r < len(self.pos.rows)) or not self.table.selectionModel().hasSelection():
            return None
        return self.pos.rows[r].plan

    def _show_split(self) -> None:
        pl = self._selected()
        p = self.perf()
        if pl is None or p is None:
            self.split.setText("Select a distribution to see each owner's part (from the cap table).")
            return
        parts = ds.owners_split(self.pf, p.holding, pl.amount)
        self.split.setText(f"{fmt_money(pl.amount)} on {pl.date}: " +
                           " · ".join(f"{n} {fmt_money(v)}" for n, v in parts))

    # ---- actions ----
    def suggest(self, *, run=None) -> int:
        """Suggested distributions (each quarter-end, the next year) — tick the ones to plan."""
        from PySide6.QtCore import Qt as _Qt
        from PySide6.QtWidgets import QListWidget, QListWidgetItem

        p = self.perf()
        if p is None:
            return 0
        sug = ds.suggest(self.pf, p)
        dlg = QDialog(self)
        dlg.setWindowTitle(f"Suggested distributions — {p.holding.name}")
        dlg.resize(560, 320)
        v = QVBoxLayout(dlg)
        pos = self.pos
        head = QLabel(f"Keeping the reserve of <b>{fmt_money(pos.reserve)}</b> ({pos.reserve_basis}) at every "
                      f"month-end; cash flow {fmt_money(pos.monthly_ncf)} a month ({pos.ncf_basis or 'none'}) and the "
                      "distributions already planned.")
        head.setWordWrap(True)
        v.addWidget(head)
        lst = QListWidget()
        for x in sug:
            it = QListWidgetItem(f"{x.date}   {fmt_money(x.amount)}  (our share {fmt_money(x.ours)})   — cash after "
                                 f"{fmt_money(x.cash_after)}")
            it.setFlags(it.flags() | _Qt.ItemFlag.ItemIsUserCheckable)
            it.setCheckState(_Qt.CheckState.Checked)
            lst.addItem(it)
        if not sug:
            lst.addItem("Nothing to suggest — the projected cash doesn't get above the reserve in the next year.")
        v.addWidget(lst, 1)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        bb.button(QDialogButtonBox.StandardButton.Ok).setText("Add Ticked to the Plan")
        bb.accepted.connect(dlg.accept)
        bb.rejected.connect(dlg.reject)
        v.addWidget(bb)
        dlg.list, dlg.suggestions = lst, sug
        if not sug or not (run(dlg) if run is not None else dlg.exec()):
            return 0
        n = 0
        for i, x in enumerate(sug):
            if lst.item(i).checkState() == _Qt.CheckState.Checked:
                ds.save_plan(self.pf, p.holding.id, ds.Planned(x.date, x.amount, "Suggested"))
                n += 1
        self.fill()
        return n

    def add(self, *, run=None) -> bool:
        p = self.perf()
        if p is None:
            return False
        dlg = PlanDialog(None, self, suggest=self.pos.available if self.pos else 0)
        if not (run(dlg) if run is not None else dlg.exec()):
            return False
        try:
            ds.save_plan(self.pf, p.holding.id, dlg.result_plan())
        except ValueError as e:
            error(self, "Couldn't save", str(e))
            return False
        self.fill()
        return True

    def edit(self, *, run=None) -> bool:
        pl, p = self._selected(), self.perf()
        if pl is None or p is None:
            return False
        dlg = PlanDialog(pl, self)
        if not (run(dlg) if run is not None else dlg.exec()):
            return False
        pl = dlg.result_plan()
        try:
            if pl.paid:                          # a paid one changed: its recorded distribution follows
                ds.mark_paid(self.pf, p.holding, pl, False)
                ds.mark_paid(self.pf, p.holding, pl, True)
            else:
                ds.save_plan(self.pf, p.holding.id, pl)
        except ValueError as e:
            error(self, "Couldn't save", str(e))
            return False
        self.fill()
        return True

    def toggle_paid(self) -> None:
        pl, p = self._selected(), self.perf()
        if pl is None or p is None:
            return
        ds.mark_paid(self.pf, p.holding, pl, not pl.paid)
        self.fill()

    def remove(self, *, ask: bool = True) -> None:
        pl = self._selected()
        if pl is None or (ask and not confirm(self, "Remove", f"Remove the {fmt_money(pl.amount)} distribution on "
                                                             f"{pl.date}?")):
            return
        ds.delete_plan(self.pf, pl.id)
        self.fill()
