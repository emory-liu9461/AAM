"""Market Data (a section at the top, beside Deal Pipeline): a dashboard of GTA housing prices, GTA rents, interest
rates and bond yields, the economy and markets — each with its latest figure, the change on the period before and on
a year ago, and a chart — and the figures behind it (see market_data.py). It updates itself from the public sources
daily or weekly, off the main thread, and works offline from what it pulled last."""

from __future__ import annotations

from PySide6.QtCore import QDate, QObject, QPointF, QRectF, QRunnable, Qt, QThreadPool, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QFont, QPainter, QPen
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QDateEdit, QDialog, QDialogButtonBox, QDoubleSpinBox,
                               QFileDialog, QFormLayout, QFrame, QGridLayout, QHBoxLayout, QHeaderView, QLabel,
                               QPushButton, QScrollArea, QTableWidget, QTableWidgetItem, QTabWidget, QVBoxLayout,
                               QWidget)

from .. import market_data as md
from .. import market_signals as ms
from .common import MUTED, NEGATIVE, POSITIVE, confirm, error, info

AUTO = True            # check for new figures by itself (turned off in the tests)
CHECK_EVERY_MS = 60 * 60 * 1000
PER_ROW = 4
HEADLINE = [("trreb_avg", "GTA average price"), ("rent_1br", "Toronto 1-bed asking rent"),
            ("cap_multires", "Multi-res cap rate"), ("boc_policy", "BoC policy rate"),
            ("goc_5y", "5-year bond yield"), ("unemp_toronto", "Toronto unemployment"),
            ("cpi_canada", "Inflation (Canada)"), ("wti", "Oil (WTI)"), ("sp500", "S&P 500")]


# ---- updating in the background ----

class _Done(QObject):
    finished = Signal(object)


class _FetchJob(QRunnable):
    def __init__(self, done: _Done):
        super().__init__()
        self.done = done

    def run(self) -> None:
        try:
            result = md.fetch_all()
        except Exception as e:  # noqa: BLE001
            result = ({}, [str(e)])
        self.done.finished.emit(result)


# ---- a small line chart ----

class MarketChart(QWidget):
    def __init__(self, series: md.Series):
        super().__init__()
        self.series = series
        self.pts: list[md.Point] = []
        self.setMinimumHeight(120)

    def set_points(self, pts: list[md.Point]) -> None:
        self.pts = pts
        self.update()

    def paintEvent(self, _e) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        text, mid = self.palette().text().color(), self.palette().mid().color()
        if len(self.pts) < 2:
            p.setPen(self.palette().placeholderText().color())
            p.drawText(self.rect(), int(Qt.AlignmentFlag.AlignCenter), "No history yet")
            return
        vals = [x.value for x in self.pts]
        hi, lo = max(vals), min(vals)
        pad = (hi - lo) * 0.1 or abs(hi) * 0.05 or 1
        hi, lo = hi + pad, (max(lo - pad, 0) if lo >= 0 else lo - pad)    # no axis below zero for a positive series
        f = p.font()
        f.setPointSizeF(f.pointSizeF() * 0.85)
        p.setFont(f)
        fm = p.fontMetrics()
        left = max(fm.horizontalAdvance(md.fmt_value(self.series, hi)),
                   fm.horizontalAdvance(md.fmt_value(self.series, lo))) + 8
        top, bottom, right = 6, self.height() - fm.height() - 6, self.width() - 6

        def y(v):
            return bottom - (bottom - top) * (v - lo) / (hi - lo)

        n = len(vals)

        def x(k):
            return left + (right - left) * k / (n - 1)

        for g in range(3):
            v = lo + (hi - lo) * g / 2
            p.setPen(QPen(mid, 1, Qt.PenStyle.DotLine))
            p.drawLine(QPointF(left, y(v)), QPointF(right, y(v)))
            p.setPen(text)
            p.drawText(QRectF(0, y(v) - 8, left - 4, 16),
                       int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter), md.fmt_value(self.series, v))
        p.setPen(text)
        first, last = md.period_label(self.pts[0].period), md.period_label(self.pts[-1].period)
        p.drawText(QRectF(left, bottom + 3, 120, fm.height()), int(Qt.AlignmentFlag.AlignLeft), first)
        p.drawText(QRectF(right - 120, bottom + 3, 120, fm.height()), int(Qt.AlignmentFlag.AlignRight), last)
        p.setPen(QPen(QColor("#2a6fdb"), 2))
        for k in range(1, n):
            p.drawLine(QPointF(x(k - 1), y(vals[k - 1])), QPointF(x(k), y(vals[k])))
        p.setBrush(QColor("#2a6fdb"))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawEllipse(QPointF(x(n - 1), y(vals[-1])), 3.5, 3.5)


# ---- signals: growth / neutral / slowing ----

ARROW = {ms.GROWTH: "▲", ms.NEUTRAL: "●", ms.SLOW: "▼", None: "○"}


def signal_colour(sig: int | None) -> QColor:
    return {ms.GROWTH: POSITIVE, ms.SLOW: NEGATIVE}.get(sig, MUTED)


def signal_text(sig: int | None, word: str) -> str:
    return f"{ARROW.get(sig, '○')} {word}"


def badge_style(sig: int | None) -> str:
    c = signal_colour(sig)
    return (f"color: {c.name()}; border: 1px solid {c.name()}; border-radius: 9px; padding: 1px 8px; "
            "font-weight: bold")


class ScoreBar(QWidget):
    """Where the overall score sits between slow (−1, left) and growth (+1, right), the balanced band shaded."""

    def __init__(self):
        super().__init__()
        self.score: float | None = None
        self.setMinimumHeight(34)

    def set_score(self, score: float | None) -> None:
        self.score = score
        self.update()

    def paintEvent(self, _e) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, top, h = self.width() - 2, 6, 12

        def x(v):
            return 1 + (v + 1) / 2 * w

        for lo, hi, c in ((-1, -ms.CALL_LINE, NEGATIVE), (-ms.CALL_LINE, ms.CALL_LINE, MUTED),
                          (ms.CALL_LINE, 1, POSITIVE)):
            col = QColor(c)
            col.setAlpha(70)
            p.fillRect(QRectF(x(lo), top, x(hi) - x(lo), h), col)
        p.setPen(self.palette().text().color())
        f = p.font()
        f.setPointSizeF(f.pointSizeF() * 0.85)
        p.setFont(f)
        p.drawText(QRectF(1, top + h + 1, 120, 16), int(Qt.AlignmentFlag.AlignLeft), "Slow")
        p.drawText(QRectF(x(0) - 60, top + h + 1, 120, 16), int(Qt.AlignmentFlag.AlignHCenter), "Balanced")
        p.drawText(QRectF(w - 119, top + h + 1, 120, 16), int(Qt.AlignmentFlag.AlignRight), "Growth")
        if self.score is not None:
            cx = x(max(-1.0, min(1.0, self.score)))
            p.setPen(QPen(self.palette().text().color(), 3))
            p.drawLine(QPointF(cx, top - 4), QPointF(cx, top + h + 4))


