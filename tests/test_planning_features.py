from datetime import date
from types import SimpleNamespace as NS

import pytest
from PySide6.QtWidgets import QApplication

from am_accounting import coming_up as cu
from am_accounting import market_data as md
from am_accounting import month_close as mc
from am_accounting import operations as ops
from am_accounting import personal_planning as pp
from am_accounting import planning as pl
from am_accounting import portfolio as pfm
from am_accounting import recurring as rc
from am_accounting.books import Books


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def _books(tmp_path):
    b = Books.open(tmp_path / "co.amdb")
    bank = b.bank_accounts()[0]
    exp = next(a for a in b.accounts() if a.type == "expense")
    liab = next(a for a in b.accounts() if a.type == "liability")
    return b, bank, exp, liab


# ---- month-end close and recurring entries ----

def test_close_locks_the_month_everywhere(tmp_path):
    b, bank, exp, _ = _books(tmp_path)
    tx = b.add_manual_transaction(bank.id, "2026-01-30", "Hydro", -12000)
    ck = {c.item: c for c in mc.checklist(b, "2026-01")}
    assert not ck["Every bank transaction categorized"].ok
    assert ck["Statements imported to the end of the month"].ok and ck["The ledger balances"].ok
    with pytest.raises(ValueError, match="Not done yet"):
        mc.close_month(b, "2026-01")
    b.set_category(tx, exp.id)
    for item in mc.MANUAL_ITEMS:
        mc.tick(b, "2026-01", item, who="tester")
    assert all(c.ok for c in mc.checklist(b, "2026-01"))
    assert mc.close_month(b, "2026-01") == date(2026, 1, 31)
    with pytest.raises(Exception, match="PERIOD LOCKED"):           # adding, changing, deleting: all refused
        b.add_manual_transaction(bank.id, "2026-01-15", "Late", -500)
    with pytest.raises(Exception, match="PERIOD LOCKED"):
        b.set_category(tx, None)
    with pytest.raises(Exception, match="PERIOD LOCKED"):
        b.add_journal_entry("2026-01-31", "Accrual", [(exp.id, 100, 0), (bank.id, 0, 100)])
    b.add_manual_transaction(bank.id, "2026-02-01", "Fine", -500)    # the next month is open
    b.close()
    b = Books.open(tmp_path / "co.amdb")                              # kept in the file
    assert mc.lock_date(b) == date(2026, 1, 31) and mc.is_locked(b, "2026-01-02")
    with pytest.raises(ValueError, match="already closed"):
        mc.close_month(b, "2026-01")
    assert mc.reopen(b, "2026-01") is None
    b.set_category(tx, None)
    mc.tick(b, "2026-01", mc.MANUAL_ITEMS[0], False)
    assert not {c.item: c for c in mc.checklist(b, "2026-01")}[mc.MANUAL_ITEMS[0]].ok
    assert mc.months(b, date(2026, 3, 5)) == ["2026-03", "2026-02", "2026-01"]


def test_recurring_entries_post_once_and_skip_closed_months(tmp_path):
    b, bank, exp, liab = _books(tmp_path)
    b.add_manual_transaction(bank.id, "2026-01-02", "Start", 100_00, category_id=exp.id)
    with pytest.raises(ValueError, match="balance"):
        rc.save(b, rc.Recurring("Bad", [(exp.id, 100, 0), (liab.id, 0, 90)], start="2026-01-01"))
    r = rc.Recurring("Depreciation", [(exp.id, 500_00, 0), (liab.id, 0, 500_00)], "M", 31, "2026-01-31",
                     end_date="2026-06-30")
    rc.save(b, r)
    q = rc.Recurring("Insurance", [(exp.id, 1200_00, 0), (liab.id, 0, 1200_00)], "Q", 15, "2026-01-15")
    rc.save(b, q)
    assert [d.isoformat() for d in rc.dates(r, date(2026, 12, 31))] == [
        "2026-01-31", "2026-02-28", "2026-03-31", "2026-04-30", "2026-05-31", "2026-06-30"]
    assert [d.isoformat() for d in rc.dates(q, date(2026, 12, 31))] == [
        "2026-01-15", "2026-04-15", "2026-07-15", "2026-10-15"]
    mc.close_month(b, "2026-01", force=True)
    due = rc.due(b, date(2026, 4, 30))
    assert [(x.name, d.isoformat()) for x, d in due] == [("Depreciation", "2026-02-28"), ("Depreciation", "2026-03-31"),
                                                         ("Insurance", "2026-04-15"), ("Depreciation", "2026-04-30")]
    assert rc.post_due(b, date(2026, 4, 30)) == 4 and rc.due(b, date(2026, 4, 30)) == []
    assert rc.post_due(b, date(2026, 4, 30)) == 0                      # never twice
    ck = {c.item: c for c in mc.checklist(b, "2026-05")}
    assert not ck["Recurring entries posted"].ok and "1 due" in ck["Recurring entries posted"].detail
    assert rc.next_date(b, r, date(2026, 5, 1)) == date(2026, 5, 31)
    entry = next(e for e in b.journal_entries(kind="manual") if e["date"] == "2026-04-30")
    b.delete_journal_entry(entry["id"])                               # deleting a posting makes it due again
    assert [d.isoformat() for _x, d in rc.due(b, date(2026, 4, 30))] == ["2026-04-30"]


