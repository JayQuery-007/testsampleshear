"""
gui/widgets/metrics_panel.py — Left panel: live metrics, compact action row,
embedded live alert list, and current sheet number.

Changes vs previous version:
  - Added CURRENT SHEET badge at the top, wired via attach_sheet_store().
  - Button property classes, font sizing, and all other styling preserved
    exactly from the original so QSS rules continue to apply correctly.
"""

from PySide6.QtCore import Qt, Signal, Slot
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QSizePolicy,
)

from gui.widgets.alert_list_view import AlertListView
from services.alert_manager import AlertManager


class MetricsPanel(QWidget):
    """
    Left-side panel with live metrics, a compact action-button row, and a
    live alert list.

    Signals emitted:
        start_clicked, stop_clicked, clear_clicked, engineer_login_clicked

    Public value labels (updated by parent):
        val_sheet_no, val_profiles, val_thickness, val_avg_thickness,
        val_quality, val_length, val_tilt, avg_thick_details
    """

    start_clicked          = Signal()
    stop_clicked           = Signal()
    clear_clicked          = Signal()
    engineer_login_clicked = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setProperty("class", "MetricsPanel")
        self.setFixedWidth(300)

        v = QVBoxLayout(self)
        v.setContentsMargins(12, 16, 12, 16)
        v.setSpacing(8)

        # ── Header ───────────────────────────────────────────────────────
        lbl_hdr = QLabel("LIVE METRICS")
        lbl_hdr.setProperty("class", "PanelHeader")
        v.addWidget(lbl_hdr)

        # ── Current sheet badge ───────────────────────────────────────────
        sheet_card = QWidget()
        sheet_card.setProperty("class", "MetricCard")
        sheet_card.setStyleSheet(
            "QWidget[class='MetricCard'] { border: 1.5px solid #F97316; background: #FFF7ED; }"
        )
        sheet_lay = QVBoxLayout(sheet_card)
        sheet_lay.setContentsMargins(10, 8, 10, 8)
        sheet_lay.setSpacing(2)

        lbl_sheet_hdr = QLabel("CURRENT SHEET")
        lbl_sheet_hdr.setProperty("class", "MetricCardLabel")
        sheet_lay.addWidget(lbl_sheet_hdr)

        self.val_sheet_no = QLabel("—")
        self.val_sheet_no.setProperty("class", "MetricCardValueLarge")
        self.val_sheet_no.setStyleSheet(
            "font-size: 26px; font-weight: bold; color: #F97316;"
        )
        sheet_lay.addWidget(self.val_sheet_no)
        v.addWidget(sheet_card)

        # ── Standard metric cells ─────────────────────────────────────────
        self.val_profiles  = self._make_info_cell("PROFILES CAPTURED", "0",        v)
        self.val_thickness = self._make_info_cell("CURRENT THICKNESS", "0.000 mm", v)

        # ── AVG THICKNESS panel with details ──────────────────────────────
        avg_panel = QWidget()
        avg_panel.setProperty("class", "MetricCard")
        avg_lay = QVBoxLayout(avg_panel)
        avg_lay.setContentsMargins(10, 8, 10, 8)
        avg_lay.setSpacing(4)

        lbl_avg = QLabel("AVG THICKNESS (RANGE)")
        lbl_avg.setProperty("class", "MetricCardLabel")
        avg_lay.addWidget(lbl_avg)

        self.val_avg_thickness = QLabel("—")
        avg_font = self.val_avg_thickness.font()
        avg_font.setPointSize(18)
        avg_font.setBold(True)
        self.val_avg_thickness.setFont(avg_font)
        self.val_avg_thickness.setStyleSheet("color: #1f2328;")
        avg_lay.addWidget(self.val_avg_thickness)

        self.avg_thick_details = QLabel("Profile: — | Length: —")
        details_font = self.avg_thick_details.font()
        details_font.setPointSize(8)
        self.avg_thick_details.setFont(details_font)
        self.avg_thick_details.setStyleSheet("color: #57606a;")
        avg_lay.addWidget(self.avg_thick_details)

        v.addWidget(avg_panel)

        self.val_quality = self._make_info_cell("QUALITY STATUS", "WAITING", v)
        self.val_length  = self._make_info_cell("TRUE LENGTH",     "—",      v)
        self.val_tilt    = self._make_info_cell("TILT ANGLE",      "—",      v)

        # ── Compact action button row ─────────────────────────────────────
        btn_row = QHBoxLayout()
        btn_row.setSpacing(6)
        btn_row.setContentsMargins(0, 2, 0, 2)

        btn_start = QPushButton("Start")
        btn_start.setProperty("class", "ActionStartButton")
        btn_start.clicked.connect(self.start_clicked.emit)

        btn_stop = QPushButton("Stop")
        btn_stop.setProperty("class", "ActionStopButton")
        btn_stop.clicked.connect(self.stop_clicked.emit)

        btn_clear = QPushButton("Clear")
        btn_clear.setProperty("class", "ActionSecondaryButton")
        btn_clear.clicked.connect(self.clear_clicked.emit)

        btn_engineer = QPushButton("Engineer")
        btn_engineer.setProperty("class", "ActionSecondaryButton")
        btn_engineer.clicked.connect(self.engineer_login_clicked.emit)

        for b in (btn_start, btn_stop, btn_clear, btn_engineer):
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setMinimumHeight(32)
            b.setMaximumHeight(34)
            b.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            # Font size via QFont only — preserves class-based QSS colour rules
            bf = b.font()
            bf.setPointSize(9)
            b.setFont(bf)
            btn_row.addWidget(b)

        v.addLayout(btn_row)

        # ── Embedded live alert list ──────────────────────────────────────
        alert_hdr = QLabel("ACTIVE ALERTS")
        alert_hdr.setProperty("class", "PanelHeader")
        v.addWidget(alert_hdr)

        self.alert_list = AlertListView(compact=True)
        v.addWidget(self.alert_list, stretch=1)

    # ── Sheet store wiring ────────────────────────────────────────────────

    def attach_sheet_store(self, store):
        """Connect to SheetStore so the operator always sees the current sheet."""
        store.sheet_added.connect(self._on_sheet_added)
        # Replay current count if switching modes mid-session
        if store.count > 0:
            self.val_sheet_no.setText(f"#{store.count}")

    @Slot(int, dict)
    def _on_sheet_added(self, sheet_no: int, record: dict):
        self.val_sheet_no.setText(f"#{sheet_no}")

    # ── Alert wiring ──────────────────────────────────────────────────────

    def attach_alert_manager(self, manager: AlertManager):
        self.alert_list.attach_manager(manager)

    # ── Helpers ───────────────────────────────────────────────────────────

    def _make_info_cell(self, title: str, content: str, target_layout) -> QLabel:
        block = QWidget()
        block.setProperty("class", "MetricCard")
        lay = QVBoxLayout(block)
        lay.setContentsMargins(10, 8, 10, 8)
        lay.setSpacing(2)

        lbl = QLabel(title)
        lbl.setProperty("class", "MetricCardLabel")
        lay.addWidget(lbl)

        val = QLabel(content)
        val.setProperty("class", "MetricCardValue")
        lay.addWidget(val)

        target_layout.addWidget(block)
        return val

    def set_quality(self, quality_pass: bool):
        status = "PASS" if quality_pass else "FAIL"
        state  = "pass" if quality_pass else "fail"
        self.val_quality.setText(status)
        self.val_quality.setProperty("state", state)
        self.val_quality.style().unpolish(self.val_quality)
        self.val_quality.style().polish(self.val_quality)

    def clear(self):
        """Reset all live metric values. Sheet number intentionally NOT cleared."""
        self.val_profiles.setText("0")
        self.val_thickness.setText("0.000 mm")
        self.val_avg_thickness.setText("—")
        self.avg_thick_details.setText("Profile: — | Length: —")
        self.val_quality.setText("WAITING")
        self.val_quality.setProperty("state", "idle")
        self.val_quality.style().unpolish(self.val_quality)
        self.val_quality.style().polish(self.val_quality)
        self.val_length.setText("—")
        self.val_tilt.setText("—")