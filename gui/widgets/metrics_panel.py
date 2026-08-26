"""
gui/widgets/metrics_panel.py — Left panel: 4 metrics + sheet counter + alerts.

Layout (top to bottom):
  LIVE METRICS header
  CURRENT SHEET badge    (was in topbar, now here)
  THICKNESS
  AVG THICKNESS (range)
  LENGTH (naive: delta_profile × mm_per_profile)
  TILT ANGLE
  PASS / FAIL quality badge
  2×2 button grid  [Start] [Stop]
                   [Clear] [Engineer]
  ──────────────────────────────────
  ACTIVE ALERTS
  <alert list>

`val_tilt` was added because gui/pages/operator_page.py calls
`self.metrics.val_tilt.setText(...)` on every profile to show the sheet's
tilt angle, but this widget never defined that attribute — it was raising
an AttributeError on every single profile (100-200x/sec), which is
expensive on its own (exception handling + console traceback spam) quite
apart from the tilt reading never actually being visible.
"""

from PySide6.QtCore import Qt, Signal, Slot
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QGridLayout, QHBoxLayout,
    QLabel, QPushButton, QSizePolicy, QFrame,
)

from gui.widgets.alert_list_view import AlertListView
from services.alert_manager import AlertManager


class MetricsPanel(QWidget):
    start_clicked          = Signal()
    stop_clicked           = Signal()
    clear_clicked          = Signal()
    engineer_login_clicked = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setProperty("class", "MetricsPanel")
        self.setFixedWidth(284)

        v = QVBoxLayout(self)
        v.setContentsMargins(12, 14, 12, 14)
        v.setSpacing(8)

        # ── Header ────────────────────────────────────────────────────────
        hdr = QLabel("LIVE METRICS")
        hdr.setProperty("class", "PanelHeader")
        v.addWidget(hdr)

        # ── Current Sheet badge ───────────────────────────────────────────
        sheet_card = QWidget()
        sheet_card.setProperty("class", "MetricCard")
        sheet_card.setStyleSheet(
            "QWidget[class='MetricCard'] { border: 1.5px solid #F97316; background: #FFF7ED; }"
        )
        sc_lay = QVBoxLayout(sheet_card)
        sc_lay.setContentsMargins(12, 8, 12, 8)
        sc_lay.setSpacing(2)
        lbl_sheet = QLabel("CURRENT SHEET")
        lbl_sheet.setProperty("class", "MetricCardLabel")
        self.val_sheet_no = QLabel("—")
        self.val_sheet_no.setStyleSheet(
            "font-size: 24px; font-weight: bold; color: #F97316;"
        )
        sc_lay.addWidget(lbl_sheet)
        sc_lay.addWidget(self.val_sheet_no)
        v.addWidget(sheet_card)

        # ── THICKNESS ─────────────────────────────────────────────────────
        self.val_thickness = self._metric_card("THICKNESS", "— mm", v, pt=17)

        # ── AVG THICKNESS ─────────────────────────────────────────────────
        avg_card = QWidget()
        avg_card.setProperty("class", "MetricCard")
        avg_lay = QVBoxLayout(avg_card)
        avg_lay.setContentsMargins(12, 8, 12, 8)
        avg_lay.setSpacing(4)
        avg_lay.addWidget(self._lbl("AVG THICKNESS  (SELECTION)", "MetricCardLabel"))
        self.val_avg_thickness = QLabel("—")
        f = QFont(); f.setPointSize(16); f.setBold(True)
        self.val_avg_thickness.setFont(f)
        self.val_avg_thickness.setStyleSheet("color: #0D1B2A;")
        avg_lay.addWidget(self.val_avg_thickness)
        self.avg_thick_details = QLabel("Profile: — | Length: —")
        df = QFont(); df.setPointSize(8)
        self.avg_thick_details.setFont(df)
        self.avg_thick_details.setStyleSheet("color: #57606a;")
        avg_lay.addWidget(self.avg_thick_details)
        v.addWidget(avg_card)

        # ── LENGTH ───────────────────────────────────────────────────────
        self.val_length = self._metric_card("LENGTH", "—", v, pt=17)

        # ── TILT ANGLE ───────────────────────────────────────────────────
        self.val_tilt = self._metric_card("TILT ANGLE", "—", v, pt=17)

        # ── QUALITY ──────────────────────────────────────────────────────
        qual_card = QWidget()
        qual_card.setProperty("class", "MetricCard")
        ql = QVBoxLayout(qual_card)
        ql.setContentsMargins(12, 8, 12, 8)
        ql.setSpacing(4)
        ql.addWidget(self._lbl("QUALITY STATUS", "MetricCardLabel"))
        self.val_quality = QLabel("WAITING")
        qf = QFont(); qf.setPointSize(15); qf.setBold(True)
        self.val_quality.setFont(qf)
        self.val_quality.setStyleSheet("color: #5A7184;")
        ql.addWidget(self.val_quality)
        v.addWidget(qual_card)

        # ── 2×2 button grid ──────────────────────────────────────────────
        btn_grid = QGridLayout()
        btn_grid.setSpacing(6)
        btn_grid.setContentsMargins(0, 4, 0, 0)

        self._btn_start    = self._btn("Start",    "ActionStartButton")
        self._btn_stop     = self._btn("Stop",     "ActionStopButton")
        self._btn_clear    = self._btn("Clear",    "ActionSecondaryButton")
        self._btn_engineer = self._btn("Engineer", "ActionSecondaryButton")

        self._btn_start.clicked.connect(self.start_clicked.emit)
        self._btn_stop.clicked.connect(self.stop_clicked.emit)
        self._btn_clear.clicked.connect(self.clear_clicked.emit)
        self._btn_engineer.clicked.connect(self.engineer_login_clicked.emit)

        btn_grid.addWidget(self._btn_start,    0, 0)
        btn_grid.addWidget(self._btn_stop,     0, 1)
        btn_grid.addWidget(self._btn_clear,    1, 0)
        btn_grid.addWidget(self._btn_engineer, 1, 1)

        v.addLayout(btn_grid)

        # ── Divider ───────────────────────────────────────────────────────
        div = QFrame()
        div.setFrameShape(QFrame.Shape.HLine)
        div.setStyleSheet("background: #C8D4E0; max-height: 1px; border: none;")
        v.addWidget(div)

        # ── Active alerts ─────────────────────────────────────────────────
        alert_hdr = QLabel("ACTIVE ALERTS")
        alert_hdr.setProperty("class", "PanelHeader")
        v.addWidget(alert_hdr)

        self.alert_list = AlertListView(compact=True)
        v.addWidget(self.alert_list, stretch=1)

    # ── Sheet store wiring ────────────────────────────────────────────────

    def attach_sheet_store(self, store):
        store.sheet_added.connect(self._on_sheet_added)
        store.sheet_count_changed.connect(self._on_count_changed)
        if store.count > 0:
            self.val_sheet_no.setText(f"#{store.count}")

    @Slot(int, dict)
    def _on_sheet_added(self, sheet_no: int, record: dict):
        self.val_sheet_no.setText(f"#{sheet_no}")

    @Slot(int)
    def _on_count_changed(self, count: int):
        if count == 0:
            self.val_sheet_no.setText("—")
        else:
            self.val_sheet_no.setText(f"#{count}")

    # ── Alert wiring ──────────────────────────────────────────────────────

    def attach_alert_manager(self, manager: AlertManager):
        self.alert_list.attach_manager(manager)

    # ── Quality ───────────────────────────────────────────────────────────

    def set_quality(self, quality_pass: bool):
        colour = "#16A34A" if quality_pass else "#DC2626"
        text   = "PASS" if quality_pass else "FAIL"
        state  = "pass" if quality_pass else "fail"
        self.val_quality.setText(text)
        self.val_quality.setStyleSheet(
            f"font-size: 15px; font-weight: bold; color: {colour};"
        )
        self.val_quality.setProperty("state", state)
        self.val_quality.style().unpolish(self.val_quality)
        self.val_quality.style().polish(self.val_quality)

    # ── Clear ─────────────────────────────────────────────────────────────

    def clear(self):
        self.val_thickness.setText("— mm")
        self.val_avg_thickness.setText("—")
        self.avg_thick_details.setText("Profile: — | Length: —")
        self.val_length.setText("—")
        self.val_tilt.setText("—")
        self.val_quality.setText("WAITING")
        self.val_quality.setStyleSheet(
            "font-size: 15px; font-weight: bold; color: #5A7184;"
        )
        self.val_quality.setProperty("state", "idle")
        self.val_quality.style().unpolish(self.val_quality)
        self.val_quality.style().polish(self.val_quality)

    # ── Helpers ───────────────────────────────────────────────────────────

    def _metric_card(self, title: str, initial: str, target, pt: int = 16) -> QLabel:
        card = QWidget()
        card.setProperty("class", "MetricCard")
        lay = QVBoxLayout(card)
        lay.setContentsMargins(12, 8, 12, 8)
        lay.setSpacing(2)
        lay.addWidget(self._lbl(title, "MetricCardLabel"))
        val = QLabel(initial)
        f = QFont(); f.setPointSize(pt); f.setBold(True)
        val.setFont(f)
        val.setStyleSheet("color: #0D1B2A;")
        lay.addWidget(val)
        target.addWidget(card)
        return val

    @staticmethod
    def _lbl(text: str, cls: str) -> QLabel:
        l = QLabel(text)
        l.setProperty("class", cls)
        return l

    @staticmethod
    def _btn(text: str, cls: str) -> QPushButton:
        b = QPushButton(text)
        b.setProperty("class", cls)
        b.setCursor(Qt.CursorShape.PointingHandCursor)
        b.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        b.setMinimumHeight(34)
        b.setMaximumHeight(36)
        f = b.font(); f.setPointSize(9); b.setFont(f)
        return b