class TrackChart(QWidget):
    """The track record: bars for what the price benchmark did over the next 12 months (from each month), and the
    signals' score that month as a line (scaled to the bars)."""

    def __init__(self):
        super().__init__()
        self.records: list[ms.Record] = []
        self.setMinimumHeight(170)

    def set_records(self, records) -> None:
        self.records = records
        self.update()

    def paintEvent(self, _e) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        text, mid = self.palette().text().color(), self.palette().mid().color()
        if not self.records:
            p.setPen(self.palette().placeholderText().color())
            p.drawText(self.rect(), int(Qt.AlignmentFlag.AlignCenter), "Not enough history yet")
            return
        f = p.font()
        f.setPointSizeF(f.pointSizeF() * 0.85)
        p.setFont(f)
        fm = p.fontMetrics()
        top, bottom, left, right = 22, self.height() - fm.height() - 6, 46, self.width() - 40
        span = max(max(abs(r.future) for r in self.records), 1.0) * 1.1

        def y(v):                                      # % change: −span … +span
            return top + (bottom - top) * (span - v) / (2 * span)

        n = len(self.records)
        bw = (right - left) / n
        p.setPen(QPen(mid, 1, Qt.PenStyle.DotLine))
        p.drawLine(QPointF(left, y(0)), QPointF(right, y(0)))
        p.setPen(text)
        for v in (span / 1.1, -span / 1.1):
            p.drawText(QRectF(0, y(v) - 8, left - 4, 16), int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter),
                       f"{v:+.0f}%")
        for v, lab in ((1, "+1"), (-1, "−1")):
            p.drawText(QRectF(right + 4, y(v * span / 1.1) - 8, 36, 16), int(Qt.AlignmentFlag.AlignLeft |
                       Qt.AlignmentFlag.AlignVCenter), lab)
        for k, r in enumerate(self.records):
            c = QColor(POSITIVE if r.future >= 0 else NEGATIVE)
            c.setAlpha(110)
            y0, y1 = y(0), y(r.future)
            p.fillRect(QRectF(left + k * bw + 1, min(y0, y1), max(bw - 2, 1), abs(y1 - y0)), c)
        p.setPen(QPen(QColor("#2a6fdb"), 2))
        for k in range(1, n):
            a, b = self.records[k - 1], self.records[k]
            p.drawLine(QPointF(left + (k - 0.5) * bw, y(a.score * span / 1.1)),
                       QPointF(left + (k + 0.5) * bw, y(b.score * span / 1.1)))
        p.setPen(text)
        p.drawText(QRectF(left, bottom + 3, 120, fm.height()), int(Qt.AlignmentFlag.AlignLeft),
                   md.period_label(self.records[0].month))
        p.drawText(QRectF(right - 120, bottom + 3, 120, fm.height()), int(Qt.AlignmentFlag.AlignRight),
                   md.period_label(self.records[-1].month))
        p.drawText(QRectF(left, 2, right - left, 16), int(Qt.AlignmentFlag.AlignLeft),
                   "Bars: price change over the next 12 months   ·   Line: the signals' score that month (−1 … +1)")


