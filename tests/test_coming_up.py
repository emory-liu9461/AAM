from datetime import date

import pytest
from PySide6.QtWidgets import QApplication

from am_accounting import coming_up as cu
from am_accounting import deal_costs as dc
from am_accounting import deals as dl
from am_accounting import distributions as ds
from am_accounting import master_cash_flow as mcf
from am_accounting import portfolio as pfm
from am_accounting import receivables as rx
from am_accounting.books import Books, CompanyProfile
from am_accounting.companies import CompanyRegistry


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def test_everything_coming_up(app, tmp_path):
    today = date(2026, 11, 15)
    reg = CompanyRegistry(tmp_path / "companies.json", tmp_path / "Companies")
    op = reg.create(CompanyProfile("Saguenay Ltd"))
    b = Books.open(op)
    rep = b.account_by_code("6450").id
    rx.add_document(b, "bill", "Roe Renovations", "2026-11-01", "2026-12-10", 18_000_00, rep, number="R-12")
    rx.add_document(b, "bill", "Late Vendor", "2026-10-01", "2026-10-31", 500_00, rep)          # overdue
    rx.add_document(b, "bill", "Far Vendor", "2026-11-01", "2027-06-30", 900_00, rep)           # too far out
    b.close()
    pf = pfm.Portfolio(tmp_path / "p.ampf")
    h = pfm.Holding("286 Saguenay", "Real estate", company_path=str(op))
    pf.save_holding(h)
    pfm.save_loan(pf, h.id, pfm.Loan("Private lender", "Short-term note", 300_000_00, 300_000_00, 9.0,
                                     payment_cents=2_250_00, payment_freq="Monthly", start_date="2026-06-05",
                                     maturity="2027-01-05", repayment="Interest only"))
    d = dl.Deal("Hamilton", stage="Under Contract", equity_cents=400_000_00, closing_date="2027-01-30")
    dl.save(pf, d)
    dc.save(pf, d.id, dc.DealCost("Deposit", "deposit", 50_000_00, "2026-12-01", payer_name="Holdco Inc"))
    ds.save_plan(pf, h.id, ds.Planned("2026-12-20", 30_000_00, "Q4"))
    cu.add(pf, cu.Item("2027-01-10", "Construction draw 3", "286 Saguenay", -75_000_00, note="roof"))
    cu.add(pf, cu.Item("2027-05-01", "Later thing", "286 Saguenay", -1_00))                    # past the window
    items = cu.coming_up(pf, today, 3)
    names = [(x.date, x.item, x.company, x.amount) for x in items]
    assert ("2026-12-01", "Deposit — Hamilton", "Holdco Inc", -50_000_00) in names
    assert ("2027-01-30", "Cash to close — Hamilton", "Hamilton", -350_000_00) in names
    assert ("2026-12-05", "Short-term note payment — Private lender", "286 Saguenay", -2_250_00) in names
    assert any(x.item == "Short-term note due — Private lender (balance)" and x.date == "2027-01-05"
               and x.amount == -300_000_00 for x in items)                               # the note comes due
    assert ("2026-12-20", "Distribution (planned) — Q4", "286 Saguenay", -30_000_00) in names
    assert ("2026-12-10", "Bill — Roe Renovations #R-12", "286 Saguenay", -18_000_00) in names
    assert ("2026-11-15", "Bill — Late Vendor", "286 Saguenay", -500_00) in names            # overdue: now
    assert not any("Far Vendor" in x.item or x.item == "Later thing" for x in items)
    assert [x.date for x in items] == sorted(x.date for x in items)                          # soonest first
    m = mcf.build(pf, performances=[], today=today)                                          # added items count
    assert [x.name for x in m.planned] == ["Construction draw 3", "Later thing"]
    assert m.planned_total[1] == -75_000_00 and m.net[1] == m.planned_total[1] + m.deal_total[1] + \
        m.business_total[1] + m.personal_net[1]

    from am_accounting.gui.master_cash_flow_page import ComingUpView, MasterCashFlowPage

    page = MasterCashFlowPage(pf)
    assert [page.views.tabText(i) for i in range(page.views.count())] == ["Month by Month", "Coming Up"]
    view = ComingUpView(pf)
    view.fill()
    assert view.table.horizontalHeaderItem(1).text() == "Item" and view.table.rowCount() == len(view.rows)

    def add(dlg):
        dlg.item.setText("Property tax instalment")
        dlg.amount.setValue(4_200)
        return True

    assert view.add_item(run=add)
    mine = next(i for i, x in enumerate(view.rows) if x.item == "Property tax instalment")
    assert view.rows[mine].amount == -4_200_00
    view.table.selectRow(mine)
    assert view.remove_item(ask=False) and not any(x.item == "Property tax instalment" for x in view.rows)
    pf.close()
