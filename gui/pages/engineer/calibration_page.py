"""
gui/pages/engineer/calibration_page.py — Master thickness & geometry calibration.

Edits flow live to a running MetrologyEngine (subscribed to ConfigStore),
so a calibration correction can be dialed in while inspecting.
"""

from PySide6.QtWidgets import QLabel

from gui.pages.engineer._base import ConfigPageBase


class CalibrationPage(ConfigPageBase):
    def __init__(self, parent=None):
        super().__init__(parent)

        note = QLabel(
            "Changes apply immediately to any in-progress acquisition — no restart needed."
        )
        note.setWordWrap(True)
        note.setStyleSheet("color: #6e7681; font-size: 11px; padding: 2px 4px;")
        self.add_widget(note)

        f = self.add_section(
            "Sensor Geometry",
            "Physical distance between the two sensor faces, plus a fine-tuning offset.",
        )
        self.bind_double(
            f, "Profile gap offset", "PROFILE_GAP_OFFSET_MM",
            minimum=0.0, maximum=2000.0, decimals=3, step=0.1, suffix=" mm",
        )
        self.bind_double(
            f, "Calibration offset (top sensor)", "CALIBRATION_OFFSET_MM",
            minimum=-100.0, maximum=100.0, decimals=4, step=0.001, suffix=" mm",
        )

        f = self.add_section(
            "Product Specification",
            "Target thickness and acceptable tolerance band for PASS/FAIL quality gating.",
        )
        self.bind_double(
            f, "Target thickness", "TARGET_THICKNESS_MM",
            minimum=0.0, maximum=500.0, decimals=3, step=0.01, suffix=" mm",
        )
        self.bind_double(
            f, "Thickness tolerance (±)", "THICKNESS_TOLERANCE_MM",
            minimum=0.0, maximum=50.0, decimals=4, step=0.001, suffix=" mm",
        )

        f = self.add_section(
            "Length Calibration",
            "Encoder-derived distance travelled per count / per profile.",
        )
        self.bind_double(
            f, "mm per encoder count", "MM_PER_COUNT",
            minimum=0.0, maximum=1000.0, decimals=6, step=0.001,
        )
        self.bind_double(
            f, "mm per profile", "MM_PER_PROFILE",
            minimum=0.0, maximum=1000.0, decimals=6, step=0.001,
        )

        f = self.add_section(
            "Length Tracking Reference Columns",
            "X positions (mm) used to detect sheet entry tilt and reference length.",
        )
        self.bind_double(f, "Tilt reference X1", "LENGTH_TRACK_X1", minimum=-1000.0, maximum=1000.0, decimals=2, suffix=" mm")
        self.bind_double(f, "Tilt reference X2", "LENGTH_TRACK_X2", minimum=-1000.0, maximum=1000.0, decimals=2, suffix=" mm")
        self.bind_double(f, "Length reference X", "LENGTH_TRACK_X_REF", minimum=-1000.0, maximum=1000.0, decimals=2, suffix=" mm")
        self.bind_double(f, "Detection tolerance", "LENGTH_TRACK_TOLERANCE_MM", minimum=0.01, maximum=100.0, decimals=3, suffix=" mm")

        self.add_stretch()