class SignalsView(QWidget):
    """Market Data → Signals: the price outlook from the leading signals, the price benchmark beside it, every signal
    with its rule, and how well the signals have called prices before."""

    COLS = ["Signal", "Indicator", "Area", "Weight", "Reading", "As of", "The rule"]

    def __init__(self):
        super().__init__()
        outer = QVBoxLayout(self)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        inner = QWidget()
        lay = QVBoxLayout(inner)
        scroll.setWidget(inner)
        outer.addWidget(scroll)
        card = QFrame()
        card.setFrameShape(QFrame.Shape.StyledPanel)
        cl = QHBoxLayout(card)
        left = QVBoxLayout()
        cap = QLabel("Price outlook — the next 12 months")
        cap.setStyleSheet(f"color: {MUTED.name()}")
        left.addWidget(cap)
        self.verdict = QLabel("—")
        vf = QFont(self.verdict.font())
        vf.setPointSizeF(vf.pointSizeF() * 2.0)
        vf.setBold(True)
        self.verdict.setFont(vf)
        left.addWidget(self.verdict)
        self.counts = QLabel()
        self.counts.setTextFormat(Qt.TextFormat.RichText)
        left.addWidget(self.counts)
        self.bar = ScoreBar()
        left.addWidget(self.bar)
        cl.addLayout(left, 3)
        sep = QFrame()
        sep.setFrameShape(QFrame.Shape.VLine)
        cl.addWidget(sep)
        right = QVBoxLayout()
        cap2 = QLabel("Prices now — the benchmark")
        cap2.setStyleSheet(f"color: {MUTED.name()}")
        right.addWidget(cap2)
        self.now = QLabel("—")
        nf = QFont(self.now.font())
        nf.setPointSizeF(nf.pointSizeF() * 1.5)
        nf.setBold(True)
        self.now.setFont(nf)
        right.addWidget(self.now)
        self.now_detail = QLabel()
        self.now_detail.setTextFormat(Qt.TextFormat.RichText)
        self.now_detail.setWordWrap(True)
        right.addWidget(self.now_detail)
        self.reading = QLabel()                         # what the outlook against prices now means
        self.reading.setTextFormat(Qt.TextFormat.RichText)
        self.reading.setWordWrap(True)
        right.addWidget(self.reading)
        right.addStretch(1)
        cl.addLayout(right, 2)
        lay.addWidget(card)
        self.areas = QLabel()
        self.areas.setTextFormat(Qt.TextFormat.RichText)
        self.areas.setWordWrap(True)
        lay.addWidget(self.areas)
        self.table = QTableWidget(0, len(self.COLS))
        self.table.setHorizontalHeaderLabels(self.COLS)
        self.table.verticalHeader().hide()
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setWordWrap(True)
        self.table.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        head = self.table.horizontalHeader()
        head.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        head.setSectionResizeMode(6, QHeaderView.ResizeMode.Stretch)
        lay.addWidget(self.table)
        # the track record
        tr = QFrame()
        tr.setFrameShape(QFrame.Shape.StyledPanel)
        tl = QVBoxLayout(tr)
        tt = QLabel("Track record — how the signals have called prices before")
        tf = tt.font()
        tf.setBold(True)
        tt.setFont(tf)
        tl.addWidget(tt)
        self.track_text = QLabel()
        self.track_text.setTextFormat(Qt.TextFormat.RichText)
        self.track_text.setWordWrap(True)
        tl.addWidget(self.track_text)
        self.track_chart = TrackChart()
        tl.addWidget(self.track_chart)
        lay.addWidget(tr)
        note = QLabel("Prices are the benchmark — what the signals try to call — so they aren't counted. The signals "
                      "are the figures that move ahead of prices: bond yields and rates, rental vacancy and "
                      "unemployment count most (the Weight column), the rest support them. Each is a rule of thumb "
                      "worked out here from the dashboard's figures — nothing is sent anywhere. A guide to reading "
                      "the market, not advice.")
        note.setObjectName("hint")
        note.setWordWrap(True)
        lay.addWidget(note)
        lay.addStretch(1)

    def fill(self, c: ms.Call, track: ms.TrackRecord | None = None) -> None:
        self.verdict.setText(signal_text(c.direction, c.outlook))
        self.verdict.setStyleSheet(f"color: {signal_colour(c.direction).name()}")
        g, n, sl = c.counts()
        none = sum(1 for x in c.leading if x.signal is None)
        self.counts.setText(f"<b style='color:{POSITIVE.name()}'>{g} pointing up</b> · {n} neutral · "
                            f"<b style='color:{NEGATIVE.name()}'>{sl} pointing down</b>"
                            + (f" <span style='color:{MUTED.name()}'>· {none} without enough data</span>" if none
                               else "")
                            + ("" if c.score is None else f" <span style='color:{MUTED.name()}'>· score "
                               f"{c.score:+.2f}</span>".replace("+-", "−").replace(" -", " −")))
        self.bar.set_score(c.score)
        bench = ms.prices_now(c)
        if bench is None:
            self.now.setText("—")
            self.now.setStyleSheet("")
            self.now_detail.setText(f"<span style='color:{MUTED.name()}'>No price figures yet</span>")
            self.reading.setText("")
        else:
            self.now.setText(signal_text(bench.signal, bench.word))
            self.now.setStyleSheet(f"color: {signal_colour(bench.signal).name()}")
            self.now_detail.setText(f"{bench.name}: {bench.reading} <span style='color:{MUTED.name()}'>"
                                    f"({bench.period})</span>")
            if c.direction is None:
                txt = ""
            elif c.direction == bench.signal:
                txt = "The signals agree with where prices are heading now: more of the same likely."
            elif bench.signal == ms.SLOW and c.direction != ms.SLOW:
                txt = ("Prices are falling now, but the signals point to " + ("a recovery" if c.direction ==
                       ms.GROWTH else "them levelling off") + " — a possible turn.")
            elif bench.signal == ms.GROWTH and c.direction != ms.GROWTH:
                txt = ("Prices are rising now, but the signals point to " + ("a decline" if c.direction ==
                       ms.SLOW else "them levelling off") + " — momentum may fade.")
            else:
                txt = ("Prices are flat now; the signals point to them " + ("rising" if c.direction == ms.GROWTH
                       else "softening") + ".")
            self.reading.setText(f"<span style='color:{MUTED.name()}'>{txt}</span>")
        parts = []
        for area, gc in ms.by_area(c.signals).items():
            if gc.score is not None:
                parts.append(f"{area}: <b style='color:{signal_colour(gc.direction).name()}'>"
                             f"{ARROW[gc.direction]} {WORDS_SHORT[gc.direction]}</b>")
        self.areas.setText("<b>By area</b> &nbsp; " + " &nbsp;·&nbsp; ".join(parts) if parts else "")
        t = self.table
        rows = c.leading + [None] + c.benchmark
        t.clearSpans()
        t.setRowCount(len(rows))
        for r, x in enumerate(rows):
            if x is None:                                # the benchmark below
                head = QTableWidgetItem("PRICE BENCHMARK — what prices did (not counted)")
                hf = head.font()
                hf.setBold(True)
                head.setFont(hf)
                head.setForeground(MUTED)
                t.setItem(r, 0, head)
                for col in range(1, len(self.COLS)):
                    t.setItem(r, col, QTableWidgetItem(""))
                t.setSpan(r, 0, 1, len(self.COLS))
                continue
            sig = QTableWidgetItem(signal_text(x.signal, x.word))
            sig.setForeground(signal_colour(x.signal) if x.group != ms.BENCHMARK or x.signal is None else
                              signal_colour(x.signal))
            f = sig.font()
            f.setBold(x.signal is not None)
            sig.setFont(f)
            t.setItem(r, 0, sig)
            for col, v in enumerate((x.name, x.group, "—" if x.group == ms.BENCHMARK else f"{x.weight:g}",
                                     x.reading, x.period, x.why), start=1):
                it = QTableWidgetItem(v)
                if x.signal is None or x.group == ms.BENCHMARK:
                    it.setForeground(MUTED)
                t.setItem(r, col, it)
        t.resizeRowsToContents()
        t.setFixedHeight(t.horizontalHeader().height() + sum(t.rowHeight(r) for r in range(t.rowCount()))
                         + 2 * t.frameWidth() + 2)
        self.fill_track(track)

    def fill_track(self, track: ms.TrackRecord | None) -> None:
        if track is None or not track.records:
            self.track_text.setText(f"<span style='color:{MUTED.name()}'>Not enough history yet: it needs the "
                                    "price benchmark and the signals over at least a year.</span>")
            self.track_chart.set_records([])
            return
        name = md.BY_KEY[track.benchmark].label
        hr, cor = track.hit_rate, track.correlation
        rs = track.records
        verdict = ("a useful guide" if (cor or 0) >= 0.4 and hr >= 0.5 else
                   "a rough guide" if (cor or 0) >= 0.2 else "not a reliable guide on its own")
        self.track_text.setText(
            f"Replaying the same rules on what was known each month ({md.period_label(rs[0].month)} to "
            f"{md.period_label(rs[-1].month)}, {len(rs)} months) against <b>{name}</b> 12 months later: the call "
            f"(rising, flat within ±{ms.OUTCOME_LINE:g}%, or softening) was right <b>{hr:.0%}</b> of the time"
            + ("" if cor is None else f", and the score's correlation with the price change was "
               f"<b>{cor:+.2f}</b>".replace("+-", "−")) + f" — so far {verdict}. "
            f"<span style='color:{MUTED.name()}'>Enter TRREB's benchmark or average price for three years or more "
            "and the record uses it instead of the new housing price index.</span>")
        self.track_chart.set_records(rs)


WORDS_SHORT = {ms.GROWTH: "Up", ms.NEUTRAL: "Flat", ms.SLOW: "Down", None: "—"}


# ---- one figure ----

