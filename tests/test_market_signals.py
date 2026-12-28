import pytest
from PySide6.QtWidgets import QApplication

from am_accounting import market_data as md
from am_accounting import market_signals as ms
from am_accounting import portfolio as pfm


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def months(start_year: int, start_month: int, values: list[float]) -> list[md.Point]:
    out = []
    for i, v in enumerate(values):
        k = start_year * 12 + start_month - 1 + i
        out.append(md.Point(f"{k // 12:04d}-{k % 12 + 1:02d}", v))
    return out


def by_name(c: ms.Call) -> dict[str, ms.Signal]:
    return {s.name: s for s in c.signals}


def hot_market(pf):
    """Leading signals all pointing up: yields falling, vacancy tight and tightening, jobs growing."""
    md.save_points(pf, "trreb_sales", months(2026, 11, [6_000]))
    md.save_points(pf, "trreb_listings", months(2026, 11, [9_000]))
    md.save_points(pf, "trreb_avg", months(2025, 11, [1_000_000] + [1_020_000] * 11 + [960_000]))   # falling now
    md.save_points(pf, "rent_1br", [md.Point("2025-Q2", 2_000), md.Point("2026-Q2", 2_100)])
    md.save_points(pf, "boc_policy", months(2026, 6, [3.0] * 6 + [2.5]))
    md.save_points(pf, "goc_5y", months(2026, 9, [3.6, 3.5, 3.4, 3.2]))
    md.save_points(pf, "goc_10y", months(2026, 12, [3.9]))
    md.save_points(pf, "goc_2y", months(2026, 12, [3.1]))
    md.save_points(pf, "vacancy_toronto", [md.Point("2024", 2.6), md.Point("2025", 1.8)])
    md.save_points(pf, "unemp_toronto", months(2025, 11, [8.0] * 12 + [7.4]))
    md.save_points(pf, "unemp_canada", months(2025, 11, [7.0] * 12 + [6.5]))
    md.save_points(pf, "cpi_canada", months(2026, 10, [2.1]))
    md.save_points(pf, "gdp_canada", months(2025, 9, [2.30] + [2.33] * 11 + [2.36]))
    md.save_points(pf, "canada_shares", months(2025, 10, [200] + [210] * 11 + [230]))
    md.enter_quarter(pf, "2026-Q3", {"cap_multires": 4.5})                # 0.6 pts over the 10-year


def test_leading_signals_call_prices(tmp_path):
    pf = pfm.Portfolio(tmp_path / "p.ampf")
    hot_market(pf)
    c = ms.call(pf)
    s = by_name(c)
    # the leading signals, weighted: bond yields, vacancy and unemployment most
    assert s["5-year bond yield (fixed mortgages)"].signal == ms.GROWTH and s["5-year bond yield (fixed mortgages)"].weight == 3
    assert s["Bank of Canada policy rate"].reading == "−50 bps over 6 months"
    assert s["Toronto rental vacancy"].signal == ms.GROWTH and s["Toronto rental vacancy"].reading == "1.8%"
    assert s["Toronto vacancy trend"].reading == "−0.8 pts on a year before"
    assert s["Toronto unemployment"].weight == 3 and s["Toronto unemployment"].reading.startswith("−0.6 pts")
    assert s["GTA sales-to-new-listings ratio"].reading == "67% (a seller's market)"
    assert s["Cap rate spread (multi-res over the 10-year)"].signal == ms.SLOW
    assert s["Inflation (Canada)"].signal == ms.NEUTRAL
    # prices are the benchmark: shown, not counted
    avg = s["GTA average price"]
    assert avg.group == ms.BENCHMARK and avg.word == "Falling" and not avg.counted and avg.reading.startswith("$960,000")
    assert ms.prices_now(c) is avg                                         # TRREB's average (no benchmark entered)
    assert all(x.group != ms.BENCHMARK for x in c.leading)
    assert c.direction == ms.GROWTH and c.outlook == "Prices likely to rise" and c.score > 0.8
    assert c.counts() == (11, 1, 1)                                         # inflation in its band: neutral
    assert ms.by_area(c.signals)[ms.VACANCY].direction == ms.GROWTH


