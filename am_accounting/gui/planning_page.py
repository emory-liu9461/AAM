"""Planning (a section at the top, beside Market Data): the portfolio looked at forward against today's market —
debt and renewals, valuation at the market cap rate, lease expiries and the capital plan (see planning.py)."""

from __future__ import annotations

from datetime import date

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFormLayout, QHBoxLayout,
                               QLabel, QLineEdit, QPushButton, QSpinBox, QTableWidgetItem, QTabWidget, QVBoxLayout,
                               QWidget)

from .. import market_data as md
from .. import planning as pl
from ..money import fmt_money, parse_money
from .common import ALIGN_RIGHT, MUTED, NEGATIVE, POSITIVE, confirm, error


def _item(text: str, right: bool = False, colour=None, tip: str = "") -> QTableWidgetItem:
    it = QTableWidgetItem(text)
    if right:
        it.setTextAlignment(ALIGN_RIGHT)
    if colour is not None:
        it.setForeground(colour)
    if tip:
        it.setToolTip(tip)
    return it


def _fill(t, rows: list[list]) -> None:
    t.setRowCount(len(rows))
    for r, row in enumerate(rows):
        for c, v in enumerate(row):
            t.setItem(r, c, v if isinstance(v, QTableWidgetItem) else _item(str(v), c > 0 and _num(v)))


def _num(v) -> bool:
    s = str(v).strip()
    return bool(s) and (s[0] in "$−-+(" or s[0].isdigit())


def _pct(v: float | None, nd: int = 2) -> str:
    return "—" if v is None else f"{v:.{nd}f}%"


def _months(m: int | None) -> str:
    if m is None:
        return "—"
    if m < 0:
        return f"{-m} mo ago"
    return "this month" if m == 0 else f"{m} mo"


class _Tab(QWidget):
    def __init__(self, cols: list[str], stretch: int = 0):
        super().__init__()
        from .asset_mgmt import _table

        self.lay = QVBoxLayout(self)
        self.head = QLabel()
        self.head.setTextFormat(Qt.TextFormat.RichText)
        self.head.setWordWrap(True)
        self.lay.addWidget(self.head)
        self.table = _table(cols, stretch)
        self.lay.addWidget(self.table, 1)
        self.note = QLabel()
        self.note.setObjectName("hint")
        self.note.setWordWrap(True)
        self.lay.addWidget(self.note)


class DebtTab(_Tab):
    COLS = ["Company", "Lender", "Type", "Balance", "Rate", "Matures", "In", "Payment", "At maturity",
            "Renewal rate", "New payment", "Change a year"]

    def __init__(self, pf):
        super().__init__(self.COLS, 1)
        self.pf = pf
        row = QHBoxLayout()
        row.addWidget(QLabel("Renewal spread over the 5-year GoC yield:"))
        self.spread = QDoubleSpinBox()
        self.spread.setRange(0, 10)
        self.spread.setSingleStep(0.10)
        self.spread.setSuffix(" pts")
        self.spread.setValue(pl.spread(pf))
        self.spread.setToolTip("What lenders charge over the bond yield — about 1.2–2.0 pts for a conventional "
                               "multi-residential mortgage; less for CMHC-insured")
        self.spread.valueChanged.connect(self._spread_changed)
        row.addWidget(self.spread)
        row.addStretch(1)
        self.lay.insertLayout(1, row)
        self.note.setText(f"Loans maturing within {pl.HORIZON_MONTHS} months are flagged. The new payment is on the "
                          "balance the schedule leaves at maturity, over the amortization left, at the renewal rate. "
                          "The 5-year yield is from Market Data.")

    def _spread_changed(self, v: float) -> None:
        pl.set_spread(self.pf, v)
        self.fill()

    def fill(self, today: date | None = None) -> None:
        p = self.plan = pl.debt_plan(self.pf, today)
        rows = []
        for r in p.rows:
            flag = NEGATIVE if r.soon and (r.annual_change or 0) > 0 else None
            ch = r.annual_change
            rows.append([
                _item(r.company), _item(r.lender + (" (no terms entered)" if r.terms_missing else "")), _item(r.kind),
                _item(fmt_money(r.balance), True), _item(_pct(r.rate), True),
                _item(r.maturity or "—", True, flag), _item(_months(r.months_left), True, flag),
                _item(fmt_money(r.payment) + f" {r.freq.lower()}" if r.payment else "—", True),
                _item(fmt_money(r.balance_at_maturity) if r.balance_at_maturity is not None else "—", True),
                _item(_pct(r.renewal_rate), True),
                _item(fmt_money(r.new_payment) if r.new_payment is not None else "—", True),
                _item("—" if ch is None else ("+" if ch > 0 else "") + fmt_money(ch), True,
                      None if ch is None else (NEGATIVE if ch > 0 else POSITIVE))])
        _fill(self.table, rows)
        self.table.resizeColumnsToContents()
        y = "not pulled in yet (Market Data → Update Now)" if p.yield_5y is None else \
            f"{p.yield_5y:.2f}% ({md.period_label(p.yield_period)})"
        self.head.setText(
            f"<b>Total debt {fmt_money(p.total)}</b> at a weighted {_pct(p.weighted_rate)} &nbsp;·&nbsp; "
            f"<b>{fmt_money(p.maturing_soon)}</b> matures within {pl.HORIZON_MONTHS} months &nbsp;·&nbsp; "
            f"5-year GoC yield {y}, renewal rate {_pct(p.renewal_rate)}"
            + (f" &nbsp;·&nbsp; renewing what matures soon changes payments by <b>"
               f"{'+' if p.annual_change_soon > 0 else ''}{fmt_money(p.annual_change_soon)}</b> a year"
               if p.renewal_rate is not None else ""))


