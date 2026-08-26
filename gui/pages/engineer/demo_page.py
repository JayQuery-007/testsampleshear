"""
gui/pages/engineer/demo_page.py — CAD-vs-scan overlay demo (Aug 2026).

Purpose: a standalone demo screen — load CAD (STEP) reference geometry for
a known constant cross-section (e.g. an aluminium extrusion), run the part
through the laser sensors, and see the live-scanned profile stitched into
3D and overlaid against the CAD's reference outline, side by side with a
live 2D per-profile view.

Alignment (Aug 2026 update)
----------------------------
The sensors report Z in "world frame" — see metrology/engine.py's
zt_world = PROFILE_GAP_OFFSET_MM - zt_roi + CALIBRATION_OFFSET_MM — which
carries a large, physically-meaningful-but-arbitrary offset (the ~249mm
gap between the two sensor faces). The CAD file's Z coordinates are in
whatever local origin the CAD author drew the sketch at. Neither offset
means anything relative to the other, so overlaying the raw numbers (as
the first version of this page did) put the scan and the CAD nowhere near
each other on screen even though both were individually correct.

Fix: both the CAD outline and the live-scanned points are re-centred so
their own bounding boxes sit on (0, 0) before drawing — see
metrology/cad_step.py::CadProfile.centered() for the CAD side, and
_scan_transform()/_transform_points() below for the scan side, which also
tracks a running bounding box across all captured profiles so the centring
doesn't jump around profile-to-profile.

Per your request, the scan is ALSO rescaled (independently in X and Z) so
its bounding box matches the CAD outline's bounding box exactly. This is a
deliberate demo-only normalisation, not a real dimensional measurement —
it makes the two curves superimpose for visual defect-shape comparison,
but it means the overlay can no longer be read as "the CAD is N mm and the
scan measured M mm" once this scaling is on. A true to-scale comparison
needs the ROI/geometry actually set up for this part's real size, at which
point the transform below should be swapped for translation-only centring
(set _MATCH_SCALE = False).

Two independent CAD load slots
-------------------------------
A 2D sketch STEP and a 3D solid STEP for the same part don't have to be
the same file, and you may only have one or the other for a given part —
so they're loaded independently: "Load 2D CAD" sets the cross-section
outline shown in the 2D plot; "Load 3D CAD" sets the outline AND the
extrusion length used for the 3D wireframe. If only one is loaded, it's
used for both (a 2D sketch's outline still draws fine as a 3D wireframe,
just without a known extrusion length — falls back to the scanned span).

This is still demo-scope, not a certified dimensional-inspection feature:
  - Alignment is bounding-box centring (+ optional scale-matching, above)
    — not a real registration/ICP fit.
  - The laser sensors only see the outer top-facing and bottom-facing
    surfaces at each X position — they cannot see inside the profile's
    internal ribs/cavities the way the CAD's closed outline shows them.
  - 3D rendering uses matplotlib (mpl_toolkits.mplot3d), rebuilt on a
    timer/on demand rather than every profile (too slow at acquisition
    rate) — see _on_render_tick_3d.
"""

import math

import numpy as np
from PySide6.QtCore import Qt, Signal, Slot, QTimer
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QSplitter, QPushButton,
    QLabel, QFileDialog, QFrame, QSizePolicy, QDoubleSpinBox, QCheckBox,
)
import pyqtgraph as pg

import matplotlib
matplotlib.use("QtAgg")
from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
from matplotlib.figure import Figure

from config.runtime_config import config_store
from metrology.cad_step import extract_profile, CadProfile

# Background is a mid-tone so BOTH the "seen by sensor" (white solid) and
# "not seen by sensor" (black dashed) overlay lines stay visible — a plain
# white or black canvas would swallow one of the two.
_BG      = "#4B5563"
_GRID    = "#6B7280"
_AXIS_FG = "#E5E7EB"
_CAD_COLOR    = "#06B6D4"   # cyan — CAD reference (used only in the 3D view)
_SCAN_COLOR   = "#DC2626"   # red  — sensor-scanned profile
_VISIBLE_COLOR = "#FFFFFF"  # white — CAD outline where the sensor can see it
_HIDDEN_COLOR  = "#000000"  # black dashed — CAD outline the sensor can't see