def test_a_softening_outlook(tmp_path):
    pf = pfm.Portfolio(tmp_path / "p.ampf")
    md.save_points(pf, "goc_5y", months(2026, 9, [3.0, 3.2, 3.4, 3.5]))
    md.save_points(pf, "boc_policy", months(2026, 6, [2.25] * 6 + [2.75]))
    md.save_points(pf, "goc_10y", months(2026, 12, [3.0]))
    md.save_points(pf, "goc_2y", months(2026, 12, [3.4]))                 # inverted
    md.save_points(pf, "vacancy_toronto", [md.Point("2024", 3.0), md.Point("2025", 4.0)])
    md.save_points(pf, "unemp_toronto", months(2025, 11, [7.0] * 12 + [7.8]))
    md.save_points(pf, "nhpi_toronto", months(2025, 10, [100] + [101] * 11 + [104]))   # rising now
    c = ms.call(pf)
    s = by_name(c)
    assert s["Yield curve (10-year less 2-year)"].reading == "−0.40 pts (inverted)"
    assert {x.name for x in c.leading if x.signal == ms.SLOW} == {
        "5-year bond yield (fixed mortgages)", "Bank of Canada policy rate", "Yield curve (10-year less 2-year)",
        "Toronto rental vacancy", "Toronto vacancy trend", "Toronto unemployment"}
    assert c.score == -1 and c.outlook == "Prices likely to soften"
    assert ms.prices_now(c).name == "Toronto new home prices" and ms.prices_now(c).word == "Rising"
    assert by_name(c)["Real GDP (Canada)"].word == "No data"
    mixed = ms.call(None, [ms.Signal("a", ms.RATES, ms.GROWTH, "", "", weight=3),
                           ms.Signal("b", ms.JOBS, ms.SLOW, "", "", weight=3),
                           ms.Signal("p", ms.BENCHMARK, ms.GROWTH, "", "", weight=0)])
    assert mixed.score == 0 and mixed.outlook == "Prices likely to hold flat"
    assert ms.call(None, []).outlook == "Not enough data"


def test_sales_ratio_needs_the_same_month(tmp_path):
    pf = pfm.Portfolio(tmp_path / "p.ampf")
    md.save_points(pf, "trreb_sales", months(2026, 11, [5_000]))
    md.save_points(pf, "trreb_listings", months(2026, 10, [8_000]))
    assert by_name(ms.call(pf))["GTA sales-to-new-listings ratio"].signal is None


def test_track_record_uses_only_what_was_known(tmp_path):
    pf = pfm.Portfolio(tmp_path / "p.ampf")
    # 2022: yields jump (softening); prices then fall 10% over the next year. 2024: yields fall; prices then rise.
    yields = [2.0] * 3 + [3.0] * 21 + [2.4] * 24                          # 2022-01 … 2025-12
    md.save_points(pf, "goc_5y", months(2022, 1, yields))
    nhpi = [100.0] * 12 + [100 - k * 10 / 12 for k in range(1, 13)] + [90.0] * 12 + [90 + k for k in range(1, 13)]
    md.save_points(pf, "nhpi_toronto", months(2022, 1, nhpi))
    data = ms.Data(pf)
    early = ms.score_of(ms.signals_of(data.at(2022 * 12 + 3)))            # April 2022: the jump is known
    assert early == -1
    assert ms.score_of(ms.signals_of(data.at(2021 * 12 + 11))) is None    # before any figure was out
    # a monthly Statistics Canada figure isn't known in its own month
    assert md.available(md.BY_KEY["unemp_toronto"], "2026-10") == 2026 * 12 + 10
    assert md.available(md.BY_KEY["goc_5y"], "2026-10") == 2026 * 12 + 9
    assert md.available(md.BY_KEY["vacancy_toronto"], "2025") == 2026 * 12    # the October survey: January
    tr = ms.track_record(pf)
    assert tr.benchmark == "nhpi_toronto" and tr.records[0].month == "2022-04"   # 3 months of yields first
    r = {x.month: x for x in tr.records}
    assert r["2022-04"].called == ms.SLOW and r["2022-04"].happened == ms.SLOW
    assert r["2024-03"].called == ms.GROWTH and r["2024-03"].happened == ms.GROWTH   # yields just fell
    assert 0 < tr.hit_rate <= 1 and tr.correlation > 0          # a single signal: right in direction, loosely
    assert ms.track_record(pfm.Portfolio(tmp_path / "empty.ampf")).records == []