class Tile(QFrame):
    def __init__(self, series: md.Series, on_enter=None):
        super().__init__()
        self.series = series
        self.setFrameShape(QFrame.Shape.StyledPanel)
        self.setObjectName("marketTile")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 10, 12, 10)
        lay.setSpacing(3)
        t = QLabel(series.label)
        tf = t.font()
        tf.setBold(True)
        t.setFont(tf)
        t.setWordWrap(True)
        row = QHBoxLayout()
        row.addWidget(t, 1)
        self.badge = QLabel()                       # this figure's signal: growth / neutral / slowing
        self.badge.hide()
        row.addWidget(self.badge, 0, Qt.AlignmentFlag.AlignTop)
        lay.addLayout(row)
        self.value = QLabel("—")
        vf = QFont(self.value.font())
        vf.setPointSizeF(vf.pointSizeF() * 1.9)
        vf.setBold(True)
        self.value.setFont(vf)
        lay.addWidget(self.value)
        self.when = QLabel()
        self.when.setStyleSheet(f"color: {MUTED.name()}")
        lay.addWidget(self.when)
        self.changes = QLabel()
        self.changes.setTextFormat(Qt.TextFormat.RichText)
        lay.addWidget(self.changes)
        self.chart = MarketChart(series)
        lay.addWidget(self.chart, 1)
        foot = QLabel(series.source + (f" — {series.note}" if series.note else ""))
        foot.setWordWrap(True)
        foot.setStyleSheet(f"color: {MUTED.name()}; font-size: 8pt")
        lay.addWidget(foot)
        self.enter = None
        if series.manual and on_enter is not None:
            self.enter = QPushButton("Enter a Quarter…" if series.freq == "Q" else "Enter a Month…")
            self.enter.clicked.connect(lambda *_: on_enter())
            lay.addWidget(self.enter, 0, Qt.AlignmentFlag.AlignLeft)

    def set_signal(self, sig: ms.Signal | None) -> None:
        if sig is None or sig.signal is None:
            self.badge.hide()
            return
        bench = sig.group == ms.BENCHMARK
        self.badge.setText(("Benchmark: " if bench else "") + signal_text(sig.signal, sig.word))
        self.badge.setStyleSheet(badge_style(sig.signal))
        self.badge.setToolTip(f"{sig.name}: {sig.reading}\n{sig.why}")
        self.badge.show()

    def _change_html(self, label: str, ch: float | None) -> str:
        s = self.series
        txt = md.fmt_change(s, ch)
        colour = MUTED
        if ch is not None and abs(ch) >= 0.005 and s.good:     # e.g. higher rates cost the borrower
            colour = POSITIVE if (ch > 0) == (s.good == "up") else NEGATIVE
        return f"<span style='color:{MUTED.name()}'>{label}</span> <b style='color:{colour.name()}'>{txt}</b>"

    def fill(self, pf) -> None:
        s = self.series
        lt = md.latest(pf, s.key)
        self.value.setText(md.fmt_value(s, lt.value))
        if lt.value is None:
            self.when.setText(("Not entered yet — from a cap rate report" if s.group == md.CAPS else
                               "Not entered yet — from TRREB's Market Watch") if s.manual else "Not pulled in yet")
            self.changes.setText("")
        else:
            per = {"M": "month", "Q": "quarter", "Y": "year"}[s.freq]
            self.when.setText(md.period_label(lt.period) + (f" (as of {lt.as_of})" if s.daily and lt.as_of else ""))
            parts = [self._change_html(f"vs last {per}", lt.change(lt.previous))]
            if s.freq != "Y":
                parts.append(self._change_html("vs a year ago", lt.change(lt.year_ago)))
            self.changes.setText(" &nbsp;·&nbsp; ".join(parts))
        self.chart.set_points(md.points(pf, s.key)[-{"M": 60, "Q": 20, "Y": 10}[s.freq]:])


# ---- HouseSigma, by GTA region ----

REGION_COLOURS = ["#2a6fdb", "#d9822b", "#2e9e5b", "#9b4dca", "#c23b3b"]


class RegionChart(QWidget):
    """The median sold price of each region over time, one line each."""

    def __init__(self):
        super().__init__()
        self.lines: list[tuple[str, list[md.Point]]] = []
        self.setMinimumHeight(190)

    def set_lines(self, lines: list[tuple[str, list[md.Point]]]) -> None:
        self.lines = [(n, pts) for n, pts in lines if pts]
        self.update()

    def paintEvent(self, _e) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        text, mid = self.palette().text().color(), self.palette().mid().color()
        months = sorted({x.period for _, pts in self.lines for x in pts})
        if len(months) < 2:
            p.setPen(self.palette().placeholderText().color())
            p.drawText(self.rect(), int(Qt.AlignmentFlag.AlignCenter),
                       "Median sold price by region — enter two months or more to see the trend")
            return
        series = md.BY_KEY[md.region_key("toronto", "median")]
        vals = [x.value for _, pts in self.lines for x in pts]
        hi, lo = max(vals), min(vals)
        pad = (hi - lo) * 0.1 or hi * 0.05 or 1
        hi, lo = hi + pad, max(lo - pad, 0)
        f = p.font()
        f.setPointSizeF(f.pointSizeF() * 0.85)
        p.setFont(f)
        fm = p.fontMetrics()
        left = fm.horizontalAdvance(md.fmt_value(series, hi)) + 8
        top, right = fm.height() + 10, self.width() - 6
        bottom = self.height() - fm.height() - 6
        idx = {m: k for k, m in enumerate(months)}

        def y(v):
            return bottom - (bottom - top) * (v - lo) / (hi - lo)

        def x(m):
            return left + (right - left) * idx[m] / (len(months) - 1)

        for g in range(3):
            v = lo + (hi - lo) * g / 2
            p.setPen(QPen(mid, 1, Qt.PenStyle.DotLine))
            p.drawLine(QPointF(left, y(v)), QPointF(right, y(v)))
            p.setPen(text)
            p.drawText(QRectF(0, y(v) - 8, left - 4, 16),
                       int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter), md.fmt_value(series, v))
        p.drawText(QRectF(left, bottom + 3, 120, fm.height()), int(Qt.AlignmentFlag.AlignLeft),
                   md.period_label(months[0]))
        p.drawText(QRectF(right - 120, bottom + 3, 120, fm.height()), int(Qt.AlignmentFlag.AlignRight),
                   md.period_label(months[-1]))
        lx = left
        names = [n for _, n in md.REGION_NAMES]
        for name, pts in self.lines:
            c = QColor(REGION_COLOURS[names.index(name) % len(REGION_COLOURS)])
            p.setPen(QPen(c, 2))
            for a, b in zip(pts, pts[1:]):
                p.drawLine(QPointF(x(a.period), y(a.value)), QPointF(x(b.period), y(b.value)))
            if len(pts) == 1:
                p.setBrush(c)
                p.drawEllipse(QPointF(x(pts[0].period), y(pts[0].value)), 3, 3)
            p.drawLine(QPointF(lx, fm.height() / 2 + 3), QPointF(lx + 16, fm.height() / 2 + 3))
            p.setPen(text)
            p.drawText(QPointF(lx + 20, fm.ascent() + 2), name)
            lx += 28 + fm.horizontalAdvance(name)