class ValuationTab(_Tab):
    def __init__(self, pf, performances):
        super().__init__(["Company", "NOI (12 mo)", "Value on file", "Its cap rate"] +
                         [""] * len(pl.CAP_STEPS) + ["Debt", "Equity at market"], 0)
        self.pf, self.performances = pf, performances
        row = QHBoxLayout()
        row.addWidget(QLabel("Cap rate:"))
        self.cap = QDoubleSpinBox()
        self.cap.setRange(0, 0)
        self.cap.setDecimals(2)
        self.cap.setSingleStep(0.25)
        self.cap.setSuffix("%")
        self.cap.setSpecialValueText("market")
        self.cap.setRange(0, 20)
        self.cap.setToolTip("Leave at “market” for the multi-residential cap rate on Market Data, or try your own")
        self.cap.valueChanged.connect(lambda *_: self.fill())
        row.addWidget(self.cap)
        row.addStretch(1)
        self.lay.insertLayout(1, row)
        self.note.setText("Value = last twelve months' NOI (revenue less operating costs, from the books, at 100%) ÷ "
                          "the cap rate. Equity = value less debt. A guide to sensitivity, not an appraisal.")

    def fill(self) -> None:
        try:
            perfs = self.performances() or []
        except Exception:  # noqa: BLE001
            perfs = []
        p = self.plan = pl.valuation_plan(self.pf, perfs, self.cap.value() or None)
        caps = p.caps
        hdr = ["Company", "NOI (12 mo)", "Value on file", "Its cap rate"] + \
            [("—" if c is None else f"at {c:.2f}%") + (" (market)" if s == 0 else "")
             for c, s in zip(caps, pl.CAP_STEPS)] + ["Debt", "Equity at market"]
        self.table.setHorizontalHeaderLabels(hdr)
        mid = pl.CAP_STEPS.index(0.0)
        rows = []
        for r in p.rows:
            eq = r.equity(mid) if p.market_cap is not None else None
            rows.append([_item(r.company), _item(fmt_money(r.noi), True),
                         _item(fmt_money(r.value_now) if r.value_now else "—", True),
                         _item(_pct(r.implied_cap), True)] +
                        [_item(fmt_money(v) if p.market_cap is not None else "—", True) for v in r.values] +
                        [_item(fmt_money(r.debt), True),
                         _item("—" if eq is None else fmt_money(eq), True, None if eq is None or eq >= 0 else NEGATIVE)])
        if p.rows and p.market_cap is not None:
            rows.append([_item("Total")] + [_item("") for _ in range(3)] +
                        [_item(fmt_money(p.total(i)), True) for i in range(len(pl.CAP_STEPS))] +
                        [_item(fmt_money(sum(r.debt for r in p.rows)), True),
                         _item(fmt_money(p.total_equity(mid)), True)])
        _fill(self.table, rows)
        self.table.resizeColumnsToContents()
        if p.market_cap is None:
            self.head.setText("<b>No market cap rate yet.</b> Enter one on Market Data → Enter Cap Rates…, or type a "
                              "cap rate above.")
        else:
            src = f"the market multi-residential cap rate ({md.period_label(p.cap_period)})" if p.cap_period else \
                "the cap rate you typed"
            lo, hi = pl.CAP_STEPS.index(-0.25), pl.CAP_STEPS.index(0.25)
            self.head.setText(
                f"At {src}, {p.market_cap:.2f}%: <b>{fmt_money(p.total(mid))}</b> of real estate, "
                f"<b>{fmt_money(p.total_equity(mid))}</b> of equity. Every 25 bps the cap rate moves is about "
                f"<b>{fmt_money((p.total(lo) - p.total(hi)) // 2)}</b> of value.")
        if p.left_out:
            self.note.setText(self.note.text().split(" Left out")[0] + " Left out (no NOI from the books): " +
                              ", ".join(p.left_out) + ".")