def test_signals_on_the_page(app, tmp_path):
    from am_accounting.gui import market_data_page as mdp

    pf = pfm.Portfolio(tmp_path / "p.ampf")
    page = mdp.MarketDataPage(pf)
    assert "Not enough data" in page.verdict_btn.text()
    assert "Not enough history" in page.signals_view.track_text.text()
    hot_market(pf)
    page.refresh()
    assert page.verdict_btn.text().startswith("Outlook: ▲ Prices likely to rise")
    v = page.signals_view
    assert v.verdict.text() == "▲ Prices likely to rise"
    assert v.now.text() == "▼ Falling" and "a possible turn" in v.reading.text()
    t = v.table
    assert t.rowCount() == len(page.call.leading) + 1 + len(page.call.benchmark)
    assert t.item(0, 1).text() == "5-year bond yield (fixed mortgages)" and t.item(0, 3).text() == "3"
    sep = len(page.call.leading)
    assert t.item(sep, 0).text().startswith("PRICE BENCHMARK") and t.columnSpan(sep, 0) == len(v.COLS)
    assert "Vacancy" in v.areas.text()
    assert page.tiles["vacancy_toronto"].badge.text() == "▲ Growth"
    assert page.tiles["trreb_avg"].badge.text() == "Benchmark: ▼ Falling"
    assert page.tiles["usdcad"].badge.isHidden()
    assert "▲ Up" in page.group_heads[md.RENTS].text()                    # vacancy and rents: its signals
    page.verdict_btn.click()
    assert page.tabs.currentWidget() is page.signals_view
    page.resize(1300, 900)
    page.grab()
    page.close()


def test_cap_rates_entered_imported_and_read(tmp_path):
    pf = pfm.Portfolio(tmp_path / "p.ampf")
    md.enter_quarter(pf, "2025-Q3", {"cap_multires": 4.0, "cap_office": 6.5})
    md.enter_quarter(pf, "2026-Q3", {"cap_multires": 4.6, "cap_industrial": None})
    with pytest.raises(ValueError):
        md.enter_quarter(pf, "2026-Q5", {"cap_multires": 4.6})
    with pytest.raises(ValueError):
        md.enter_quarter(pf, "2026-Q3", {"cap_multires": 460})          # not a %
    with pytest.raises(ValueError):
        md.enter_quarter(pf, "2026-Q3", {"trreb_avg": 1})                # monthly, not quarterly
    with pytest.raises(ValueError):
        md.enter_month(pf, "2026-10", {"cap_office": 6.0})
    lt = md.latest(pf, "cap_multires")
    assert (lt.period, lt.value, lt.year_ago) == ("2026-Q3", 4.6, 4.0)
    assert md.fmt_change(lt.series, lt.change(lt.year_ago)) == "+60 bps"
    csv = tmp_path / "caps.csv"
    csv.write_text("Quarter,Multi-residential,Industrial,Office,Retail\n"
                   "Q4 2026,4.75%,5.5,7.25,\n2027-Q1,4.8,,,6.3\nNov 2025,4.1,,,\n")
    assert md.import_csv(pf, csv) == 3
    assert md.latest(pf, "cap_multires").period == "2027-Q1"
    assert [p.period for p in md.points(pf, "cap_multires")] == ["2025-Q3", "2025-Q4", "2026-Q3", "2026-Q4",
                                                                 "2027-Q1"]   # a month → its quarter
    assert md.latest(pf, "cap_retail").value == 6.3 and md.latest(pf, "cap_industrial").value == 5.5
    # the signals: spread over the 10-year, and the trend
    md.save_points(pf, "goc_10y", months(2027, 3, [3.6]))
    s = by_name(ms.call(pf))
    spread = s["Cap rate spread (multi-res over the 10-year)"]
    assert spread.reading == "+1.20 pts" and spread.signal == ms.NEUTRAL and spread.group == ms.SUPPORT
    trend = s["Multi-res cap rates"]
    assert trend.signal is None                                             # no 2026-Q1 to compare with
    md.enter_quarter(pf, "2026-Q1", {"cap_multires": 4.2})
    s = by_name(ms.call(pf))
    assert s["Multi-res cap rates"].reading == "+60 bps on a year before"
    assert s["Multi-res cap rates"].signal == ms.SLOW                       # expanding: values falling
    assert s["Multi-res cap rates"].group == ms.BENCHMARK                   # a price measure: not counted
    md.save_points(pf, "goc_10y", months(2027, 3, [2.5]))
    assert by_name(ms.call(pf))["Cap rate spread (multi-res over the 10-year)"].signal == ms.GROWTH


