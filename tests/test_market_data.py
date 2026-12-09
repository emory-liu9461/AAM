import json
from datetime import date, datetime

import pytest
from PySide6.QtWidgets import QApplication

from am_accounting import market_data as md
from am_accounting import portfolio as pfm


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


BOC = {"observations": [
    {"d": "2025-11-28", "V39079": {"v": "2.75"}, "BD.CDN.5YR.DQ.YLD": {"v": "3.10"}},
    {"d": "2026-11-02", "V39079": {"v": "2.75"}, "V80691311": {"v": "4.95"}},
    {"d": "2026-11-27", "V39079": {"v": "2.50"}, "V80691311": {"v": "4.70"}, "V80691335": {"v": "6.19"},
     "BD.CDN.5YR.DQ.YLD": {"v": "3.46"}},
    {"d": "2026-12-08", "V39079": {"v": "2.50"}, "BD.CDN.5YR.DQ.YLD": {"v": "3.48"}, "BD.CDN.2YR.DQ.YLD": {"v": "3.35"},
     "BD.CDN.10YR.DQ.YLD": {"v": "3.71"}, "BD.CDN.LONG.DQ.YLD": {"v": "4.10"}, "FXUSDCAD": {"v": "1.4256"}},
]}


MONTHLY = {14100287: 6.5, 14100460: 7.5, 34100156: 22.0, 36100434: 2_380_000.0}   # value; CPI below


def _statcan(body):
    out = []
    for req in json.loads(body):
        pid, coord = req["productId"], req["coordinate"]
        scale = 0
        if pid == 18100205:
            pts = [("2025-10-01", 110.0), ("2026-09-01", 105.0), ("2026-10-01", 104.7)]
        elif pid == 46100092:
            pts = [("2025-04-01", 2200.0), ("2026-01-01", 2110.0), ("2026-04-01", 2090.0)]
        elif pid == 34100133:
            pts = [("2024-01-01", 1979.0), ("2025-01-01", 2056.0)]
        elif pid == 34100127:                    # vacancy
            pts = [("2024-01-01", 2.5), ("2025-01-01", 3.0)]
        elif pid == 18100004:                    # CPI: 2025-10 165.3 … 2026-10 170.4
            pts = [("2025-09-01", 164.9), ("2025-10-01", 165.3), ("2026-09-01", 170.0), ("2026-10-01", 170.4)]
        else:
            scale = {34100156: 3, 36100434: 6}.get(pid, 0)
            pts = [("2026-09-01", MONTHLY[pid] - 0.1), ("2026-10-01", MONTHLY[pid])]
        out.append({"status": "SUCCESS", "object": {"productId": pid, "coordinate": coord.replace(".0", "", 3),
                                                     "vectorDataPoint": [{"refPer": r, "value": v,
                                                                          "scalarFactorCode": scale}
                                                                         for r, v in pts]}})
    return out


FRED = {"SP500": [("2025-12-31", "6800.5"), ("2026-11-27", "7344.7"), ("2026-12-08", "7257.08")],
        "DCOILWTICO": [("2026-11-27", "83.44"), ("2026-11-30", "82.77"), ("2026-12-01", "86.72"), ("2026-12-02", "")],
        "DCOILBRENTEU": [("2026-12-01", "98.28")], "DGS10": [("2026-12-07", "5.01")],
        "SPASTT01CAM661N": [("2026-10-01", "249.6663")]}


def fake_get(url, body=None):
    if "bankofcanada" in url:
        assert "start_date=" in url and "V39079" in url
        return BOC
    if "fred.stlouisfed.org" in url:
        sid = url.split("id=")[1].split("&")[0]
        return f"observation_date,{sid}\n" + "\n".join(f"{d},{v}" for d, v in FRED[sid])
    assert "statcan" in url
    return _statcan(body)