class LeaseTab(_Tab):
    COLS = ["Company", "Unit", "Tenant", "Type", "Lease ends", "In", "Rent", "Market rent", "Below market",
            "Market from"]

    def __init__(self, pf):
        super().__init__(self.COLS, 2)
        self.pf = pf
        self.note.setText(f"Leases ending within {pl.HORIZON_MONTHS} months, or ended and not month-to-month. "
                          "Market rent is the rent roll's; where a unit has none, Toronto's average asking rent for "
                          "its size (Market Data). In Ontario most residential rents can only rise by the guideline "
                          "while a tenant stays — the gap is what turnover can recover.")

    def fill(self, today: date | None = None) -> None:
        p = self.plan = pl.lease_plan(self.pf, today)
        rows = []
        for x in p.rows:
            late = x.months_left is not None and x.months_left < 0
            rows.append([_item(x.company), _item(x.unit), _item(x.tenant), _item(x.unit_type),
                         _item(x.lease_end, True, NEGATIVE if late else None),
                         _item(_months(x.months_left), True, NEGATIVE if late else None),
                         _item(fmt_money(x.rent), True), _item(fmt_money(x.market) if x.market else "—", True),
                         _item(fmt_money(x.gap) if x.gap else "—", True, POSITIVE if x.gap > 0 else None),
                         _item(x.market_source)])
        _fill(self.table, rows)
        self.table.resizeColumnsToContents()
        qs = " · ".join(f"{q[5:]} {q[:4]}: {n}" for q, n in list(p.by_quarter.items())[:8]) or "none"
        self.head.setText(
            f"<b>{p.occupied}</b> of {p.units} units occupied &nbsp;·&nbsp; <b>{len(p.rows) - len(p.ended)}</b> "
            f"leases end in the next {pl.HORIZON_MONTHS} months, <b>{len(p.ended)}</b> already ended &nbsp;·&nbsp; "
            f"{p.mtm} month-to-month &nbsp;·&nbsp; loss to lease <b>{fmt_money(p.loss_to_lease)}</b> a month "
            f"({fmt_money(p.loss_to_lease * 12)} a year)<br><span style='color:{MUTED.name()}'>Ending by quarter: "
            f"{qs}</span>")


class CapitalItemDialog(QDialog):
    def __init__(self, pf, it: pl.CapitalItem | None = None, parent=None):
        super().__init__(parent)
        self.pf = pf
        self.it = it or pl.CapitalItem(0, "")
        self.setWindowTitle("Capital Plan Item")
        form = QFormLayout(self)
        self.company = QComboBox()
        for h in pf.holdings():
            if h.status == "active":
                self.company.addItem(h.name, h.id)
        if self.it.holding_id:
            self.company.setCurrentIndex(max(self.company.findData(self.it.holding_id), 0))
        form.addRow("Company", self.company)
        self.component = QComboBox()
        self.component.setEditable(True)
        self.component.addItems(list(pl.TYPICAL_LIFE))
        self.component.setCurrentText(self.it.component)
        self.component.currentTextChanged.connect(self._typical)
        form.addRow("Component", self.component)
        self.last = QSpinBox()
        self.last.setRange(1900, 2100)
        self.last.setValue(self.it.last_replaced or date.today().year)
        form.addRow("Last replaced (year)", self.last)
        self.life = QSpinBox()
        self.life.setRange(0, 100)
        self.life.setSuffix(" years")
        self.life.setValue(self.it.life_years)
        form.addRow("Lasts", self.life)
        self.cost = QLineEdit(fmt_money(self.it.cost_cents, parens=False) if self.it.cost_cents else "")
        self.cost.setPlaceholderText("$ cost to replace (today's dollars)")
        form.addRow("Cost", self.cost)
        self.planned = QLineEdit(self.it.planned)
        self.planned.setPlaceholderText("YYYY-MM — leave blank to use last replaced + its life")
        form.addRow("Planned for", self.planned)
        self.note = QLineEdit(self.it.note)
        form.addRow("Note", self.note)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(self.save)
        bb.rejected.connect(self.reject)
        form.addRow(bb)
        if not self.it.id:
            self._typical(self.component.currentText())

    def _typical(self, text: str) -> None:
        if text in pl.TYPICAL_LIFE and not self.it.id:
            self.life.setValue(pl.TYPICAL_LIFE[text])

    def save(self) -> None:
        if self.company.currentData() is None:
            error(self, "Capital Plan", "Add a company to the portfolio first")
            return
        it = self.it
        it.holding_id = self.company.currentData()
        it.component = self.component.currentText()
        it.last_replaced = self.last.value()
        it.life_years = self.life.value()
        it.cost_cents = parse_money(self.cost.text()) or 0
        it.planned = self.planned.text().strip()
        it.note = self.note.text().strip()
        try:
            pl.save_capital_item(self.pf, it)
        except ValueError as e:
            error(self, "Capital Plan", str(e))
            return
        self.accept()


