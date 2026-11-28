from datetime import date

import pytest
from PySide6.QtWidgets import QApplication

from am_accounting import personal_finance as pfi
from am_accounting import personal_receipts as prc
from am_accounting import personal_statements as pst
from am_accounting import portfolio as pfm
from am_accounting.invoice_dump import DocInfo


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def _tx(pf, d, desc, amount, cat="", approved=None):
    """A statement line; one given a category is taken as approved unless said otherwise."""
    pst.ready(pf)
    approved = bool(cat) if approved is None else approved
    with pf.conn:
        return pf.conn.execute("INSERT INTO personal_tx(date, description, amount, category, source, dupkey, "
                               "cat_source, approved) VALUES (?,?,?,?,?,?,?,?)",
                               (d, desc, amount, cat, "visa.csv", f"{d}|{amount}|{desc}",
                                "manual" if cat else "", int(approved))).lastrowid


def _reader(infos):
    def read(p):
        return "test", infos[p.name]
    return read


def test_receipts_match_sort_and_cash(tmp_path):
    pf = pfm.Portfolio(tmp_path / "p.ampf")
    folder = tmp_path / "Receipts"
    folder.mkdir()
    for n in ("loblaws.pdf", "farmers market.jpg", "hardware.png"):
        (folder / n).write_bytes(n.encode())
    prc.set_folder(pf, folder)
    grocery = _tx(pf, "2026-05-03", "LOBLAWS #1234 TORONTO", -84_50)
    _tx(pf, "2026-05-02", "SHELL", -84_50, "Transportation")              # same amount, different store
    infos = {"loblaws.pdf": DocInfo(total=84_50, doc_date=date(2026, 5, 2), party="Loblaws"),
             "farmers market.jpg": DocInfo(total=40_00, doc_date=date(2026, 5, 9), party="Farmers Market"),
             "hardware.png": DocInfo(total=120_00, doc_date=date(2026, 5, 20), party="Home Depot")}
    res = prc.scan(pf, reader=_reader(infos))
    assert res.read == 3 and res.matched == 1 and res.unmatched == 2
    assert prc.by_transaction(pf)[grocery].store == "Loblaws"            # the one sharing the store's name
    row = pf.conn.execute("SELECT category, cat_source, approved FROM personal_tx WHERE id=?", (grocery,)).fetchone()
    assert tuple(row) == ("Groceries", "receipt", 0)                     # suggested from the receipt: to approve
    assert prc.scan(pf, reader=_reader(infos)).read == 0                  # each file read once
    cash = next(r for r in prc.receipts(pf, unmatched_only=True) if r.store == "Farmers Market")
    prc.add_as_expense(pf, cash.id, category="Groceries")                  # paid cash: an expense by itself
    assert pst.monthly(pf, 2026)["Groceries"][5] == 40_00                  # the cash one (you chose it)
    pst.approve(pf, [grocery])                                            # approved: now an actual too
    assert pst.monthly(pf, 2026)["Groceries"][5] == 84_50 + 40_00
    # the card statement with the hardware store comes in later: matched then
    card = _tx(pf, "2026-05-21", "HOME DEPOT 7001", -120_00)
    assert prc.rematch(pf) == 1 and prc.by_transaction(pf)[card].store == "Home Depot"
    assert [r.store for r in prc.receipts(pf, unmatched_only=True)] == []
    pf.close()


def test_expenses_line_by_line(app, tmp_path):
    from am_accounting.gui.personal_expenses import ExpensesView

    pf = pfm.Portfolio(tmp_path / "p.ampf")
    g = _tx(pf, "2026-05-03", "LOBLAWS", -84_50, "Groceries")
    _tx(pf, "2026-05-04", "TRANSFER TO SAVINGS", -500_00, pst.TRANSFER)   # not an expense
    _tx(pf, "2026-05-05", "PAYROLL", 3_000_00, "Salary / employment")     # money in
    _tx(pf, "2026-06-01", "MYSTERY CO", -12_00)                           # not sorted yet
    pfi.set_actual(pf, 2026, "Dining out", 5, 60_00)                      # typed on the Budget
    view = ExpensesView(pf, lambda: 2026)
    view.month.setCurrentIndex(0)                                         # all months
    descs = [d["desc"] for d in view.rows]
    assert descs == ["LOBLAWS", "Entered on the Budget"]      # MYSTERY CO isn't approved: it waits on To Review
    view.month.setCurrentIndex(5)                                         # May
    assert sum(d["amount"] for d in view.rows) == 84_50 + 60_00
    view.category.setCurrentIndex(view.category.findData("Groceries"))
    assert [d["tx"] for d in view.rows] == [g]
    from am_accounting.gui.personal_expenses import ReviewView

    review = ReviewView(pf, lambda: 2026)
    assert [x.description for x in review.txs] == ["MYSTERY CO"] and "1 not recognized" in review.summary.text()
    review.choose(review.txs[0].id, "Dining out")                          # chosen: approved, an actual
    assert review.txs == [] and "Nothing to review" in review.summary.text()
    view.month.setCurrentIndex(0)
    view.category.setCurrentIndex(0)
    assert [d["desc"] for d in view.rows] == ["MYSTERY CO", "LOBLAWS", "Entered on the Budget"]
    pf.close()


