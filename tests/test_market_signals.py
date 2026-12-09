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
    """A market heating up: prices, sales and rents rising, rates being cut, jobs growing."""
    md.save_points(pf, "trreb_avg", months(2025, 11, [1_000_000] + [1_020_000] * 11 + [1_060_000]))
    md.save_points(pf, "trreb_sales", months(2025, 11, [5_000] + [5_400] * 11 + [6_000]))
    md.save_points(pf, "trreb_listings", months(2026, 11, [9_000]))
    md.save_points(pf, "nhpi_toronto", months(2025, 10, [100] + [102] * 11 + [103]))
    md.save_points(pf, "starts_toronto", months(2025, 5, [20_000] * 12 + [25_000] * 6))
    md.save_points(pf, "rent_1br", [md.Point("2025-Q2", 2_000), md.Point("2026-Q2", 2_100)])
    md.save_points(pf, "rent_2br", [md.Point("2025-Q2", 2_600), md.Point("2026-Q2", 2_700)])
    md.save_points(pf, "cmhc_2br", [md.Point("2024", 2_000), md.Point("2025", 2_100)])
    md.save_points(pf, "boc_policy", months(2026, 6, [3.0] * 6 + [2.5]))
    md.save_points(pf, "goc_5y", months(2026, 9, [3.6, 3.5, 3.4, 3.2]))
    md.save_points(pf, "goc_10y", months(2026, 12, [3.9]))
    md.save_points(pf, "goc_2y", months(2026, 12, [3.1]))
    md.save_points(pf, "unemp_toronto", months(2025, 11, [8.0] * 12 + [7.4]))
    md.save_points(pf, "unemp_canada", months(2025, 11, [7.0] * 12 + [6.5]))
    md.save_points(pf, "cpi_canada", months(2026, 10, [2.1]))
    md.save_points(pf, "gdp_canada", months(2025, 9, [2.30] + [2.33] * 11 + [2.36]))
    md.save_points(pf, "canada_shares", months(2025, 10, [200] + [210] * 11 + [230]))
    md.save_points(pf, "sp500", months(2025, 12, [6_000] + [6_200] * 11 + [6_600]))


def test_a_growth_market(tmp_path):
    pf = pfm.Portfolio(tmp_path / "p.ampf")
    hot_market(pf)
    c = ms.call(pf)
    s = by_name(c)
    assert s["GTA average price"].signal == ms.GROWTH and s["GTA average price"].reading == "+6.0% on a year before"
    ratio = s["GTA sales-to-new-listings ratio"]
    assert ratio.signal == ms.GROWTH and ratio.reading == "67% (a seller's market)"
    assert s["Toronto housing starts"].signal == ms.GROWTH                 # 6 months on the same 6 a year before
    assert s["Bank of Canada policy rate"].reading == "−50 bps over 6 months"
    assert s["Bank of Canada policy rate"].signal == ms.GROWTH            # cutting: easing
    assert s["5-year bond yield (fixed mortgages)"].signal == ms.GROWTH   # −40 bps in 3 months
    assert s["Yield curve (10-year less 2-year)"].signal == ms.GROWTH
    assert s["Toronto unemployment"].signal == ms.GROWTH and s["Toronto unemployment"].reading.startswith("−0.6 pts")
    assert s["Inflation (Canada)"].signal == ms.NEUTRAL                    # inside the 1–3% band
    assert all(x.signal is not None for x in c.signals)
    assert c.word == "Growth market" and c.direction == ms.GROWTH and c.score > 0.8
    assert ms.by_group(c.signals)[md.RATES].word == "Growth market"
    assert s["GTA average price"].key == "trreb_avg" and s["Inflation (Canada)"].key == "cpi_canada"


def test_a_slow_market_and_mixed(tmp_path):
    pf = pfm.Portfolio(tmp_path / "p.ampf")
    md.save_points(pf, "trreb_avg", months(2025, 11, [1_100_000] + [1_050_000] * 11 + [1_000_000]))
    md.save_points(pf, "trreb_sales", months(2026, 11, [3_500]))
    md.save_points(pf, "trreb_listings", months(2026, 11, [12_000]))
    md.save_points(pf, "boc_policy", months(2026, 6, [2.25] * 6 + [2.75]))
    md.save_points(pf, "goc_10y", months(2026, 12, [3.0]))
    md.save_points(pf, "goc_2y", months(2026, 12, [3.4]))                 # inverted
    md.save_points(pf, "cpi_canada", months(2026, 10, [4.2]))
    md.save_points(pf, "unemp_toronto", months(2025, 11, [7.0] * 12 + [7.8]))
    c = ms.call(pf)
    s = by_name(c)
    assert s["GTA sales-to-new-listings ratio"].reading == "29% (a buyer's market)"
    assert s["Yield curve (10-year less 2-year)"].reading == "−0.40 pts (inverted)"
    assert s["Inflation (Canada)"].signal == ms.SLOW
    assert {x.name for x in c.signals if x.signal == ms.SLOW} == {
        "GTA average price", "GTA sales-to-new-listings ratio", "Bank of Canada policy rate",
        "Yield curve (10-year less 2-year)", "Inflation (Canada)", "Toronto unemployment"}
    assert c.word == "Slow market" and c.score == -1
    assert s["S&P 500"].signal is None and s["S&P 500"].word == "No data"   # shown, not counted
    g, n, sl = c.counts()
    assert (g, n, sl) == (0, 0, 6)
    # one growth and one slow of the same weight: balanced
    mixed = ms.call(None, [ms.Signal("a", md.HOUSING, ms.GROWTH, "", "", weight=2),
                           ms.Signal("b", md.RATES, ms.SLOW, "", "", weight=2),
                           ms.Signal("c", md.MARKETS, None, "", "", weight=1)])
    assert mixed.score == 0 and mixed.word == "Balanced market"
    assert ms.call(None, []).word == "Not enough data"


def test_sales_ratio_needs_the_same_month(tmp_path):
    pf = pfm.Portfolio(tmp_path / "p.ampf")
    md.save_points(pf, "trreb_sales", months(2026, 11, [5_000]))
    md.save_points(pf, "trreb_listings", months(2026, 10, [8_000]))
    assert by_name(ms.call(pf))["GTA sales-to-new-listings ratio"].signal is None


def test_signals_on_the_page(app, tmp_path):
    from am_accounting.gui import market_data_page as mdp

    pf = pfm.Portfolio(tmp_path / "p.ampf")
    page = mdp.MarketDataPage(pf)
    assert "Not enough data" in page.verdict_btn.text()
    assert page.signals_view.verdict.text() == "○ Not enough data"
    hot_market(pf)
    page.refresh()
    assert page.verdict_btn.text().startswith("Signals: ▲ Growth market")
    assert page.signals_view.verdict.text() == "▲ Growth market"
    t = page.signals_view.table
    assert t.rowCount() == len(page.call.signals)
    assert t.item(0, 0).text() == "▲ Growth" and t.item(0, 1).text() == "GTA average price"
    assert "Growth" in page.signals_view.areas.text()
    tile = page.tiles["trreb_avg"]
    assert not tile.badge.isHidden() and tile.badge.text() == "▲ Growth"
    assert "Rising more than 3%" in tile.badge.toolTip()
    assert page.tiles["usdcad"].badge.isHidden()                         # not a signal
    assert "▲ Growth" in page.group_heads[md.HOUSING].text()
    page.verdict_btn.click()
    assert page.tabs.currentWidget() is page.signals_view
    page.resize(1300, 900)
    page.grab()                                                           # paints (the score bar too)
    page.close()
