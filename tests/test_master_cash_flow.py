from datetime import date

import pytest
from PySide6.QtWidgets import QApplication

from am_accounting import master_cash_flow as mcf
from am_accounting import personal_accounts as pacc
from am_accounting import personal_finance as pfi
from am_accounting import portfolio as pfm


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def test_next_twelve_months_everything_together(app, tmp_path):
    pf = pfm.Portfolio(tmp_path / "p.ampf")
    h = pfm.Holding("Maple Court", "Real estate", ownership_pct=50)
    pf.save_holding(h)
    pfm.save_projections(pf, h.id, [pfm.Projection(2027, revenue=1_200_000_00, opex=600_000_00, nonop=120_000_00,
                                                   capex=120_000_00, fin_out=120_000_00)])
    lines = pfi.budget_lines(pf, 2026)
    for ln in lines:
        ln.budget = {"Salary / employment": 6_000_00, "Groceries": 1_000_00, "Housing (mortgage / rent)": 3_000_00,
                     pfi.BUSINESS: 2_000_00}.get(ln.category, 0)
    pfi.save_budget_lines(pf, lines, 2026)
    a = pacc.load(pf)
    a.banks.append(pacc.BankAccount("Chequing", balance=5_000_00, id=a.new_id()))
    pacc.save(pf, a)
    d = mcf.build(pf, today=date(2026, 11, 15))
    assert d.months[0] == (2026, 12) and d.months[-1] == (2027, 11) and len(d.months) == 12
    biz = d.businesses[0]
    assert biz.by_month[0] == 0 and biz.basis == "projections"       # 2026: no projections or books
    assert biz.by_month[1] == round(240_000_00 * 0.5 / 12)            # 2027 projections, at our 50%
    assert d.personal_income[0] == 6_000_00 and d.personal_spend[0] == 4_000_00   # business income left out
    assert d.distributions[0] == 2_000_00                             # memo only
    assert d.net[0] == 2_000_00 and d.cash_start == 5_000_00 and d.cash_end[0] == 7_000_00

    from am_accounting.gui.master_cash_flow_page import MasterCashFlowPage

    page = MasterCashFlowPage(pf, today=date(2026, 11, 15))
    page.past.setCurrentIndex(0)                                       # the coming months only
    t = page.table
    labels = [t.item(r, 0).text() for r in range(t.rowCount())]
    assert "Cash flow from businesses" in labels and "Personal cash flow" in labels and "Net cash flow" in labels
    r = labels.index("Cash at the end of the month")
    assert t.item(r, 1).text() == "$7,000.00" and t.horizontalHeaderItem(1).text() == "Dec 2026"
    pf.close()


def test_deal_pipeline_deposits_and_cash_to_close(app, tmp_path):
    from am_accounting import deal_costs as dc
    from am_accounting import deals as dl

    pf = pfm.Portfolio(tmp_path / "p.ampf")
    today = date(2026, 11, 15)
    d = dl.Deal("Birch Lane", stage="Under Contract", equity_cents=500_000_00, closing_date="2027-02-27")
    dl.save(pf, d)
    dc.save(pf, d.id, dc.DealCost("Deposit", "deposit", 50_000_00, "2026-12-05"))
    dc.save(pf, d.id, dc.DealCost("Appraisal", "cost", 5_000_00, "2026-11-20"))
    paid = dc.DealCost("First deposit", "deposit", 25_000_00, "2026-10-01", how="bank")   # already paid
    dc.save(pf, d.id, paid)
    dl.save(pf, dl.Deal("Just Looking", stage="New", equity_cents=1_000_000_00, closing_date="2027-01-31"))
    dl.save(pf, dl.Deal("No Date", stage="Due Diligence", equity_cents=200_000_00))
    m = mcf.build(pf, performances=[], today=today)
    rows = {x.name: x for x in m.deals}
    assert "Just Looking" not in rows                               # a new deal isn't counted yet
    b = rows["Birch Lane"]
    assert b.by_month[0] == -(50_000_00 + 5_000_00)                  # Dec: the deposit (and the Nov appraisal, due now)
    assert b.by_month[2] == -(500_000_00 - 80_000_00)                # Feb: cash to close, less what's paid / planned
    assert sum(b.by_month) == -500_000_00 + 25_000_00                # the paid deposit isn't counted again
    assert "no closing date" in rows["No Date"].note and not any(rows["No Date"].by_month)
    assert m.net[0] == m.deal_total[0] + m.business_total[0] + m.personal_net[0]

    from am_accounting.gui.master_cash_flow_page import MasterCashFlowPage

    page = MasterCashFlowPage(pf)
    page.fill()
    labels = [page.table.item(r, 0).text().strip() for r in range(page.table.rowCount())]
    assert "Birch Lane (Under Contract)" in labels and "Cash for deals" in labels
    pf.close()


