"""Property manager reports: read (any layout), suggested lines, approved and posted to the books."""

from datetime import date

import pytest
from PySide6.QtWidgets import QApplication

from am_accounting import pm_reports as pmr
from am_accounting.books import Books, CompanyProfile, ParsedTransaction
from am_accounting.companies import CompanyRegistry


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


# one manager's layout: a CSV with month and year-to-date columns
CSV = """Owner Statement,Maple Court Apartments
Period,10/01/2026 - 10/31/2026
Description,Month,Year to date
Rent - Unit 101,"1,850.00","18,500.00"
Rent - Unit 102,"1,900.00","19,000.00"
Laundry income,120.00,"1,180.00"
Total income,"3,870.00","38,680.00"
Management fee (5%),(193.50),"(1,934.00)"
Plumbing repair - unit 102,(412.00),(980.00)
Hydro - common area,(98.25),(940.10)
Mystery charge,(25.00),(25.00)
Total expenses,(728.75),"(3,879.10)"
Owner distribution,"3,141.25","34,800.90"
"""

# another manager's layout: plain text lines (as read from a PDF)
TEXT = """ACME PROPERTY MANAGEMENT
STATEMENT FOR OCTOBER 2026
Rental income collected            $4,200.00
Parking                              $150.00
Snow removal contract               -$300.00
Insurance premium                   -$210.00
Property tax instalment             -$650.00
Reserve held                         $500.00
Net to owner                       $2,690.00
"""


def _books(tmp_path):
    reg = CompanyRegistry(tmp_path / "companies.json", tmp_path / "Companies")
    return Books.open(reg.create(CompanyProfile("Maple Court Ltd")))


def test_reads_and_suggests_any_layout(tmp_path):
    books = _books(tmp_path)
    f = tmp_path / "maple october.csv"
    f.write_text(CSV)
    rep = pmr.read(books, f)
    assert rep.period_end == date(2026, 10, 31) and not rep.error
    by = {ln.label: ln for ln in rep.lines}
    assert by["Rent - Unit 101"].kind == "income" and by["Rent - Unit 101"].amount == 1_850_00   # this month
    assert by["Rent - Unit 101"].account_name == "Rental Income" or by["Rent - Unit 101"].account_id
    assert by["Laundry income"].kind == "income"
    assert by["Management fee (5%)"].kind == "expense" and by["Management fee (5%)"].negative
    assert by["Plumbing repair - unit 102"].kind == "expense"               # repair, though it says unit
    assert by["Hydro - common area"].kind == "expense"
    assert by["Total income"].kind == "skip" and not by["Total income"].use
    assert by["Owner distribution"].kind == "distribution"
    assert by["Mystery charge"].why == "" and by["Mystery charge"].kind == "expense"   # not recognized: by its sign
    assert rep.total("income") == 3_870_00 and rep.total("expense") == 728_75
    assert rep.difference == 0                                                # it adds up
    text = pmr.parse_lines(TEXT.splitlines())
    pmr.suggest(books, text)
    kinds = {ln.label: ln.kind for ln in text}
    assert kinds["Rental income collected"] == "income" and kinds["Parking"] == "income"
    assert kinds["Snow removal contract"] == kinds["Insurance premium"] == kinds["Property tax instalment"] == "expense"
    assert kinds["Net to owner"] == "distribution"
    assert pmr._period_end(TEXT.splitlines()) == date(2026, 10, 31)         # "October 2026"
    books.close()


