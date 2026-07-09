"""
gui/pages/engineer/dashboard_page.py  —  Thickness stats + sheet history + alert status.

Layout (top → bottom)
─────────────────────
  [Stat tile grid]         — 6 tiles: latest thickness, profiles, pass rate, mean, std, Cpk
  [Sheet history table]    — one row per completed sheet, newest first, scrollable
  [Unified alert status]   — driven by AlertManager, no local alarm logic

Wire-up
-------
    dashboard_page.attach_alert_manager(alert_manager)   # from engineer_page
    dashboard_page.attach_sheet_store(sheet_store)        # from main_window

All alert evaluation lives in services/alert_manager.py.
All sheet records originate in services/sheet_store.py.
This page only displays.
"""

import statistics
from datetime import datetime

from PySide6.QtCore import Qt, Slot
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QGridLayout, QLabel, QFrame,
    QPushButton, QHBoxLayout, QTableWidget, QTableWidgetItem,
    QHeaderView, QSizePolicy,
)

from config.runtime_config import config_store
from services.alert_manager import AlertManager


# ── Helpers ───────────────────────────────────────────────────────────────────

def _stat_tile(title: str):
    box = QFrame()
    box.setProperty("class", "PanelCard")
    layout = QGridLayout(box)
    layout.setContentsMargins(14, 10, 14, 10)
    layout.setSpacing(2)

    lbl_title = QLabel(title)
    lbl_title.setStyleSheet("color: #6e7681; font-size: 11px; font-weight: bold;")
    lbl_value = QLabel("—")
    lbl_value.setStyleSheet("font-size: 22px; font-weight: bold;")

    layout.addWidget(lbl_title, 0, 0)
    layout.addWidget(lbl_value, 1, 0)
    return box, lbl_value


# Column definitions for the sheet history table
_COL_HEADERS = [
    "Sheet No.",
    "Time",
    "Avg Thickness (mm)",
    "Length (mm)",
    "Profiles",
    "Tilt (°)",
    "Result",
]
_COL_NO        = 0
_COL_TIME      = 1
_COL_THICKNESS = 2
_COL_LENGTH    = 3
_COL_PROFILES  = 4
_COL_TILT      = 5
_COL_RESULT    = 6