def test_close_and_recurring_windows(app, tmp_path, monkeypatch):
    from am_accounting.gui import close_dialog as cd

    monkeypatch.setattr(cd, "info", lambda *a: None)
    monkeypatch.setattr(cd, "error", lambda *a: (_ for _ in ()).throw(AssertionError(a[-1])))

    b, bank, exp, liab = _books(tmp_path)
    b.add_manual_transaction(bank.id, "2026-01-28", "Rent", 2000_00, category_id=exp.id)
    rc.save(b, rc.Recurring("Fee", [(exp.id, 100_00, 0), (liab.id, 0, 100_00)], "M", 1, "2026-01-01"))
    dlg = cd.MonthCloseDialog(b, today=date(2026, 2, 10))
    assert dlg.month.currentData() == "2026-01"
    assert dlg.table.rowCount() == 4 + len(mc.MANUAL_ITEMS)
    row = next(i for i, c in enumerate(dlg.checks) if not c.auto)
    dlg._clicked(row, 1)
    assert dlg.checks[row].ok
    mc.close_month(b, "2026-01", force=True)
    dlg.fill()
    assert not dlg.close_btn.isEnabled() and dlg.reopen_btn.isEnabled() and "Jan 31, 2026" in dlg.lock.text()
    rd = cd.RecurringDialog(b, today=date(2026, 3, 5))
    assert rd.table.rowCount() == 1 and "2 postings due" in rd.due_label.text()   # Feb 1, Mar 1 (Jan is closed)
    rd.post()
    assert "Nothing due" in rd.due_label.text()
    ed = cd.RecurringEditor(b, None, rd)
    ed.name.setText("Snow contract")
    ed.lines.cellWidget(0, 0).setCurrentIndex(ed.lines.cellWidget(0, 0).findData(exp.id))
    ed.lines.item(0, 1).setText("250.00")
    ed.lines.cellWidget(1, 0).setCurrentIndex(ed.lines.cellWidget(1, 0).findData(liab.id))
    ed.lines.item(1, 2).setText("250.00")
    ed.save()
    assert any(x.name == "Snow contract" and x.amount == 250_00 for x in rc.all_entries(b))
    for w in (dlg, rd, ed):
        w.close()


# ---- planning ----

def _portfolio(tmp_path):
    pf = pfm.Portfolio(tmp_path / "p.ampf")
    hid = pf.save_holding(pfm.Holding("Maple Court", type="Real estate"))
    md.save_points(pf, "goc_5y", [md.Point("2026-11", 3.0, "2026-11-28")])
    md.enter_quarter(pf, "2026-Q3", {"cap_multires": 4.5})
    return pf, hid