def test_post_match_deposit_learn_and_undo(tmp_path):
    books = _books(tmp_path)
    bank = books.account_by_code("1000").id
    books.import_transactions(bank, [ParsedTransaction(date(2026, 11, 4), "ACME PROP MGMT EFT", 3_141_25)])
    f = tmp_path / "maple october.csv"
    f.write_text(CSV)
    rep = pmr.read(books, f)
    for ln in rep.lines:
        if ln.label == "Mystery charge":
            ln.account_id = books.account_by_code("6450").id                  # you chose Repairs
    res = pmr.post(books, rep)
    assert res["net"] == 3_141_25 and res["deposit"] is not None
    clearing = next(a for a in books.accounts() if a.name == pmr.CLEARING)
    assert books.transaction(res["deposit"].id).category_id == clearing.id    # the deposit clears it
    rental = next(a for a in books.accounts() if a.name == "Rental Income")
    tb = books.ledger_totals()
    assert tb[rental.id] == -3_750_00                                          # credited (income)
    assert tb[clearing.id] == 0                                                # net in, deposit out: cleared
    with pytest.raises(ValueError):
        pmr.post(books, pmr.read(books, f))                                    # not twice
    nxt = tmp_path / "maple november.csv"
    nxt.write_text(CSV.replace("10/31/2026", "11/30/2026").replace("10/01/2026", "11/01/2026"))
    again = {ln.label: ln for ln in pmr.read(books, nxt).lines}
    assert again["Mystery charge"].why == "learned" and again["Mystery charge"].account_id == \
        books.account_by_code("6450").id                                       # remembered
    (row,) = pmr.posted(books)
    pmr.undo(books, row["id"])
    assert pmr.posted(books) == [] and books.transaction(res["deposit"].id).category_id is None
    books.close()


def test_review_dialog(app, tmp_path, monkeypatch):
    import am_accounting.gui.pm_reports_page as page
    from am_accounting.gui.pm_reports_page import ReviewDialog

    said = []
    monkeypatch.setattr(page, "error", lambda *a: said.append(a[1]))

    books = _books(tmp_path)
    f = tmp_path / "r.csv"
    f.write_text(CSV)
    rep = pmr.read(books, f)
    dlg = ReviewDialog(books, rep)
    assert "difference $0.00" in dlg.check.text()
    dlg.which.setCurrentIndex(1)                                               # year-to-date column
    assert rep.total("income") == 38_680_00
    dlg.which.setCurrentIndex(0)
    i = next(i for i, ln in enumerate(rep.lines) if ln.label == "Mystery charge")
    assert not dlg.approve() and said == ["Choose the accounts"]               # it needs an account
    dlg.table.cellWidget(i, 4).setCurrentIndex(dlg.table.cellWidget(i, 4).findData(books.account_by_code("6450").id))
    assert dlg.approve() and dlg.result_info["net"] == 3_141_25
    books.close()


def test_folder_flow_like_the_invoice_dump(tmp_path):
    books = _books(tmp_path)
    base = tmp_path / "Maple Court" / pmr.FOLDER
    pmr.set_folder(books, base)
    base.mkdir(parents=True)
    (base / "Oct statement.csv").write_text(CSV)
    (base / "notes.docx").write_text("not a report")
    assert [p.name for p in pmr.pending(books)] == ["Oct statement.csv"]          # waiting to review
    p = pmr.pending(books)[0]
    rep = pmr.read(books, p)
    for ln in rep.lines:
        if ln.label == "Mystery charge":
            ln.use = False
    res = pmr.post(books, rep, p)
    filed = base / res["filed"]
    assert res["filed"] == "Posted/2026/2026-10/2026-10-31 Property Manager Report – Oct statement.csv"
    assert filed.exists() and not p.exists() and pmr.pending(books) == []
    elsewhere = tmp_path / "Downloads" / "Nov statement.csv"                       # picked from anywhere: copied in
    elsewhere.parent.mkdir()
    elsewhere.write_text(CSV.replace("10/31/2026", "11/30/2026"))
    inside = pmr.bring_in(books, elsewhere)
    assert inside.parent == base and elsewhere.exists() and [x.name for x in pmr.pending(books)] == [inside.name]
    (row,) = pmr.posted(books)
    pmr.undo(books, row["id"])                                                      # back to review
    assert (base / "Oct statement.csv").exists() and not filed.exists()
    assert sorted(x.name for x in pmr.pending(books)) == ["Nov statement.csv", "Oct statement.csv"]
    books.close()
