"""Personal Finance → Taxes, Goals and Bills & Renewals (see personal_planning.py)."""

from __future__ import annotations

from datetime import date

from PySide6.QtCore import QDate, Qt
from PySide6.QtWidgets import (QComboBox, QDateEdit, QDialog, QDialogButtonBox, QDoubleSpinBox, QFormLayout,
                               QGridLayout, QGroupBox, QHBoxLayout, QLabel, QLineEdit, QProgressBar, QPushButton,
                               QScrollArea, QSpinBox, QTableWidgetItem, QVBoxLayout, QWidget)

from .. import personal_planning as pp
from ..money import fmt_money, parse_money
from .common import ALIGN_RIGHT, MUTED, NEGATIVE, POSITIVE, confirm, error


def _d(v: float) -> str:
    """Dollars, rounded."""
    return f"−${-v:,.0f}" if v < 0 else f"${v:,.0f}"


def _money_box(maximum: float = 100_000_000) -> QDoubleSpinBox:
    b = QDoubleSpinBox()
    b.setRange(0, maximum)
    b.setDecimals(0)
    b.setPrefix("$")
    b.setGroupSeparatorShown(True)
    b.setSingleStep(1000)
    return b


def _item(text: str, right: bool = False, colour=None) -> QTableWidgetItem:
    it = QTableWidgetItem(text)
    if right:
        it.setTextAlignment(ALIGN_RIGHT)
    if colour is not None:
        it.setForeground(colour)
    return it


# ---- taxes ----