def test_portfolio_cap_rate():
    from types import SimpleNamespace as NS

    def perf(name, kind, revenue, noi, value, status="active"):
        return NS(holding=NS(name=name, type=kind, sector="", status=status),
                  financials=NS(revenue_ltm=revenue, ebitda_ltm=noi), company_value=value)

    pc = ms.portfolio_cap([perf("Maple Court", "Real estate", 600_000_00, 330_000_00, 7_000_000_00),
                           perf("Oak Plaza", "Real estate", 400_000_00, 170_000_00, 3_000_000_00),
                           perf("No Value Yet", "Real estate", 100_000_00, 50_000_00, None),
                           perf("Widgets Inc", "Operating company", 900_000_00, 300_000_00, 2_000_000_00),
                           perf("Sold Tower", "Real estate", 1, 1, 1, status="exited")])
    assert pc.count == 2 and pc.noi == 500_000_00 and pc.value == 10_000_000_00
    assert pc.rate == pytest.approx(5.0) and pc.left_out == ["No Value Yet"]
    assert ms.portfolio_cap([]).rate is None


def test_cap_rates_on_the_page(app, tmp_path, monkeypatch):
    from types import SimpleNamespace as NS

    from am_accounting.gui import market_data_page as mdp

    pf = pfm.Portfolio(tmp_path / "p.ampf")
    md.enter_quarter(pf, "2026-Q3", {"cap_multires": 4.5})
    md.save_points(pf, "goc_10y", months(2026, 12, [3.7]))
    perfs = [NS(holding=NS(name="Maple Court", type="Real estate", sector="", status="active"),
                financials=NS(revenue_ltm=600_000_00, ebitda_ltm=330_000_00), company_value=6_000_000_00)]
    page = mdp.MarketDataPage(pf, performances=lambda: perfs)
    assert page.tiles["cap_multires"].value.text() == "4.50%"
    assert page.tiles["cap_office"].enter.text() == "Enter a Quarter…"
    assert page.portfolio_cap.value.text() == "5.50%"
    d = page.portfolio_cap.detail.text()
    assert "+100 bps" in d and "more income for the price" in d and "+1.80 pts" in d
    assert page.heads["cap_multires"][0].text() == "4.50%"
    dlg = mdp.CapRateDialog(pf, page)
    dlg.year.setValue(2026)
    dlg.quarter.setCurrentIndex(2)                                          # Q3: what's there is loaded
    assert dlg.boxes["cap_multires"].value() == 4.5
    dlg.boxes["cap_office"].setValue(7.0)
    dlg.save()
    assert md.latest(pf, "cap_office").value == 7.0 and md.latest(pf, "cap_office").period == "2026-Q3"
    empty = mdp.MarketDataPage(pf)                                           # no portfolio: says so
    assert empty.portfolio_cap.value.text() == "—"
    page.close()
    empty.close()


