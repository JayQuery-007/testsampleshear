"""
metrology/engine.py — Thickness measurement engine (dual-sensor geometry).

Refactored from metrology_engine.py to import constants from config module.
No more hardcoded values — all thresholds, ROI, and calibration come from
config/constants.py.

Signal preprocessing (Aug 2026 update): after the paired-sort step, both
Z arrays are passed through metrology.preprocessing_data.SignalPreprocessor,
which applies a two-layer noise-reduction pipeline (Layer 1: COG/FIR,
Layer 2: MA/RA/RMED). Configured live from ConfigStore via ProcessingPage.
"""

import numpy as np

from config.runtime_config import config_store
from metrology.preprocessing_data import SignalPreprocessor

# Constant name -> MetrologyEngine attribute, kept in sync live via ConfigStore.
_CONFIG_ATTR_MAP = {
    "PROFILE_GAP_OFFSET_MM": "profile_gap_offset_mm",
    "CALIBRATION_OFFSET_MM": "calibration_offset_mm",
    "TARGET_THICKNESS_MM": "target_thickness_mm",
    "THICKNESS_TOLERANCE_MM": "tolerance_mm",
    "ROI_HALF_WIDTH_MM": "roi_half_width_mm",
    "NUM_SECTIONS": "num_sections",
}


