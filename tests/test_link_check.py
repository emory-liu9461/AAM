from datetime import date

import pytest
from PySide6.QtWidgets import QApplication

from am_accounting import link_check as lc
from am_accounting import operations as op
from am_accounting import portfolio as pfm
from am_accounting.books import Books, CompanyProfile, ParsedTransaction
from am_accounting.companies import CompanyRegistry


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def test_checks_find_what_isnt_linked(app, tmp_path):
    reg = CompanyRegistry(tmp_path / "companies.json", tmp_path / "Companies")
    op_path = reg.create(CompanyProfile("Saguenay Ltd"))
    b = Books.open(op_path)
    bank = b.account_by_code("1000").id
    b.import_transactions(bank, [ParsedTransaction(date(2026, 10, 1), "RENT DEPOSIT", 20_000_00),
                                 ParsedTransaction(date(2026, 10, 5), "SOMETHING", -500_00)])
    b.set_category(b.transactions()[0].id, b.account_by_code("4100").id, source="manual")
    b.close()
    pf = pfm.Portfolio(tmp_path / "p.ampf")
    h = pfm.Holding("Saguenay", "Real estate", company_path=str(op_path))
    pf.save_holding(h)
    pf.add_valuation(h.id, pfm.Valuation("2026-06-30", 800_000_00, company_value_cents=5_600_000_00,
                                          debt_cents=4_800_000_00))
    op.save_unit(pf, h.id, op.Unit("101", "A Tenant", rent_cents=2_000_00))
    p = pfm.performance(pf, h, date(2026, 11, 1))
    found = lc.check(pf, p, date(2026, 11, 1))
    by = {}
    for f in found:
        by.setdefault(f.area, []).append(f)
    assert by["Books"][0].ok
    assert not by["Debt"][0].ok and by["Debt"][0].go == "financing"            # valuation debt, no loans
    assert not by["Bank feed"][0].ok and "1 bank transaction" in by["Bank feed"][0].what
    assert by["Rent roll"][0].level == lc.ACCOUNTING                            # rent roll vs books revenue
    assert not by["Rent roll"][0].ok                                           # $24,000 a year vs $20,000 in books
    assert any(f.area == "Cap table" and not f.ok and f.level == lc.TABS for f in found)
    assert any(f.area == "Projections" and not f.ok for f in found)
    nobooks = pfm.Holding("Loose", "Real estate")
    pf.save_holding(nobooks)
    f0 = lc.check(pf, pfm.performance(pf, nobooks, date(2026, 11, 1)))[0]
    assert f0.area == "Books" and not f0.ok and f0.go == "holdings"

    from am_accounting.gui.checks_page import ChecksPage

    class View:
        def __init__(self):
            self.pf = pf
            self.summary = pfm.summary(pf, date(2026, 11, 1))
            self.tabs = None
            self.went = []

        def go_to(self, where, hid):
            self.went.append((where, hid))

    page = ChecksPage(View())
    page.fill_pick(page.view.summary.performances, h.id)
    page.fill()
    assert "to fix in the links to the accounting" in page.summary.text()
    r = next(i for i, f in enumerate(page.rows) if f is not None and f.area == "Debt")
    page.table.cellWidget(r, 5).click()
    assert page.view.went == [("financing", h.id)]
    page.scope.setCurrentIndex(1)                                               # all companies
    assert {f.company for f in page.findings} == {"Saguenay", "Loose"}
    pf.close()


def test_go_to_every_place_and_address_in_edit_holding(app, tmp_path):
    from am_accounting.gui.asset_mgmt import AssetManagementView, HoldingDialog

    pf = pfm.Portfolio(tmp_path / "portfolio.ampf")
    h = pfm.Holding("Saguenay", "Real estate")
    pf.save_holding(h)
    pf.close()
    v = AssetManagementView(str(tmp_path / "portfolio.ampf"), lambda: [])
    v.refresh()
    for where in ("financing", "cap_table", "rent_roll", "op_costs", "cv", "pm_reports", "capex", "distributions",
                  "projections", "folder", "holdings"):
        v.go_to(where, h.id)
    v.go_to("rent_roll", h.id)
    assert v.tabs.currentWidget() is v.ops_page and v.ops_page.sub.tabText(v.ops_page.sub.currentIndex()) == "Rent Roll"
    v.go_to("distributions", h.id)
    assert v.tabs.currentWidget() is v.dist_page
    dlg = HoldingDialog(v.pf, [], v.pf.holdings()[0])
    dlg.address.setText("286 & 296 Saguenay Ave, Oshawa, ON")
    dlg.use_exit.setChecked(True)
    dlg.save()
    info = op.dash_info(v.pf, h.id)
    assert info.address == "286 & 296 Saguenay Ave, Oshawa, ON" and info.exit_date
    from PySide6.QtWidgets import QPushButton

    assert not any(b.text() == "Details…" for b in v.dash_page.findChildren(QPushButton))
    v.close()


def test_valuation_lives_on_distribution_and_valuation(app, tmp_path):
    from PySide6.QtCore import QUrl
    from PySide6.QtWidgets import QPushButton

    from am_accounting.gui.asset_mgmt import AssetManagementView

    pf = pfm.Portfolio(tmp_path / "portfolio.ampf")
    h = pfm.Holding("Saguenay", "Real estate")
    pf.save_holding(h)
    pf.close()
    v = AssetManagementView(str(tmp_path / "portfolio.ampf"), lambda: [])
    v.refresh()
    assert not any(b.text() == "Add Valuation…" for b in v.dash_page.findChildren(QPushButton))   # no inputs
    assert "Distribution && Valuation" in [v.tabs.tabText(i) for i in range(v.tabs.count())]
    v.dash_page.fill_pick(v.summary.performances, h.id)
    v.dash_page._go(QUrl("go:valuation"))                    # the Dashboard's Current value, clicked
    assert v.tabs.currentWidget() is v.dist_page

    page = v.dist_page
    page.fill_pick(v.summary.performances, h.id)
    page.fill()
    assert page.valuations.rowCount() == 0
    v.pf.add_valuation(h.id, pfm.Valuation("2026-06-30", 800_000_00, company_value_cents=5_600_000_00,
                                            debt_cents=4_800_000_00))
    v.refresh()
    page.fill_pick(v.summary.performances, h.id)
    page.fill()
    assert page.valuations.rowCount() == 1 and page.valuations.item(0, 1).text() == "$5,600,000.00"
    assert "$5,600,000.00" in page.value_line.text()
    page.valuations.selectRow(0)
    assert page.delete_valuation(ask=False) and v.pf.valuations(h.id) == []
    v.close()