def test_housesigma_regions_entered_imported_and_read(tmp_path):
    pf = pfm.Portfolio(tmp_path / "p.ampf")
    k = md.region_key("peel", "median")
    assert md.BY_KEY[k].manual and md.BY_KEY[k].group == md.REGIONS
    assert len(md.REGION_KEYS) == 30
    md.enter_month(pf, "2025-10", {k: 1_000_000, md.region_key("peel", "ratio"): 97.5})
    assert md.points(pf, k)[0].value == 1_000_000
    with pytest.raises(ValueError):
        md.enter_month(pf, "2025-10", {md.region_key("peel", "ratio"): 975})
    assert md.fmt_value(md.BY_KEY[md.region_key("york", "dom")], 21) == "21 days"
    csv = tmp_path / "hs.csv"
    rows = ["Month,Region,Median Price,Average Price,Sales,New Listings,Days on Market,Sold-to-Ask %"]
    for region, sales, lis in (("Toronto", 2000, 5000), ("Peel Region", 800, 2000), ("York", 700, 1500),
                               ("Durham", 500, 1000), ("Halton", 300, 500)):
        rows.append(f"Oct 2026,{region},\"$1,050,000\",1100000,{sales},{lis},24,98.5%")
    rows.append("2026-10,Peel,,,,,,")                                   # a blank row is skipped
    csv.write_text("\n".join(rows) + "\n")
    assert md.import_csv(pf, csv) == 5
    lt = md.latest(pf, k)
    assert lt.period == "2026-10" and lt.value == 1_050_000 and lt.year_ago == 1_000_000
    assert md.latest(pf, md.region_key("halton", "dom")).value == 24
    assert md.latest(pf, md.region_key("durham", "ratio")).value == 98.5
    assert md.latest(pf, md.region_key("toronto", "average")).value == 1_100_000
    bad = tmp_path / "bad.csv"
    bad.write_text("Month,Region,Median\n2026-10,Ottawa,500000\n")
    with pytest.raises(ValueError, match="GTA region"):
        md.import_csv(pf, bad)
    # the signals: each region's median is a benchmark (not counted); sales over listings stands in for TRREB's
    c = ms.call(pf)
    peel = next(s for s in c.benchmark if s.name == "Peel median price")
    assert peel.signal == ms.GROWTH and not peel.counted and "+5.0%" in peel.reading
    ratio = next(s for s in c.signals if "sales-to-new-listings" in s.name)
    assert "HouseSigma" in ratio.name and ratio.reading.startswith("43%")
    md.enter_month(pf, "2026-10", {"trreb_sales": 6000, "trreb_listings": 9000})
    ratio = next(s for s in ms.call(pf).signals if "sales-to-new-listings" in s.name)
    assert "HouseSigma" not in ratio.name and ratio.reading.startswith("67%")


def test_housesigma_on_the_page(app, tmp_path):
    from am_accounting.gui import market_data_page as mdp

    pf = pfm.Portfolio(tmp_path / "p.ampf")
    md.enter_month(pf, "2025-11", {md.region_key("york", "median"): 1_200_000})
    md.enter_month(pf, "2026-11", {md.region_key("york", "median"): 1_140_000,
                                   md.region_key("york", "sales"): 600, md.region_key("york", "listings"): 2000,
                                   md.region_key("york", "dom"): 30})
    page = mdp.MarketDataPage(pf)
    t = page.regions.table
    york = [n for _, n in md.REGION_NAMES].index("York")
    assert t.item(york, 0).text() == "York" and t.item(york, 1).text() == "Nov 2026"
    assert t.item(york, 2).text() == "$1,140,000" and t.item(york, 3).text() == "−5.0%"
    assert t.item(york, 7).text() == "30%" and t.item(york, 8).text() == "30 days"
    assert t.item(0, 1).text() == "Not entered yet" and t.item(0, 2).text() == "—"
    assert "York" in [n for n, _ in page.regions.chart.lines]
    assert md.REGIONS in page.group_heads and not any(k.startswith("hs_") for k in page.tiles)
    dlg = mdp.HouseSigmaDialog(pf, page)
    dlg.month.setDate(mdp.QDate(2026, 11, 1))
    assert dlg.boxes[md.region_key("york", "median")].value() == 1_140_000
    dlg.boxes[md.region_key("durham", "ratio")].setValue(99.2)
    dlg.save()
    assert md.latest(pf, md.region_key("durham", "ratio")).value == 99.2
    page.close()