class CapitalTab(_Tab):
    COLS = ["Company", "Component", "Last replaced", "Lasts", "Due", "Cost", "Note"]

    def __init__(self, pf):
        super().__init__(self.COLS, 6)
        from .asset_mgmt import _table

        self.pf = pf
        self.table.cellDoubleClicked.connect(lambda r, _c: self.edit(r))
        bar = QHBoxLayout()
        for text, slot in (("Add…", lambda: self.edit(None)), ("Edit…", lambda: self.edit(self.table.currentRow())),
                           ("Delete", self.delete)):
            b = QPushButton(text)
            b.clicked.connect(lambda *_, s=slot: s())
            bar.addWidget(b)
        bar.addStretch(1)
        self.lay.insertLayout(1, bar)
        self.years = _table(["Company"], 0)
        self.years.setMaximumHeight(200)
        self.lay.insertWidget(3, self.years)
        self.note.setText("Each component's replacement falls in the year it's due (last replaced + how long it lasts, "
                          "or the month you plan). Those due in the next twelve months show on Coming Up and the "
                          "Master Cash Flow. Typical lives are filled in to start from — change them to your "
                          "building's.")

    def fill(self, today: date | None = None) -> None:
        today = today or date.today()
        self.items = pl.capital_items(self.pf)
        rows = []
        for it in self.items:
            over = it.due_year is not None and it.due < f"{today.year:04d}-{today.month:02d}"
            rows.append([_item(it.company), _item(it.component), _item(str(it.last_replaced or "—"), True),
                         _item(f"{it.life_years} yrs" if it.life_years else "—", True),
                         _item((it.due or "—") + (" (overdue)" if over else ""), True, NEGATIVE if over else None),
                         _item(fmt_money(it.cost_cents), True), _item(it.note)])
        _fill(self.table, rows)
        self.table.resizeColumnsToContents()
        ys, by, overdue = pl.capital_by_year(self.pf, today)
        t = self.years
        t.setColumnCount(len(ys) + 1)
        t.setHorizontalHeaderLabels(["Company"] + [str(y) for y in ys])
        rows = [[_item(name)] + [_item(fmt_money(v) if v else "", True) for v in vals] for name, vals in by.items()]
        if by:
            sums = [sum(v[i] for v in by.values()) for i in range(len(ys))]
            rows.append([_item("Total")] + [_item(fmt_money(x) if x else "", True) for x in sums])
        _fill(t, rows)
        t.resizeColumnsToContents()
        total10 = sum(sum(v) for v in by.values())
        self.head.setText(f"<b>{fmt_money(total10)}</b> of replacements due over the next {len(ys)} years"
                          + (f" &nbsp;·&nbsp; <b style='color:{NEGATIVE.name()}'>{fmt_money(overdue)}</b> overdue"
                             if overdue else ""))

    def edit(self, row: int | None) -> None:
        it = None
        if row is not None:
            if row < 0 or row >= len(self.items):
                return
            it = self.items[row]
        if CapitalItemDialog(self.pf, it, self).exec():
            self.fill()

    def delete(self) -> None:
        r = self.table.currentRow()
        if r < 0 or not confirm(self, "Delete", f"Delete {self.items[r].component} ({self.items[r].company})?"):
            return
        pl.delete_capital_item(self.pf, self.items[r].id)
        self.fill()


class PlanningPage(QWidget):
    def __init__(self, pf, performances=None):
        super().__init__()
        self.pf = pf
        lay = QVBoxLayout(self)
        title = QLabel("Planning")
        f = title.font()
        f.setPointSizeF(f.pointSizeF() * 1.4)
        f.setBold(True)
        title.setFont(f)
        lay.addWidget(title)
        self.tabs = QTabWidget()
        self.debt = DebtTab(pf)
        self.valuation = ValuationTab(pf, performances or (lambda: []))
        self.leases = LeaseTab(pf)
        self.capital = CapitalTab(pf)
        self.tabs.addTab(self.debt, "Debt && Renewals")
        self.tabs.addTab(self.valuation, "Valuation")
        self.tabs.addTab(self.leases, "Lease Expiries")
        self.tabs.addTab(self.capital, "Capital Plan")
        lay.addWidget(self.tabs, 1)
        self.refresh()

    def refresh(self) -> None:
        for t in (self.debt, self.valuation, self.leases, self.capital):
            t.fill()
