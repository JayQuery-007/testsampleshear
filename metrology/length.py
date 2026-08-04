"""
metrology/length.py — Sheet length measurement with tilt-angle correction.

Refactored from length_tracker.py to import defaults from config module.

FIX: _EdgeColumn.update() now casts profile_count to int() explicitly,
     preventing ctypes c_uint/c_long objects from leaking into arithmetic
     in finalize() and causing 'unsupported operand type(s) for *: c_long'.
"""

import numpy as np
from dataclasses import dataclass

from config.runtime_config import config_store


@dataclass
class TiltTrackerResult:
    """Result of tilt detection and length calculation."""
    status: str  # "OK" or "INSUFFICIENT_DATA"
    theta_deg: float = 0.0
    theta_rad: float = 0.0
    naive_length_mm: float = 0.0
    true_length_mm: float = 0.0
    correction_factor: float = 1.0
    reason: str = ""
    leading_count_x1: int | None = None
    leading_count_x2: int | None = None
    leading_count_ref: int | None = None
    trailing_count_ref: int | None = None


class _EdgeColumn:
    """Tracks the leading and trailing edge arrival times at one fixed x-column."""

    def __init__(self, x_target: float, tolerance_mm: float = 1.0):
        self.x_target = x_target
        self.tolerance_mm = tolerance_mm
        self.leading_count: int | None = None
        self.trailing_count: int | None = None

    def update(self, x_array, profile_count: int):
        """Call once per profile. Records material arrival/departure."""
        x_array = np.asarray(x_array, dtype=float)
        has_material = np.any(np.abs(x_array - self.x_target) <= self.tolerance_mm)

        if has_material:
            # Cast to plain Python int — guards against ctypes c_uint/c_long
            # objects being passed in from data_gen(), which would cause
            # TypeError on multiplication in finalize().
            count = int(profile_count)
            if self.leading_count is None:
                self.leading_count = count
            self.trailing_count = count


class SheetTiltLengthTracker:
    """
    Detects sheet entry tilt and computes tilt-corrected length.

    Usage:
        tracker = SheetTiltLengthTracker()
        for profile_idx, x_array in enumerate(profiles):
            tracker.update(x_array, profile_idx)
        result = tracker.finalize(mm_per_profile=1.0416)
        print(f"True length: {result.true_length_mm:.1f} mm @ θ={result.theta_deg:.2f}°")
    """

    def __init__(
        self,
        x1: float = None,
        x2: float = None,
        x_ref: float = None,
        tolerance_mm: float = None,
    ):
        """
        Parameters
        ----------
        x1, x2       : Reference positions (mm) for tilt angle. Defaults to the
                       live config_store value (so each new tracker — created
                       once per sheet — picks up the latest calibration).
        x_ref        : Position (mm) for length measurement
        tolerance_mm : Detection window (±mm)
        """
        self.x1 = x1 if x1 is not None else config_store.get("LENGTH_TRACK_X1")
        self.x2 = x2 if x2 is not None else config_store.get("LENGTH_TRACK_X2")
        self.x_ref = x_ref if x_ref is not None else config_store.get("LENGTH_TRACK_X_REF")
        self.tolerance_mm = (
            tolerance_mm if tolerance_mm is not None
            else config_store.get("LENGTH_TRACK_TOLERANCE_MM")
        )
        x1, x2, x_ref, tolerance_mm = self.x1, self.x2, self.x_ref, self.tolerance_mm

        self._col1    = _EdgeColumn(x1,    tolerance_mm)
        self._col2    = _EdgeColumn(x2,    tolerance_mm)
        self._col_ref = _EdgeColumn(x_ref, tolerance_mm)

    def update(self, x_array, profile_count: int):
        """Process one profile's x-array, tracking edge arrivals."""
        self._col1.update(x_array, profile_count)
        self._col2.update(x_array, profile_count)
        self._col_ref.update(x_array, profile_count)

    def reset(self):
        """Reset all edge columns for a new sheet."""
        self._col1    = _EdgeColumn(self.x1,    self.tolerance_mm)
        self._col2    = _EdgeColumn(self.x2,    self.tolerance_mm)
        self._col_ref = _EdgeColumn(self.x_ref, self.tolerance_mm)

    def finalize(self, mm_per_profile: float) -> TiltTrackerResult:
        """
        Compute entry tilt angle and tilt-corrected sheet length.

        Parameters
        ----------
        mm_per_profile : Distance traveled per captured profile (mm)

        Returns
        -------
        TiltTrackerResult
        """
        # Check that all columns saw material
        if (self._col1.leading_count is None or
                self._col2.leading_count is None or
                self._col_ref.leading_count is None or
                self._col_ref.trailing_count is None):
            return TiltTrackerResult(
                status="INSUFFICIENT_DATA",
                reason=(
                    "One or more tracked columns never saw material. "
                    "Check x1/x2/x_ref vs. sensor ROI and sheet width."
                ),
            )

        # Tilt from leading-edge arrival times
        dy_mm     = (self._col2.leading_count - self._col1.leading_count) * mm_per_profile
        dx_mm     = self.x2 - self.x1
        theta_rad = float(np.arctan2(dy_mm, dx_mm))
        theta_deg = float(np.degrees(theta_rad))

        # True length at reference column.
        # theta_deg is converted to radians explicitly for the cos call.
        d_y_mm        = (self._col_ref.trailing_count - self._col_ref.leading_count) * mm_per_profile
        cos_theta     = float(np.cos(np.radians(theta_deg)))
        true_length_mm = d_y_mm * cos_theta

        result = TiltTrackerResult(
            status="OK",
            theta_rad=theta_rad,
            theta_deg=theta_deg,
            naive_length_mm=float(d_y_mm),
            true_length_mm=true_length_mm,
            correction_factor=cos_theta,
            leading_count_x1=self._col1.leading_count,
            leading_count_x2=self._col2.leading_count,
            leading_count_ref=self._col_ref.leading_count,
            trailing_count_ref=self._col_ref.trailing_count,
        )

        # Warn if same-frame collision
        if self._col1.leading_count == self._col2.leading_count:
            result.reason = (
                "leading_count_x1 == leading_count_x2: edge crossing unresolved. "
                "θ is not necessarily zero. Start sheet further back."
            )

        return result