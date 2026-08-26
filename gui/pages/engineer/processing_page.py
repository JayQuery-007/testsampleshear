"""
gui/pages/engineer/processing_page.py — Filter/ROI/robustness-gate configuration.

Everything here maps 1:1 onto MetrologyEngine attributes and is picked up
live via ConfigStore while an inspection is running.

Aug 2026: added top-level "Signal Preprocessing" section — two-layer noise
reduction (COG/FIR + MA/RA/RMED) applied inside MetrologyEngine before
per-section geometry. See metrology/preprocessing_data.py.
"""

from PySide6.QtWidgets import QLabel

from gui.pages.engineer._base import ConfigPageBase


class ProcessingPage(ConfigPageBase):
    def __init__(self, parent=None):
        super().__init__(parent)

        note = QLabel("Changes apply immediately to the running measurement engine.")
        note.setWordWrap(True)
        note.setStyleSheet("color: #6e7681; font-size: 11px; padding: 2px 4px;")
        self.add_widget(note)

        # ── Signal preprocessing (NEW) ────────────────────────────────────
        f = self.add_section(
            "Signal Preprocessing",
            "Two-layer noise reduction applied to sorted Z arrays before the "
            "metrology engine computes per-section thickness. Both layers are "
            "optional — set either to 'None' to disable that stage.  "
            "Recommended baseline: L1 = FIR (win=7), L2 = Rolling Median (win=5). "
            "Increase L1 window for more surface smoothing; increase L2 window "
            "if occasional spikes leak through.",
        )
        self.bind_choice(f, "Layer 1 — algorithm", "PREPROCESS_L1_ALGO", [
            ("none", "None (skip Layer 1)"),
            ("cog",  "COG — weighted centroid (spike-aware)"),
            ("fir",  "FIR — Gaussian smoothing (recommended)"),
        ])
        self.bind_int(
            f, "Layer 1 window (points, odd)", "PREPROCESS_L1_WINDOW",
            minimum=3, maximum=31, step=2,
        )
        self.bind_choice(f, "Layer 2 — smoother", "PREPROCESS_L2_ALGO", [
            ("none", "None (skip Layer 2)"),
            ("ma",   "Moving Average — centred equal-weight mean"),
            ("ra",   "Rolling Average — causal (backward-only) mean"),
            ("rmed", "Rolling Median — spike-resistant (recommended)"),
        ])
        self.bind_int(
            f, "Layer 2 window (points)", "PREPROCESS_L2_WINDOW",
            minimum=3, maximum=31, step=2,
        )

        # ── Region of interest ────────────────────────────────────────────
        f = self.add_section(
            "Region of Interest",
            "Window around sheet centre used for thickness computation.",
        )
        self.bind_double(f, "ROI half-width", "ROI_HALF_WIDTH_MM", minimum=0.1, maximum=1000.0, decimals=2, suffix=" mm")
        self.bind_int(f, "Number of cross-section sections", "NUM_SECTIONS", minimum=1, maximum=200)
        self.bind_int(f, "Section label frequency (every Nth)", "SECTION_LABEL_FREQ", minimum=1, maximum=50)

        # ── Averaging & statistics ────────────────────────────────────────
        # Removed (Aug 2026): edge-exclusion averaging is gone. The reported
        # average thickness is now always the plain mean of the operator
        # view's selected range on the Length-vs-Thickness plot (full sheet
        # by default) — nothing to configure here anymore.

        # ── Scanner timing ────────────────────────────────────────────────
        f = self.add_section(
            "Scanner Timing",
            "Acquisition loop timing and failure handling.",
        )
        self.bind_double(f, "Frame timeout", "SCANNER_FRAME_TIMEOUT_S", minimum=0.05, maximum=60.0, decimals=2, suffix=" s")
        self.bind_int(f, "Max consecutive failures", "MAX_CONSECUTIVE_FAILURES", minimum=1, maximum=10_000)
        self.bind_int(f, "Loop sleep", "LOOP_SLEEP_MS", minimum=0, maximum=10_000, suffix=" ms")
        self.bind_double(f, "Idle timeout (scan-complete trigger)", "IDLE_TIMEOUT_S", minimum=0.1, maximum=600.0, decimals=1, suffix=" s")

        self.add_stretch()