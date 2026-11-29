from datetime import date

import pytest
from PySide6.QtWidgets import QApplication

from am_accounting import distributions as ds
from am_accounting import personal_finance as pfi
from am_accounting import portfolio as pfm
from am_accounting.books import Books, CompanyProfile, ParsedTransaction
from am_accounting.companies import CompanyRegistry


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def _setup(tmp_path):
    reg = CompanyRegistry(tmp_path / "companies.json", tmp_path / "Companies")
    op = reg.create(CompanyProfile("Maple Court Ltd"))
    b = Books.open(op)
    bank = b.account_by_code("1000").id
    b.import_transactions(bank, [ParsedTransaction(date.today(), "RENT", 100_000_00)])
    b.set_category(b.transactions()[0].id, b.account_by_code("4100").id, source="manual")
    b.close()
    pf = pfm.Portfolio(tmp_path / "p.ampf")
    h = pfm.Holding("Maple Court", "Real estate", ownership_pct=50, company_path=str(op))
    pf.save_holding(h)
    pfm.save_shareholder(pf, h.id, pfm.Shareholder("Pat Lee", "", 50_000_00, link="me"))
    pfm.save_shareholder(pf, h.id, pfm.Shareholder("Sam Roe", "", 50_000_00))
    return pf, h


def test_cash_reserve_plan_and_paid(app, tmp_path):
    pf, h = _setup(tmp_path)
    today = date.today()
    p = pfm.performance(pf, h, today)
    pos = ds.position(pf, p, today)
    assert pos.has_books and pos.cash == 100_000_00 and pos.available == 100_000_00
    ds.set_reserve(pf, h.id, ds.Reserve(30_000_00))
    pos = ds.position(pf, p, today)
    assert pos.reserve == 30_000_00 and pos.available == 70_000_00
    ds.save_plan(pf, h.id, ds.Planned(today.isoformat(), 60_000_00, "Q1"))
    ds.save_plan(pf, h.id, ds.Planned(today.isoformat(), 20_000_00, "Q2"))
    pos = ds.position(pf, p, today)
    first, second = pos.rows
    assert first.cash_after == 40_000_00 and first.ok and first.ours == 30_000_00
    assert second.cash_after == 20_000_00 and not second.ok              # below the 30,000 reserve
    assert pos.planned_ahead == 80_000_00
    ds.mark_paid(pf, h, first.plan)                                      # recorded on the holding at our share
    flows = [f for f in pf.flows(h.id) if f.kind == "distribution"]
    assert [f.amount_cents for f in flows] == [30_000_00]
    row = next(x for x in pfi.from_portfolio(pf, today.year) if x.holding_id == h.id)
    assert row.distributions == 30_000_00 and row.source == "recorded"   # your personal income (all yours here)
    ds.mark_paid(pf, h, first.plan, False)                               # undone
    assert not [f for f in pf.flows(h.id) if f.kind == "distribution"]
    assert ds.owners_split(pf, h, 10_000_00) == [("Pat Lee", 5_000_00), ("Sam Roe", 5_000_00)]
    pf.close()


def test_page(app, tmp_path):
    from am_accounting.gui.distributions_page import DistributionsPage

    pf, h = _setup(tmp_path)

    class View:
        def __init__(self):
            self.pf = pf
            self.summary = pfm.summary(pf, date.today())
            self.tabs = None

    page = DistributionsPage(View())
    page.fill_pick(page.view.summary.performances)
    page.fill()
    assert page.cards["cash"].value.text() == "$100,000.00"

    def plan(dlg):
        dlg.amount.setValue(25_000)
        return True

    assert page.add(run=plan)
    assert page.table.rowCount() == 1 and page.table.item(0, 2).text() == "$12,500.00"     # our 50%
    page.table.selectRow(0)
    page.toggle_paid()
    assert page.table.item(0, 5).text() == "Paid"
    pf.close()