def test_debt_renewals_at_market(tmp_path):
    pf, hid = _portfolio(tmp_path)
    pfm.save_loan(pf, hid, pfm.Loan("First Bank", "Mortgage", 1_000_000_00, rate_pct=2.5, start_date="2022-01-01",
                                    term_months=60, amort_months=300))
    pfm.save_loan(pf, hid, pfm.Loan("Credit Union", "Term loan", 200_000_00, rate_pct=6.0, start_date="2025-06-01",
                                    term_months=120, amort_months=120))
    p = pl.debt_plan(pf, date(2026, 12, 1), with_books=False)
    assert p.renewal_rate == pytest.approx(4.5) and p.spread == pl.DEFAULT_SPREAD
    first = p.rows[0]
    assert first.lender == "First Bank" and first.maturity == "2027-01-01" and first.months_left == 1 and first.soon
    assert 0 < first.balance_at_maturity < 1_000_000_00
    assert first.new_payment > first.payment and first.annual_change > 0      # 2.5% → 4.5%: payments go up
    assert not p.rows[1].soon
    assert p.maturing_soon == first.balance and p.annual_change_soon == first.annual_change
    pl.set_spread(pf, 1.0)
    assert pl.debt_plan(pf, date(2026, 12, 1), with_books=False).renewal_rate == pytest.approx(4.0)
    with pytest.raises(ValueError):
        pl.set_spread(pf, 20)


def test_valuation_at_the_market_cap_rate(tmp_path):
    pf, _ = _portfolio(tmp_path)
    perfs = [NS(holding=NS(name="Maple Court", type="Real estate", sector="", status="active"),
                financials=NS(ebitda_ltm=450_000_00, error=""), company_value=9_000_000_00, debt=6_000_000_00,
                share=1.0),
             NS(holding=NS(name="No Books", type="Real estate", sector="", status="active"), financials=None,
                company_value=None, debt=0, share=1.0),
             NS(holding=NS(name="Widgets", type="Operating company", sector="", status="active"),
                financials=NS(ebitda_ltm=1, error=""), company_value=1, debt=0, share=1.0)]
    v = pl.valuation_plan(pf, perfs)
    assert v.market_cap == 4.5 and v.left_out == ["No Books"] and len(v.rows) == 1
    r = v.rows[0]
    mid = pl.CAP_STEPS.index(0.0)
    assert r.values[mid] == 10_000_000_00 and r.equity(mid) == 4_000_000_00
    assert r.implied_cap == pytest.approx(5.0)
    assert r.values[0] > r.values[mid] > r.values[-1]                  # lower cap rate, higher value
    assert pl.valuation_plan(pf, perfs, 5.0).rows[0].values[mid] == 9_000_000_00


def test_lease_expiries_and_loss_to_lease(tmp_path):
    pf, hid = _portfolio(tmp_path)
    md.save_points(pf, "rent_1br", [md.Point("2026-Q3", 2400.0, "2026-09-01")])
    for u in (ops.Unit("101", "A. Tenant", "1 Bed", rent_cents=2000_00, market_cents=2300_00, lease_end="2027-03-31"),
              ops.Unit("102", "B. Tenant", "1 Bed", rent_cents=1800_00, lease_end="2026-10-31"),
              ops.Unit("103", "C. Tenant", "2 Bed", rent_cents=2500_00, market_cents=2600_00, lease_end="MTM"),
              ops.Unit("104", "D. Tenant", "2 Bed", rent_cents=2500_00, market_cents=2600_00, lease_end="2030-01-31"),
              ops.Unit("105", "", "1 Bed", status="Vacant", market_cents=2300_00)):
        ops.save_unit(pf, hid, u)
    lp = pl.lease_plan(pf, date(2026, 12, 1))
    assert lp.units == 5 and lp.occupied == 4 and lp.mtm == 1
    assert [x.unit for x in lp.rows] == ["102", "101"] and [x.unit for x in lp.ended] == ["102"]
    assert lp.rows[0].market == 2400_00 and lp.rows[0].market_source == "Toronto asking rent"
    assert lp.loss_to_lease == 300_00 + 600_00 + 100_00 + 100_00
    assert lp.by_quarter == {"2027-Q1": 1}