def test_parse_and_store(tmp_path):
    pf = pfm.Portfolio(tmp_path / "p.ampf")
    n, problems = md.refresh(pf, date(2026, 12, 9), get=fake_get)
    assert not problems and n > 0
    pol = md.points(pf, "boc_policy")
    assert [(p.period, p.value) for p in pol] == [("2025-11", 2.75), ("2026-11", 2.5), ("2026-12", 2.5)]
    assert pol[1].as_of == "2026-11-27"                     # the month's latest day
    lt = md.latest(pf, "goc_5y")
    assert (lt.period, lt.value, lt.previous) == ("2026-12", 3.48, 3.46)
    assert md.fmt_change(lt.series, lt.change(lt.previous)) == "+2 bps"
    rent = md.latest(pf, "rent_1br")
    assert rent.period == "2026-Q2" and rent.previous == 2110 and rent.year_ago == 2200
    assert md.fmt_change(rent.series, rent.change(rent.year_ago)) == "−5.0%"
    assert md.latest(pf, "cmhc_2br").period == "2025"
    infl = md.latest(pf, "cpi_canada")
    assert (infl.period, infl.value) == ("2026-10", 3.09) and md.fmt_value(infl.series, infl.value) == "3.1%"
    assert md.points(pf, "cpi_canada")[0].period == "2026-09"              # the CPI a year before is needed
    starts = md.latest(pf, "starts_toronto")
    assert starts.value == 22_000 and md.fmt_value(starts.series, starts.value) == "22,000"   # given in thousands
    assert md.fmt_value(md.BY_KEY["gdp_canada"], md.latest(pf, "gdp_canada").value) == "$2.38T"
    wti = md.points(pf, "wti")
    assert [(p.period, p.value, p.as_of) for p in wti] == [("2026-11", 82.77, "2026-11-30"),
                                                           ("2026-12", 86.72, "2026-12-01")]   # blank days skipped
    sp = md.latest(pf, "sp500")
    assert sp.previous == 7344.7 and sp.year_ago == 6800.5                 # Dec 2025 a year before
    assert md.fmt_value(md.BY_KEY["usdcad"], 1.4256) == "C$1.4256" and md.fmt_value(wti and md.BY_KEY["wti"],
                                                                                         86.72) == "US$86.72"
    nh = md.latest(pf, "nhpi_toronto")
    assert nh.period == "2026-10" and nh.year_ago == 110.0
    assert md.period_label("2026-10") == "Oct 2026" and md.period_label("2026-Q2") == "Q2 2026"
    assert md.refresh(pf, date(2026, 12, 9), get=fake_get)[0] == 0       # nothing new the second time
    assert md.last_update(pf) is not None


def test_a_source_down_keeps_what_was_there(tmp_path):
    pf = pfm.Portfolio(tmp_path / "p.ampf")
    md.refresh(pf, get=fake_get)

    def down(url, body=None):
        if "bankofcanada" in url:
            raise OSError("no connection")
        return fake_get(url, body)

    n, problems = md.refresh(pf, get=down)
    assert problems == ["Bank of Canada: no connection"]
    assert md.latest(pf, "prime").value == 4.70
    tries = []

    def busy_once(url, body=None):                 # FRED now and then answers with a busy page: tried again
        if "fred" in url:
            tries.append(url)
            if len(tries) == 1:
                return "<html>busy</html>"
        return fake_get(url, body)

    n, problems = md.refresh(pf, get=busy_once)
    assert not problems and len(tries) == len([s for s in md.SERIES if s.fetch and s.fetch[0] == "fred"]) + 1

    def fred_down(url, body=None):
        if "fred" in url:
            raise OSError("timed out")
        return fake_get(url, body)

    n, problems = md.refresh(pf, get=fred_down)
    assert problems == ["FRED: couldn't reach it (timed out)"]           # one try (and once more), not each series
    assert md.latest(pf, "wti").value == 86.72                          # the figures pulled last stay


def test_how_often(tmp_path):
    pf = pfm.Portfolio(tmp_path / "p.ampf")
    assert md.frequency(pf) == "daily" and md.due(pf)
    md.store(pf, {"prime": [md.Point("2026-12", 4.7)]}, when=datetime(2026, 12, 9, 8, 0))
    assert not md.due(pf, datetime(2026, 12, 9, 20, 0))
    assert md.due(pf, datetime(2026, 12, 10, 8, 0))
    md.set_frequency(pf, "weekly")
    assert not md.due(pf, datetime(2026, 12, 12, 8, 0)) and md.due(pf, datetime(2026, 12, 16, 8, 0))
    md.set_frequency(pf, "off")
    assert not md.due(pf, datetime(2027, 6, 1))
    with pytest.raises(ValueError):
        md.set_frequency(pf, "hourly")


