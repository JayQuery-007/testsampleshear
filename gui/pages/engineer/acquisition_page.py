"""
gui/pages/engineer/acquisition_page.py — Sensor connectivity & live capture control.

Structure
---------
  Top (always visible):
    Status bar + Start/Stop buttons
    Profile count label

  QTabWidget with three tabs:
    Tab 0 — Length & Counters
      Group A  Profile Counters (Start / Now / End / Delta)
      Group B  Encoder Counters (Start / Now / End / Delta)
      Group C  Derived Measurements (Length / True Length / Tilt)
      Calibration spinboxes (MM_PER_PROFILE, MM_PER_COUNT)
      Sheet History table (profile + encoder boundaries per sheet)
      Current Acquisition Configuration (read-only summary)

    Tab 1 — Thickness Diagnostics
      Live tiles  Median thickness / Std Dev / Valid Sections / Quality
      Per-Section Geometry table  (updated every profile frame)
      Sheet Thickness History table  (one row per completed sheet)

    Tab 2 — (reserved / future)

Per-profile throttling
-----------------------
`on_metrics_updated` used to recompute the running mean/stdev over the
*entire* sheet-so-far with `statistics.mean`/`statistics.stdev` (which use
exact Fraction arithmetic internally — slow, and O(n) per call, so O(n^2)
over a sheet) and insert a new table row, every single profile.

Fix: the running mean/stdev are now maintained incrementally (Welford's
algorithm — O(1) per profile, plain floats) instead of being recomputed
from scratch. Every profile is still recorded and still gets its own table
row (no data lost, one row per profile as before) — but new rows are
queued and flushed to the table in batches on a fixed-rate QTimer instead
of one at a time, with widget updates suspended during the batch, so the
GUI thread isn't paying for N separate table relayouts per second.

`on_counters_updated` also used to do 10 direct setText() calls (Profile/
Encoder/Length/Tilt tiles) on every single profile. It now just caches the
latest values, and the same fixed-rate timer that flushes the profile
table applies them in one batch — no data lost, just painted less often.
"""

import math
import statistics as _st
from datetime import datetime

from PySide6.QtCore import Signal, Slot, Qt, QTimer
from PySide6.QtGui import QFont, QColor
from PySide6.QtWidgets import (
    QLabel, QPushButton, QHBoxLayout, QVBoxLayout,
    QWidget, QFrame, QGridLayout, QDoubleSpinBox,
    QGroupBox, QTableWidget, QTableWidgetItem, QHeaderView,
    QSizePolicy, QTabWidget, QScrollArea,
)

from config.runtime_config import config_store


# ─────────────────────────────────────────────────────────────────────────────
# Shared style constants
# ─────────────────────────────────────────────────────────────────────────────

_GRP = (
    "QGroupBox { font-weight: bold; font-size: 11px; color: #374151; "
    "border: 1.5px solid #d1d5db; border-radius: 6px; "
    "margin-top: 8px; padding-top: 12px; } "
    "QGroupBox::title { subcontrol-origin: margin; left: 10px; padding: 0 4px; }"
)

_TABLE_QSS = (
    "QTableWidget { border: 1px solid #d1d5db; border-radius: 6px; "
    "font-size: 11px; background: #ffffff; } "
    "QHeaderView::section { background: #f3f4f6; font-weight: bold; "
    "font-size: 10px; padding: 4px 3px; border: none; "
    "border-bottom: 1px solid #d1d5db; border-right: 1px solid #e5e7eb; } "
    "QTableWidget::item { padding: 3px 6px; } "
    "QTableWidget::item:alternate { background: #f9fafb; }"
)

_PASS_BG = QColor("#f0fdf4")
_FAIL_BG = QColor("#fff1f2")
_PASS_FG = QColor("#166534")
_FAIL_FG = QColor("#9f1239")


# ─────────────────────────────────────────────────────────────────────────────
# Helpers
# ─────────────────────────────────────────────────────────────────────────────