class DashboardPage(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)

        self._thickness_values: list[float] = []
        self._pass_count   = 0
        self._fail_count   = 0
        self._profile_total = 0
        self._manager = None

        root = QVBoxLayout(self)
        root.setContentsMargins(4, 4, 4, 4)
        root.setSpacing(12)

        # ── Stat tile grid ────────────────────────────────────────────────
        tile_grid = QWidget()
        grid = QGridLayout(tile_grid)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(10)

        box, self.val_thickness = _stat_tile("LATEST THICKNESS")
        grid.addWidget(box, 0, 0)

        box, self.val_sheets = _stat_tile("SHEETS THIS SESSION")
        grid.addWidget(box, 0, 1)

        box, self.val_pass_rate = _stat_tile("PASS RATE")
        grid.addWidget(box, 0, 2)

        box, self.val_mean = _stat_tile("MEAN THICKNESS")
        grid.addWidget(box, 1, 0)

        box, self.val_std = _stat_tile("STD DEVIATION")
        grid.addWidget(box, 1, 1)

        box, self.val_cpk = _stat_tile("PROCESS Cpk")
        grid.addWidget(box, 1, 2)

        root.addWidget(tile_grid)

        # ── Sheet history table ───────────────────────────────────────────
        history_card = QFrame()
        history_card.setProperty("class", "PanelCard")
        history_layout = QVBoxLayout(history_card)
        history_layout.setContentsMargins(12, 10, 12, 10)
        history_layout.setSpacing(6)

        history_header = QHBoxLayout()
        history_header.setContentsMargins(0, 0, 0, 0)

        h_lbl = QLabel("SHEET HISTORY — THIS SESSION")
        h_lbl.setStyleSheet(
            "color: #6e7681; font-size: 11px; font-weight: bold; letter-spacing: 0.5px;"
        )
        history_header.addWidget(h_lbl, stretch=1)

        self._row_count_lbl = QLabel("0 sheets")
        self._row_count_lbl.setStyleSheet("color: #8FA5B8; font-size: 11px;")
        history_header.addWidget(self._row_count_lbl)

        history_layout.addLayout(history_header)

        self._table = QTableWidget(0, len(_COL_HEADERS))
        self._table.setHorizontalHeaderLabels(_COL_HEADERS)
        self._table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self._table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self._table.setAlternatingRowColors(True)
        self._table.verticalHeader().setVisible(False)
        self._table.setSortingEnabled(False)     # newest-first manual ordering

        hh = self._table.horizontalHeader()
        hh.setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        hh.setSectionResizeMode(_COL_NO,       QHeaderView.ResizeMode.ResizeToContents)
        hh.setSectionResizeMode(_COL_RESULT,   QHeaderView.ResizeMode.ResizeToContents)
        hh.setSectionResizeMode(_COL_PROFILES, QHeaderView.ResizeMode.ResizeToContents)

        self._table.setStyleSheet("""
            QTableWidget {
                background: #FFFFFF;
                border: 1.5px solid #C8D4E0;
                border-radius: 4px;
                gridline-color: #E8ECF0;
                alternate-background-color: #F8FAFB;
            }
            QTableWidget::item { padding: 4px 6px; color: #0D1B2A; }
            QTableWidget::item:selected {
                background: #FFF7ED;
                color: #0D1B2A;
                border-left: 3px solid #F97316;
            }
            QHeaderView::section {
                background: #F1F4F8;
                border: none;
                border-bottom: 1.5px solid #C8D4E0;
                border-right: 1px solid #E8ECF0;
                padding: 4px 6px;
                font-size: 11px;
                font-weight: bold;
                color: #2E4057;
            }
        """)

        # Fixed height — shows ~8 rows without scrolling
        self._table.setFixedHeight(220)
        history_layout.addWidget(self._table)
        root.addWidget(history_card)

        # ── Unified alert status bar ───────────────────────────────────────
        status_row = QHBoxLayout()
        status_row.setContentsMargins(0, 0, 0, 0)
        status_row.setSpacing(10)

        self.status_bar = QLabel("All Clear — no active alerts")
        self.status_bar.setStyleSheet(
            "font-size: 12px; font-weight: bold; padding: 8px 12px; "
            "background: rgba(45, 164, 78, 0.12); border-radius: 5px; color: #2da44e;"
        )
        status_row.addWidget(self.status_bar, stretch=1)

        self._goto_btn = QPushButton("View Alerts")
        self._goto_btn.setVisible(False)
        self._goto_btn.setCursor(
            __import__("PySide6.QtCore", fromlist=["Qt"]).Qt.CursorShape.PointingHandCursor
        )
        self._goto_btn.setStyleSheet("""
            QPushButton {
                background: #cf222e; color: white;
                font-size: 11px; font-weight: 700;
                border: none; border-radius: 4px; padding: 6px 16px;
            }
            QPushButton:hover { background: #a3001a; }
        """)
        status_row.addWidget(self._goto_btn)

        root.addLayout(status_row)
        root.addStretch()

    # ── Alert manager wiring ──────────────────────────────────────────────

    def attach_alert_manager(self, manager: AlertManager):
        """Connect to the shared AlertManager — single source of alert truth."""
        self._manager = manager
        manager.alert_count_changed.connect(self._on_alert_counts)
        active = manager.active_alerts
        crit = sum(1 for a in active if a.severity.value == "CRITICAL")
        warn = sum(1 for a in active if a.severity.value == "WARNING")
        info = sum(1 for a in active if a.severity.value == "INFO")
        self._on_alert_counts(crit, warn, info)

    @Slot(int, int, int)
    def _on_alert_counts(self, crit: int, warn: int, info: int):
        if crit > 0:
            self.status_bar.setText(f"⚠ {crit} CRITICAL alert{'s' if crit > 1 else ''} active")
            self.status_bar.setStyleSheet(
                "font-size: 12px; font-weight: bold; padding: 8px 12px; "
                "background: rgba(207,34,46,0.10); border-radius: 5px; color: #cf222e;"
            )
            self._goto_btn.setStyleSheet(self._goto_btn.styleSheet().replace("#D97706", "#cf222e"))
            self._goto_btn.setVisible(True)
        elif warn > 0:
            self.status_bar.setText(f"⚑ {warn} warning{'s' if warn > 1 else ''} active")
            self.status_bar.setStyleSheet(
                "font-size: 12px; font-weight: bold; padding: 8px 12px; "
                "background: rgba(217,119,6,0.10); border-radius: 5px; color: #D97706;"
            )
            self._goto_btn.setVisible(True)
        else:
            self.status_bar.setText("All Clear — no active alerts")
            self.status_bar.setStyleSheet(
                "font-size: 12px; font-weight: bold; padding: 8px 12px; "
                "background: rgba(45,164,78,0.12); border-radius: 5px; color: #2da44e;"
            )
            self._goto_btn.setVisible(False)

    # ── SheetStore wiring ─────────────────────────────────────────────────

    def attach_sheet_store(self, store):
        """
        Connect to a SheetStore instance.
        Call from main_window after both objects are constructed.
        """
        store.sheet_added.connect(self._on_sheet_added)
        store.sheet_cleared.connect(self._on_sheet_cleared)

        # Populate with any records already in the store (mode-switch replay)
        for record in store.sheets:
            self._insert_row(record, prepend=False)
        self._refresh_stats()
        self._refresh_row_count()

    @Slot(int, dict)
    def _on_sheet_added(self, sheet_no: int, record: dict):
        """Called each time a sheet scan completes."""
        self._insert_row(record, prepend=True)

        # Update running stats
        t = record.get("avg_thickness", 0.0)
        if t > 0:
            self._thickness_values.append(t)
        if record.get("pass", True):
            self._pass_count += 1
        else:
            self._fail_count += 1

        self._refresh_stats()
        self._refresh_row_count()

    @Slot()
    def _on_sheet_cleared(self):
        """Clear the visible table but keep the counter tile."""
        self._table.setRowCount(0)
        self._thickness_values.clear()
        self._pass_count = 0
        self._fail_count = 0
        self._refresh_stats()
        self._refresh_row_count()

    # ── Table helpers ─────────────────────────────────────────────────────

    def _insert_row(self, record: dict, prepend: bool = True):
        """Insert a sheet record into the table.  prepend=True → newest first."""
        self._table.setSortingEnabled(False)
        row = 0 if prepend else self._table.rowCount()
        self._table.insertRow(row)

        # Sheet number
        no_item = QTableWidgetItem(str(record.get("sheet_no", "?")))
        no_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
        self._table.setItem(row, _COL_NO, no_item)

        # Timestamp — show HH:MM:SS
        ts = record.get("timestamp_iso", "")
        try:
            ts_display = datetime.fromisoformat(ts).strftime("%H:%M:%S")
        except Exception:
            ts_display = ts
        ts_item = QTableWidgetItem(ts_display)
        ts_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
        self._table.setItem(row, _COL_TIME, ts_item)

        # Avg thickness
        t = record.get("avg_thickness", 0.0)
        t_item = QTableWidgetItem(f"{t:.4f}")
        t_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
        self._table.setItem(row, _COL_THICKNESS, t_item)

        # Length
        length = record.get("length_mm", 0.0)
        l_item = QTableWidgetItem(f"{length:.1f}" if length > 0 else "—")
        l_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
        self._table.setItem(row, _COL_LENGTH, l_item)

        # Profile count
        np_item = QTableWidgetItem(str(record.get("num_profiles", 0)))
        np_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
        self._table.setItem(row, _COL_PROFILES, np_item)

        # Tilt
        tilt = record.get("tilt_deg", 0.0)
        tilt_item = QTableWidgetItem(f"{tilt:+.2f}")
        tilt_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
        self._table.setItem(row, _COL_TILT, tilt_item)

        # Result — coloured PASS/FAIL
        passed = record.get("pass", True)
        result_item = QTableWidgetItem("PASS" if passed else "FAIL")
        result_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
        result_item.setForeground(
            __import__("PySide6.QtGui", fromlist=["QColor"]).QColor(
                "#16A34A" if passed else "#DC2626"
            )
        )
        self._table.setItem(row, _COL_RESULT, result_item)

    # ── Stat helpers ──────────────────────────────────────────────────────

    def _refresh_stats(self):
        total = self._pass_count + self._fail_count
        n     = len(self._thickness_values)

        if total > 0:
            self.val_pass_rate.setText(f"{self._pass_count / total * 100:.1f}%")
        else:
            self.val_pass_rate.setText("—")

        if n > 0:
            mean = statistics.mean(self._thickness_values)
            self.val_mean.setText(f"{mean:.4f} mm")
            self.val_thickness.setText(f"{self._thickness_values[-1]:.4f} mm")

            if n >= 2:
                std = statistics.stdev(self._thickness_values)
                self.val_std.setText(f"{std:.4f} mm")

                target    = float(config_store.get("TARGET_THICKNESS_MM") or 0.0)
                tolerance = float(config_store.get("THICKNESS_TOLERANCE_MM") or 0.05)
                if std > 0 and target > 0:
                    cpu = (target + tolerance - mean) / (3 * std)
                    cpl = (mean - (target - tolerance)) / (3 * std)
                    cpk = min(cpu, cpl)
                    self.val_cpk.setText(f"{cpk:.3f}")
                else:
                    self.val_cpk.setText("—")
            else:
                self.val_std.setText("—")
                self.val_cpk.setText("—")
        else:
            self.val_thickness.setText("—")
            self.val_mean.setText("—")
            self.val_std.setText("—")
            self.val_cpk.setText("—")

    def _refresh_row_count(self):
        n = self._table.rowCount()
        self._row_count_lbl.setText(f"{n} sheet{'s' if n != 1 else ''}")

    # ── Called by main_window to update the SHEETS count tile directly ────

    @Slot(int)
    def on_sheet_count_changed(self, count: int):
        """Update the 'Sheets This Session' stat tile."""
        self.val_sheets.setText(str(count))