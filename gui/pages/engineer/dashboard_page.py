"""
gui/pages/engineer/dashboard_page.py  —  Thickness stats + unified alert status.

Top section : 6 stat tiles (latest thickness, profiles, pass rate, mean, std, Cpk).
Bottom bar  : Single status bar driven by AlertManager.alert_count_changed.
              Shows the highest-severity active alert count, or "All Clear".

There is NO separate alarm logic in this file.  All alert evaluation lives in
services/alert_manager.py.  This page simply reflects whatever the AlertManager
reports via alert_count_changed(crit, warn, info).

Wire-up in engineer_page.py:
    dashboard_page.attach_alert_manager(alert_manager)
"""

import statistics

from PySide6.QtCore import Slot
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QGridLayout, QLabel, QFrame, QPushButton, QHBoxLayout,
)

from config.runtime_config import config_store
from services.alert_manager import AlertManager


def _stat_tile(title):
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


class DashboardPage(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)

        self._thickness_values = []
        self._pass_count = 0
        self._fail_count = 0
        self._manager = None

        root = QVBoxLayout(self)
        root.setContentsMargins(4, 4, 4, 4)
        root.setSpacing(12)

        # ── Stat tile grid ────────────────────────────────────────────────
        tile_grid = QWidget()
        grid = QGridLayout(tile_grid)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(12)

        box, self.val_thickness = _stat_tile("LATEST THICKNESS")
        grid.addWidget(box, 0, 0)

        box, self.val_profiles = _stat_tile("PROFILES CAPTURED")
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

        # ── Unified alert status bar ───────────────────────────────────────
        # Driven entirely by AlertManager — no local alarm state here.
        status_row = QHBoxLayout()
        status_row.setContentsMargins(0, 0, 0, 0)
        status_row.setSpacing(10)

        self.status_bar = QLabel("All Clear — no active alerts")
        self.status_bar.setStyleSheet(
            "font-size: 12px; font-weight: bold; padding: 8px 12px; "
            "background: rgba(45, 164, 78, 0.12); border-radius: 5px; color: #2da44e;"
        )
        status_row.addWidget(self.status_bar, stretch=1)

        # Quick-link button to jump to Alerts page (optional UX shortcut)
        self._goto_btn = QPushButton("View Alerts")
        self._goto_btn.setVisible(False)
        self._goto_btn.setCursor(__import__('PySide6.QtCore', fromlist=['Qt']).Qt.CursorShape.PointingHandCursor)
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
        # Reflect current state immediately (in case alerts already active)
        active = manager.active_alerts
        crit = sum(1 for a in active if a.severity.value == "CRITICAL")
        warn = sum(1 for a in active if a.severity.value == "WARNING")
        info = sum(1 for a in active if a.severity.value == "INFO")
        self._on_alert_counts(crit, warn, info)

    @Slot(int, int, int)
    def _on_alert_counts(self, crit: int, warn: int, info: int):
        """Update the status bar to reflect the current alert state."""
        total = crit + warn + info

        if total == 0:
            self.status_bar.setText("All Clear — no active alerts")
            self.status_bar.setStyleSheet(
                "font-size: 12px; font-weight: bold; padding: 8px 12px; "
                "background: rgba(45, 164, 78, 0.12); border-radius: 5px; color: #2da44e;"
            )
            self._goto_btn.setVisible(False)
            return

        # Build a descriptive summary
        parts = []
        if crit: parts.append(f"{crit} critical")
        if warn: parts.append(f"{warn} warning{'s' if warn > 1 else ''}")
        if info: parts.append(f"{info} info")
        summary = "  |  ".join(parts)

        if crit:
            self.status_bar.setText(f"ALERT: {summary} — see Alerts page for details")
            self.status_bar.setStyleSheet(
                "font-size: 12px; font-weight: bold; padding: 8px 12px; "
                "background: rgba(207, 34, 46, 0.15); border-radius: 5px; color: #cf222e;"
            )
            self._goto_btn.setStyleSheet("""
                QPushButton {
                    background: #cf222e; color: white;
                    font-size: 11px; font-weight: 700;
                    border: none; border-radius: 4px; padding: 6px 16px;
                }
                QPushButton:hover { background: #a3001a; }
            """)
        else:
            self.status_bar.setText(f"Notice: {summary} — see Alerts page for details")
            self.status_bar.setStyleSheet(
                "font-size: 12px; font-weight: bold; padding: 8px 12px; "
                "background: rgba(217, 119, 6, 0.12); border-radius: 5px; color: #d97706;"
            )
            self._goto_btn.setStyleSheet("""
                QPushButton {
                    background: #d97706; color: white;
                    font-size: 11px; font-weight: 700;
                    border: none; border-radius: 4px; padding: 6px 16px;
                }
                QPushButton:hover { background: #b45309; }
            """)

        self._goto_btn.setVisible(True)

    # ── Metrics update ────────────────────────────────────────────────────

    @Slot(float, float, bool, list, list, list, list, list, list, float)
    def on_metrics_updated(self, thickness, length, quality_pass,
                           xt, zt, xb, zb, zt_display, sections, sheet_tilt_deg):
        self._thickness_values.append(thickness)
        if quality_pass:
            self._pass_count += 1
        else:
            self._fail_count += 1

        n = len(self._thickness_values)
        self.val_thickness.setText(f"{thickness:.3f} mm")
        self.val_profiles.setText(str(n))

        total = self._pass_count + self._fail_count
        pass_rate = 100.0 * self._pass_count / total if total else 0.0
        self.val_pass_rate.setText(f"{pass_rate:.1f}%")

        mean = statistics.fmean(self._thickness_values)
        self.val_mean.setText(f"{mean:.3f} mm")

        if n >= 2:
            std = statistics.pstdev(self._thickness_values)
            self.val_std.setText(f"{std:.4f} mm")

            target = config_store.get("TARGET_THICKNESS_MM")
            tol = config_store.get("THICKNESS_TOLERANCE_MM")
            if std > 1e-9:
                cpu = (target + tol - mean) / (3 * std)
                cpl = (mean - (target - tol)) / (3 * std)
                cpk = min(cpu, cpl)
                self.val_cpk.setText(f"{cpk:.2f}")
            else:
                self.val_cpk.setText("—")
        else:
            self.val_std.setText("—")
            self.val_cpk.setText("—")

    @Slot()
    def reset(self):
        self._thickness_values.clear()
        self._pass_count = 0
        self._fail_count = 0
        for lbl in (self.val_thickness, self.val_profiles, self.val_pass_rate,
                    self.val_mean, self.val_std, self.val_cpk):
            lbl.setText("—")
        # Do NOT reset the status bar — alert state is managed by AlertManager,
        # not by the scan session. Alerts persist across scan resets.