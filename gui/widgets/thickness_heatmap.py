"""
gui/widgets/thickness_heatmap.py -- Thickness heatmap (light theme).

`add_profile()` is called on every incoming profile and must stay cheap:
it only records the profile's data. The actual image repaint (rebuilding
the full numpy array + re-uploading it to the GPU/backing image) is a
comparatively expensive operation that grows with how many profiles have
been recorded, so it now lives in a separate `redraw()` method that the
caller is expected to invoke at a throttled rate (see gui/pages/engineer/
defect_page.py) instead of on every single profile.
"""

from collections import deque

import numpy as np
import pyqtgraph as pg
from PySide6.QtWidgets import QWidget, QVBoxLayout, QLabel

from config.runtime_config import config_store

pg.setConfigOptions(imageAxisOrder="row-major")

_BG      = "#FFFFFF"
_GRID    = "#DDE3EC"
_AXIS_FG = "#374151"

_MAX_PROFILES = 2000


class ThicknessHeatmap(QWidget):
    """
    Heatmap: thickness (color) vs sheet width (rows) vs sheet length (columns).

    Public methods:
        add_profile(length, sections) : record one profile's data (cheap)
        redraw()                      : repaint the image from recorded data
        reset()
    """

    def __init__(self, parent=None):
        super().__init__(parent)

        self._length            = deque(maxlen=_MAX_PROFILES)
        self._thickness_columns = deque(maxlen=_MAX_PROFILES)

        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(4)

        lbl = QLabel("THICKNESS HEATMAP  -  length vs width, coloured by thickness deviation")
        lbl.setProperty("class", "ChartLabel")
        v.addWidget(lbl)

        self.plot = pg.PlotWidget(background=_BG)
        self._style_axes(self.plot)
        self.plot.setLabel("bottom", "Length", units="mm",
                           color=_AXIS_FG, size="10pt")
        self.plot.setLabel("left",   "Width (x_mid)", units="mm",
                           color=_AXIS_FG, size="10pt")
        self.plot.showGrid(x=True, y=True, alpha=0.35)

        self.image = pg.ImageItem()
        self.plot.addItem(self.image)

        target    = config_store.get("TARGET_THICKNESS_MM")
        tolerance = config_store.get("THICKNESS_TOLERANCE_MM")
        span      = max(3 * tolerance, 1e-6)
        self._level_lo = target - span
        self._level_hi = target + span

        # Diverging colormap: blue (thin) -> white (on target) -> red (thick)
        self._cmap = pg.ColorMap(
            [0.0,  0.25, 0.5,       0.75, 1.0],
            [
                (0x18, 0x4E, 0x9B, 255),  # deep blue  -- very thin
                (0x93, 0xC5, 0xFD, 255),  # light blue -- slightly thin
                (0xF4, 0xF6, 0xF9, 255),  # page bg    -- on target
                (0xFD, 0xBA, 0x74, 255),  # light orange -- slightly thick
                (0xDC, 0x26, 0x26, 255),  # deep red   -- very thick
            ],
        )
        self.image.setLookupTable(self._cmap.getLookupTable(nPts=256))
        self.image.setLevels([self._level_lo, self._level_hi])

        self.colorbar = pg.ColorBarItem(
            values=(self._level_lo, self._level_hi),
            colorMap=self._cmap,
            label="thickness (mm)",
        )
        self.colorbar.setImageItem(self.image, insert_in=self.plot.plotItem)

        v.addWidget(self.plot)

    @staticmethod
    def _style_axes(pw: pg.PlotWidget) -> None:
        pi = pw.getPlotItem()
        for axis_name in ("bottom", "left", "top", "right"):
            ax = pi.getAxis(axis_name)
            ax.setPen(pg.mkPen(color=_GRID, width=1))
            ax.setTextPen(pg.mkPen(color=_AXIS_FG))

    def add_profile(self, length, sections):
        """Record one profile's data. Cheap — does not repaint the image.
        Call `redraw()` separately (e.g. from a throttled timer) to update
        what's on screen."""
        if not sections:
            return
        num_sections = config_store.get("NUM_SECTIONS")

        col = [float("nan")] * num_sections
        for s in sections:
            idx = s["section_idx"]
            if 0 <= idx < num_sections:
                col[idx] = s["thickness"]

        self._length.append(length)
        self._thickness_columns.append(col)

    def redraw(self):
        """Repaint the heatmap image from whatever has been recorded so far."""
        num_sections      = config_store.get("NUM_SECTIONS")
        roi_half_width_mm = config_store.get("ROI_HALF_WIDTH_MM")
        self._redraw(num_sections, roi_half_width_mm)

    def _redraw(self, num_sections, roi_half_width_mm):
        if not self._length:
            return
        data = np.array(self._thickness_columns, dtype=float).T
        self.image.setImage(data, autoLevels=False,
                            levels=[self._level_lo, self._level_hi])
        length = list(self._length)
        lo, hi = length[0], length[-1]
        span   = max(hi - lo, 1e-6)
        self.image.setRect(lo, -roi_half_width_mm, span, 2 * roi_half_width_mm)
        self.plot.setXRange(lo, hi, padding=0.02)
        self.plot.setYRange(-roi_half_width_mm, roi_half_width_mm, padding=0.02)

    def reset(self):
        self._length.clear()
        self._thickness_columns.clear()
        self.image.clear()