def test_approve_suggested(app, tmp_path):
    from am_accounting.gui.personal_expenses import ReviewView

    pf = pfm.Portfolio(tmp_path / "p.ampf")
    a = _tx(pf, "2026-05-03", "LOBLAWS", -84_50, "Groceries", approved=False)
    _tx(pf, "2026-05-04", "SHELL", -50_00, "Transportation", approved=False)
    _tx(pf, "2026-05-05", "WHO KNOWS", -9_00)
    review = ReviewView(pf, lambda: 2026)
    assert len(review.txs) == 3
    review.table.selectRow(next(i for i, x in enumerate(review.txs) if x.id == a))
    assert review.approve_selected() == 1
    assert review.approve_all() == 1 and [x.description for x in review.txs] == ["WHO KNOWS"]   # yours to choose
    assert pst.monthly(pf, 2026) == {"Groceries": {5: 84_50}, "Transportation": {5: 50_00}}
    pf.close()


def test_budget_tab_has_expenses_page(app, tmp_path):
    from am_accounting.gui.personal_finance_page import BudgetTab

    pf = pfm.Portfolio(tmp_path / "p.ampf")
    tab = BudgetTab(pf)
    assert [tab.views.tabText(i) for i in range(tab.views.count())] == ["Budget", "Expenses — line by line",
                                                                        "To Review"]
    _tx(pf, "2026-05-05", "WHO KNOWS", -9_00)
    tab.fill()
    assert tab.views.tabText(2) == "To Review (1)"
    pf.close()


def test_manual_entry(app, tmp_path):
    from PySide6.QtCore import QDate, Qt

    from am_accounting.gui.personal_finance_page import BudgetTab

    pf = pfm.Portfolio(tmp_path / "p.ampf")
    folder = tmp_path / "Receipts"
    prc.set_folder(pf, folder)
    photo = tmp_path / "IMG_0042.jpg"
    photo.write_bytes(b"receipt photo")
    tab = BudgetTab(pf)
    tab.year.setValue(2026)

    def enter(dlg):
        dlg.when.setDate(QDate(2026, 5, 9))
        dlg.amount.setValue(40)
        dlg.store.setText("Farmers Market")
        dlg.category.setCurrentIndex(dlg.category.findData("Groceries"))
        dlg.receipt.setText(str(photo))
        return dlg.save()

    assert tab.manual_entry(run=enter)
    assert pst.monthly(pf, 2026)["Groceries"] == {5: 40_00}                # an actual at once
    r = prc.by_transaction(pf)
    (rec,) = r.values()
    assert rec.store == "Farmers Market" and (folder / rec.name).exists()  # copied into Receipts, attached
    i = next(i for i, (k, x) in enumerate(tab._rows) if k == "line" and x.line.category == "Groceries")
    may = tab.table.item(i, tab.JAN + 4)
    assert may.text() == "$40.00" and not may.flags() & Qt.ItemFlag.ItemIsEditable   # from entries, not typed
    with pytest.raises(ValueError):
        prc.add_manual(pf, "2026-05-10", 0, "X", "Groceries")
    pf.close()


def test_budget_grid_headings_box_and_this_month(app, tmp_path):
    from PySide6.QtCore import Qt

    from am_accounting.gui.personal_finance_page import BudgetTab, _BoxColumn

    pf = pfm.Portfolio(tmp_path / "p.ampf")
    tab = BudgetTab(pf)
    tab.year.setValue(date.today().year)
    t = tab.table
    fm = t.horizontalHeader().fontMetrics()
    assert t.columnWidth(1) >= fm.horizontalAdvance("Budget / month") + 16           # not cut off
    assert isinstance(t.itemDelegate(), _BoxColumn) and t.itemDelegate().column == 1
    cur = tab.JAN + date.today().month - 1
    assert t.horizontalHeaderItem(cur).font().bold()
    assert t.item(3, cur).background().color().alpha() > 0
    assert t.item(3, cur - 1 if cur > tab.JAN else cur + 1).background().style() == Qt.BrushStyle.NoBrush
    pf.close()