def test_past_months_are_actual(app, tmp_path):
    from am_accounting import deal_costs as dc
    from am_accounting import deals as dl
    from am_accounting import personal_receipts as prc
    from am_accounting.books import Books, CompanyProfile, ParsedTransaction
    from am_accounting.companies import CompanyRegistry

    today = date(2026, 11, 15)
    reg = CompanyRegistry(tmp_path / "companies.json", tmp_path / "Companies")
    op = reg.create(CompanyProfile("Maple Court Ltd"))
    b = Books.open(op)
    bank = b.account_by_code("1000").id
    b.import_transactions(bank, [ParsedTransaction(date(2026, 9, 10), "RENT", 10_000_00),
                                 ParsedTransaction(date(2026, 10, 3), "REPAIRS", -4_000_00)])
    b.close()
    pf = pfm.Portfolio(tmp_path / "p.ampf")
    h = pfm.Holding("Maple Court", "Real estate", ownership_pct=50, company_path=str(op))
    pf.save_holding(h)
    prc.add_manual(pf, "2026-10-12", 300_00, "Loblaws", "Groceries")
    d = dl.Deal("Birch Lane", stage="Under Contract", equity_cents=100_000_00, closing_date="2027-01-15")
    dl.save(pf, d)
    dc.save(pf, d.id, dc.DealCost("Deposit", "deposit", 20_000_00, "2026-10-20", how="bank",
                                  payer_path=str(tmp_path / "holdco.amdb")))
    perf = [pfm.performance(pf, h, today)]
    m = mcf.build(pf, perf, today, past=3)
    assert m.n_actual == 4 and m.months[:4] == [(2026, 8), (2026, 9), (2026, 10), (2026, 11)]
    assert m.months[4] == (2026, 12) and len(m.months) == 16
    biz = m.businesses[0]
    assert biz.by_month[1] == 5_000_00 and biz.by_month[2] == -2_000_00       # its bank, at our 50%
    assert m.personal_spend[2] == 300_00                                       # October's groceries
    deal = next(x for x in m.deals if x.name == "Birch Lane")
    assert deal.by_month[2] == -20_000_00                                      # the deposit paid in October
    assert deal.by_month[4 + 1] == -(100_000_00 - 20_000_00)                   # cash to close in January
    ends = m.cash_end
    assert ends[3] == m.cash_start                                             # this month: cash now
    assert ends[2] == m.cash_start - m.net[3]                                  # worked back from it
    assert ends[4] == m.cash_start + m.net[4]
    pf.close()


def test_deals_once_closed_add_their_cash_flow(app, tmp_path):
    from am_accounting import deals as dl

    pf = pfm.Portfolio(tmp_path / "p.ampf")
    today = date(2026, 11, 15)
    dl.save(pf, dl.Deal("Hamilton", stage="Under Contract", noi_cents=120_000_00, closing_date="2027-01-20"))
    dl.save(pf, dl.Deal("Just Looking", stage="New", noi_cents=500_000_00, closing_date="2027-01-01"))
    m = mcf.build(pf, performances=[], today=today)
    (h,) = m.potential
    assert h.name == "Hamilton" and h.by_month[:2] == [0, 0]               # Dec, Jan: not yet
    assert h.by_month[2] == round(h.by_month[2]) and h.by_month[2] != 0      # from February
    assert all(v == h.by_month[2] for v in h.by_month[2:])
    with_ = m.net
    off = mcf.build(pf, performances=[], today=today, with_potential=False)
    assert [a - b for a, b in zip(with_, off.net)] == h.by_month             # counted only when ticked

    from am_accounting.gui.master_cash_flow_page import MasterCashFlowPage

    page = MasterCashFlowPage(pf)
    page.past.setCurrentIndex(0)
    labels = [page.table.item(r, 0).text().strip() for r in range(page.table.rowCount())]
    assert "Hamilton — cash flow once closed" in labels and "Cash flow from deals once closed (counted)" in labels
    page.potential.setChecked(False)
    heads = [page.table.item(r, 0).text() for r in range(page.table.rowCount())]
    assert any("tick Count deals once closed" in x for x in heads)
    pf.close()


