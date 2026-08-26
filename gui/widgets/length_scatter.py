"""
gui/widgets/length_scatter.py -- Length vs Thickness scatter chart (light theme).
"""

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QWidget, QVBoxLayout, QLabel
import pyqtgraph as pg

# Light theme graph palette
_BG      = "#FFFFFF"
_GRID    = "#DDE3EC"
_AXIS_FG = "#374151"
_SCATTER = "#F97316"   # orange data points
_LINE    = "#2563EB"   # blue connecting line
_REGION  = (249, 115, 22, 30)  # translucent orange region


class LengthThicknessPlot(QWidget):
    """
    Scatter plot: thickness along sheet length, draggable range for avg.

    Signals:
        point_clicked(int)              : profile index clicked
        region_changed(float, float)    : live region update, fires continuously
                                           while the operator is dragging (or once
                                           per redraw tick, before Aug 2026 — see
                                           _following below)
        region_committed(float, float)  : the operator finished a drag (mouse
                                           released) — this is the signal to treat
                                           as "the operator picked this range",
                                           e.g. to commit it as the sheet's
                                           official average.

    `_following`
    ------------
    Aug 2026 fix: set_data() used to call avg_region.setRegion(...) on every
    redraw tick (~25 Hz) to keep the selector's right edge tracking the growing
    sheet length. That programmatic setRegion() call fired sigRegionChanged
    exactly like a real user drag would, so:
      1. The GUI recomputed the selection average from scratch, filtering the
         (unbounded, ever-growing) profile list, ~25x/second, even when nobody
         had touched the selector.
      2. If an operator actually dragged the selector mid-scan, the very next
         tick would silently snap it back to full-width — their selection was
         being overwritten every 40ms and never actually stuck.
    Fix: the programmatic setRegion() call in set_data() is now wrapped in
    blockSignals(), so it never triggers _on_region_changed. Only a genuine
    user drag reaches _on_region_changed, which then sets _following=False so
    set_data() stops auto-extending the selector and leaves the operator's
    chosen range alone. _following resets to True on clear() (new sheet).
    """

    point_clicked     = Signal(int)
    region_changed    = Signal(float, float)
    region_committed  = Signal(float, float)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._following = True   # True = selector auto-tracks full sheet length

        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(4)

        lbl = QLabel("SHEET LENGTH vs THICKNESS  -  click a point to inspect profile")
        lbl.setProperty("class", "ChartLabel")
        v.addWidget(lbl)

        self.plot = pg.PlotWidget(background=_BG)
        self._style_axes(self.plot)
        self.plot.setLabel("bottom", "Length Along Sheet", units="mm",
                           color=_AXIS_FG, size="10pt")
        self.plot.setLabel("left", "Thickness", units="mm",
                           color=_AXIS_FG, size="10pt")
        self.plot.showGrid(x=True, y=True, alpha=0.35)
        self.plot.enableAutoRange()

        # Scatter
        self.scatter = pg.ScatterPlotItem(
            size=8,
            brush=pg.mkBrush(color=_SCATTER),
            pen=pg.mkPen(color=_SCATTER, width=1.5),
            pxMode=True,
        )
        self.plot.addItem(self.scatter)

        # Connecting line
        self.line = self.plot.plot(pen=pg.mkPen(color=_LINE, width=1.5))

        self.scatter.sigClicked.connect(self._on_point_clicked)

        # Draggable range selector
        self.avg_region = pg.LinearRegionItem(values=[0, 1])
        self.avg_region.setZValue(10)
        self.avg_region.setBrush(pg.mkBrush(*_REGION))
        # Style the two boundary lines directly
        border_pen = pg.mkPen(color=_SCATTER, width=1.2)
        for line in self.avg_region.lines:
            line.setPen(border_pen)
        self.avg_region.sigRegionChanged.connect(self._on_region_changed)
        self.avg_region.sigRegionChangeFinished.connect(self._on_region_committed)
        self.plot.addItem(self.avg_region)

        v.addWidget(self.plot)

    # ------------------------------------------------------------------ style

    @staticmethod
    def _style_axes(pw: pg.PlotWidget) -> None:
        """Apply light-theme colours to all four plot axes."""
        pi = pw.getPlotItem()
        for axis_name in ("bottom", "left", "top", "right"):
            ax = pi.getAxis(axis_name)
            ax.setPen(pg.mkPen(color=_GRID, width=1))
            ax.setTextPen(pg.mkPen(color=_AXIS_FG))

    # ------------------------------------------------------------------ public

    def set_data(self, y_positions, thicknesses):
        self.scatter.setData(y_positions, thicknesses)
        self.line.setData(y_positions, thicknesses)
        if y_positions and self._following:
            lo, _ = self.avg_region.getRegion()
            # Blocked so this programmatic auto-extend never triggers
            # _on_region_changed / _on_region_committed — see class docstring.
            self.avg_region.blockSignals(True)
            self.avg_region.setRegion([lo, y_positions[-1]])
            self.avg_region.blockSignals(False)

    def get_region(self):
        return self.avg_region.getRegion()

    def clear(self):
        self.scatter.setData([], [])
        self.line.setData([], [])
        self._following = True
        self.avg_region.blockSignals(True)
        self.avg_region.setRegion([0, 1])
        self.avg_region.blockSignals(False)

    # ------------------------------------------------------------------ slots

    def _on_point_clicked(self, plot, points):
        if points:
            self.point_clicked.emit(int(points[0].index()))

    def _on_region_changed(self):
        # Only reachable from a genuine user drag now (see class docstring) —
        # stop auto-following so the next redraw tick doesn't snap the
        # selector back to full width mid-drag.
        self._following = False
        x_min, x_max = self.avg_region.getRegion()
        self.region_changed.emit(float(x_min), float(x_max))

    def _on_region_committed(self):
        """Fires once when the operator releases the drag handle."""
        x_min, x_max = self.avg_region.getRegion()
        self.region_committed.emit(float(x_min), float(x_max))