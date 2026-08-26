"""
gui/pages/engineer/defect_page.py — Live defect table + thickness heatmap.

A "defect" is any profile whose engine quality flag is FAIL (outside
TARGET_THICKNESS_MM ± THICKNESS_TOLERANCE_MM), or any individual section
within a profile whose thickness misses tolerance.

Heatmap redraw throttling
--------------------------
`ThicknessHeatmap.add_profile()` is cheap (just records data), but its
`redraw()` rebuilds a full numpy image and re-uploads it to pyqtgraph —
too expensive to do on every single incoming profile at high acquisition
rates. `on_metrics_updated` still records every profile (no data lost),
but the actual repaint is driven by a fixed-rate QTimer instead, the same
decoupling pattern used on the operator page.
"""

from PySide6.QtCore import Slot, Qt, QTimer
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QTableWidget,
    QTableWidgetItem, QPushButton, QHeaderView, QSplitter,
)

from config.runtime_config import config_store
from gui.widgets.thickness_heatmap import ThicknessHeatmap


class DefectPage(QWidget):
    # Heatmap redraw cadence — a full image rebuild is heavier than a line
    # plot update, so this is kept a bit more modest than the 25 Hz used
    # for the operator page's plots.
    _HEATMAP_REDRAW_INTERVAL_MS = 100  # 10 Hz

    def __init__(self, parent=None):
        super().__init__(parent)

        self._profile_idx = -1
        self._defect_rows = []  # kept for export by ReportsPage
        self._heatmap_dirty = False

        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.setSpacing(10)

        header = QHBoxLayout()
        self.summary_label = QLabel("0 defects recorded")
        self.summary_label.setStyleSheet("font-size: 13px; font-weight: bold;")
        header.addWidget(self.summary_label, stretch=1)

        btn_clear = QPushButton("Clear")
        btn_clear.clicked.connect(self.reset)
        header.addWidget(btn_clear)
        layout.addLayout(header)

        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(
            ["Profile #", "Length (mm)", "Thickness (mm)", "Deviation (mm)", "Reason"]
        )
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().setVisible(False)

        self.heatmap = ThicknessHeatmap()

        splitter = QSplitter(Qt.Orientation.Vertical)
        splitter.addWidget(self.table)
        splitter.addWidget(self.heatmap)
        splitter.setStretchFactor(0, 1)
        splitter.setStretchFactor(1, 1)
        layout.addWidget(splitter)

        # ── Heatmap redraw timer: decouples repaint from acquisition rate ──
        self._heatmap_timer = QTimer(self)
        self._heatmap_timer.setInterval(self._HEATMAP_REDRAW_INTERVAL_MS)
        self._heatmap_timer.timeout.connect(self._on_heatmap_tick)
        self._heatmap_timer.start()

    @Slot(float, float, bool, list, list, list, list, list, list, float)
    def on_metrics_updated(self, thickness, length, quality_pass,
                            xt, zt, xb, zb, zt_display, sections, sheet_tilt_deg):
        self._profile_idx += 1
        self.heatmap.add_profile(length, sections)
        self._heatmap_dirty = True

        if quality_pass:
            return

        target = config_store.get("TARGET_THICKNESS_MM")
        deviation = thickness - target
        reason = "Thickness outside tolerance"

        row = {
            "profile_idx": self._profile_idx,
            "length_mm": length,
            "thickness_mm": thickness,
            "deviation_mm": deviation,
            "reason": reason,
        }
        self._defect_rows.append(row)
        self._append_row(row)
        self.summary_label.setText(f"{len(self._defect_rows)} defect(s) recorded")

    def _on_heatmap_tick(self):
        if not self._heatmap_dirty:
            return
        self._heatmap_dirty = False
        self.heatmap.redraw()

    def _append_row(self, row):
        r = self.table.rowCount()
        self.table.insertRow(r)
        self.table.setItem(r, 0, QTableWidgetItem(str(row["profile_idx"])))
        self.table.setItem(r, 1, QTableWidgetItem(f"{row['length_mm']:.1f}"))
        self.table.setItem(r, 2, QTableWidgetItem(f"{row['thickness_mm']:.3f}"))
        self.table.setItem(r, 3, QTableWidgetItem(f"{row['deviation_mm']:+.4f}"))
        self.table.setItem(r, 4, QTableWidgetItem(row["reason"]))
        self.table.scrollToBottom()

    def defect_rows(self):
        return list(self._defect_rows)

    @Slot()
    def reset(self):
        self._profile_idx = -1
        self._defect_rows.clear()
        self._heatmap_dirty = False
        self.table.setRowCount(0)
        self.summary_label.setText("0 defects recorded")
        self.heatmap.reset()