def test_firm_deals_always_count(app, tmp_path):
    from am_accounting import deals as dl

    pf = pfm.Portfolio(tmp_path / "p.ampf")
    today = date(2026, 11, 15)
    dl.save(pf, dl.Deal("Firm One", stage="Under Contract", noi_cents=60_000_00, firm_date="2026-11-01",
                        closing_date="2026-12-15"))
    dl.save(pf, dl.Deal("Still Conditional", stage="Under Contract", noi_cents=60_000_00, firm_date="2026-12-01",
                        closing_date="2027-01-15"))
    dl.save(pf, dl.Deal("Waived Early", stage="New", noi_cents=24_000_00, firm_date="2026-11-10",
                        closing_date="2026-12-31", equity_cents=90_000_00))                         # firm, though still at New
    off = mcf.build(pf, performances=[], today=today, with_potential=False)
    by = {x.name: x for x in off.potential}
    assert by["Firm One"].firm and by["Waived Early"].firm and not by["Still Conditional"].firm
    counted = off.potential_total
    assert counted[1] == by["Firm One"].by_month[1] + by["Waived Early"].by_month[1]   # January: the firm ones
    assert by["Still Conditional"].by_month[2] and counted[2] == by["Firm One"].by_month[2] + \
        by["Waived Early"].by_month[2]                                            # conditional one left out
    assert any(x.name == "Waived Early" for x in off.deals)                    # its cash to close too
    pf.close()


def test_cash_coming_in_and_going_out(app, tmp_path):
    from am_accounting import coming_up as cu

    pf = pfm.Portfolio(tmp_path / "p.ampf")
    h = pfm.Holding("Maple Court", "Real estate", ownership_pct=50)
    pf.save_holding(h)
    pfm.save_projections(pf, h.id, [pfm.Projection(2027, revenue=1_200_000_00, opex=600_000_00, nonop=120_000_00,
                                                   capex=120_000_00)])
    lines = pfi.budget_lines(pf, 2027)
    for ln in lines:
        ln.budget = {"Salary / employment": 6_000_00, "Groceries": 1_000_00}.get(ln.category, 0)
    pfi.save_budget_lines(pf, lines, 2027)
    cu.add(pf, cu.Item("2027-02-10", "Sale of a lot", "Maple Court", 40_000_00))
    m = mcf.build(pf, performances=[pfm.performance(pf, h, date(2026, 12, 15))], today=date(2026, 12, 15))
    jan, feb = 0, 1
    assert m.cash_in[jan] == 50_000_00 + 6_000_00                  # revenue at our 50% ÷ 12 + your salary
    assert m.cash_in[feb] == 50_000_00 + 6_000_00 + 40_000_00      # and the sale coming in
    assert m.cash_out[jan] == m.net[jan] - m.cash_in[jan]
    assert m.cash_out[jan] == -(25_000_00 + 5_000_00 + 5_000_00 + 1_000_00)   # costs at 50% ÷ 12, groceries

    from am_accounting.gui.master_cash_flow_page import MasterCashFlowPage

    page = MasterCashFlowPage(pf, lambda: [pfm.performance(pf, h, date.today())])
    page.past.setCurrentIndex(0)
    labels = [page.table.item(r, 0).text() for r in range(page.table.rowCount())]
    assert labels.index("Cash coming in") < labels.index("Cash going out") < labels.index("Net cash flow")
    pf.close()


def test_backups_are_never_pulled_in_as_holdings(tmp_path):
    from am_accounting.books import Books, CompanyProfile
    from am_accounting.companies import CompanyRegistry

    reg = CompanyRegistry(tmp_path / "companies.json", tmp_path / "Companies")
    op = reg.create(CompanyProfile("Maple Ltd"))
    backup = tmp_path / "Companies" / "Backups" / "Daily" / "Maple Ltd 2026-11-29.amdb"
    backup.parent.mkdir(parents=True)
    Books.open(op).close()
    backup.write_bytes(op.read_bytes())
    pf = pfm.Portfolio(tmp_path / "p.ampf")
    added = pfm.sync_operating_companies(pf, [("Maple Ltd", str(op), "operating"),
                                              ("Maple Ltd", str(backup), "operating")])
    assert added == ["Maple Ltd"] and [h.name for h in pf.holdings()] == ["Maple Ltd"]
    pf.close()