class TaxTab(QScrollArea):
    def __init__(self, pf, today: date | None = None):
        super().__init__()
        self.pf, self.today = pf, today or date.today()
        self.setWidgetResizable(True)
        self.setFrameShape(QScrollArea.Shape.NoFrame)
        inner = QWidget()
        lay = QVBoxLayout(inner)
        warn = QLabel(f"An estimate for an Ontario resident at {pp.RATES['year']} rates — not a return, and not every "
                      "credit is counted. Check anything you act on with your accountant.")
        warn.setObjectName("hint")
        warn.setWordWrap(True)
        lay.addWidget(warn)

        # this year
        g1 = QGroupBox("This year's estimate")
        f1 = QGridLayout(g1)
        self.year = QSpinBox()
        self.year.setRange(2015, 2100)
        self.year.setValue(self.today.year)
        self.year.valueChanged.connect(lambda *_: self._load_income())
        self.emp, self.other, self.div, self.rrsp_ded = _money_box(), _money_box(), _money_box(), _money_box()
        for r, (label, w) in enumerate((("Year", self.year), ("Salary and bonus", self.emp),
                                        ("Fees, consulting, other", self.other),
                                        ("Dividends (non-eligible)", self.div), ("RRSP deduction", self.rrsp_ded))):
            f1.addWidget(QLabel(label), r, 0)
            f1.addWidget(w, r, 1)
            if w is not self.year:
                w.valueChanged.connect(lambda *_: self.fill_estimate())
        from_btn = QPushButton("Fill from Income from Businesses")
        from_btn.clicked.connect(lambda *_: self._load_income())
        f1.addWidget(from_btn, 5, 1)
        self.est = QLabel()
        self.est.setTextFormat(Qt.TextFormat.RichText)
        self.est.setAlignment(Qt.AlignmentFlag.AlignTop)
        f1.addWidget(self.est, 0, 2, 6, 1)
        f1.setColumnStretch(2, 1)
        lay.addWidget(g1)

        # salary or dividend
        g2 = QGroupBox("Salary or dividend")
        f2 = QGridLayout(g2)
        self.profit = _money_box()
        self.profit.setValue(150_000)
        self.profit.setToolTip("The company's profit before tax that you'd pay out to yourself")
        self.profit.valueChanged.connect(lambda *_: self.fill_compare())
        f2.addWidget(QLabel("Company profit to pay out"), 0, 0)
        f2.addWidget(self.profit, 0, 1)
        self.compare = QLabel()
        self.compare.setTextFormat(Qt.TextFormat.RichText)
        self.compare.setWordWrap(True)
        f2.addWidget(self.compare, 1, 0, 1, 3)
        f2.setColumnStretch(2, 1)
        lay.addWidget(g2)

        # room
        g3 = QGroupBox("RRSP and TFSA room")
        f3 = QGridLayout(g3)
        r = pp.room_inputs(pf)
        self.carry, self.earned, self.pa, self.rrsp_in = _money_box(), _money_box(), _money_box(), _money_box()
        self.carry.setValue(r.rrsp_carryforward)
        self.earned.setValue(r.earned_income_last_year)
        self.pa.setValue(r.pension_adjustment)
        self.rrsp_in.setValue(r.rrsp_contributed)
        self.birth = QSpinBox()
        self.birth.setRange(0, 2100)
        self.birth.setSpecialValueText("—")
        self.birth.setValue(r.birth_year)
        self.tfsa_in, self.tfsa_out = _money_box(), _money_box()
        self.tfsa_in.setValue(r.tfsa_contributed)
        self.tfsa_out.setValue(r.tfsa_withdrawn)
        rows = (("Unused RRSP room carried forward (notice of assessment)", self.carry),
                ("Last year's earned income (salary, net rental income …)", self.earned),
                ("Pension adjustment", self.pa), ("RRSP contributions for this year", self.rrsp_in),
                ("Year you were born", self.birth), ("TFSA contributions, all years", self.tfsa_in),
                ("TFSA withdrawals before this year", self.tfsa_out))
        for i, (label, w) in enumerate(rows):
            f3.addWidget(QLabel(label), i, 0)
            f3.addWidget(w, i, 1)
            w.valueChanged.connect(lambda *_: self._room_changed())
        self.room = QLabel()
        self.room.setTextFormat(Qt.TextFormat.RichText)
        self.room.setWordWrap(True)
        self.room.setAlignment(Qt.AlignmentFlag.AlignTop)
        f3.addWidget(self.room, 0, 2, len(rows), 1)
        f3.setColumnStretch(2, 1)
        lay.addWidget(g3)
        lay.addStretch(1)
        self.setWidget(inner)
        self._load_income()
        self.fill_compare()
        self.fill_room()

    def fill(self) -> None:
        self.fill_estimate()
        self.fill_room()

    def _load_income(self) -> None:
        try:
            inc = pp.income_for_tax(self.pf, self.year.value())
        except Exception:  # noqa: BLE001
            inc = {"employment": 0, "other": 0, "dividends": 0}
        for w, k in ((self.emp, "employment"), (self.other, "other"), (self.div, "dividends")):
            w.blockSignals(True)
            w.setValue(inc[k])
            w.blockSignals(False)
        self.fill_estimate()

    def fill_estimate(self) -> None:
        e = self.est_now = pp.estimate(self.emp.value(), self.other.value(), self.div.value(), self.rrsp_ded.value())
        avg = e.average_rate
        rows = [("Taxable income", e.taxable), ("Federal tax", e.federal), ("Ontario tax", e.ontario),
                ("Ontario surtax", e.surtax), ("Ontario health premium", e.health), ("CPP (yours)", e.cpp)]
        html = "<table cellspacing=4>" + "".join(f"<tr><td>{k}</td><td align=right>{_d(v)}</td></tr>" for k, v in rows)
        html += (f"<tr><td><b>Total</b></td><td align=right><b>{_d(e.total)}</b></td></tr>"
                 f"<tr><td><b>After tax</b></td><td align=right><b>{_d(e.after_tax)}</b></td></tr></table>"
                 + (f"<span style='color:{MUTED.name()}'>Average rate {avg:.1%}</span>" if avg else ""))
        self.est.setText(html)

    def fill_compare(self) -> None:
        sal, div = pp.salary_or_dividend(self.profit.value(), self.other.value())
        better = sal if sal.in_pocket > div.in_pocket else div
        rows = [("Paid to you", sal.paid, div.paid), ("Company tax", sal.company_tax, div.company_tax),
                ("CPP (company's side)", sal.employer_cpp, div.employer_cpp),
                ("CPP (yours)", sal.personal.cpp, div.personal.cpp),
                ("Your income tax", sal.personal.income_tax, div.personal.income_tax),
                ("In your pocket", sal.in_pocket, div.in_pocket),
                ("RRSP room it makes", sal.rrsp_room, div.rrsp_room)]
        html = "<table cellspacing=6><tr><td></td><td align=right><b>Salary</b></td><td align=right><b>Dividend</b></td></tr>"
        html += "".join(f"<tr><td>{k}</td><td align=right>{_d(a)}</td><td align=right>{_d(b)}</td></tr>"
                        for k, a, b in rows)
        html += (f"</table><b>{better.label}</b> leaves you {_d(abs(sal.in_pocket - div.in_pocket))} more now. "
                 f"<span style='color:{MUTED.name()}'>A salary also builds RRSP room and CPP pension; a dividend "
                 "keeps the company's small-business rate (on its first $500,000 of active income). On top of "
                 "your other income above.</span>")
        self.compare.setText(html)

    def _room_changed(self) -> None:
        r = pp.RoomInputs(self.carry.value(), self.earned.value(), self.pa.value(), self.rrsp_in.value(),
                          self.birth.value(), self.tfsa_in.value(), self.tfsa_out.value())
        pp.save_room_inputs(self.pf, r)
        self.fill_room()

    def fill_room(self) -> None:
        r = pp.room_inputs(self.pf)
        y = self.today.year
        new, left = pp.rrsp_room(r, y)
        cum, tleft = pp.tfsa_room(r, y)
        self.room.setText(
            f"<b>RRSP:</b> {_d(new)} of new room for {y} (limit {_d(pp.RRSP_LIMITS.get(y, 0))}); "
            f"<b style='color:{(NEGATIVE if left < 0 else POSITIVE).name()}'>{_d(left)}</b> left"
            + (" — over-contributed (1% a month penalty over $2,000)" if left < -2000 else "") +
            f"<br><br><b>TFSA:</b> {_d(cum)} of limits since {max(2009, r.birth_year + 18) if r.birth_year else 2009}; "
            f"<b style='color:{(NEGATIVE if tleft < 0 else POSITIVE).name()}'>{_d(tleft)}</b> left"
            f"<br><br><span style='color:{MUTED.name()}'>The notice of assessment and CRA My Account give the exact "
            f"figures — use them over these.</span>")