def _tile(title: str, subtitle: str = "") -> tuple:
    frame = QFrame()
    frame.setProperty("class", "CounterTile")
    frame.setFrameShape(QFrame.Shape.StyledPanel)
    frame.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    lay = QVBoxLayout(frame)
    lay.setContentsMargins(10, 8, 10, 8)
    lay.setSpacing(2)

    lbl_t = QLabel(title)
    lbl_t.setAlignment(Qt.AlignmentFlag.AlignCenter)
    ft = QFont(); ft.setPointSize(8); ft.setBold(True)
    lbl_t.setFont(ft)
    lbl_t.setStyleSheet("color: #1a56db;")
    lay.addWidget(lbl_t)

    if subtitle:
        lbl_s = QLabel(subtitle)
        lbl_s.setAlignment(Qt.AlignmentFlag.AlignCenter)
        fs = QFont(); fs.setPointSize(7)
        lbl_s.setFont(fs)
        lbl_s.setStyleSheet("color: #6e7681;")
        lay.addWidget(lbl_s)

    lbl_v = QLabel("—")
    lbl_v.setAlignment(Qt.AlignmentFlag.AlignCenter)
    fv = QFont(); fv.setPointSize(15); fv.setBold(True)
    lbl_v.setFont(fv)
    lbl_v.setStyleSheet("color: #111827; padding-top: 2px;")
    lay.addWidget(lbl_v)

    return frame, lbl_v


