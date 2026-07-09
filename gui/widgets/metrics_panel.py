"""
gui/widgets/metrics_panel.py — Left panel: live metrics, compact action row,
and an embedded live alert list.

Changes vs original:
  - The four action buttons (Start / Stop / Clear / Engineer) now sit in a
    single compact horizontal row instead of stacked full-width buttons.
  - A live alert list (AlertListView, compact) is embedded below the buttons.
    Wire it by calling attach_alert_manager(manager) from OperatorPage.

All public labels and signals are unchanged so operator_page.py needs no edits
to its metric-update logic.
"""

from PySide6.QtCore import Qt, Signal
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
        val_profiles, val_thickness, val_avg_thickness, val_quality,
        val_length, val_tilt, avg_thick_details
    """

    start_clicked = Signal()
    stop_clicked = Signal()
    clear_clicked = Signal()
    engineer_login_clicked = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setProperty("class", "PanelCard")
        self.setFixedWidth(340)

        v = QVBoxLayout(self)
        v.setContentsMargins(16, 16, 16, 16)
        v.setSpacing(10)

        # ── Header ───────────────────────────────────────────────────────
        lbl_hdr = QLabel("LIVE METRICS")
        lbl_hdr.setProperty("class", "CardHeaderTitle")
        v.addWidget(lbl_hdr)

        # ── Live metric cells ────────────────────────────────────────────
        self.val_profiles = self._make_info_cell("PROFILES CAPTURED", "0", v)
        self.val_thickness = self._make_info_cell("CURRENT THICKNESS", "0.000 mm", v)

        # ── AVG THICKNESS panel with details ─────────────────────────────
        avg_panel = QWidget()
        avg_panel.setProperty("class", "StatusContainerBlock")
        avg_lay = QVBoxLayout(avg_panel)
        avg_lay.setContentsMargins(8, 8, 8, 8)
        avg_lay.setSpacing(4)

        lbl_avg = QLabel("AVG THICKNESS (RANGE)")
        lbl_avg.setProperty("class", "StatusLabelText")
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
        self.val_length = self._make_info_cell("TRUE LENGTH", "—", v)
        self.val_tilt = self._make_info_cell("TILT ANGLE", "—", v)

        # ── Compact action button row (single line) ──────────────────────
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
            # Shrink font via QFont only — never inline stylesheet, so the
            # class-based button colours from the global QSS are preserved.
            bf = b.font()
            bf.setPointSize(9)
            b.setFont(bf)
            btn_row.addWidget(b, stretch=1)

        v.addLayout(btn_row)

        # ── Embedded live alert list ─────────────────────────────────────
        alert_hdr = QLabel("ACTIVE ALERTS")
        alert_hdr.setProperty("class", "CardHeaderTitle")
        v.addWidget(alert_hdr)

        self.alert_list = AlertListView(compact=True)
        v.addWidget(self.alert_list, stretch=1)

    # ── Alert wiring ──────────────────────────────────────────────────────
    def attach_alert_manager(self, manager: AlertManager):
        """Connect the shared AlertManager to the embedded alert list."""
        self.alert_list.attach_manager(manager)

    # ── Helpers ───────────────────────────────────────────────────────────
    def _make_info_cell(self, title, content, target_layout):
        """Create a labeled value cell."""
        block = QWidget()
        block.setProperty("class", "StatusContainerBlock")
        lay = QVBoxLayout(block)
        lay.setContentsMargins(8, 6, 8, 6)
        lay.setSpacing(1)

        lbl = QLabel(title)
        lbl.setProperty("class", "StatusLabelText")
        lay.addWidget(lbl)

        val = QLabel(content)
        val.setStyleSheet("font-size: 16px; font-weight: bold; color: #1f2328;")
        lay.addWidget(val)

        target_layout.addWidget(block)
        return val

    def set_quality(self, quality_pass: bool):
        """Update quality label with color."""
        status = "PASS" if quality_pass else "FAIL"
        color = "#2da44e" if quality_pass else "#cf222e"
        self.val_quality.setText(status)
        self.val_quality.setStyleSheet(
            f"font-size: 16px; font-weight: bold; color: {color};"
        )

    def clear(self):
        """Reset all values."""
        self.val_profiles.setText("0")
        self.val_thickness.setText("0.000 mm")
        self.val_avg_thickness.setText("—")
        self.avg_thick_details.setText("Profile: — | Length: —")
        self.val_length.setText("—")
        self.val_tilt.setText("—")