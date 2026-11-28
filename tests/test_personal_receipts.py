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


def _tx(pf, d, desc, amount, cat=""):
    pst.ready(pf)
    with pf.conn:
        return pf.conn.execute("INSERT INTO personal_tx(date, description, amount, category, source, dupkey) "
                               "VALUES (?,?,?,?,?,?)", (d, desc, amount, cat, "visa.csv", f"{d}|{amount}|{desc}")
                               ).lastrowid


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
    assert pf.conn.execute("SELECT category FROM personal_tx WHERE id=?", (grocery,)).fetchone()[0] == "Groceries"
    assert prc.scan(pf, reader=_reader(infos)).read == 0                  # each file read once
    cash = next(r for r in prc.receipts(pf, unmatched_only=True) if r.store == "Farmers Market")
    prc.add_as_expense(pf, cash.id, category="Groceries")                  # paid cash: an expense by itself
    assert pfi.budget(pf, 2026).rows and pst.monthly(pf, 2026)["Groceries"][5] == 84_50 + 40_00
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
    assert descs == ["MYSTERY CO", "LOBLAWS", "Entered on the Budget"]       # a typed month after its days
    view.month.setCurrentIndex(5)                                         # May
    assert sum(d["amount"] for d in view.rows) == 84_50 + 60_00
    view.category.setCurrentIndex(view.category.findData("Groceries"))
    assert [d["tx"] for d in view.rows] == [g]
    view.month.setCurrentIndex(0)
    view.category.setCurrentIndex(view.category.findData(""))            # not sorted
    assert [d["desc"] for d in view.rows] == ["MYSTERY CO"]
    view.sort(view.rows[0]["tx"], "Dining out")
    assert view.rows == []
    pf.close()


def test_budget_tab_has_expenses_page(app, tmp_path):
    from am_accounting.gui.personal_finance_page import BudgetTab

    pf = pfm.Portfolio(tmp_path / "p.ampf")
    tab = BudgetTab(pf)
    assert [tab.views.tabText(i) for i in range(tab.views.count())] == ["Budget", "Expenses — line by line"]
    pf.close()