def test_capital_plan_by_year_and_on_coming_up(tmp_path):
    pf, hid = _portfolio(tmp_path)
    with pytest.raises(ValueError):
        pl.save_capital_item(pf, pl.CapitalItem(hid, " "))
    pl.save_capital_item(pf, pl.CapitalItem(hid, "Roof", 2007, 20, 180_000_00))               # due 2027-01
    pl.save_capital_item(pf, pl.CapitalItem(hid, "Boiler", 2000, 25, 90_000_00))              # 2025: overdue
    pl.save_capital_item(pf, pl.CapitalItem(hid, "Windows", 2020, 30, 400_000_00, planned="2029-06"))
    items = pl.capital_items(pf)
    assert [i.component for i in items] == ["Boiler", "Roof", "Windows"] and items[2].due == "2029-06"
    ys, by, overdue = pl.capital_by_year(pf, date(2026, 12, 1))
    assert ys[0] == 2026 and overdue == 90_000_00
    assert by["Maple Court"][ys.index(2027)] == 180_000_00 and by["Maple Court"][ys.index(2029)] == 400_000_00
    items = [x for x in cu.coming_up(pf, date(2026, 12, 1), months=3) if x.source == "Capital plan"]
    assert sorted((x.item, x.date, x.amount) for x in items) == [
        ("Boiler (capital plan)", "2026-12-01", -90_000_00), ("Roof (capital plan)", "2027-01-01", -180_000_00)]
    pl.delete_capital_item(pf, items and pl.capital_items(pf)[0].id)
    assert len(pl.capital_items(pf)) == 2


def test_planning_page(app, tmp_path, monkeypatch):
    from am_accounting.gui import planning_page as pp_page

    monkeypatch.setattr(pp_page, "error", lambda *a: (_ for _ in ()).throw(AssertionError(a[-1])))

    pf, hid = _portfolio(tmp_path)
    pfm.save_loan(pf, hid, pfm.Loan("First Bank", "Mortgage", 1_000_000_00, rate_pct=2.5, start_date="2022-01-01",
                                    term_months=60, amort_months=300))
    ops.save_unit(pf, hid, ops.Unit("101", "A. Tenant", "1 Bed", rent_cents=2000_00, market_cents=2300_00,
                                    lease_end="2027-03-31"))
    pl.save_capital_item(pf, pl.CapitalItem(hid, "Roof", 2010, 20, 180_000_00))
    perfs = [NS(holding=NS(name="Maple Court", type="Real estate", sector="", status="active"),
                financials=NS(ebitda_ltm=450_000_00, error=""), company_value=9_000_000_00, debt=6_000_000_00,
                share=1.0)]
    page = pp_page.PlanningPage(pf, performances=lambda: perfs)
    assert page.debt.table.rowCount() == 1 and "First Bank" in page.debt.table.item(0, 1).text()
    assert "renewal rate 4.50%" in page.debt.head.text()
    page.debt.spread.setValue(2.0)
    assert pl.spread(pf) == 2.0 and "renewal rate 5.00%" in page.debt.head.text()
    assert page.valuation.table.rowCount() == 2 and "$10,000,000" in page.valuation.head.text()
    page.valuation.cap.setValue(5.0)
    assert "the cap rate you typed" in page.valuation.head.text()
    assert page.leases.table.rowCount() == 1 and "loss to lease" in page.leases.head.text()
    assert page.capital.table.rowCount() == 1 and page.capital.years.rowCount() == 2
    dlg = pp_page.CapitalItemDialog(pf, None, page)
    dlg.component.setCurrentText("Boiler")
    assert dlg.life.value() == pl.TYPICAL_LIFE["Boiler"]
    dlg.cost.setText("95,000")
    dlg.save()
    page.capital.fill()
    assert page.capital.table.rowCount() == 2
    page.close()


# ---- personal planning ----

def test_tax_estimate_and_salary_or_dividend():
    e = pp.estimate(employment=100_000)
    assert 19_000 < e.income_tax < 23_000 and e.cpp == pytest.approx(4430.45, abs=1)
    assert pp.estimate(employment=200_000).surtax > 0 and pp.estimate(employment=30_000).surtax == 0
    assert pp.health_premium(15_000) == 0 and pp.health_premium(60_000) == 600 and pp.health_premium(300_000) == 900
    assert pp.estimate(employment=100_000, rrsp=10_000).income_tax < e.income_tax
    assert pp.estimate(dividends=50_000).income_tax < pp.estimate(employment=50_000).income_tax
    sal, div = pp.salary_or_dividend(150_000)
    assert sal.paid + sal.employer_cpp == pytest.approx(150_000, abs=1)
    assert div.paid == pytest.approx(150_000 * (1 - pp.RATES["small_business_rate"]))
    assert sal.rrsp_room == pytest.approx(min(sal.paid * 0.18, pp.RRSP_LIMITS[2026]))
    assert div.rrsp_room == 0 and abs(sal.in_pocket - div.in_pocket) < 15_000