def test_opened_from_income_from_businesses(app, tmp_path):
    from am_accounting.gui.asset_mgmt import AssetManagementView

    pf, h = _setup(tmp_path)
    path = str(tmp_path / "p.ampf")
    pf.close()
    v = AssetManagementView(path, lambda: [])
    v.refresh()
    v.show_personal()
    asked = []
    v.show_company.connect(asked.append)
    v.personal_page.income.open_distributions(h.id)      # what a double-click on its distributions does
    assert v.tabs.currentWidget() is v.dist_page and v.dist_page.pick.currentData() == h.id
    assert asked == [h.company_path]                     # the Company box at the top follows
    v.close()


def test_suggested_distributions_keep_the_reserve(app, tmp_path):
    pf, h = _setup(tmp_path)
    today = date.today()
    p = pfm.performance(pf, h, today)
    ds.set_reserve(pf, h.id, ds.Reserve(20_000_00))                      # keep $20,000 in the bank
    sug = ds.suggest(pf, p, today)
    ends = ds.quarter_ends(today)
    assert [s.date for s in sug] == [d.isoformat() for d in ends]        # one each quarter-end, the next year
    assert all(s.amount % 100_00 == 0 and s.amount > 0 for s in sug)
    assert all(s.cash_after >= 20_000_00 for s in sug)                   # never below the reserve
    assert sug[0].amount >= 80_000_00                                    # the cash on hand above it, at first
    assert sug[0].ours == sug[0].amount // 2                             # our 50%
    # a big distribution already planned leaves less to suggest
    ds.save_plan(pf, h.id, ds.Planned(ends[0].isoformat(), 70_000_00, "Planned"))
    assert ds.suggest(pf, p, today)[0].amount <= sug[0].amount - 70_000_00
    pf.close()


def test_reserve_as_a_percent_of_costs_and_financing(app, tmp_path):
    pf, h = _setup(tmp_path)
    today = date.today()
    pfm.save_loan(pf, h.id, pfm.Loan("First National", "Mortgage", 1_000_000_00, 1_000_000_00, 5.0,
                                     payment_cents=6_000_00, payment_freq="Monthly"))
    p = pfm.performance(pf, h, today)
    ds.set_reserve(pf, h.id, ds.Reserve(pct=25))
    pos = ds.position(pf, p, today)
    assert pos.debt_service == 72_000_00                                 # 12 × $6,000
    assert pos.reserve == round((pos.operating_costs + 72_000_00) * 0.25)
    assert "25% of operating costs + financing payments" == pos.reserve_basis
    assert ds.reserve(pf, h.id).pct == 25
    pf.close()


def test_suggest_from_the_page(app, tmp_path):
    from am_accounting.gui.distributions_page import DistributionsPage

    pf, h = _setup(tmp_path)

    class View:
        def __init__(self):
            self.pf = pf
            self.summary = pfm.summary(pf, date.today())
            self.tabs = None

    page = DistributionsPage(View())
    page.fill_pick(page.view.summary.performances)
    page.fill()
    page.reserve_kind.setCurrentIndex(page.reserve_kind.findData("pct"))
    page.reserve_pct.setValue(10)
    page._save_reserve()
    assert ds.reserve(pf, h.id).pct == 10 and page.reserve_pct.isVisibleTo(page)

    def keep_first(dlg):
        from PySide6.QtCore import Qt

        for i in range(1, dlg.list.count()):
            dlg.list.item(i).setCheckState(Qt.CheckState.Unchecked)
        return True

    assert page.suggest(run=keep_first) == 1
    assert [x.plan.note for x in page.pos.rows] == ["Suggested"]
    pf.close()