def _group_box(title: str, tiles: list, cols: int) -> tuple:
    box = QGroupBox(title)
    box.setStyleSheet(_GRP)
    grid = QGridLayout(box)
    grid.setContentsMargins(8, 8, 8, 8)
    grid.setSpacing(8)
    vals = []
    for i, (t, s) in enumerate(tiles):
        fr, v = _tile(t, s)
        grid.addWidget(fr, i // cols, i % cols)
        vals.append(v)
    return box, vals


def _make_table(cols: list, min_h: int = 180) -> QTableWidget:
    t = QTableWidget(0, len(cols))
    t.setHorizontalHeaderLabels(cols)
    t.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
    t.verticalHeader().setVisible(False)
    t.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
    t.setAlternatingRowColors(True)
    t.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
    t.setSortingEnabled(False)
    t.setMinimumHeight(min_h)
    t.setStyleSheet(_TABLE_QSS)
    return t


def _cell(text: str) -> QTableWidgetItem:
    item = QTableWidgetItem(text)
    item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
    return item


def _scrollable(widget: QWidget) -> QScrollArea:
    """Wrap a widget in a scroll area for use as a tab."""
    sa = QScrollArea()
    sa.setWidgetResizable(True)
    sa.setFrameShape(QFrame.Shape.NoFrame)
    sa.setWidget(widget)
    return sa


# ─────────────────────────────────────────────────────────────────────────────
# Page
# ─────────────────────────────────────────────────────────────────────────────

_LENGTH_HISTORY_COLS = [
    "Sheet #", "Profile\nStart", "Profile\nEnd", "Δ Profiles",
    "Encoder\nStart", "Encoder\nEnd", "Δ Encoder",
    "Length\n(naive, mm)", "True Length\n(tilt-corr, mm)", "Tilt\n(°)", "Pass",
]

_PROFILE_COLS = [
    "Profile #",
    "Avg Thickness\n(mm)",
    "Std Dev\n(sections, mm)",
    "Min Section\n(mm)",
    "Max Section\n(mm)",
    "Quality",
]

_THICK_HISTORY_COLS = [
    "Sheet #", "Time",
    "Avg Thickness\n(mm)", "Std Dev\n(session, mm)",
    "Pass",
]


class AcquisitionPage(QWidget):
    start_clicked = Signal()
    stop_clicked  = Signal()

    # Table-flush cadence for the per-profile Thickness Diagnostics table —
    # decoupled from acquisition rate. Every profile is still queued and
    # still gets its own row; this only controls how often the batch of
    # queued rows is actually painted.
    _TABLE_FLUSH_INTERVAL_MS = 100  # 10 Hz

    def __init__(self, parent=None):
        super().__init__(parent)

        root = QVBoxLayout(self)
        root.setContentsMargins(8, 8, 8, 8)
        root.setSpacing(8)

        # ── Always-visible: status bar + profile count ────────────────────
        status_box = QWidget()
        sl = QHBoxLayout(status_box)
        sl.setContentsMargins(0, 0, 0, 0)

        self.status_label = QLabel("STOPPED")
        self.status_label.setStyleSheet(
            "font-size: 15px; font-weight: bold; padding: 6px 4px;"
        )
        sl.addWidget(self.status_label, stretch=1)

        self.btn_start = QPushButton("Start Acquisition")
        self.btn_start.clicked.connect(self.start_clicked.emit)
        sl.addWidget(self.btn_start)

        self.btn_stop = QPushButton("Stop Acquisition")
        self.btn_stop.clicked.connect(self.stop_clicked.emit)
        sl.addWidget(self.btn_stop)

        root.addWidget(status_box)

        self.profile_count_label = QLabel("Profiles received this session: 0")
        self.profile_count_label.setStyleSheet(
            "color: #6e7681; font-size: 12px; padding: 0 4px;"
        )
        root.addWidget(self.profile_count_label)
        self._profile_count = 0

        # ── Tab widget — fills remaining vertical space ────────────────────
        self._tabs = QTabWidget()
        root.addWidget(self._tabs, stretch=1)

        self._tabs.addTab(_scrollable(self._build_length_tab()),    "Length && Counters")
        self._tabs.addTab(_scrollable(self._build_thickness_tab()), "Thickness Diagnostics")

        # Config-change listener
        config_store.changed.connect(self._on_config_changed)

        # Internal state
        self._enc_start:  int | None = None
        self._prof_start: int | None = None
        self._session_thickness: list[float] = []
        self._last_tilt_deg: float | None = None  # None = never received

        # ── Incremental running mean/stdev (Welford's algorithm) ──────────
        # Replaces per-profile statistics.mean()/statistics.stdev() over the
        # whole sheet-so-far (O(n) per call, Fraction-based — slow) with an
        # O(1)-per-profile running update using plain floats.
        self._run_count = 0
        self._run_mean = 0.0
        self._run_m2 = 0.0  # sum of squared differences from the running mean

        # ── Pending rows for the per-profile table, flushed on a timer ────
        self._pending_profile_rows: list[tuple] = []

        # ── Latest counters_updated args, applied on the same timer tick ──
        self._pending_counters: tuple | None = None

        self._table_flush_timer = QTimer(self)
        self._table_flush_timer.setInterval(self._TABLE_FLUSH_INTERVAL_MS)
        self._table_flush_timer.timeout.connect(self._on_table_flush_tick)
        self._table_flush_timer.start()

    # ─────────────────────────────────────────────────────────────────────
    # Tab builders
    # ─────────────────────────────────────────────────────────────────────

    def _build_length_tab(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(8, 8, 8, 8)
        v.setSpacing(12)

        # Group A — Profile Counters
        grp_a, pv = _group_box(
            "Profile Counters",
            [
                ("Profile Start", "counter at leading edge"),
                ("Profile Now",   "current counter"),
                ("Profile End",   "counter at trailing edge"),
                ("Δ Profiles",    "end − start"),
            ],
            cols=4,
        )
        (self._v_prof_start, self._v_prof_now,
         self._v_prof_end,   self._v_delta_prof) = pv
        v.addWidget(grp_a)

        # Group B — Encoder Counters
        grp_b, ev = _group_box(
            "Encoder Counters",
            [
                ("Encoder Start", "count at leading edge"),
                ("Encoder Now",   "current absolute count"),
                ("Encoder End",   "count at trailing edge"),
                ("Δ Encoder",     "end − start"),
            ],
            cols=4,
        )
        (self._v_enc_start, self._v_enc_now,
         self._v_enc_end,   self._v_delta_enc) = ev
        v.addWidget(grp_b)

        # Group C — Derived Measurements
        grp_c, mv = _group_box(
            "Derived Measurements",
            [
                ("Length",      "naive, mm (Δ profiles × mm/profile)"),
                ("True Length", "tilt-corrected, mm"),
                ("Tilt Angle",  "entry angle θ (°)"),
            ],
            cols=3,
        )
        self._v_len_naive, self._v_len_true, self._v_tilt = mv
        v.addWidget(grp_c)

        # Calibration spinboxes
        cal_box = QGroupBox("Calibration")
        cal_box.setStyleSheet(_GRP)
        cl = QHBoxLayout(cal_box)
        cl.setSpacing(20)

        cl.addWidget(QLabel("MM per Profile:"))
        self._spin_mm_profile = QDoubleSpinBox()
        self._spin_mm_profile.setRange(0.001, 100.0)
        self._spin_mm_profile.setDecimals(5)
        self._spin_mm_profile.setSingleStep(0.0001)
        self._spin_mm_profile.setValue(float(config_store.get("MM_PER_PROFILE") or 1.0))
        self._spin_mm_profile.setToolTip(
            "Distance (mm) the sheet travels per captured profile.\n"
            "Recalibrate with a known-length reference sheet."
        )
        self._spin_mm_profile.valueChanged.connect(
            lambda v: config_store.set("MM_PER_PROFILE", v)
        )
        cl.addWidget(self._spin_mm_profile)
        cl.addSpacing(12)

        cl.addWidget(QLabel("MM per Encoder Count:"))
        self._spin_mm_count = QDoubleSpinBox()
        self._spin_mm_count.setRange(0.0, 10.0)
        self._spin_mm_count.setDecimals(6)
        self._spin_mm_count.setSingleStep(0.00001)
        self._spin_mm_count.setSpecialValueText("(not set)")
        self._spin_mm_count.setValue(float(config_store.get("MM_PER_COUNT") or 0.0))
        self._spin_mm_count.setToolTip(
            "Distance (mm) per encoder pulse.\n= wheel circumference ÷ PPR"
        )
        self._spin_mm_count.valueChanged.connect(
            lambda v: config_store.set("MM_PER_COUNT", v)
        )
        cl.addWidget(self._spin_mm_count)
        cl.addStretch()
        v.addWidget(cal_box)

        # Sheet history table
        hdr = QLabel("Sheet History — Encoder & Profile Boundaries")
        hdr.setStyleSheet(
            "font-size: 13px; font-weight: bold; padding: 6px 0 2px 2px; color: #111827;"
        )
        v.addWidget(hdr)

        self._length_table = _make_table(_LENGTH_HISTORY_COLS, min_h=220)
        v.addWidget(self._length_table)

        # Config summary
        cfg_box = QGroupBox("Current Acquisition Configuration")
        cfg_box.setStyleSheet(_GRP)
        from PySide6.QtWidgets import QFormLayout
        cfg_form = QFormLayout(cfg_box)
        cfg_form.setSpacing(8)
        cfg_form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft)
        self._rows = {}
        for label, key in [
            ("Top sensor IP",            "SENSOR_TOP_IP"),
            ("Bottom sensor IP",         "SENSOR_BOT_IP"),
            ("Frame timeout",            "SCANNER_FRAME_TIMEOUT_S"),
            ("Max consecutive failures", "MAX_CONSECUTIVE_FAILURES"),
            ("Loop sleep (ms)",          "LOOP_SLEEP_MS"),
            ("Idle timeout (s)",         "IDLE_TIMEOUT_S"),
        ]:
            lbl = QLabel(str(config_store.get(key)))
            cfg_form.addRow(label, lbl)
            self._rows[key] = lbl
        v.addWidget(cfg_box)
        v.addStretch()

        return w

    def _build_thickness_tab(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(8, 8, 8, 8)
        v.setSpacing(12)

        grp_live, tv = _group_box(
            "Current Sheet — Live Thickness",
            [
                ("Avg Thickness",     "running avg across all profiles, mm"),
                ("Std Dev",           "spread across profiles this sheet, mm"),
                ("Quality",           "PASS / FAIL vs tolerance"),
            ],
            cols=3,
        )
        self._tv_avg, self._tv_std, self._tv_quality = tv
        v.addWidget(grp_live)

        prof_hdr = QLabel("Profile-wise Thickness  (current sheet, one row per profile)")
        prof_hdr.setStyleSheet(
            "font-size: 12px; font-weight: bold; color: #374151; padding: 4px 0 2px 2px;"
        )
        v.addWidget(prof_hdr)

        self._prof_table = _make_table(_PROFILE_COLS, min_h=220)
        v.addWidget(self._prof_table)

        th_hdr = QLabel("Sheet Thickness History  (one row per completed sheet)")
        th_hdr.setStyleSheet(
            "font-size: 13px; font-weight: bold; color: #111827; padding: 6px 0 2px 2px;"
        )
        v.addWidget(th_hdr)

        self._thick_table = _make_table(_THICK_HISTORY_COLS, min_h=200)
        v.addWidget(self._thick_table)
        v.addStretch()

        self._sheet_profile_thicknesses: list[float] = []

        return w

    # ─────────────────────────────────────────────────────────────────────
    # Slots
    # ─────────────────────────────────────────────────────────────────────

    @Slot(str)
    def on_connection_status(self, msg: str):
        self.status_label.setText(msg)

    @Slot()
    def on_started(self):
        self._profile_count = 0
        self._last_tilt_deg = None
        self._reset_live_tiles()
        for lbl in (self._tv_avg, self._tv_std, self._tv_quality):
            lbl.setText("—")
            lbl.setStyleSheet("font-size: 15px; font-weight: bold; color: #111827; padding-top: 2px;")
        self._prof_table.setRowCount(0)
        self._sheet_profile_thicknesses.clear()
        self._pending_profile_rows.clear()
        self._pending_counters = None
        self._run_count = 0
        self._run_mean = 0.0
        self._run_m2 = 0.0
        self._refresh_profile_count()

    @Slot()
    def on_stopped(self):
        self.status_label.setText("STOPPED")

    @Slot(list, list, list, list)
    def on_raw_profiles(self, xt, zt, xb, zb):
        self._profile_count += 1
        self._refresh_profile_count()

    @Slot(float, float, bool, list, list, list, list, list, list, float)
    def on_metrics_updated(
        self,
        thickness: float,
        length: float,
        quality_pass: bool,
        xt: list, zt: list,
        xb: list, zb: list,
        zt_display: list,
        sections: list,
        sheet_tilt_deg: float,
    ):
        """Feeds Thickness Diagnostics tab — one row per profile, accumulates during sheet.

        Runs on every profile — kept O(1) via an incremental running mean/
        stdev instead of recomputing over the whole sheet each time. The
        table row is queued and flushed in batches by `_on_table_flush_tick`
        rather than inserted (and repainted) immediately.
        """
        self._sheet_profile_thicknesses.append(thickness)
        n = len(self._sheet_profile_thicknesses)

        # Welford's online update — O(1), replaces statistics.mean/stdev.
        self._run_count += 1
        delta = thickness - self._run_mean
        self._run_mean += delta / self._run_count
        delta2 = thickness - self._run_mean
        self._run_m2 += delta * delta2

        sheet_avg = self._run_mean
        sheet_std = math.sqrt(self._run_m2 / (self._run_count - 1)) if self._run_count >= 2 else 0.0

        sec_vals = [s["thickness"] for s in sections] if sections else [thickness]
        sec_std  = _st.stdev(sec_vals) if len(sec_vals) >= 2 else 0.0
        sec_min  = min(sec_vals)
        sec_max  = max(sec_vals)

        self._pending_profile_rows.append((
            n, thickness, sec_std, sec_min, sec_max, quality_pass,
            sheet_avg, sheet_std, len(sec_vals),
        ))

    def _on_table_flush_tick(self):
        """Flush queued profile rows to the table in one batch, then update
        the live tiles from the most recent profile in the batch."""
        if self._pending_counters is not None:
            self._apply_counters(*self._pending_counters)
            self._pending_counters = None

        if not self._pending_profile_rows:
            return

        pending = self._pending_profile_rows
        self._pending_profile_rows = []

        self._prof_table.setUpdatesEnabled(False)
        try:
            for (n, thickness, sec_std, sec_min, sec_max, quality_pass,
                 sheet_avg, sheet_std, sec_count) in pending:
                self._prof_table.insertRow(0)
                bg = _PASS_BG if quality_pass else _FAIL_BG
                fg = _PASS_FG if quality_pass else _FAIL_FG
                for c, val in enumerate([
                    str(n),
                    f"{thickness:.4f}",
                    f"{sec_std:.4f}" if sec_count >= 2 else "—",
                    f"{sec_min:.4f}",
                    f"{sec_max:.4f}",
                    "PASS" if quality_pass else "FAIL",
                ]):
                    item = _cell(val)
                    item.setBackground(bg)
                    if c == 5:
                        item.setForeground(fg)
                        font = item.font(); font.setBold(True); item.setFont(font)
                    self._prof_table.setItem(0, c, item)
        finally:
            self._prof_table.setUpdatesEnabled(True)

        # Live tiles reflect the most recent profile in this batch.
        _, _, _, _, _, quality_pass, sheet_avg, sheet_std, _ = pending[-1]
        self._tv_avg.setText(f"{sheet_avg:.4f}")
        self._tv_std.setText(f"{sheet_std:.4f}" if self._run_count >= 2 else "—")
        colour = "#16A34A" if quality_pass else "#DC2626"
        self._tv_quality.setText("PASS" if quality_pass else "FAIL")
        self._tv_quality.setStyleSheet(
            f"font-size: 15px; font-weight: bold; color: {colour}; padding-top: 2px;"
        )

    @Slot(int, int, int, int, float, float, float)
    def on_counters_updated(
        self,
        profile_start: int,
        profile_now: int,
        encoder_start: int,
        encoder_now: int,
        naive_length_mm: float,
        true_length_mm: float,
        tilt_deg: float,
    ):
        """Runs on every profile. Kept O(1): just caches the latest values —
        the 10 setText() calls (each with layout/paint cost) are applied in
        a batch by the same fixed-rate timer that flushes the profile table,
        instead of running unthrottled on every single profile.
        """
        self._enc_start  = encoder_start
        self._prof_start = profile_start
        # display_tilt_deg is computed from true/naive ratio so always reflects
        # the actual correction angle, not the edge-column tracker state.
        self._last_tilt_deg = tilt_deg  # cache latest value

        self._pending_counters = (
            profile_start, profile_now, encoder_start, encoder_now,
            naive_length_mm, true_length_mm, tilt_deg,
        )

    def _apply_counters(
        self, profile_start, profile_now, encoder_start, encoder_now,
        naive_length_mm, true_length_mm, tilt_deg,
    ):
        self._v_prof_start.setText(str(profile_start))
        self._v_prof_now.setText(str(profile_now))
        self._v_prof_end.setText("—")
        self._v_delta_prof.setText(str(profile_now - profile_start))

        self._v_enc_start.setText(str(encoder_start))
        self._v_enc_now.setText(str(encoder_now))
        self._v_enc_end.setText("—")
        self._v_delta_enc.setText(str(encoder_now - encoder_start))

        self._v_len_naive.setText(f"{naive_length_mm:.1f}" if naive_length_mm > 0 else "—")
        self._v_len_true.setText(f"{true_length_mm:.1f}" if true_length_mm > 0 else "—")

        self._v_tilt.setText(f"{tilt_deg:.2f}°")

    @Slot(int, int, int, int, int, float, float, float, float, bool)
    def on_scan_complete_extended(
        self,
        sheet_no: int,
        profile_start: int,
        profile_end: int,
        encoder_start: int,
        encoder_end: int,
        naive_length_mm: float,
        true_length_mm: float,
        tilt_deg: float,
        avg_thickness: float,
        passed: bool,
    ):
        # Flush any rows still queued for the sheet that just finished,
        # before resetting for the next one.
        self._on_table_flush_tick()

        self._v_prof_end.setText(str(profile_end))
        self._v_enc_end.setText(str(encoder_end))
        self._v_delta_prof.setText(str(profile_end - profile_start))
        self._v_delta_enc.setText(str(encoder_end - encoder_start))
        self._v_tilt.setText(f"{tilt_deg:+.2f}°")
        self._last_tilt_deg = tilt_deg

        self._append_length_row(
            sheet_no, profile_start, profile_end,
            encoder_start, encoder_end,
            naive_length_mm, true_length_mm, tilt_deg, passed,
        )

        self._append_thick_row(sheet_no, avg_thickness, passed)
        self._prof_table.setRowCount(0)
        self._sheet_profile_thicknesses.clear()
        self._run_count = 0
        self._run_mean = 0.0
        self._run_m2 = 0.0
        for lbl in (self._tv_avg, self._tv_std, self._tv_quality):
            lbl.setText("—")
            lbl.setStyleSheet("font-size: 15px; font-weight: bold; color: #111827; padding-top: 2px;")

        result_str = "PASS" if passed else "FAIL"
        self.status_label.setText(
            f"Sheet {sheet_no} complete — {result_str} | "
            f"True length {true_length_mm:.1f} mm | θ {tilt_deg:+.2f}°"
        )

    # ─────────────────────────────────────────────────────────────────────
    # Internal helpers
    # ─────────────────────────────────────────────────────────────────────

    def _append_length_row(
        self, sheet_no, profile_start, profile_end,
        encoder_start, encoder_end,
        naive_length_mm, true_length_mm, tilt_deg, passed,
    ):
        bg = _PASS_BG if passed else _FAIL_BG
        fg = _PASS_FG if passed else _FAIL_FG
        self._length_table.insertRow(0)
        vals = [
            str(sheet_no),
            str(profile_start), str(profile_end),
            str(profile_end - profile_start),
            str(encoder_start), str(encoder_end),
            str(encoder_end - encoder_start),
            f"{naive_length_mm:.1f}",
            f"{true_length_mm:.1f}",
            f"{tilt_deg:+.2f}",
            "PASS" if passed else "FAIL",
        ]
        for c, text in enumerate(vals):
            item = _cell(text)
            item.setBackground(bg)
            if c == len(vals) - 1:
                item.setForeground(fg)
                font = item.font(); font.setBold(True); item.setFont(font)
            self._length_table.setItem(0, c, item)
        self._length_table.scrollToTop()

    def _append_thick_row(self, sheet_no: int, avg_thickness: float, passed: bool):
        self._session_thickness.append(avg_thickness)
        n   = len(self._session_thickness)
        std = _st.stdev(self._session_thickness) if n >= 2 else 0.0

        bg = _PASS_BG if passed else _FAIL_BG
        fg = _PASS_FG if passed else _FAIL_FG
        ts = datetime.now().strftime("%H:%M:%S")

        self._thick_table.insertRow(0)
        vals = [
            str(sheet_no),
            ts,
            f"{avg_thickness:.4f}",
            f"{std:.4f}" if n >= 2 else "—",
            "PASS" if passed else "FAIL",
        ]
        for c, text in enumerate(vals):
            item = _cell(text)
            item.setBackground(bg)
            if c == 4:
                item.setForeground(fg)
                font = item.font(); font.setBold(True); item.setFont(font)
            self._thick_table.setItem(0, c, item)
        self._thick_table.scrollToTop()

    def _reset_live_tiles(self):
        for lbl in (
            self._v_prof_start, self._v_prof_now, self._v_prof_end, self._v_delta_prof,
            self._v_enc_start,  self._v_enc_now,  self._v_enc_end,  self._v_delta_enc,
            self._v_len_naive,  self._v_len_true, self._v_tilt,
        ):
            lbl.setText("—")

    def _refresh_profile_count(self):
        self.profile_count_label.setText(
            f"Profiles received this session: {self._profile_count}"
        )

    def _on_config_changed(self, name: str, value):
        if name in self._rows:
            self._rows[name].setText(str(value))
        elif name == "MM_PER_PROFILE":
            self._spin_mm_profile.blockSignals(True)
            self._spin_mm_profile.setValue(float(value))
            self._spin_mm_profile.blockSignals(False)
        elif name == "MM_PER_COUNT":
            self._spin_mm_count.blockSignals(True)
            self._spin_mm_count.setValue(float(value))
            self._spin_mm_count.blockSignals(False)