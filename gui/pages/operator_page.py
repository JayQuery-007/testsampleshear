"""
gui/pages/operator_page.py — Operator mode viewport.

Composes MetricsPanel + LengthThicknessPlot + CrossSectionOverlay
into the full operator-facing screen.
"""

from PySide6.QtCore import Qt, Signal, Slot
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QSplitter,
)

from gui.widgets.metrics_panel import MetricsPanel
from gui.widgets.crosssection_overlay import CrossSectionOverlay
from gui.widgets.length_scatter import LengthThicknessPlot

from config.runtime_config import config_store
from services.alert_manager import AlertManager


class OperatorPage(QWidget):
    """
    Full operator viewport: left metrics panel + right graphs (scatter above,
    cross-section below).

    Signals:
        start_clicked, stop_clicked, clear_clicked, engineer_login_clicked
    """

    start_clicked = Signal()
    stop_clicked = Signal()
    clear_clicked = Signal()
    engineer_login_clicked = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)

        self._all_profiles: list[dict] = []
        self._mm_per_profile = config_store.get("MM_PER_PROFILE")
        self._selected_profile_idx = -1
        config_store.changed.connect(self._on_config_changed)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(16)

        # ── LEFT: Metrics Panel ──────────────────────────────────────────
        self.metrics = MetricsPanel()
        self.metrics.start_clicked.connect(self.start_clicked.emit)
        self.metrics.stop_clicked.connect(self.stop_clicked.emit)
        self.metrics.clear_clicked.connect(self._on_clear)
        self.metrics.engineer_login_clicked.connect(self.engineer_login_clicked.emit)
        layout.addWidget(self.metrics)

        # ── RIGHT: Graph Panel ───────────────────────────────────────────
        right_panel = QWidget()
        right_panel.setProperty("class", "PanelCard")
        v_right = QVBoxLayout(right_panel)
        v_right.setContentsMargins(10, 10, 10, 10)
        v_right.setSpacing(6)

        splitter = QSplitter(Qt.Orientation.Vertical)
        splitter.setHandleWidth(6)

        # Length vs Thickness scatter
        self.length_plot = LengthThicknessPlot()
        self.length_plot.point_clicked.connect(self._on_point_clicked)
        self.length_plot.region_changed.connect(self._on_region_changed)
        splitter.addWidget(self.length_plot)

        # Cross-section overlay
        self.crosssection = CrossSectionOverlay()
        splitter.addWidget(self.crosssection)

        splitter.setSizes([350, 300])
        v_right.addWidget(splitter)
        layout.addWidget(right_panel, stretch=1)

    # ── Public API ───────────────────────────────────────────────────────

    def attach_alert_manager(self, manager: AlertManager):
        """Forward the shared AlertManager to the embedded metrics-panel alert list."""
        self.metrics.attach_alert_manager(manager)

    @Slot(float, float, bool, list, list, list, list, list, list, float)
    def on_metrics_updated(
        self, thickness, length, quality_pass,
        xt, zt, xb, zb, zt_display, sections, sheet_tilt_deg
    ):
        """Handle live metrics update from worker."""
        # Update thickness display
        self.metrics.val_thickness.setText(f"{thickness:.3f} mm")

        # Update quality
        self.metrics.set_quality(quality_pass)

        # Accumulate profile record
        profile_idx = len(self._all_profiles)
        y_mm = profile_idx * self._mm_per_profile

        profile_record = {
            "profile_idx": profile_idx,
            "y_mm": y_mm,
            "xt": xt,
            "zt": zt,
            "xb": xb,
            "zb": zb,
            "zt_display": zt_display,
            "sections": sections,
            "thickness": thickness,
            "quality_pass": quality_pass,
            "tilt_deg": sheet_tilt_deg,
        }
        self._all_profiles.append(profile_record)

        # Update profile counter
        self.metrics.val_profiles.setText(str(len(self._all_profiles)))

        # Update length scatter
        all_y = [p["y_mm"] for p in self._all_profiles]
        all_t = [p["thickness"] for p in self._all_profiles]
        self.length_plot.set_data(all_y, all_t)

        # Update length display
        if length > 0:
            self.metrics.val_length.setText(f"{length:.1f} mm")
        else:
            self.metrics.val_length.setText("—")

        # Update tilt
        if sheet_tilt_deg != 0.0:
            self.metrics.val_tilt.setText(f"{sheet_tilt_deg:+.2f}°")
        else:
            self.metrics.val_tilt.setText("—")

        # Update cross-section (if no profile selected)
        if self._selected_profile_idx < 0:
            self.crosssection.render(xt, zt_display, xb, zb, sections)

    # ── Internal handlers ────────────────────────────────────────────────

    def _on_config_changed(self, name, value):
        if name == "MM_PER_PROFILE":
            self._mm_per_profile = value

    def _on_point_clicked(self, profile_idx: int):
        """Handle scatter point click — show that profile's cross-section."""
        if not (0 <= profile_idx < len(self._all_profiles)):
            return

        self._selected_profile_idx = profile_idx
        p = self._all_profiles[profile_idx]

        # Update thickness display to selected profile's value
        self.metrics.val_thickness.setText(f"{p['thickness']:.3f} mm")

        # Update tilt display
        tilt = p.get("tilt_deg", 0.0)
        if tilt != 0.0:
            self.metrics.val_tilt.setText(f"{tilt:+.2f}°")
        else:
            self.metrics.val_tilt.setText("—")

        # Render selected profile's cross-section
        self.crosssection.render(p["xt"], p["zt_display"], p["xb"], p["zb"], p["sections"])

    def _on_region_changed(self, x_min: float, x_max: float):
        """Handle draggable region change — recalc avg thickness in range."""
        if not self._all_profiles:
            return

        selected = [p for p in self._all_profiles if x_min <= p["y_mm"] <= x_max]

        if not selected:
            self.metrics.val_avg_thickness.setText("—")
            self.metrics.avg_thick_details.setText("Profile: — | Length: —")
            return

        thicknesses = [p["thickness"] for p in selected]
        avg = sum(thicknesses) / len(thicknesses)
        start_idx = selected[0]["profile_idx"]
        end_idx = selected[-1]["profile_idx"]
        count = len(selected)

        self.metrics.val_avg_thickness.setText(f"{avg:.3f} mm")

        length_range = f"{x_min:.1f}–{x_max:.1f} mm"
        profile_range = f"{start_idx}–{end_idx} ({count})"
        self.metrics.avg_thick_details.setText(
            f"Profile: {profile_range}  |  Length: {length_range}"
        )

    def _on_clear(self):
        """Reset all data and displays."""
        self._all_profiles.clear()
        self._selected_profile_idx = -1
        self.length_plot.clear()
        self.crosssection.clear()
        self.metrics.clear()
        self.clear_clicked.emit()