def test_rrsp_and_tfsa_room(tmp_path):
    pf = pfm.Portfolio(tmp_path / "p.ampf")
    r = pp.RoomInputs(rrsp_carryforward=10_000, earned_income_last_year=100_000, rrsp_contributed=5_000,
                      birth_year=1990, tfsa_contributed=50_000, tfsa_withdrawn=5_000)
    pp.save_room_inputs(pf, r)
    r = pp.room_inputs(pf)
    assert pp.rrsp_room(r, 2026) == (18_000, 23_000)
    assert pp.rrsp_room(pp.RoomInputs(earned_income_last_year=1_000_000), 2026)[0] == pp.RRSP_LIMITS[2026]
    cum, left = pp.tfsa_room(r, 2026)
    assert cum == 109_000 and left == 109_000 - 50_000 + 5_000                 # 18 in 2008: every year since 2009
    assert pp.tfsa_room(pp.RoomInputs(birth_year=2005), 2026)[0] == 6_500 + 7_000 * 3   # 18 in 2023
    assert pp.tfsa_room(pp.RoomInputs(tfsa_room_override=12_345), 2026) == (0.0, 12_345)


def test_goals(tmp_path):
    pf = pfm.Portfolio(tmp_path / "p.ampf")
    g = pp.Goal("Down payment", target=100_000_00, by="2028-12", saved=40_000_00, monthly=2_000_00, return_pct=0)
    pp.save_goals(pf, [g])
    s = pp.goal_status(pf, pp.goals(pf)[0], date(2026, 12, 1))
    assert s.months == 24 and s.projected == 88_000_00 and not s.on_track
    assert s.needed_monthly == 2_500_00 and s.progress == pytest.approx(0.4)
    g2 = pp.Goal("Grows", target=10_000_00, by="2036-12", saved=10_000_00, return_pct=5)
    assert pp.goal_status(pf, g2, date(2026, 12, 1)).on_track
    linked = pp.Goal("TFSA goal", target=10_000_00, by="2030-01", account="My TFSA", saved=1)
    assert pp.goal_status(pf, linked, date(2026, 12, 1), {"My TFSA": 5_000_00}).saved == 5_000_00


def test_bills_and_reminders(tmp_path):
    pf = pfm.Portfolio(tmp_path / "p.ampf")
    with pytest.raises(ValueError):
        pp.save_bills(pf, [pp.Bill("", due="2026-01-01")])
    pp.save_bills(pf, [pp.Bill("Home insurance", "Insurance", 1_800_00, "2026-01-15", "yearly", 30),
                       pp.Bill("Property tax", "Property tax", 2_000_00, "2026-03-31", "quarterly", 14),
                       pp.Bill("Passport", "Licence / registration", 0, "2027-06-01", "once", 60)])
    today = date(2026, 12, 20)
    up = pp.upcoming(pf, today, 90)
    assert [(u.bill.name, u.when.isoformat()) for u in up] == [("Home insurance", "2026-01-15"),
                                                                ("Property tax", "2026-03-31")]
    assert up[0].overdue                                     # never marked paid: overdue
    pp.mark_paid(pf, 1, today)
    assert pp.next_date(pp.bills(pf)[0]) == date(2027, 1, 15)
    pp.mark_paid(pf, 1, today)
    assert pp.next_date(pp.bills(pf)[0]) == date(2028, 1, 15)
    pp.mark_paid(pf, 2, today)
    assert pp.next_date(pp.bills(pf)[1]) == date(2026, 6, 30)
    assert [u.bill.name for u in pp.reminders(pf, date(2026, 6, 20))] == ["Property tax"]
    pp.mark_paid(pf, 3)
    assert pp.next_date(pp.bills(pf)[2]) is None
    from am_accounting import morning_summary as ms

    pf.close()
    sm = ms.build([], tmp_path / "p.ampf", ms.Settings(), date(2026, 6, 20))
    assert sm.bills_due == [("Property tax", "2026-06-30", 2_000_00)]
    assert "Property tax" in ms.html(sm) and "Property tax" in ms.text(sm)