class RegionsPanel(QFrame):
    """HouseSigma's figures for each GTA region in its latest month, and the median price of each over time."""

    COLS = ["Region", "Month", "Median sold price", "vs a year ago", "Average sold price", "Sales", "New listings",
            "Sales-to-listings", "Days on market", "Sold-to-ask"]

    def __init__(self, on_enter=None):
        super().__init__()
        self.setFrameShape(QFrame.Shape.StyledPanel)
        self.setObjectName("marketTile")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 10, 12, 10)
        self.table = QTableWidget(len(md.REGION_NAMES), len(self.COLS))
        self.table.setHorizontalHeaderLabels(self.COLS)
        self.table.verticalHeader().hide()
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.table.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.table.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        lay.addWidget(self.table)
        self.chart = RegionChart()
        lay.addWidget(self.chart)
        foot = QHBoxLayout()
        note = QLabel("HouseSigma — all home types, from its Market Trends page for each region. Entered by hand: "
                      "HouseSigma has no data feed. Hover a figure for its changes.")
        note.setWordWrap(True)
        note.setStyleSheet(f"color: {MUTED.name()}; font-size: 8pt")
        foot.addWidget(note, 1)
        self.enter = QPushButton("Enter a Month…")
        if on_enter is not None:
            self.enter.clicked.connect(lambda *_: on_enter())
        foot.addWidget(self.enter)
        lay.addLayout(foot)

    def _cell(self, r: int, c: int, text: str, tip: str = "", colour: QColor | None = None) -> None:
        it = QTableWidgetItem(text)
        if c:
            it.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        if tip:
            it.setToolTip(tip)
        if colour is not None:
            it.setForeground(colour)
        self.table.setItem(r, c, it)

    def fill(self, pf) -> None:
        lines = []
        for r, (region, name) in enumerate(md.REGION_NAMES):
            latest = {m: md.latest(pf, md.region_key(region, m)) for m, *_ in md.REGION_METRICS}
            month = max((lt.period for lt in latest.values() if lt.value is not None), default="")
            self._cell(r, 0, name)
            self._cell(r, 1, md.period_label(month) if month else "Not entered yet")
            cols = {"median": 2, "average": 4, "sales": 5, "listings": 6, "dom": 8, "ratio": 9}
            for m, c in cols.items():
                lt = latest[m]
                s = lt.series
                if lt.value is None or lt.period != month:      # only the latest month's figures, side by side
                    self._cell(r, c, "—")
                    continue
                tip = (f"{s.label}, {md.period_label(lt.period)}\nvs last month: {md.fmt_change(s, lt.change(lt.previous))}"
                       f"\nvs a year ago: {md.fmt_change(s, lt.change(lt.year_ago))}")
                self._cell(r, c, md.fmt_value(s, lt.value), tip)
            med = latest["median"]
            ago = med.change(med.year_ago) if med.period == month else None
            colour = None if ago is None or abs(ago) < 0.05 else (POSITIVE if ago > 0 else NEGATIVE)
            self._cell(r, 3, md.fmt_change(med.series, ago) if ago is not None else "—", colour=colour)
            sales, lis = latest["sales"], latest["listings"]
            ok = sales.value and lis.value and sales.period == lis.period == month
            ratio = sales.value / lis.value * 100 if ok else None
            self._cell(r, 7, "—" if ratio is None else f"{ratio:.0f}%",
                       "" if ratio is None else "Above 60%: a seller's market; below 40%: a buyer's market")
            lines.append((name, md.points(pf, md.region_key(region, "median"))[-60:]))
        self.chart.set_lines(lines)
        h = self.table.horizontalHeader().height() + sum(self.table.rowHeight(i) for i in range(self.table.rowCount()))
        self.table.setFixedHeight(h + 2 * self.table.frameWidth())


class HouseSigmaDialog(QDialog):
    """A month of HouseSigma's figures, for each GTA region."""

    def __init__(self, pf, parent=None):
        super().__init__(parent)
        self.pf = pf
        self.setWindowTitle("Enter HouseSigma Figures for a Month")
        lay = QVBoxLayout(self)
        top = QHBoxLayout()
        top.addWidget(QLabel("Month"))
        self.month = QDateEdit(QDate.currentDate().addMonths(-1))
        self.month.setDisplayFormat("MMMM yyyy")
        self.month.dateChanged.connect(lambda *_: self._load())
        top.addWidget(self.month)
        top.addStretch(1)
        lay.addLayout(top)
        grid = QGridLayout()
        for c, (_, label, *_r) in enumerate(md.REGION_METRICS):
            h = QLabel(label)
            h.setStyleSheet("font-weight: bold")
            grid.addWidget(h, 0, c + 1)
        self.boxes: dict[str, QDoubleSpinBox] = {}
        for r, (region, name) in enumerate(md.REGION_NAMES):
            grid.addWidget(QLabel(name), r + 1, 0)
            for c, (m, _label, unit, _g, _d) in enumerate(md.REGION_METRICS):
                b = QDoubleSpinBox()
                b.setSpecialValueText("—")
                b.setGroupSeparatorShown(True)
                if unit == "%":
                    b.setRange(0, 199.9)
                    b.setDecimals(1)
                    b.setSuffix("%")
                else:
                    b.setRange(0, 100_000_000)
                    b.setDecimals(0)
                    if unit == "$":
                        b.setPrefix("$")
                b.setMinimumWidth(110 if unit == "$" else 80)
                self.boxes[md.region_key(region, m)] = b
                grid.addWidget(b, r + 1, c + 1)
        lay.addLayout(grid)
        link = QLabel(f"<a href='{md.HOUSESIGMA_URL}'>Open HouseSigma</a> (in your browser) — its Market Trends page, "
                      "for each region, all home types. Leave a figure blank to skip it.")
        link.setOpenExternalLinks(True)
        link.setWordWrap(True)
        lay.addWidget(link)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(self.save)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self._load()

    def month_key(self) -> str:
        d = self.month.date()
        return f"{d.year():04d}-{d.month():02d}"

    def _load(self) -> None:
        m = self.month_key()
        for k, b in self.boxes.items():
            b.setValue(next((p.value for p in md.points(self.pf, k) if p.period == m), 0))

    def save(self) -> None:
        vals = {k: b.value() or None for k, b in self.boxes.items()}
        if not any(vals.values()):
            error(self, "Enter HouseSigma Figures", "Enter at least one figure")
            return
        md.enter_month(self.pf, self.month_key(), vals)
        self.accept()


# ---- entering TRREB figures ----