def test_trreb_entered_and_imported(tmp_path):
    pf = pfm.Portfolio(tmp_path / "p.ampf")
    md.enter_month(pf, "2026-10", {"trreb_avg": 1_050_000, "trreb_sales": 5_400, "trreb_listings": None})
    assert md.latest(pf, "trreb_avg").value == 1_050_000 and not md.points(pf, "trreb_listings")
    with pytest.raises(ValueError):
        md.enter_month(pf, "2026-10", {"prime": 5.0})          # pulled in, not entered
    csv = tmp_path / "trreb.csv"
    csv.write_text("Month,Average Price,Benchmark,Sales,New Listings\n"
                   "Oct 2025,\"$1,135,000\",\"1,070,000\",\"6,100\",\"14,200\"\n"
                   "2026-11,\"$1,020,000\",,\"4,900\",\"9,800\"\n")
    assert md.import_csv(pf, csv) == 2
    lt = md.latest(pf, "trreb_avg")
    assert lt.period == "2026-11" and lt.previous == 1_050_000 and lt.year_ago is None
    assert md.latest(pf, "trreb_benchmark").value == 1_070_000
    assert md.fmt_value(lt.series, lt.value) == "$1,020,000"
    bad = tmp_path / "bad.csv"
    bad.write_text("When,Thing\nx,1\n")
    with pytest.raises(ValueError):
        md.import_csv(pf, bad)


def test_market_data_page(app, tmp_path, monkeypatch):
    from am_accounting.gui import market_data_page as mdp

    pf = pfm.Portfolio(tmp_path / "p.ampf")
    page = mdp.MarketDataPage(pf)
    assert not page.timer.isActive()                          # no fetching by itself in the tests
    assert page.tiles["prime"].value.text() == "—" and "Not updated" in page.last.text()
    assert page.tiles["trreb_avg"].enter is not None and page.tiles["prime"].enter is None
    got, problems = md.fetch_all(date(2026, 12, 9), get=fake_get)
    page._fetched((got, problems))                            # as the background job hands it back
    assert page.tiles["prime"].value.text() == "4.70%"
    assert "−25 bps" in page.tiles["boc_policy"].changes.text()  # vs a year ago (Nov 2025: no Dec)
    assert page.heads["wti"][0].text() == "US$86.72" and page.heads["cpi_canada"][0].text() == "3.1%"
    assert "#6b7380" in page.tiles["wti"].changes.text().split("vs last month")[1][:60]   # oil: neither good nor bad
    assert "#b3261e" in page.tiles["unemp_toronto"].changes.text()          # unemployment up: bad news
    assert "+0.1 pts" in page.tiles["unemp_toronto"].changes.text()          # points, not basis points
    assert "as of" in page.tiles["wti"].when.text() and "as of" not in page.tiles["canada_shares"].when.text()
    assert page.tiles["rent_2br"].value.text() == "$2,090" and "Q2 2026" in page.tiles["rent_2br"].when.text()
    assert "Up to date" in page.status.text()
    page._fetched(({}, ["Bank of Canada: timed out"]))
    assert "Couldn't update" in page.status.text() and page.tiles["prime"].value.text() == "4.70%"
    page.pick.setCurrentIndex(page.pick.findData("boc_policy"))
    assert page.table.rowCount() == 3 and page.table.item(0, 1).text() == "2.50%"
    assert not page.delete_btn.isEnabled()
    md.enter_month(pf, "2026-11", {"trreb_avg": 1_020_000})
    page.pick.setCurrentIndex(page.pick.findData("trreb_avg"))
    assert page.delete_btn.isEnabled() and page.table.rowCount() == 1
    page.table.selectRow(0)
    monkeypatch.setattr(mdp, "confirm", lambda *a: True)
    page.delete_point()
    assert page.table.rowCount() == 0
    page.freq.setCurrentIndex(page.freq.findData("weekly"))
    assert md.frequency(pf) == "weekly"
    page.chart = page.tiles["prime"].chart
    page.resize(1200, 900)
    page.grab()                                               # paints without errors
    page.close()


def test_market_button_at_the_top(app, tmp_path):
    from am_accounting.books import CompanyProfile
    from am_accounting.companies import CompanyRegistry
    from am_accounting.gui.main_window import MainWindow

    reg = CompanyRegistry(tmp_path / "companies.json", tmp_path / "Companies")
    op = str(reg.create(CompanyProfile("Lakeshore Apartments LP")))
    w = MainWindow(op, registry=reg)
    w.set_mode("assets")
    v = w.asset_view
    v.market_btn.click()
    assert v.tabs.currentWidget() is v.market_page and v.market_btn.isChecked()
    assert not v.summary_btn.isChecked() and v.tabs.tabBar().isHidden()
    assert not v.portfolio_bar.isVisible()
    v.summary_btn.click()
    assert not v.market_btn.isChecked()
    w.close()