# ---- goals ----

class GoalDialog(QDialog):
    def __init__(self, pf, g: pp.Goal | None = None, parent=None):
        super().__init__(parent)
        self.g = g or pp.Goal("")
        self.setWindowTitle("Goal")
        form = QFormLayout(self)
        self.name = QLineEdit(self.g.name)
        self.name.setPlaceholderText("Retirement, down payment, education …")
        form.addRow("Goal", self.name)
        self.target = QLineEdit(fmt_money(self.g.target, parens=False) if self.g.target else "")
        form.addRow("Target", self.target)
        self.by = QDateEdit(QDate.fromString(self.g.by + "-01", "yyyy-MM-dd") if self.g.by
                            else QDate.currentDate().addYears(5))
        self.by.setDisplayFormat("MMMM yyyy")
        form.addRow("By", self.by)
        self.account = QComboBox()
        self.account.addItem("— none: enter what's saved —", "")
        for name in pp.account_balances(pf):
            self.account.addItem(name, name)
        self.account.setCurrentIndex(max(self.account.findData(self.g.account), 0))
        form.addRow("Saved in", self.account)
        self.saved = QLineEdit(fmt_money(self.g.saved, parens=False) if self.g.saved else "")
        form.addRow("Saved so far", self.saved)
        self.monthly = QLineEdit(fmt_money(self.g.monthly, parens=False) if self.g.monthly else "")
        form.addRow("Put away each month", self.monthly)
        self.ret = QDoubleSpinBox()
        self.ret.setRange(-10, 20)
        self.ret.setSuffix("% a year")
        self.ret.setValue(self.g.return_pct)
        form.addRow("Assumed return", self.ret)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(self.save)
        bb.rejected.connect(self.reject)
        form.addRow(bb)

    def save(self) -> None:
        g = self.g
        g.name = self.name.text().strip()
        g.target = parse_money(self.target.text()) or 0
        if not g.name or g.target <= 0:
            error(self, "Goal", "Name the goal and enter its target")
            return
        d = self.by.date()
        g.by = f"{d.year():04d}-{d.month():02d}"
        g.account = self.account.currentData() or ""
        g.saved = parse_money(self.saved.text()) or 0
        g.monthly = parse_money(self.monthly.text()) or 0
        g.return_pct = self.ret.value()
        self.accept()