class TrrebDialog(QDialog):
    KEYS = ["trreb_avg", "trreb_benchmark", "trreb_sales", "trreb_listings"]

    def __init__(self, pf, parent=None):
        super().__init__(parent)
        self.pf = pf
        self.setWindowTitle("Enter TRREB Figures for a Month")
        form = QFormLayout(self)
        self.month = QDateEdit(QDate.currentDate().addMonths(-1))
        self.month.setDisplayFormat("MMMM yyyy")
        self.month.dateChanged.connect(lambda *_: self._load())
        form.addRow("Month", self.month)
        self.boxes: dict[str, QDoubleSpinBox] = {}
        for k in self.KEYS:
            s = md.BY_KEY[k]
            b = QDoubleSpinBox()
            b.setRange(0, 100_000_000)
            b.setDecimals(0)
            b.setGroupSeparatorShown(True)
            b.setSpecialValueText("—")
            if s.unit == "$":
                b.setPrefix("$")
            self.boxes[k] = b
            form.addRow(s.label.replace("GTA ", "").capitalize(), b)
        link = QLabel(f"<a href='{md.TRREB_URL}'>Open TRREB Market Watch</a> (in your browser)")
        link.setOpenExternalLinks(True)
        form.addRow(link)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(self.save)
        bb.rejected.connect(self.reject)
        form.addRow(bb)
        self._load()

    def month_key(self) -> str:
        d = self.month.date()
        return f"{d.year():04d}-{d.month():02d}"

    def _load(self) -> None:
        m = self.month_key()
        for k, b in self.boxes.items():
            b.setValue(next((p.value for p in md.points(self.pf, k) if p.period == m), 0))

    def save(self) -> None:
        vals = {k: b.value() or None for k, b in self.boxes.items()}
        if not any(vals.values()):
            error(self, "Enter TRREB Figures", "Enter at least one figure")
            return
        md.enter_month(self.pf, self.month_key(), vals)
        self.accept()


class CapRateDialog(QDialog):
    """GTA cap rates for a quarter, by property type (in %)."""

    def __init__(self, pf, parent=None):
        super().__init__(parent)
        self.pf = pf
        self.setWindowTitle("Enter Cap Rates for a Quarter")
        form = QFormLayout(self)
        row = QHBoxLayout()
        self.quarter = QComboBox()
        for q in range(1, 5):
            self.quarter.addItem(f"Q{q}", q)
        today = QDate.currentDate()
        last = (today.month() - 1) // 3                   # the quarter just finished
        year = today.year() if last else today.year() - 1
        self.quarter.setCurrentIndex((last or 4) - 1)
        self.year = QDoubleSpinBox()
        self.year.setDecimals(0)
        self.year.setRange(1990, 2100)
        self.year.setValue(year)
        row.addWidget(self.quarter)
        row.addWidget(self.year)
        form.addRow("Quarter", row)
        self.quarter.currentIndexChanged.connect(lambda *_: self._load())
        self.year.valueChanged.connect(lambda *_: self._load())
        self.boxes: dict[str, QDoubleSpinBox] = {}
        for k in md.CAP_KEYS:
            b = QDoubleSpinBox()
            b.setRange(0, 29.99)
            b.setDecimals(2)
            b.setSingleStep(0.25)
            b.setSuffix("%")
            b.setSpecialValueText("—")
            self.boxes[k] = b
            form.addRow(md.BY_KEY[k].label.replace("GTA ", "").replace(" cap rate", "").capitalize(), b)
        hint = QLabel("From a quarterly cap rate report (CBRE, Altus …) or your broker — use the same source each "
                      "quarter so the trend is fair.")
        hint.setWordWrap(True)
        hint.setObjectName("hint")
        form.addRow(hint)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(self.save)
        bb.rejected.connect(self.reject)
        form.addRow(bb)
        self._load()

    def quarter_key(self) -> str:
        return f"{int(self.year.value())}-Q{self.quarter.currentData()}"

    def _load(self) -> None:
        q = self.quarter_key()
        for k, b in self.boxes.items():
            b.setValue(next((p.value for p in md.points(self.pf, k) if p.period == q), 0))

    def save(self) -> None:
        vals = {k: b.value() or None for k, b in self.boxes.items()}
        if not any(vals.values()):
            error(self, "Enter Cap Rates", "Enter at least one cap rate")
            return
        md.enter_quarter(self.pf, self.quarter_key(), vals)
        self.accept()


class PortfolioCapTile(QFrame):
    """Your own properties' cap rate, beside the market's."""

    def __init__(self):
        super().__init__()
        self.setFrameShape(QFrame.Shape.StyledPanel)
        self.setObjectName("marketTile")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 10, 12, 10)
        lay.setSpacing(4)
        t = QLabel("Your portfolio's cap rate")
        tf = t.font()
        tf.setBold(True)
        t.setFont(tf)
        lay.addWidget(t)
        self.value = QLabel("—")
        vf = QFont(self.value.font())
        vf.setPointSizeF(vf.pointSizeF() * 1.9)
        vf.setBold(True)
        self.value.setFont(vf)
        lay.addWidget(self.value)
        self.detail = QLabel()
        self.detail.setTextFormat(Qt.TextFormat.RichText)
        self.detail.setWordWrap(True)
        lay.addWidget(self.detail)
        lay.addStretch(1)
        foot = QLabel("Your real-estate holdings: the last 12 months' NOI (revenue less operating costs, from the "
                      "books) over their value (equity value plus debt), each at 100%.")
        foot.setWordWrap(True)
        foot.setStyleSheet(f"color: {MUTED.name()}; font-size: 8pt")
        lay.addWidget(foot)

    def fill(self, pf, performances) -> None:
        from ..money import fmt_money

        pc = ms.portfolio_cap(performances)
        self.value.setText("—" if pc.rate is None else f"{pc.rate:.2f}%")
        muted = MUTED.name()
        if pc.rate is None:
            self.detail.setText(f"<span style='color:{muted}'>No real-estate holding with NOI and a value yet"
                                + (f" ({', '.join(pc.left_out)})" if pc.left_out else "") + "</span>")
            return
        lines = [f"<span style='color:{muted}'>{pc.count} propert{'y' if pc.count == 1 else 'ies'} · NOI "
                 f"{fmt_money(pc.noi)} on {fmt_money(pc.value)}</span>"]
        mkt, ten = md.latest(pf, "cap_multires"), md.latest(pf, "goc_10y")
        if mkt.value is not None:
            bp = round((pc.rate - mkt.value) * 100)
            lines.append(f"<span style='color:{muted}'>vs GTA multi-res ({md.period_label(mkt.period)})</span> "
                         f"<b>{'+' if bp > 0 else '−' if bp < 0 else ''}{abs(bp)} bps</b>"
                         + (" — more income for the price" if bp > 0 else " — priced richer than the market"
                            if bp < 0 else ""))
        if ten.value is not None:
            sp = pc.rate - ten.value
            lines.append(f"<span style='color:{muted}'>over the 10-year bond yield</span> "
                         f"<b style='color:{(POSITIVE if sp >= 2 else NEGATIVE if sp <= 1 else MUTED).name()}'>"
                         f"{sp:+.2f} pts</b>".replace("+-", "−").replace(">-", ">−"))
        if pc.left_out:
            lines.append(f"<span style='color:{muted}'>Left out (no NOI or value): {', '.join(pc.left_out)}</span>")
        self.detail.setText("<br>".join(lines))


# ---- the page ----