class MetrologyEngine:
    """
    Steel-sheet thickness measurement engine for the dual-sensor laser system.

    See docstring in original metrology_engine.py for full geometry explanation.

    All tunable parameters are read from config.runtime_config.config_store at
    construction time and kept up to date live: editing Processing/Calibration
    values in the engineer GUI updates self.<attr> on this instance immediately,
    even mid-scan.

    Owns a SignalPreprocessor instance (self._preproc) whose settings are
    also live-editable from the engineer GUI's Processing page.
    """

    def __init__(self):
        for const_name, attr_name in _CONFIG_ATTR_MAP.items():
            setattr(self, attr_name, config_store.get(const_name))

        config_store.changed.connect(self._on_config_changed)

        # Two-layer Z-noise reducer. See metrology/preprocessing_data.py.
        # Its own settings (algorithm choice + window sizes) are wired
        # through ConfigStore, so it also updates live.
        self._preproc = SignalPreprocessor()

    def _on_config_changed(self, name, value):
        attr_name = _CONFIG_ATTR_MAP.get(name)
        if attr_name is not None:
            setattr(self, attr_name, value)

    # ────────────────────────────────────────────────────────────────────────
    @staticmethod
    def _robust_line_fit(x, z):
        """
        Ordinary least-squares slope/intercept with conditioning check.

        Returns (slope, intercept, ok). ok=False when x-spread too small
        to define a slope (the condition that makes np.polyfit warn).
        """
        n = len(x)
        if n < 2:
            return 0.0, 0.0, False

        x_mean = float(np.mean(x))
        z_mean = float(np.mean(z))
        dx = x - x_mean
        Sxx = float(np.dot(dx, dx))

        if Sxx <= 1e-9:
            return 0.0, z_mean, False

        Sxz = float(np.dot(dx, z - z_mean))
        slope = Sxz / Sxx
        intercept = z_mean - slope * x_mean
        return slope, intercept, True

    # ────────────────────────────────────────────────────────────────────────
    def process_point_clouds(self, x_top, z_top, x_bot, z_bot):
        """
        Calculate sheet thickness from dual-sensor point clouds.

        Parameters
        ----------
        x_top, z_top : list/array — Top sensor coordinates
        x_bot, z_bot : list/array — Bottom sensor coordinates

        Returns
        -------
        dict with keys:
            'status', 'thickness', 'sections', 'quality', 'preprocessing', etc.
        """
        try:
            xt = np.asarray(x_top, dtype=float)
            zt = np.asarray(z_top, dtype=float)
            xb = np.asarray(x_bot, dtype=float)
            zb = np.asarray(z_bot, dtype=float)

            # ── 1. ROI filter (centre ± roi_half_width_mm) ───────────────
            h = self.roi_half_width_mm
            top_mask = (xt > -h) & (xt < h)
            bot_mask = (xb > -h) & (xb < h)
            xt_roi, zt_roi = xt[top_mask], zt[top_mask]
            xb_roi, zb_roi = xb[bot_mask], zb[bot_mask]

            # ── 2. INVERSION — move top into the world frame ─────────────
            G = self.profile_gap_offset_mm
            zt_world = G - zt_roi + self.calibration_offset_mm

            # ── 3. PAIRED SORT by x ──────────────────────────────────────
            si_top = np.argsort(xt_roi)
            xt_s = xt_roi[si_top]
            zt_world_s = zt_world[si_top]

            si_bot = np.argsort(xb_roi)
            xb_s = xb_roi[si_bot]
            zb_s = zb_roi[si_bot]

            # ── 3b. PREPROCESSING — two-layer noise reduction ────────────
            # See metrology/preprocessing_data.py. Layers default to a
            # no-op when set to "none" in ConfigStore, so this is safe
            # to call unconditionally.
            zt_world_s = self._preproc.apply(zt_world_s)
            zb_s       = self._preproc.apply(zb_s)

            xb_lo, xb_hi = float(xb_s[0]), float(xb_s[-1])

            # ── 4. PER-SECTION GEOMETRY ────────────────────────────────
            sections = []
            local_thicknesses = []
            sw = max(1, len(xt_s) // self.num_sections)

            for i in range(self.num_sections):
                start = i * sw
                end = (i + 1) * sw if i < self.num_sections - 1 else len(xt_s)
                sec_x = xt_s[start:end]
                sec_z = zt_world_s[start:end]

                if len(sec_x) < 2:
                    continue

                # A. Robust top-surface line fit
                slope, intercept, fit_ok = self._robust_line_fit(sec_x, sec_z)
                if not fit_ok:
                    continue
                theta = np.arctan(slope)
                inv_sec = 1.0 / np.sqrt(1.0 + slope * slope)

                # B. Section midpoint on the fitted top surface
                x_mid = float(np.median(sec_x))
                z_top = float(slope * x_mid + intercept)

                # Bottom coverage — no extrapolation past the bottom sensor's
                # own x-range (not a tunable gate; interpolation would be
                # meaningless outside this span)
                if not (xb_lo <= x_mid <= xb_hi):
                    continue

                # C. Bottom surface at the same x via interpolation
                z_bot = float(np.interp(x_mid, xb_s, zb_s))

                # D. Vertical gap
                vertical_gap = z_top - z_bot
                if vertical_gap <= 0.0:
                    continue

                # E. Perpendicular thickness
                thickness = vertical_gap * inv_sec
                local_thicknesses.append(thickness)

                # F. Perpendicular endpoint in display coords
                perp_end_x = x_mid + thickness * (slope * inv_sec)
                perp_end_z = z_top - thickness * inv_sec

                # G. Slope segment endpoints
                slope_x0 = float(sec_x[0])
                slope_x1 = float(sec_x[-1])
                slope_z0 = float(slope * slope_x0 + intercept)
                slope_z1 = float(slope * slope_x1 + intercept)

                sections.append({
                    "section_idx": i,
                    "x_min":      float(sec_x[0]),
                    "x_max":      float(sec_x[-1]),
                    "x_mid":      x_mid,
                    "z_top":      z_top,
                    "z_bot":      z_bot,
                    "vertical_gap": float(vertical_gap),
                    "theta_rad":  float(theta),
                    "theta_deg":  float(np.degrees(theta)),
                    "thickness":  float(thickness),
                    "perp_end_x": float(perp_end_x),
                    "perp_end_z": float(perp_end_z),
                    "slope_x0":   slope_x0,
                    "slope_z0":   slope_z0,
                    "slope_x1":   slope_x1,
                    "slope_z1":   slope_z1,
                })

            # ── 5. PROFILE-LEVEL VALIDITY ────────────────────────────────
            if len(local_thicknesses) < 1:
                return {
                    "status": "ERROR",
                    "reason": "no valid sections (likely a sheet-edge frame)",
                    "preprocessing": self._preproc.describe(),
                }

            # ── 6. ROBUST AGGREGATION ────────────────────────────────────
            tarr = np.asarray(local_thicknesses, dtype=float)
            final_thickness = float(np.median(tarr))
            thickness_std = float(np.std(tarr))

            within_tol = abs(final_thickness - self.target_thickness_mm) <= self.tolerance_mm

            return {
                "status": "OK",
                "thickness": final_thickness,
                "thickness_std": thickness_std,
                "valid_sections": len(local_thicknesses),
                "quality": "PASS" if within_tol else "FAIL",
                "xt": xt_roi.tolist(),
                "zt": zt_roi.tolist(),
                "xb": xb_roi.tolist(),
                "zb": zb_roi.tolist(),
                "zt_display": zt_world.tolist(),
                "sections": sections,
                # New fields — sorted + preprocessed arrays available for
                # any downstream visualisation that wants to plot the
                # smoothed profiles alongside the raw ones.
                "xt_sorted":         xt_s.tolist(),
                "xb_sorted":         xb_s.tolist(),
                "zt_preprocessed":   zt_world_s.tolist(),
                "zb_preprocessed":   zb_s.tolist(),
                "preprocessing":     self._preproc.describe(),
            }

        except Exception as e:
            return {"status": f"ERROR: {str(e)}"}