class GoalsTab(QWidget):
    COLS = ["Goal", "Target", "By", "Saved", "Progress", "Put away a month", "Projected", "Needed a month", "Status"]

    def __init__(self, pf, today: date | None = None):
        super().__init__()
        from .asset_mgmt import _table

        self.pf, self.today = pf, today or date.today()
        lay = QVBoxLayout(self)
        bar = QHBoxLayout()
        for text, slot in (("Add Goal…", lambda: self.edit(None)), ("Edit…", lambda: self.edit(self.table.currentRow())),
                           ("Delete", self.delete)):
            b = QPushButton(text)
            b.clicked.connect(lambda *_, s=slot: s())
            bar.addWidget(b)
        bar.addStretch(1)
        lay.addLayout(bar)
        self.table = _table(self.COLS, 0)
        self.table.cellDoubleClicked.connect(lambda r, _c: self.edit(r))
        lay.addWidget(self.table, 1)
        note = QLabel("Saved so far is the linked account's balance (Bank Accounts / Investments), or what you enter. "
                      "Projected: what's saved plus what you put away, growing at the assumed return, by the date.")
        note.setObjectName("hint")
        note.setWordWrap(True)
        lay.addWidget(note)
        self.fill()

    def fill(self) -> None:
        self.goals = pp.goals(self.pf)
        bal = pp.account_balances(self.pf)
        t = self.table
        t.setRowCount(len(self.goals))
        for r, g in enumerate(self.goals):
            s = pp.goal_status(self.pf, g, self.today, bal)
            vals = [_item(g.name), _item(fmt_money(g.target), True), _item(g.by, True),
                    _item(fmt_money(s.saved) + (f" ({g.account})" if g.account else ""), True)]
            for c, v in enumerate(vals):
                t.setItem(r, c, v)
            bar = QProgressBar()
            bar.setRange(0, 100)
            bar.setValue(round(s.progress * 100))
            t.setCellWidget(r, 4, bar)
            t.setItem(r, 5, _item(fmt_money(g.monthly), True))
            t.setItem(r, 6, _item(fmt_money(s.projected), True))
            t.setItem(r, 7, _item(fmt_money(s.needed_monthly), True))
            t.setItem(r, 8, _item("On track" if s.on_track else f"Short {fmt_money(g.target - s.projected)}",
                                  colour=POSITIVE if s.on_track else NEGATIVE))
        t.resizeColumnsToContents()

    def edit(self, row: int | None) -> None:
        rows = list(self.goals)
        g = None
        if row is not None:
            if row < 0 or row >= len(rows):
                return
            g = rows[row]
        dlg = GoalDialog(self.pf, g, self)
        if dlg.exec():
            if g is None:
                rows.append(dlg.g)
            pp.save_goals(self.pf, rows)
            self.fill()

    def delete(self) -> None:
        r = self.table.currentRow()
        if r < 0 or not confirm(self, "Delete Goal", f"Delete “{self.goals[r].name}”?"):
            return
        pp.save_goals(self.pf, [g for i, g in enumerate(self.goals) if i != r])
        self.fill()


# ---- bills and renewals ----

class BillDialog(QDialog):
    def __init__(self, b: pp.Bill | None = None, parent=None):
        super().__init__(parent)
        self.b = b or pp.Bill("")
        self.setWindowTitle("Bill or Renewal")
        form = QFormLayout(self)
        self.name = QLineEdit(self.b.name)
        self.name.setPlaceholderText("Home insurance, property tax instalment, car licence …")
        form.addRow("What", self.name)
        self.kind = QComboBox()
        self.kind.addItems(pp.BILL_KINDS)
        self.kind.setCurrentText(self.b.kind)
        form.addRow("Kind", self.kind)
        self.amount = QLineEdit(fmt_money(self.b.amount, parens=False) if self.b.amount else "")
        self.amount.setPlaceholderText("$ (leave blank if not known)")
        form.addRow("Amount", self.amount)
        self.due = QDateEdit(QDate.fromString(self.b.due, "yyyy-MM-dd") if self.b.due else QDate.currentDate())
        self.due.setCalendarPopup(True)
        self.due.setDisplayFormat("yyyy-MM-dd")
        form.addRow("Due", self.due)
        self.repeats = QComboBox()
        for k, v in pp.REPEATS.items():
            self.repeats.addItem(v, k)
        self.repeats.setCurrentIndex(self.repeats.findData(self.b.repeats))
        form.addRow("Repeats", self.repeats)
        self.remind = QSpinBox()
        self.remind.setRange(0, 180)
        self.remind.setSuffix(" days before")
        self.remind.setValue(self.b.remind_days)
        form.addRow("Remind me", self.remind)
        self.note = QLineEdit(self.b.note)
        form.addRow("Note", self.note)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(self.save)
        bb.rejected.connect(self.reject)
        form.addRow(bb)

    def save(self) -> None:
        b = self.b
        if not self.name.text().strip():
            error(self, "Bill", "Enter what the bill is")
            return
        new_due = self.due.date().toString("yyyy-MM-dd")
        if new_due != b.due:
            b.paid_through = ""                 # a new date: start again from it
        b.name, b.kind = self.name.text().strip(), self.kind.currentText()
        b.amount = parse_money(self.amount.text()) or 0
        b.due, b.repeats = new_due, self.repeats.currentData()
        b.remind_days, b.note = self.remind.value(), self.note.text().strip()
        self.accept()