def test_personal_planning_tabs(app, tmp_path, monkeypatch):
    from am_accounting import personal_finance as pfin
    from am_accounting.gui import personal_planning_page as ppp

    monkeypatch.setattr(ppp, "error", lambda *a: (_ for _ in ()).throw(AssertionError(a[-1])))

    pf = pfm.Portfolio(tmp_path / "p.ampf")
    pfin.add_received(pf, pfin.Received("2026-03-01", "Maple Court", "Salary", 60_000_00))
    pfin.add_received(pf, pfin.Received("2026-06-01", "Maple Court", "Dividend", 20_000_00))
    tax = ppp.TaxTab(pf, today=date(2026, 12, 1))
    assert tax.emp.value() == 60_000 and tax.div.value() == 20_000
    assert "After tax" in tax.est.text() and "In your pocket" in tax.compare.text()
    tax.earned.setValue(100_000)
    assert pp.room_inputs(pf).earned_income_last_year == 100_000 and "$18,000" in tax.room.text()
    goals = ppp.GoalsTab(pf, today=date(2026, 12, 1))
    dlg = ppp.GoalDialog(pf, None, goals)
    dlg.name.setText("Cottage")
    dlg.target.setText("200,000")
    dlg.save()
    pp.save_goals(pf, [dlg.g])
    goals.fill()
    assert goals.table.rowCount() == 1 and goals.table.item(0, 0).text() == "Cottage"
    bills = ppp.BillsTab(pf, today=date(2026, 12, 1))
    pp.save_bills(pf, [pp.Bill("Car insurance", "Insurance", 900_00, "2026-12-10", "yearly", 14)])
    bills.fill()
    assert bills.due_count == 1 and "1</b> due soon" in bills.head.text()
    bills.table.setCurrentCell(0, 0)
    bills.paid()
    assert bills.due_count == 0 and bills.table.item(0, 3).text() == "2027-12-10"
    for w in (tax, goals, bills):
        w.close()


def test_planning_button_and_menu(app, tmp_path, monkeypatch):
    from am_accounting.books import CompanyProfile
    from am_accounting.companies import CompanyRegistry
    from am_accounting.gui import close_dialog as cd
    from am_accounting.gui.main_window import MainWindow

    reg = CompanyRegistry(tmp_path / "companies.json", tmp_path / "Companies")
    op = str(reg.create(CompanyProfile("Lakeshore Apartments LP")))
    w = MainWindow(op, registry=reg)
    opened = []
    monkeypatch.setattr(cd.MonthCloseDialog, "exec", lambda self: opened.append("close"))
    monkeypatch.setattr(cd.RecurringDialog, "exec", lambda self: opened.append("recurring"))
    w.month_close()
    w.recurring_entries()
    assert opened == ["close", "recurring"]
    texts = [a.text() for m in w.menuBar().actions() if m.menu() for a in m.menu().actions()]
    assert "&Month-End Close…" in texts and "Recurring &Entries…" in texts
    w.set_mode("assets")
    v = w.asset_view
    v.planning_btn.click()
    assert v.tabs.currentWidget() is v.planning_page and v.planning_btn.isChecked()
    assert not v.market_btn.isChecked() and v.tabs.tabBar().isHidden()
    v.market_btn.click()
    assert not v.planning_btn.isChecked()
    v.show_personal()
    tabs = [v.personal_page.tabs.tabText(i) for i in range(v.personal_page.tabs.count())]
    assert "Taxes" in tabs and "Goals" in tabs and any(t.startswith("Bills && Renewals") for t in tabs)
    if getattr(v, "_first_settings", None) is not None:      # the first-time Personal Settings window
        v._first_settings.reject()
    w.close()