_MATCH_SCALE = True   # demo-only: rescale scan bbox to match CAD bbox (see module docstring)
_VISIBILITY_TOL_MM = 2.0   # max CAD-outline-to-scan-point distance counted as "seen"
_Z_EXAGGERATION_CAP = 10.0  # max visual exaggeration applied to the 3D height axis


class DemoPage(QWidget):
    """
    Engineer-mode "Demo" page: CAD upload + live scan + 2D/3D overlay.

    Signals:
        start_clicked, stop_clicked — forwarded to main_window the same
        way AcquisitionPage's are, so this page can drive the same
        LiveHardwareWorker start/stop the rest of the app uses.
    """

    start_clicked = Signal()
    stop_clicked  = Signal()

    _RENDER_INTERVAL_MS = 40    # 2D live redraw — same cadence as operator view
    _RENDER_3D_INTERVAL_MS = 2000  # 3D rebuild is expensive; throttle hard

    def __init__(self, parent=None):
        super().__init__(parent)

        self._cad_2d: CadProfile | None = None   # from "Load 2D CAD"
        self._cad_3d: CadProfile | None = None   # from "Load 3D CAD"

        # Manual orientation controls — some STEP exports place the sketch
        # at an arbitrary angle/mirroring relative to the belt; there's no
        # reliable way to auto-detect "correct", so the user dials it in.
        self._cad_rotation_deg = 0.0
        self._cad_flip_x = False
        self._cad_flip_z = False

        self._profiles: list[dict] = []   # {y_mm, xt, zt_display, xb, zb}
        self._mm_per_profile = config_store.get("MM_PER_PROFILE")
        config_store.changed.connect(self._on_config_changed)

        # Running bounding box of every scanned point seen so far (top +
        # bottom, all profiles) — used to centre/scale the scan onto the
        # CAD's frame without recomputing over the whole history each tick.
        self._scan_x_min = None
        self._scan_x_max = None
        self._scan_z_min = None
        self._scan_z_max = None

        self._render_dirty = False
        self._render_3d_dirty = False

        root = QVBoxLayout(self)
        root.setContentsMargins(12, 12, 12, 12)
        root.setSpacing(10)

        # ── Top control bar ──────────────────────────────────────────────
        bar = QFrame()
        bar.setProperty("class", "PanelCard")
        bar_l = QHBoxLayout(bar)
        bar_l.setContentsMargins(12, 10, 12, 10)
        bar_l.setSpacing(10)

        self.btn_load_cad_2d = QPushButton("Load 2D CAD Sketch (.stp)")
        self.btn_load_cad_2d.clicked.connect(self._on_load_cad_2d)
        bar_l.addWidget(self.btn_load_cad_2d)

        self.btn_load_cad_3d = QPushButton("Load 3D CAD Model (.stp)")
        self.btn_load_cad_3d.clicked.connect(self._on_load_cad_3d)
        bar_l.addWidget(self.btn_load_cad_3d)

        self.lbl_cad_info = QLabel("No CAD file loaded.")
        self.lbl_cad_info.setStyleSheet("color: #6e7681; font-size: 11px;")
        self.lbl_cad_info.setWordWrap(True)
        bar_l.addWidget(self.lbl_cad_info, stretch=1)

        self.btn_start = QPushButton("Start")
        self.btn_start.setProperty("class", "ActionStartButton")
        self.btn_start.clicked.connect(self.start_clicked.emit)
        bar_l.addWidget(self.btn_start)

        self.btn_stop = QPushButton("Stop")
        self.btn_stop.setProperty("class", "ActionStopButton")
        self.btn_stop.clicked.connect(self.stop_clicked.emit)
        bar_l.addWidget(self.btn_stop)

        self.btn_clear = QPushButton("Clear")
        self.btn_clear.setProperty("class", "ActionSecondaryButton")
        self.btn_clear.clicked.connect(self.clear_scan)
        bar_l.addWidget(self.btn_clear)

        self.btn_render_3d = QPushButton("Render 3D Stitch")
        self.btn_render_3d.clicked.connect(self._render_3d)
        bar_l.addWidget(self.btn_render_3d)

        root.addWidget(bar)

        # ── CAD orientation controls ─────────────────────────────────────
        orient_bar = QFrame()
        orient_bar.setProperty("class", "PanelCard")
        orient_l = QHBoxLayout(orient_bar)
        orient_l.setContentsMargins(12, 8, 12, 8)
        orient_l.setSpacing(10)

        orient_l.addWidget(QLabel("CAD orientation:"))

        orient_l.addWidget(QLabel("Rotate"))
        self.spin_rotation = QDoubleSpinBox()
        self.spin_rotation.setRange(-180.0, 180.0)
        self.spin_rotation.setSingleStep(1.0)
        self.spin_rotation.setDecimals(1)
        self.spin_rotation.setSuffix(" deg")
        self.spin_rotation.setValue(0.0)
        self.spin_rotation.valueChanged.connect(self._on_cad_orientation_changed)
        orient_l.addWidget(self.spin_rotation)

        self.chk_flip_x = QCheckBox("Flip X")
        self.chk_flip_x.stateChanged.connect(self._on_cad_orientation_changed)
        orient_l.addWidget(self.chk_flip_x)

        self.chk_flip_z = QCheckBox("Flip Z")
        self.chk_flip_z.stateChanged.connect(self._on_cad_orientation_changed)
        orient_l.addWidget(self.chk_flip_z)

        orient_l.addStretch()
        root.addWidget(orient_bar)

        note = QLabel(
            "Demo mode: scan is centred AND scaled to match the CAD outline's bounding box "
            "for visual overlay — not yet a to-scale dimensional comparison. In the 2D view, "
            "white = CAD outline the sensor can currently see; black dashed = CAD outline the "
            "sensor cannot see from its viewpoint. The 3D height axis may be visually "
            "exaggerated so a thin cross-section stays visible (noted on the axis label)."
        )
        note.setWordWrap(True)
        note.setStyleSheet("color: #B45309; font-size: 10px; font-style: italic;")
        root.addWidget(note)

        # ── Split: 2D live profile (left) | 3D stitched overlay (right) ───
        splitter = QSplitter(Qt.Orientation.Horizontal)

        # -- 2D --
        left = QWidget()
        left_l = QVBoxLayout(left)
        left_l.setContentsMargins(0, 0, 0, 0)
        left_l.setSpacing(4)
        lbl_2d = QLabel(
            "PER-PROFILE CROSS-SECTION  —  red = scanned  |  "
            "white = CAD seen by sensor  |  black dashed = CAD not seen"
        )
        lbl_2d.setProperty("class", "ChartLabel")
        left_l.addWidget(lbl_2d)

        self.plot_2d = pg.PlotWidget(background=_BG)
        self._style_axes(self.plot_2d)
        self.plot_2d.setLabel("bottom", "X — sheet width", units="mm", color=_AXIS_FG, size="10pt")
        self.plot_2d.setLabel("left", "Z — height", units="mm", color=_AXIS_FG, size="10pt")
        self.plot_2d.showGrid(x=True, y=True, alpha=0.35)
        self.plot_2d.setAspectLocked(True)

        self.cad_visible_2d = self.plot_2d.plot(
            pen=pg.mkPen(color=_VISIBLE_COLOR, width=2.5), connect="finite"
        )
        self.cad_hidden_2d = self.plot_2d.plot(
            pen=pg.mkPen(color=_HIDDEN_COLOR, width=2.0, style=Qt.PenStyle.DashLine),
            connect="finite",
        )
        self.scan_top_2d = self.plot_2d.plot(
            pen=pg.mkPen(color=_SCAN_COLOR, width=2.0), name="Top surface"
        )
        self.scan_bot_2d = self.plot_2d.plot(
            pen=pg.mkPen(color=_SCAN_COLOR, width=2.0, style=Qt.PenStyle.DashLine),
            name="Bottom surface",
        )
        left_l.addWidget(self.plot_2d)
        splitter.addWidget(left)

        # -- 3D --
        right = QWidget()
        right_l = QVBoxLayout(right)
        right_l.setContentsMargins(0, 0, 0, 0)
        right_l.setSpacing(4)
        lbl_3d = QLabel("STITCHED 3D  —  red = scanned surface, cyan = CAD extrusion")
        lbl_3d.setProperty("class", "ChartLabel")
        right_l.addWidget(lbl_3d)

        self.fig_3d = Figure(figsize=(5, 4))
        self.canvas_3d = FigureCanvasQTAgg(self.fig_3d)
        self.canvas_3d.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.ax_3d = self.fig_3d.add_subplot(111, projection="3d")
        self._reset_3d_axes()
        right_l.addWidget(self.canvas_3d)
        splitter.addWidget(right)

        splitter.setSizes([500, 600])
        root.addWidget(splitter, stretch=1)

        # ── Render timers ────────────────────────────────────────────────
        self._render_timer = QTimer(self)
        self._render_timer.setInterval(self._RENDER_INTERVAL_MS)
        self._render_timer.timeout.connect(self._on_render_tick_2d)
        self._render_timer.start()

        self._render_3d_timer = QTimer(self)
        self._render_3d_timer.setInterval(self._RENDER_3D_INTERVAL_MS)
        self._render_3d_timer.timeout.connect(self._on_render_tick_3d)
        self._render_3d_timer.start()

    # ── Style helper ─────────────────────────────────────────────────────

    @staticmethod
    def _style_axes(pw: pg.PlotWidget) -> None:
        pi = pw.getPlotItem()
        for axis_name in ("bottom", "left", "top", "right"):
            ax = pi.getAxis(axis_name)
            ax.setPen(pg.mkPen(color=_GRID, width=1))
            ax.setTextPen(pg.mkPen(color=_AXIS_FG))

    def _reset_3d_axes(self, z_exaggeration: float = 1.0):
        self.ax_3d.clear()
        self.ax_3d.set_xlabel("X — width (mm)")
        self.ax_3d.set_ylabel("Y — length (mm)")
        z_label = "Z — height (mm)"
        if z_exaggeration > 1.01:
            z_label += f"  (exaggerated {z_exaggeration:.1f}x for visibility)"
        self.ax_3d.set_zlabel(z_label)

    # ── Active CAD accessors ─────────────────────────────────────────────

    def _active_cad_profile(self) -> CadProfile | None:
        """2D sketch wins for the cross-section shape if both are loaded —
        it's the more direct source (no end-cap-face heuristic needed)."""
        return self._cad_2d or self._cad_3d

    def _active_cad_outline(self) -> list[tuple[float, float]]:
        p = self._active_cad_profile()
        if not p:
            return []
        return p.centered(
            rotation_deg=self._cad_rotation_deg,
            flip_x=self._cad_flip_x,
            flip_z=self._cad_flip_z,
        )

    def _on_cad_orientation_changed(self, *_args):
        self._cad_rotation_deg = self.spin_rotation.value()
        self._cad_flip_x = self.chk_flip_x.isChecked()
        self._cad_flip_z = self.chk_flip_z.isChecked()
        self._render_dirty = True
        self._render_3d_dirty = True
        self._on_render_tick_2d(force=True)

    def _active_extrusion_length(self) -> float | None:
        """Only the 3D file carries a real extrusion length."""
        return self._cad_3d.extrusion_length_mm if self._cad_3d else None

    def _update_cad_info_label(self):
        parts = []
        if self._cad_2d:
            parts.append(
                f"2D: width {self._cad_2d.width_mm:.2f} mm, height {self._cad_2d.height_mm:.2f} mm"
            )
        if self._cad_3d:
            length_str = (
                f"{self._cad_3d.extrusion_length_mm:.1f} mm"
                if self._cad_3d.extrusion_length_mm else "n/a"
            )
            parts.append(
                f"3D: width {self._cad_3d.width_mm:.2f} mm, height {self._cad_3d.height_mm:.2f} mm, "
                f"extrusion length {length_str}"
            )
        self.lbl_cad_info.setText("  |  ".join(parts) if parts else "No CAD file loaded.")

    # ── CAD loading ──────────────────────────────────────────────────────

    def _on_load_cad_2d(self):
        self._load_cad(is_3d=False)

    def _on_load_cad_3d(self):
        self._load_cad(is_3d=True)

    def _load_cad(self, is_3d: bool):
        path, _filter = QFileDialog.getOpenFileName(
            self, "Load 3D CAD Model" if is_3d else "Load 2D CAD Sketch",
            "", "STEP files (*.stp *.step);;All files (*)"
        )
        if not path:
            return
        try:
            profile = extract_profile(path)
        except Exception as exc:
            self.lbl_cad_info.setText(f"Failed to read CAD file: {exc}")
            return

        if is_3d:
            self._cad_3d = profile
        else:
            self._cad_2d = profile

        self._update_cad_info_label()
        self._render_3d_dirty = True
        self._on_render_tick_2d(force=True)

    # ── Live scan intake ─────────────────────────────────────────────────

    @Slot(float, float, bool, list, list, list, list, list, list, float)
    def on_metrics_updated(self, thickness, length, quality_pass,
                            xt, zt, xb, zb, zt_display, sections, sheet_tilt_deg):
        """Same accumulation pattern as OperatorPage: O(1) per profile,
        redraws happen on the render timers instead (see module docstring
        on why 3D needs a much slower cadence than 2D)."""
        idx = len(self._profiles)
        self._profiles.append({
            "y_mm": idx * self._mm_per_profile,
            "xt": xt, "zt_display": zt_display,
            "xb": xb, "zb": zb,
        })
        self._update_scan_bbox(xt, zt_display)
        self._update_scan_bbox(xb, zb)
        self._render_dirty = True
        self._render_3d_dirty = True

    def _update_scan_bbox(self, xs, zs):
        if not xs or not zs:
            return
        x_lo, x_hi = min(xs), max(xs)
        z_lo, z_hi = min(zs), max(zs)
        self._scan_x_min = x_lo if self._scan_x_min is None else min(self._scan_x_min, x_lo)
        self._scan_x_max = x_hi if self._scan_x_max is None else max(self._scan_x_max, x_hi)
        self._scan_z_min = z_lo if self._scan_z_min is None else min(self._scan_z_min, z_lo)
        self._scan_z_max = z_hi if self._scan_z_max is None else max(self._scan_z_max, z_hi)

    def _on_config_changed(self, name, value):
        if name == "MM_PER_PROFILE":
            self._mm_per_profile = value

    # ── Scan -> CAD-frame alignment ──────────────────────────────────────

    def _scan_transform(self):
        """Returns (cx, cz, scale_x, scale_z) mapping raw scanned (x, z) to
        the CAD's centred frame:  x' = (x - cx) * scale_x,  z' = (z - cz) * scale_z

        Centring always applies once any scan data exists. Scaling to
        match the CAD's bounding box additionally applies when a CAD
        outline is loaded and _MATCH_SCALE is on (see module docstring for
        why this is demo-only, not a real dimensional comparison)."""
        if self._scan_x_min is None:
            return 0.0, 0.0, 1.0, 1.0

        cx = (self._scan_x_min + self._scan_x_max) / 2.0
        cz = (self._scan_z_min + self._scan_z_max) / 2.0
        scale_x = scale_z = 1.0

        outline = self._active_cad_outline()
        if _MATCH_SCALE and outline:
            scan_w = self._scan_x_max - self._scan_x_min
            scan_h = self._scan_z_max - self._scan_z_min
            cad_xs = [p[0] for p in outline]
            cad_zs = [p[1] for p in outline]
            cad_w = max(cad_xs) - min(cad_xs)
            cad_h = max(cad_zs) - min(cad_zs)
            if scan_w > 1e-9:
                scale_x = cad_w / scan_w
            if scan_h > 1e-9:
                scale_z = cad_h / scan_h

        return cx, cz, scale_x, scale_z

    def _transform_points(self, xs, zs):
        cx, cz, sx, sz = self._scan_transform()
        xs_t = [(x - cx) * sx for x in xs]
        zs_t = [(z - cz) * sz for z in zs]
        return xs_t, zs_t

    # ── 2D render tick ───────────────────────────────────────────────────

    @staticmethod
    def _visibility_split(outline_xs, outline_zs, scan_xs, scan_zs, tol_mm):
        """Classifies each CAD outline point as 'seen' (within tol_mm of some
        transformed scan point) or 'not seen', and returns two NaN-gapped
        polylines suitable for pyqtgraph's connect='finite' — one for the
        visible run(s), one for the hidden run(s) — so both draw as
        continuous segments rather than per-point dashes."""
        n = len(outline_xs)
        if n == 0:
            return [], [], [], []
        if not scan_xs:
            # Nothing scanned yet — the whole outline is "not seen".
            return [float("nan")] * n, [float("nan")] * n, list(outline_xs), list(outline_zs)

        ox = np.asarray(outline_xs, dtype=float)
        oz = np.asarray(outline_zs, dtype=float)
        sx = np.asarray(scan_xs, dtype=float)
        sz = np.asarray(scan_zs, dtype=float)
        d2 = (ox[:, None] - sx[None, :]) ** 2 + (oz[:, None] - sz[None, :]) ** 2
        seen = d2.min(axis=1) <= (tol_mm ** 2)

        vis_x = np.where(seen, ox, np.nan)
        vis_z = np.where(seen, oz, np.nan)
        hid_x = np.where(~seen, ox, np.nan)
        hid_z = np.where(~seen, oz, np.nan)
        return list(vis_x), list(vis_z), list(hid_x), list(hid_z)

    def _on_render_tick_2d(self, force: bool = False):
        if not (self._render_dirty or force):
            return
        self._render_dirty = False

        outline = self._active_cad_outline()
        cad_xs = [p[0] for p in outline]
        cad_zs = [p[1] for p in outline]

        if not self._profiles:
            # No scan yet: draw the whole CAD outline as "not seen".
            self.cad_visible_2d.setData([], [])
            self.cad_hidden_2d.setData(cad_xs, cad_zs)
            return

        p = self._profiles[-1]
        top_x, top_z = self._transform_points(p["xt"], p["zt_display"])
        bot_x, bot_z = self._transform_points(p["xb"], p["zb"])
        self.scan_top_2d.setData(top_x, top_z)
        self.scan_bot_2d.setData(bot_x, bot_z)

        if outline:
            scan_x_all = list(top_x) + list(bot_x)
            scan_z_all = list(top_z) + list(bot_z)
            vis_x, vis_z, hid_x, hid_z = self._visibility_split(
                cad_xs, cad_zs, scan_x_all, scan_z_all, _VISIBILITY_TOL_MM
            )
            self.cad_visible_2d.setData(vis_x, vis_z)
            self.cad_hidden_2d.setData(hid_x, hid_z)
        else:
            self.cad_visible_2d.setData([], [])
            self.cad_hidden_2d.setData([], [])

    # ── 3D render tick / manual render ───────────────────────────────────

    def _on_render_tick_3d(self):
        if not self._render_3d_dirty:
            return
        self._render_3d_dirty = False
        self._render_3d()

    def _z_exaggeration(self, width_mm: float, span_mm: float, height_mm: float) -> float:
        """A thin extrusion's cross-section (a few mm tall against a
        width/length that's tens-to-hundreds of mm) reads as a flat smear in
        a true-to-scale 3D plot. Purely for visibility, scale Z up so the
        height reads as roughly a third of the width — capped so it never
        turns into a wildly misleading spike."""
        if height_mm <= 1e-6:
            return 1.0
        target_h = 0.3 * max(width_mm, 1.0)
        factor = target_h / height_mm
        return float(np.clip(factor, 1.0, _Z_EXAGGERATION_CAP))

    def _render_3d(self):
        outline = self._active_cad_outline()
        cad_w = (max(p[0] for p in outline) - min(p[0] for p in outline)) if outline else 0.0
        cad_h = (max(p[1] for p in outline) - min(p[1] for p in outline)) if outline else 0.0

        span_mm = self._active_extrusion_length()
        if not span_mm:
            span_mm = self._profiles[-1]["y_mm"] if self._profiles else 100.0

        width_for_exag = cad_w or (self._scan_x_max - self._scan_x_min if self._scan_x_min is not None else 1.0)
        height_for_exag = cad_h or (self._scan_z_max - self._scan_z_min if self._scan_z_min is not None else 1.0)
        z_exag = self._z_exaggeration(width_for_exag, span_mm, height_for_exag)

        self._reset_3d_axes(z_exaggeration=z_exag)

        if outline:
            self._draw_cad_wireframe(outline, span_mm, z_exag)

        if self._profiles:
            self._draw_scanned_surface(z_exag)

        self.ax_3d.set_title("Stitched scan vs. CAD reference", fontsize=10)
        try:
            # Proportional to the actual data extents (width, length, EXAGGERATED
            # height) rather than a fixed guess — keeps the shape recognisable
            # instead of squashed flat or arbitrarily stretched.
            w = max(width_for_exag, 1.0)
            h = max(height_for_exag * z_exag, 1.0)
            l = max(span_mm, 1.0)
            self.ax_3d.set_box_aspect((w, l, h))  # matplotlib >= 3.3
        except Exception:
            pass
        self.canvas_3d.draw_idle()

    def _draw_cad_wireframe(self, outline: list[tuple[float, float]], span_mm: float, z_exag: float):
        """Draws the CAD's constant cross-section as repeated rings along Y,
        plus a handful of longitudinal lines — a simple wireframe 'tube'
        standing in for the true extruded solid."""
        xs = np.array([p[0] for p in outline])
        zs = np.array([p[1] for p in outline]) * z_exag

        n_rings = max(2, min(30, int(span_mm / max(span_mm / 20, 1))))
        ring_ys = np.linspace(0, span_mm, n_rings)

        for y in ring_ys:
            self.ax_3d.plot(xs, np.full_like(xs, y), zs, color=_CAD_COLOR, linewidth=0.8, alpha=0.7)

        # longitudinal lines through a handful of outline vertices
        step = max(1, len(xs) // 12)
        for i in range(0, len(xs), step):
            self.ax_3d.plot(
                np.full_like(ring_ys, xs[i]), ring_ys, np.full_like(ring_ys, zs[i]),
                color=_CAD_COLOR, linewidth=0.8, alpha=0.5,
            )

    def _draw_scanned_surface(self, z_exag: float):
        xs, ys, zs = [], [], []
        for p in self._profiles:
            y = p["y_mm"]
            for x, z in zip(p["xt"], p["zt_display"]):
                xs.append(x); ys.append(y); zs.append(z)
            for x, z in zip(p["xb"], p["zb"]):
                xs.append(x); ys.append(y); zs.append(z)

        if not xs:
            return

        # Downsample for matplotlib scatter performance if the scan is long.
        max_points = 20000
        if len(xs) > max_points:
            idx = np.linspace(0, len(xs) - 1, max_points).astype(int)
            xs = list(np.array(xs)[idx])
            ys = list(np.array(ys)[idx])
            zs = list(np.array(zs)[idx])

        xs_t, zs_t = self._transform_points(xs, zs)
        zs_t = [z * z_exag for z in zs_t]
        self.ax_3d.scatter(xs_t, ys, zs_t, color=_SCAN_COLOR, s=2, alpha=0.6)

    # ── Reset ────────────────────────────────────────────────────────────

    def clear_scan(self):
        """Clears scanned data only — the loaded CAD reference(s) stay."""
        self._profiles.clear()
        self._scan_x_min = self._scan_x_max = None
        self._scan_z_min = self._scan_z_max = None
        self._render_dirty = False
        self._render_3d_dirty = True
        self.scan_top_2d.setData([], [])
        self.scan_bot_2d.setData([], [])
        self._on_render_tick_2d(force=True)
        self._render_3d()

    def reset(self):
        """Full reset (CAD + scan) — used when leaving/entering the page
        for a fresh demo run, if the caller wants that."""
        self._cad_2d = None
        self._cad_3d = None
        self._update_cad_info_label()
        self.cad_visible_2d.setData([], [])
        self.cad_hidden_2d.setData([], [])
        self.clear_scan()