def test_debt_without_a_loan_is_flagged_and_corrected(app, tmp_path):
    pf = pfm.Portfolio(tmp_path / "p.ampf")
    h = pfm.Holding("Saguenay", "Real estate")
    pf.save_holding(h)
    pf.add_valuation(h.id, pfm.Valuation("2026-06-30", 800_000_00, company_value_cents=5_600_000_00,
                                          debt_cents=4_800_000_00))
    p = pfm.performance(pf, h, date(2026, 11, 1))
    assert p.debt == 4_800_000_00
    assert pfm.debt_gap(pf, p, date(2026, 11, 1)) == (4_800_000_00, "the latest valuation")
    pfm.save_loan(pf, h.id, pfm.Loan("Equitable Bank", "Mortgage", 4_800_000_00, 4_800_000_00, 5.0))
    p = pfm.performance(pf, h, date(2026, 11, 1))
    assert pfm.debt_gap(pf, p, date(2026, 11, 1))[0] == 0                   # entered: they agree
    h2 = pfm.Holding("No Debt Really", "Real estate")
    pf.save_holding(h2)
    pf.add_valuation(h2.id, pfm.Valuation("2026-06-30", 100_000_00, company_value_cents=500_000_00,
                                           debt_cents=400_000_00))
    assert pfm.clear_valuation_debt(pf, h2.id)
    v = pf.valuations(h2.id)[-1]
    assert v.debt_cents is None and v.value_cents == 500_000_00
    assert pfm.debt_gap(pf, pfm.performance(pf, h2, date(2026, 11, 1)))[0] == 0
    pf.close()


def test_debt_check_three_ways(app, tmp_path):
    from am_accounting.books import Books, CompanyProfile
    from am_accounting.companies import CompanyRegistry

    reg = CompanyRegistry(tmp_path / "companies.json", tmp_path / "Companies")
    op = reg.create(CompanyProfile("Saguenay Ltd"))
    b = Books.open(op)
    loan_acct = b.add_account("2700", "Mortgage Payable", "liability", "long_term").id
    b.add_journal_entry("2026-01-10", "Mortgage advanced", [(b.account_by_code("1000").id, 2_000_000_00, 0),
                                                            (loan_acct, 0, 2_000_000_00)])
    b.close()
    pf = pfm.Portfolio(tmp_path / "p.ampf")
    h = pfm.Holding("Saguenay", "Real estate", company_path=str(op))
    pf.save_holding(h)
    p = pfm.performance(pf, h, date(2026, 11, 1))
    chk = pfm.debt_check(pf, p, date(2026, 11, 1))
    assert chk.balance_sheet == 2_000_000_00 and chk.financing == 2_000_000_00 and chk.ok   # the tab shows it
    pf.add_valuation(h.id, pfm.Valuation("2026-06-30", 800_000_00, company_value_cents=5_600_000_00,
                                          debt_cents=4_800_000_00))
    chk = pfm.debt_check(pf, pfm.performance(pf, h, date(2026, 11, 1)), date(2026, 11, 1))
    assert len(chk.problems) == 2                      # the valuation's debt vs the loans, and vs the books
    assert any("balance sheet's" in x for x in chk.problems)
    pf.close()


def test_holdings_shows_cash_and_distributions(app, tmp_path):
    from am_accounting.gui.asset_mgmt import AssetManagementView

    pf, h = _setup(tmp_path)
    ds.set_reserve(pf, h.id, ds.Reserve(30_000_00))
    ds.save_plan(pf, h.id, ds.Planned(date.today().isoformat(), 40_000_00, "Q4"))
    path = str(tmp_path / "p.ampf")
    pf.close()
    v = AssetManagementView(path, lambda: [])
    v.refresh()
    v.table.selectRow(0)
    v._show_detail()
    assert "Cash <b>$100,000.00</b>" in v.dist_info.text() and "available <b>$70,000.00</b>" in v.dist_info.text()
    assert v.dist_table.rowCount() == 1 and v.dist_table.item(0, 2).text() == "$20,000.00"   # our 50%
    assert not hasattr(v, "val_table")                       # valuations live on Distribution & Valuation
    v._holding_valuation()
    assert v.tabs.currentWidget() is v.dist_page
    v.close()
