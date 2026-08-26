"""
gui/widgets/crosssection_overlay.py -- 2D cross-section chart (light theme).
"""

import numpy as np
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QWidget, QVBoxLayout, QLabel
import pyqtgraph as pg
from pyqtgraph import QtCore

from config.constants import OVERLAY_NUM_SECTIONS, OVERLAY_LABEL_FREQ

# Light theme graph palette
_BG           = "#FFFFFF"
_GRID         = "#DDE3EC"
_AXIS_FG      = "#374151"
_TOP_CURVE    = "#16A34A"   # green  -- top surface
_BOT_CURVE    = "#2563EB"   # blue   -- bottom surface
_PERP_COLOR   = "#F97316"   # orange -- perpendicular thickness lines
_VERT_COLOR   = "#9CA3AF"   # gray   -- vertical gap dash
_DIV_COLOR    = "#E5E9F0"   # faint  -- section dividers
_ARC_COLOR    = "#D97706"   # amber  -- angle arc
_LABEL_COLOR  = "#EA6C0A"   # dark orange -- text annotations


class CrossSectionOverlay(QWidget):
    """
    2D cross-section widget: top/bottom sheet surfaces with per-section
    thickness annotations.

    Public methods:
        render(xt, zt_display, xb, zb, sections) : Update all curves
        clear()                                   : Reset display
    """

    def __init__(self, parent=None):
        super().__init__(parent)

        self.NUM_SECTIONS    = OVERLAY_NUM_SECTIONS
        self.LABEL_FREQ      = OVERLAY_LABEL_FREQ
        self.current_sections = []

        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(4)

        lbl = QLabel("SELECTED PROFILE CROSS-SECTION  -  perpendicular thickness")
        lbl.setProperty("class", "ChartLabel")
        v.addWidget(lbl)

        self.chart = pg.PlotWidget(background=_BG)
        self._style_axes(self.chart)
        self.chart.setLabel("left",   "Z-Height (World Frame)", units="mm",
                            color=_AXIS_FG, size="10pt")
        self.chart.setLabel("bottom", "Sheet Width X",          units="mm",
                            color=_AXIS_FG, size="10pt")
        self.chart.showGrid(x=True, y=True, alpha=0.35)
        self.chart.setXRange(-26, 26)
        self.chart.setYRange(120, 130)  # placeholder until first render() fits to real data

        # Surface curves
        self.curve_top = self.chart.plot(
            pen=pg.mkPen(color=_TOP_CURVE, width=2.5), name="Top Surface"
        )
        self.curve_bot = self.chart.plot(
            pen=pg.mkPen(color=_BOT_CURVE, width=2.5), name="Bottom Surface"
        )

        # Per-section overlay items
        self.overlay_section_dividers = []
        self.overlay_perps            = []
        self.overlay_verticals        = []
        self.overlay_angle_arcs       = []
        self.overlay_labels           = []

        perp_pen    = pg.mkPen(color=_PERP_COLOR,  width=3.0)
        vert_pen    = pg.mkPen(color=_VERT_COLOR,  width=1.5,
                               style=QtCore.Qt.PenStyle.DashLine)
        divider_pen = pg.mkPen(color=_DIV_COLOR,   width=0.8,
                               style=QtCore.Qt.PenStyle.DashLine)

        for _ in range(self.NUM_SECTIONS):
            self.overlay_section_dividers.append(self.chart.plot([], [], pen=divider_pen))
            self.overlay_perps.append(self.chart.plot([], [], pen=perp_pen))
            self.overlay_verticals.append(self.chart.plot([], [], pen=vert_pen))
            self.overlay_angle_arcs.append(
                self.chart.plot([], [], pen=pg.mkPen(_ARC_COLOR, width=1.5))
            )
            label = pg.TextItem(text="", anchor=(0.0, 0.5),
                                color=pg.mkColor(_LABEL_COLOR))
            label.setFont(QFont("Segoe UI", 8))
            self.chart.addItem(label)
            self.overlay_labels.append(label)

        # Hover tooltip
        self.tooltip = pg.TextItem(text="", anchor=(0, 1))
        self.tooltip.setFont(QFont("Segoe UI", 9))
        self.chart.addItem(self.tooltip)
        self.tooltip.hide()

        self.chart.scene().sigMouseMoved.connect(self._on_mouse_move)

        v.addWidget(self.chart)

    # ------------------------------------------------------------------ style

    @staticmethod
    def _style_axes(pw: pg.PlotWidget) -> None:
        pi = pw.getPlotItem()
        for axis_name in ("bottom", "left", "top", "right"):
            ax = pi.getAxis(axis_name)
            ax.setPen(pg.mkPen(color=_GRID, width=1))
            ax.setTextPen(pg.mkPen(color=_AXIS_FG))

    # ------------------------------------------------------------------ public

    def render(self, xt, zt_display, xb, zb, sections):
        xt_aligned = [-x for x in xt]
        self.curve_top.setData(xt_aligned, zt_display)
        self.curve_bot.setData(xb, zb)
        self._render_section_overlay(sections)
        self.current_sections = sections
        self._fit_view(xt_aligned, zt_display, xb, zb)

    def _fit_view(self, xt_aligned, zt_display, xb, zb):
        """
        Explicitly range the plot to the actual surface-curve data, with a
        small padding margin. We do NOT use scene-wide autoRange() here --
        it fits every item in the scene (including the hidden tooltip
        TextItem and per-section overlay items anchored near 0,0), which
        was dragging the Y-axis down to include 0 even though the real
        curve only spans a narrow band around the sheet's true Z-height.
        """
        all_x = list(xt_aligned) + list(xb)
        all_z = list(zt_display) + list(zb)
        if not all_x or not all_z:
            return

        x_lo, x_hi = min(all_x), max(all_x)
        z_lo, z_hi = min(all_z), max(all_z)

        x_pad = max((x_hi - x_lo) * 0.05, 1.0)
        z_pad = max((z_hi - z_lo) * 0.15, 0.5)

        self.chart.setXRange(x_lo - x_pad, x_hi + x_pad, padding=0)
        self.chart.setYRange(z_lo - z_pad, z_hi + z_pad, padding=0)

    def clear(self):
        self.curve_top.setData([], [])
        self.curve_bot.setData([], [])
        for item in (self.overlay_section_dividers + self.overlay_perps
                     + self.overlay_verticals + self.overlay_angle_arcs):
            item.setData([], [])
        for label in self.overlay_labels:
            label.setText("")
        self.current_sections = []

    # ------------------------------------------------------------------ internal

    def _render_section_overlay(self, sections):
        for i in range(self.NUM_SECTIONS):
            if i < len(sections):
                s = sections[i]

                if i < len(sections) - 1:
                    xb_disp = -s["x_max"]
                    self.overlay_section_dividers[i].setData(
                        [xb_disp, xb_disp], [123, 124.5]
                    )
                else:
                    self.overlay_section_dividers[i].setData([], [])

                x_mid_disp = -s["x_mid"]
                self.overlay_verticals[i].setData(
                    [x_mid_disp, x_mid_disp], [s["z_top"], s["z_bot"]]
                )

                perp_end_x_disp = -s["perp_end_x"]
                self.overlay_perps[i].setData(
                    [x_mid_disp, perp_end_x_disp], [s["z_top"], s["perp_end_z"]]
                )

                self._draw_angle_arc(
                    i, x_mid_disp, s["z_top"], s["z_bot"],
                    s["theta_rad"], s["vertical_gap"]
                )

                mid_x = 0.5 * (x_mid_disp + perp_end_x_disp) - 0.8
                mid_z = 0.5 * (s["z_top"] + s["perp_end_z"])
                self.overlay_labels[i].setPos(mid_x, mid_z)

                if i % self.LABEL_FREQ == 0:
                    self.overlay_labels[i].setHtml(
                        f"<span style='color:{_LABEL_COLOR};"
                        f"font-weight:bold;font-size:8px;'>"
                        f"{s['thickness']:.2f}<br>theta={s['theta_deg']:+.1f}deg"
                        f"</span>"
                    )
                else:
                    self.overlay_labels[i].setText("")
            else:
                self.overlay_section_dividers[i].setData([], [])
                self.overlay_perps[i].setData([], [])
                self.overlay_verticals[i].setData([], [])
                self.overlay_angle_arcs[i].setData([], [])
                self.overlay_labels[i].setText("")

    def _draw_angle_arc(self, idx, x_mid, z_top, z_bot, theta_rad, vertical_gap):
        arc_radius = vertical_gap * 0.15
        theta_deg  = np.degrees(theta_rad)
        start_a    = 270
        end_a      = 270 - theta_deg
        angles     = np.linspace(np.radians(start_a), np.radians(end_a), 20)
        arc_x      = x_mid + arc_radius * np.sin(angles)
        arc_z      = z_top - arc_radius * (1 - np.cos(angles))
        self.overlay_angle_arcs[idx].setData(arc_x, arc_z)

    def _on_mouse_move(self, pos):
        if not self.current_sections:
            return
        plot_pos = self.chart.plotItem.vb.mapSceneToView(pos)
        hover_x, hover_z = plot_pos.x(), plot_pos.y()

        found = None
        for sec in self.current_sections:
            x_mid_disp = -sec["x_mid"]
            z_mid = 0.5 * (sec["z_top"] + sec["z_bot"])
            if abs(hover_x - x_mid_disp) < 1.0 and abs(hover_z - z_mid) < 0.5:
                found = sec
                break

        if found:
            tip = (
                f"<div style='background:#1E293B;color:#F8FAFC;"
                f"padding:6px 8px;border-radius:5px;font-size:11px;'>"
                f"<b>Section {found['section_idx']}</b><br>"
                f"Thickness: <b>{found['thickness']:.4f} mm</b><br>"
                f"Vertical gap: {found['vertical_gap']:.4f} mm<br>"
                f"Angle: {found['theta_deg']:.3f} deg"
                f"</div>"
            )
            self.tooltip.setHtml(tip)
            self.tooltip.setPos(hover_x + 0.5, hover_z + 0.2)
            self.tooltip.show()
        else:
            self.tooltip.hide()