class BillsTab(QWidget):
    COLS = ["What", "Kind", "Amount", "Next due", "In", "Repeats", "Note"]

    def __init__(self, pf, today: date | None = None):
        super().__init__()
        from .asset_mgmt import _table

        self.pf, self.today = pf, today or date.today()
        self.on_change = None
        lay = QVBoxLayout(self)
        self.head = QLabel()
        self.head.setTextFormat(Qt.TextFormat.RichText)
        lay.addWidget(self.head)
        bar = QHBoxLayout()
        for text, slot in (("Add…", lambda: self.edit(None)), ("Edit…", lambda: self.edit(self.table.currentRow())),
                           ("Mark Paid", self.paid), ("Delete", self.delete)):
            b = QPushButton(text)
            b.clicked.connect(lambda *_, s=slot: s())
            bar.addWidget(b)
        bar.addStretch(1)
        lay.addLayout(bar)
        self.table = _table(self.COLS, 6)
        self.table.cellDoubleClicked.connect(lambda r, _c: self.edit(r))
        lay.addWidget(self.table, 1)
        note = QLabel("Mark a repeating bill paid and it moves to its next date. Bills inside their reminder window "
                      "show in red here and are counted on this tab's name.")
        note.setObjectName("hint")
        note.setWordWrap(True)
        lay.addWidget(note)
        self.fill()

    def fill(self) -> None:
        self.all = pp.bills(self.pf)
        nxt = {b.id: pp.next_date(b, self.today) for b in self.all}
        self.rows = sorted(self.all, key=lambda b: (nxt[b.id] is None, nxt[b.id] or date.max))
        t = self.table
        t.setRowCount(len(self.rows))
        soon = 0
        total90 = 0
        for r, b in enumerate(self.rows):
            nd = nxt[b.id]
            days = None if nd is None else (nd - self.today).days
            hot = days is not None and days <= b.remind_days
            soon += hot
            if days is not None and days <= 90:
                total90 += b.amount
            colour = NEGATIVE if hot else None
            when = "paid" if nd is None else ("overdue " + f"{-days} d" if days < 0 else
                                               "today" if days == 0 else f"{days} days")
            vals = [_item(b.name, colour=colour), _item(b.kind), _item(fmt_money(b.amount) if b.amount else "—", True),
                    _item(nd.isoformat() if nd else "—", True, colour), _item(when, True, colour),
                    _item(pp.REPEATS[b.repeats]), _item(b.note)]
            for c, v in enumerate(vals):
                t.setItem(r, c, v)
        t.resizeColumnsToContents()
        self.due_count = soon
        self.head.setText(f"<b>{soon}</b> due soon or overdue &nbsp;·&nbsp; {fmt_money(total90)} due in the next "
                          "90 days")

    def _changed(self) -> None:
        self.fill()
        if self.on_change:
            self.on_change()

    def edit(self, row: int | None) -> None:
        b = None
        if row is not None:
            if row < 0 or row >= len(self.rows):
                return
            b = self.rows[row]
        dlg = BillDialog(b, self)
        if dlg.exec():
            rows = list(self.all) + ([dlg.b] if b is None else [])
            pp.save_bills(self.pf, rows)
            self._changed()

    def paid(self) -> None:
        r = self.table.currentRow()
        if r < 0:
            return
        pp.mark_paid(self.pf, self.rows[r].id, self.today)
        self._changed()

    def delete(self) -> None:
        r = self.table.currentRow()
        if r < 0 or not confirm(self, "Delete", f"Delete “{self.rows[r].name}”?"):
            return
        gone = self.rows[r].id
        pp.save_bills(self.pf, [b for b in self.all if b.id != gone])
        self._changed()