class MarketDataPage(QWidget):
    updated = Signal()

    def __init__(self, pf, performances=None):
        super().__init__()
        self.pf = pf
        self.performances = performances or (lambda: [])     # () -> the portfolio's performances
        self._busy = False
        self._done = _Done()
        self._done.finished.connect(self._fetched)
        lay = QVBoxLayout(self)
        bar = QHBoxLayout()
        title = QLabel("Market Data")
        f = title.font()
        f.setPointSizeF(f.pointSizeF() * 1.4)
        f.setBold(True)
        title.setFont(f)
        bar.addWidget(title)
        bar.addSpacing(12)
        self.last = QLabel()
        self.last.setStyleSheet(f"color: {MUTED.name()}")
        bar.addWidget(self.last)
        bar.addSpacing(16)
        self.verdict_btn = QPushButton()              # the overall call; opens the signals
        self.verdict_btn.setFlat(True)
        self.verdict_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.verdict_btn.setToolTip("Where the leading signals say prices are headed over the next 12 months — "
                                    "click for each signal, its rule and the track record")
        self.verdict_btn.clicked.connect(lambda *_: self.tabs.setCurrentWidget(self.signals_view))
        bar.addWidget(self.verdict_btn)
        bar.addStretch(1)
        bar.addWidget(QLabel("Update automatically:"))
        self.freq = QComboBox()
        for text, key in (("Daily", "daily"), ("Weekly", "weekly"), ("Off", "off")):
            self.freq.addItem(text, key)
        self.freq.setCurrentIndex(max(self.freq.findData(md.frequency(pf)), 0))
        self.freq.currentIndexChanged.connect(lambda *_: md.set_frequency(self.pf, self.freq.currentData()))
        bar.addWidget(self.freq)
        self.update_btn = QPushButton("Update Now")
        self.update_btn.setObjectName("primary")
        self.update_btn.setToolTip("Pull the latest figures from the Bank of Canada, Statistics Canada and FRED")
        self.update_btn.clicked.connect(lambda *_: self.update_now())
        bar.addWidget(self.update_btn)
        enter = QPushButton("Enter TRREB Month…")
        enter.setToolTip("TRREB's GTA resale figures aren't a data feed: enter them from its monthly Market Watch")
        enter.clicked.connect(lambda *_: self.enter_trreb())
        bar.addWidget(enter)
        hs = QPushButton("Enter HouseSigma Month…")
        hs.setToolTip("HouseSigma's figures for Toronto, Peel, York, Durham and Halton, from its Market Trends page")
        hs.clicked.connect(lambda *_: self.enter_housesigma())
        bar.addWidget(hs)
        caps = QPushButton("Enter Cap Rates…")
        caps.setToolTip("GTA cap rates by property type, each quarter, from a cap rate report or your broker")
        caps.clicked.connect(lambda *_: self.enter_caps())
        bar.addWidget(caps)
        imp = QPushButton("Import CSV…")
        imp.setToolTip("TRREB figures (a Month column and any of: Average, Benchmark, Sales, New listings) or cap "
                       "rates (a Quarter column and any of: Multi-residential, Industrial, Office, Retail) or "
                       "HouseSigma's figures (Month and Region columns and any of: Median, Average, Sales, New "
                       "listings, Days on market, Sold-to-ask)")
        imp.clicked.connect(lambda *_: self.import_trreb())
        bar.addWidget(imp)
        lay.addLayout(bar)
        self.status = QLabel()
        self.status.setWordWrap(True)
        self.status.hide()
        lay.addWidget(self.status)

        # the headline figures, big, in a bar across the top (like the Portfolio Summary)
        self.headline = QFrame()
        self.headline.setObjectName("marketHeadline")
        self.headline.setFrameShape(QFrame.Shape.StyledPanel)
        hl = QHBoxLayout(self.headline)
        hl.setContentsMargins(14, 8, 14, 8)
        self.heads: dict[str, tuple[QLabel, QLabel]] = {}
        for i, (key, name) in enumerate(HEADLINE):
            if i:
                sep = QFrame()
                sep.setFrameShape(QFrame.Shape.VLine)
                sep.setStyleSheet(f"color: {MUTED.name()}")
                hl.addWidget(sep)
            cell = QVBoxLayout()
            cell.setSpacing(0)
            lab = QLabel(name)
            lab.setStyleSheet(f"color: {MUTED.name()}")
            val = QLabel("—")
            vf = QFont(val.font())
            vf.setPointSizeF(vf.pointSizeF() * 2.0)
            vf.setBold(True)
            val.setFont(vf)
            sub = QLabel()
            sub.setTextFormat(Qt.TextFormat.RichText)
            cell.addWidget(lab)
            cell.addWidget(val)
            cell.addWidget(sub)
            hl.addLayout(cell, 1)
            self.heads[key] = (val, sub)
        lay.addWidget(self.headline)

        self.tabs = QTabWidget()
        lay.addWidget(self.tabs, 1)
        # dashboard
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        inner = QWidget()
        il = QVBoxLayout(inner)
        self.tiles: dict[str, Tile] = {}
        self.group_heads: dict[str, QLabel] = {}
        for group in md.GROUPS:
            h = QLabel(group)
            h.setTextFormat(Qt.TextFormat.RichText)
            self.group_heads[group] = h
            hf = h.font()
            hf.setPointSizeF(hf.pointSizeF() * 1.2)
            hf.setBold(True)
            h.setFont(hf)
            il.addSpacing(6)
            il.addWidget(h)
            grid = QGridLayout()
            grid.setSpacing(10)
            if group == md.REGIONS:                    # a table of the regions, not 30 tiles
                self.regions = RegionsPanel(on_enter=self.enter_housesigma)
                il.addWidget(self.regions)
                continue
            members = [s for s in md.SERIES if s.group == group]
            for i, s in enumerate(members):
                tile = Tile(s, on_enter=self.enter_caps if s.group == md.CAPS else self.enter_trreb)
                tile.setMinimumHeight(250)
                self.tiles[s.key] = tile
                grid.addWidget(tile, i // PER_ROW, i % PER_ROW)
            if group == md.CAPS:                       # your own properties beside the market
                self.portfolio_cap = PortfolioCapTile()
                k = len(members)
                grid.addWidget(self.portfolio_cap, k // PER_ROW, k % PER_ROW)
            for c in range(PER_ROW):
                grid.setColumnStretch(c, 1)
            il.addLayout(grid)
        il.addStretch(1)
        scroll.setWidget(inner)
        self.tabs.addTab(scroll, "Dashboard")
        self.signals_view = SignalsView()
        self.tabs.addTab(self.signals_view, "Signals")
        # the figures
        data = QWidget()
        dl = QVBoxLayout(data)
        top = QHBoxLayout()
        top.addWidget(QLabel("Series:"))
        self.pick = QComboBox()
        for s in md.SERIES:
            self.pick.addItem(f"{s.label} ({s.source})", s.key)
        self.pick.currentIndexChanged.connect(lambda *_: self.fill_data())
        top.addWidget(self.pick, 1)
        self.delete_btn = QPushButton("Delete Figure")
        self.delete_btn.setToolTip("Take out a figure you entered")
        self.delete_btn.clicked.connect(lambda *_: self.delete_point())
        top.addWidget(self.delete_btn)
        dl.addLayout(top)
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["Period", "Value", "As of", "Change"])
        self.table.verticalHeader().hide()
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        dl.addWidget(self.table, 1)
        note = QLabel("Public data only: the Bank of Canada (interest rates, bond yields, the dollar), Statistics "
                      "Canada (housing prices, rents, housing starts, unemployment, inflation, GDP) and FRED, the "
                      "Federal Reserve Bank of St. Louis (oil, stocks, US yields). Nothing about you or your "
                      "companies is sent. TRREB's GTA resale figures and HouseSigma's figures by region are entered "
                      "by hand each month.")
        note.setObjectName("hint")
        note.setWordWrap(True)
        dl.addWidget(note)
        self.tabs.addTab(data, "Figures")

        self.timer = QTimer(self)
        self.timer.setInterval(CHECK_EVERY_MS)
        self.timer.timeout.connect(self.check_due)
        if AUTO:
            self.timer.start()
            QTimer.singleShot(1500, self.check_due)
        self.refresh()

    # -- filling --

    def refresh(self) -> None:
        for t in self.tiles.values():
            t.fill(self.pf)
        try:
            perfs = self.performances() or []
        except Exception:  # noqa: BLE001
            perfs = []
        self.portfolio_cap.fill(self.pf, perfs)
        self.regions.fill(self.pf)
        for key, (val, sub) in self.heads.items():
            tile = self.tiles[key]
            lt = md.latest(self.pf, key)
            val.setText(md.fmt_value(tile.series, lt.value))
            if lt.value is None:
                sub.setText(f"<span style='color:{MUTED.name()}'>not entered yet</span>" if tile.series.manual
                            else "")
            else:
                ago = lt.change(lt.year_ago)
                sub.setText(f"<span style='color:{MUTED.name()}'>{md.period_label(lt.period)}</span>"
                            + (" &nbsp;" + tile._change_html("vs 1 yr", ago) if ago is not None else ""))
        last = md.last_update(self.pf)
        self.last.setText(f"Updated {last:%b %d, %Y %H:%M}" if last else "Not updated yet")
        self.fill_signals()
        self.fill_data()

    def fill_signals(self) -> None:
        data = ms.Data(self.pf)
        c = self.call = ms.call(None, ms.signals_of(data))
        self.track = ms.track_record(data=data)
        self.signals_view.fill(c, self.track)
        g, n, sl = c.counts()
        self.verdict_btn.setText(f"Outlook: {signal_text(c.direction, c.outlook)}" + (
            f"  ({g} up · {n} neutral · {sl} down)" if c.score is not None else ""))
        self.verdict_btn.setStyleSheet(f"color: {signal_colour(c.direction).name()}; font-weight: bold")
        by_key = {}
        for x in c.signals:
            if x.key and x.key not in by_key:
                by_key[x.key] = x
        for key, tile in self.tiles.items():
            tile.set_signal(by_key.get(key))
        for group, h in self.group_heads.items():          # each section: its counted signals
            mine = [x for x in c.leading if x.key and md.BY_KEY[x.key].group == group]
            sc = ms.score_of(mine)
            d = None if sc is None else ms.Call(sc, mine).direction
            h.setText(group + ("" if sc is None else
                               f" &nbsp;<span style='color:{signal_colour(d).name()}; font-size:small'>"
                               f"{ARROW[d]} {WORDS_SHORT[d]}</span>"))

    def fill_data(self) -> None:
        key = self.pick.currentData()
        if not key:
            return
        s = md.BY_KEY[key]
        pts = list(reversed(md.points(self.pf, key)))
        t = self.table
        t.setRowCount(len(pts))
        for r, p in enumerate(pts):
            prev = pts[r + 1].value if r + 1 < len(pts) else None
            ch = None
            if prev is not None:
                ch = p.value - prev if s.unit == "%" else ((p.value - prev) / prev * 100 if prev else None)
            for c, v in enumerate((md.period_label(p.period), md.fmt_value(s, p.value), p.as_of,
                                   md.fmt_change(s, ch) if prev is not None else "")):
                it = QTableWidgetItem(v)
                it.setData(Qt.ItemDataRole.UserRole, p.period)
                if c:
                    it.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                t.setItem(r, c, it)
        self.delete_btn.setEnabled(s.manual)

    # -- updating --

    def check_due(self) -> None:
        if md.due(self.pf):
            self.update_now(quiet=True)

    def update_now(self, quiet: bool = False) -> None:
        if self._busy:
            return
        self._busy = True
        self._quiet = quiet
        self.update_btn.setEnabled(False)
        self.update_btn.setText("Updating…")
        QThreadPool.globalInstance().start(_FetchJob(self._done))

    def _fetched(self, result) -> None:
        got, problems = result
        self._busy = False
        self.update_btn.setEnabled(True)
        self.update_btn.setText("Update Now")
        try:
            n = md.store(self.pf, got)
        except Exception as e:  # noqa: BLE001
            n, problems = 0, problems + [str(e)]
        self.show_status(n, problems)
        self.refresh()
        self.updated.emit()

    def show_status(self, n: int, problems: list[str]) -> None:
        if problems:
            self.status.setText("<b style='color:%s'>Couldn't update everything</b> — showing the figures pulled "
                                "last. %s" % (NEGATIVE.name(), "; ".join(problems)))
            self.status.show()
        elif not getattr(self, "_quiet", False):
            self.status.setText(f"Up to date — {n} new or revised figure{'s' if n != 1 else ''}.")
            self.status.show()
        else:
            self.status.hide()

    # -- TRREB --

    def enter_trreb(self) -> None:
        if TrrebDialog(self.pf, self).exec():
            self.refresh()

    def enter_housesigma(self) -> None:
        if HouseSigmaDialog(self.pf, self).exec():
            self.refresh()

    def enter_caps(self) -> None:
        if CapRateDialog(self.pf, self).exec():
            self.refresh()

    def import_trreb(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Import Figures", "", "CSV files (*.csv)")
        if not path:
            return
        try:
            n = md.import_csv(self.pf, path)
        except Exception as e:  # noqa: BLE001
            error(self, "Import Figures", str(e))
            return
        info(self, "Import Figures", f"{n} row{'s' if n != 1 else ''} imported.")
        self.refresh()

    def delete_point(self) -> None:
        key = self.pick.currentData()
        r = self.table.currentRow()
        if not key or r < 0 or not md.BY_KEY[key].manual:
            return
        period = self.table.item(r, 0).data(Qt.ItemDataRole.UserRole)
        if confirm(self, "Delete Figure", f"Delete {md.BY_KEY[key].label} for {md.period_label(period)}?"):
            md.delete_point(self.pf, key, period)
            self.refresh()

    def open_trreb(self) -> None:
        QDesktopServices.openUrl(QUrl(md.TRREB_URL))
