"""
gui/pages/engineer/reports_page.py — Session logging, CSV exports & history browser.

Two tabs inside the Reports page:

  Tab 0 — "Current Session"
      Everything that was already here: live session summary, Standard /
      Advanced / Quick exports, defect log, auto-save on stop.

  Tab 1 — "History"
      Bank-statement-style browser over retained session_* folders.
      Filter by date range + shift (A/B/C), quick presets (Today / Last 7 /
      Last 30), aggregate footer stats, detail pane from summary.csv, and
      Open Folder / Open summary.csv buttons.

Retention (CCTV-style rotation):
      SessionLogger.purge_older_than(RETENTION_DAYS) is called on init and
      after every save. No database — folder names are the index.
"""

import csv
import os
import subprocess
from datetime import datetime, date, timedelta
from pathlib import Path

from PySide6.QtCore import Qt, QDate, Slot, QTimer
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QCheckBox,
    QFileDialog, QMessageBox, QGroupBox, QFormLayout, QDialog,
    QTabWidget, QSplitter, QTableWidget, QTableWidgetItem, QTextEdit,
    QHeaderView, QAbstractItemView, QDateEdit, QComboBox, QFrame,
    QSpinBox,
)

from config.runtime_config import config_store
from services.session_logger import SessionLogger
from gui.dialogs.advanced_export_dialog import AdvancedExportDialog


_DEFAULT_LOGS_DIR = r"C:\Users\dhake\Desktop\steelsheet\logs"

# Default shift definitions if not in constants yet.
_DEFAULT_SHIFTS = [
    ("A", "06:00", "14:00"),
    ("B", "14:00", "22:00"),
    ("C", "22:00", "06:00"),
]


def _parse_shift_defs():
    """
    Read SHIFT_DEFINITIONS from config_store and return as
    [(label, datetime.time, datetime.time), ...].
    Falls back to _DEFAULT_SHIFTS if the key is absent or malformed.
    """
    from datetime import time as dtime
    raw = config_store.get("SHIFT_DEFINITIONS", None)
    if not raw:
        raw = _DEFAULT_SHIFTS
    out = []
    for row in raw:
        try:
            label, start, end = row
            if isinstance(start, str):
                hh, mm = start.split(":")
                start = dtime(int(hh), int(mm))
            if isinstance(end, str):
                hh, mm = end.split(":")
                end = dtime(int(hh), int(mm))
            out.append((str(label), start, end))
        except Exception:
            continue
    return out


class ReportsPage(QWidget):
    # Session-summary refresh cadence — decoupled from acquisition rate so
    # a fast-arriving stream of profiles doesn't re-run the O(n) summary
    # scan (pass/fail counts over the whole session) on every single one.
    _SUMMARY_REFRESH_INTERVAL_MS = 200  # 5 Hz — plenty for a text label

    def __init__(self, defect_page=None, parent=None):
        super().__init__(parent)
        self._defect_page = defect_page

        # ── Live session state ────────────────────────────────────────────
        self._profiles: list[dict] = []
        self._env_samples: list[tuple] = []
        self._session_start_dt: datetime | None = None
        self._session_end_dt: datetime | None = None
        self._last_saved_dir: Path | None = None
        self._summary_dirty = False

        # ── Logger (retention sweep runs on construction) ─────────────────
        logs_root = config_store.get("LOGS_DIR", _DEFAULT_LOGS_DIR)
        retention_days = int(config_store.get("RETENTION_DAYS", 90))
        self._shifts = _parse_shift_defs()
        self._logger = SessionLogger(
            logs_root,
            retention_days=retention_days,
            shifts=self._shifts,
        )

        self._build_ui(logs_root, retention_days)

        # ── Summary refresh timer: decouples refresh from acquisition rate ──
        self._summary_timer = QTimer(self)
        self._summary_timer.setInterval(self._SUMMARY_REFRESH_INTERVAL_MS)
        self._summary_timer.timeout.connect(self._on_summary_tick)
        self._summary_timer.start()

    # ══════════════════════════════════════════════════════════════════════
    # UI BUILD
    # ══════════════════════════════════════════════════════════════════════

    def _build_ui(self, logs_root: str, retention_days: int):
        root = QVBoxLayout(self)
        root.setContentsMargins(6, 6, 6, 6)
        root.setSpacing(8)

        tabs = QTabWidget()
        tabs.addTab(self._build_current_session_tab(logs_root), "Current Session")
        tabs.addTab(self._build_history_tab(logs_root, retention_days), "History")

        root.addWidget(tabs)

    # ── Tab 0: Current Session ────────────────────────────────────────────

    def _build_current_session_tab(self, logs_root: str) -> QWidget:
        w = QWidget()
        layout = QVBoxLayout(w)
        layout.setContentsMargins(6, 8, 6, 6)
        layout.setSpacing(12)

        # Session summary
        summary_box = QGroupBox("Session Summary")
        summary_form = QFormLayout(summary_box)
        summary_form.setSpacing(8)

        self.summary_label = QLabel("No inspection data captured yet.")
        self.summary_label.setWordWrap(True)
        self.summary_label.setStyleSheet("font-size: 13px;")
        summary_form.addRow(self.summary_label)

        self.session_time_label = QLabel("—")
        summary_form.addRow("Session period:", self.session_time_label)

        self.env_status_label = QLabel("No environment samples this session.")
        self.env_status_label.setStyleSheet("color: #6e7681; font-size: 11px;")
        summary_form.addRow("Ambient log:", self.env_status_label)

        self.logs_dir_label = QLabel(str(logs_root))
        self.logs_dir_label.setStyleSheet("color: #6e7681; font-size: 11px;")
        self.logs_dir_label.setWordWrap(True)
        summary_form.addRow("Logs folder:", self.logs_dir_label)

        layout.addWidget(summary_box)

        # Structured exports
        exports_box = QGroupBox("Structured Session Export")
        exports_layout = QVBoxLayout(exports_box)
        main_row = QHBoxLayout()

        btn_standard = QPushButton("Standard Export  \u25b8  Full Session Bundle")
        btn_standard.setToolTip(
            "Writes a full session folder: summary.csv, profiles.csv, "
            "sections.csv, raw profile arrays, config_snapshot.json, environment.csv."
        )
        btn_standard.clicked.connect(self._export_standard)
        main_row.addWidget(btn_standard)

        btn_advanced = QPushButton("Advanced Export  \u25b8  Choose Fields...")
        btn_advanced.setToolTip(
            "Opens a checkbox tree of every constant and per-profile / summary "
            "field. Only ticked items end up in the export."
        )
        btn_advanced.clicked.connect(self._export_advanced)
        main_row.addWidget(btn_advanced)
        exports_layout.addLayout(main_row)
        layout.addWidget(exports_box)

        # Quick / legacy exports
        quick_box = QGroupBox("Quick Exports")
        quick_layout = QHBoxLayout(quick_box)

        btn_quick_profiles = QPushButton("Profile Log (single CSV)")
        btn_quick_profiles.clicked.connect(self._export_profiles_quick)
        quick_layout.addWidget(btn_quick_profiles)

        btn_export_defects = QPushButton("Defect Log")
        btn_export_defects.clicked.connect(self._export_defects)
        quick_layout.addWidget(btn_export_defects)

        btn_open_folder = QPushButton("Open Logs Folder")
        btn_open_folder.clicked.connect(self._open_logs_folder)
        quick_layout.addWidget(btn_open_folder)

        layout.addWidget(quick_box)

        # Session control
        session_box = QGroupBox("Session Control")
        session_layout = QVBoxLayout(session_box)

        self.chk_autosave = QCheckBox("Auto-save session bundle when inspection stops")
        self.chk_autosave.setChecked(True)
        session_layout.addWidget(self.chk_autosave)

        clear_row = QHBoxLayout()
        btn_clear = QPushButton("Clear Session Data")
        btn_clear.clicked.connect(self._clear_confirm)
        clear_row.addWidget(btn_clear)
        clear_row.addStretch(1)
        session_layout.addLayout(clear_row)

        layout.addWidget(session_box)
        layout.addStretch(1)
        return w

    # ── Tab 1: History ────────────────────────────────────────────────────

    _HIST_COLS = [
        ("Date",          110),
        ("Time",           90),
        ("Shift",          70),
        ("Duration",       95),
        ("Profiles",       80),
        ("Pass %",         75),
        ("Avg Thk (mm)",  105),
        ("Length (mm)",   100),
        ("Folder",        240),
    ]

    def _build_history_tab(self, logs_root: str, retention_days: int) -> QWidget:
        w = QWidget()
        root = QVBoxLayout(w)
        root.setContentsMargins(6, 8, 6, 6)
        root.setSpacing(10)

        # ── Retention control ─────────────────────────────────────────────
        ret_box = QGroupBox("Data Retention")
        ret_lay = QHBoxLayout(ret_box)
        ret_lay.setSpacing(10)

        ret_lay.addWidget(QLabel("Keep sessions for:"))

        self.hist_retention_spin = QSpinBox()
        self.hist_retention_spin.setMinimum(1)
        self.hist_retention_spin.setMaximum(365)
        self.hist_retention_spin.setValue(retention_days)
        self.hist_retention_spin.setSuffix(" days")
        self.hist_retention_spin.setFixedWidth(110)
        self.hist_retention_spin.setToolTip(
            "Sessions older than this are deleted automatically on app start "
            "and after every save. Changes take effect when you click Apply."
        )
        ret_lay.addWidget(self.hist_retention_spin)

        btn_apply_retention = QPushButton("Apply")
        btn_apply_retention.setFixedWidth(80)
        btn_apply_retention.setToolTip(
            "Save the new retention window, purge any sessions that are now "
            "too old, and refresh the table."
        )
        btn_apply_retention.clicked.connect(self._hist_apply_retention)
        ret_lay.addWidget(btn_apply_retention)

        ret_lay.addStretch(1)

        self.hist_retention_info = QLabel(
            "Archive: <b>{}</b>   |   Purge: older than <b>{} days</b> "
            "(runs on app start and after each save).".format(logs_root, retention_days)
        )
        self.hist_retention_info.setWordWrap(True)
        self.hist_retention_info.setStyleSheet("color: #6e7681; font-size: 11px;")
        ret_lay.addWidget(self.hist_retention_info, stretch=1)

        root.addWidget(ret_box)

        # ── Filter bar
        filter_box = QGroupBox("Filter")
        f_lay = QHBoxLayout(filter_box)
        f_lay.setSpacing(8)

        f_lay.addWidget(QLabel("From:"))
        self.hist_date_from = QDateEdit(calendarPopup=True)
        self.hist_date_from.setDisplayFormat("yyyy-MM-dd")
        default_from = date.today() - timedelta(days=max(0, retention_days - 1))
        self.hist_date_from.setDate(
            QDate(default_from.year, default_from.month, default_from.day)
        )
        f_lay.addWidget(self.hist_date_from)

        f_lay.addWidget(QLabel("To:"))
        self.hist_date_to = QDateEdit(calendarPopup=True)
        self.hist_date_to.setDisplayFormat("yyyy-MM-dd")
        today = date.today()
        self.hist_date_to.setDate(QDate(today.year, today.month, today.day))
        f_lay.addWidget(self.hist_date_to)

        f_lay.addWidget(QLabel("Shift:"))
        self.hist_shift_combo = QComboBox()
        self.hist_shift_combo.addItem("All")
        for label, _, _ in self._shifts:
            self.hist_shift_combo.addItem(label)
        f_lay.addWidget(self.hist_shift_combo)

        f_lay.addStretch(1)

        btn_today = QPushButton("Today")
        btn_today.clicked.connect(self._hist_filter_today)
        f_lay.addWidget(btn_today)

        btn_7 = QPushButton("Last 7 days")
        btn_7.clicked.connect(lambda: self._hist_filter_last_n(7))
        f_lay.addWidget(btn_7)

        btn_30 = QPushButton("Last 30 days")
        btn_30.clicked.connect(lambda: self._hist_filter_last_n(30))
        f_lay.addWidget(btn_30)

        btn_refresh = QPushButton("Refresh")
        btn_refresh.clicked.connect(self._hist_refresh)
        f_lay.addWidget(btn_refresh)

        root.addWidget(filter_box)

        # Table + detail pane
        splitter = QSplitter(Qt.Orientation.Vertical)

        self.hist_table = QTableWidget(0, len(self._HIST_COLS))
        self.hist_table.setHorizontalHeaderLabels([c[0] for c in self._HIST_COLS])
        for i, (_, cw) in enumerate(self._HIST_COLS):
            self.hist_table.setColumnWidth(i, cw)
        self.hist_table.horizontalHeader().setStretchLastSection(True)
        self.hist_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.hist_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.hist_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.hist_table.setAlternatingRowColors(True)
        self.hist_table.verticalHeader().setVisible(False)
        self.hist_table.itemSelectionChanged.connect(self._hist_on_selection_changed)
        self.hist_table.doubleClicked.connect(self._hist_open_folder)
        splitter.addWidget(self.hist_table)

        # Detail pane
        detail_box = QGroupBox("Session Details")
        detail_lay = QVBoxLayout(detail_box)

        self.hist_detail_title = QLabel("Select a session above to view its summary.")
        self.hist_detail_title.setStyleSheet(
            "font-size: 13px; font-weight: bold; padding: 2px 0;"
        )
        detail_lay.addWidget(self.hist_detail_title)

        self.hist_detail_text = QTextEdit()
        self.hist_detail_text.setReadOnly(True)
        self.hist_detail_text.setStyleSheet(
            "font-family: Consolas, monospace; font-size: 11px;"
        )
        detail_lay.addWidget(self.hist_detail_text)

        action_row = QHBoxLayout()
        self.hist_btn_open_folder = QPushButton("Open Folder")
        self.hist_btn_open_folder.clicked.connect(self._hist_open_folder)
        self.hist_btn_open_folder.setEnabled(False)
        action_row.addWidget(self.hist_btn_open_folder)

        self.hist_btn_open_summary = QPushButton("Open summary.csv")
        self.hist_btn_open_summary.clicked.connect(self._hist_open_summary)
        self.hist_btn_open_summary.setEnabled(False)
        action_row.addWidget(self.hist_btn_open_summary)

        action_row.addStretch(1)
        detail_lay.addLayout(action_row)

        splitter.addWidget(detail_box)
        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 2)
        root.addWidget(splitter, stretch=1)

        # Footer stats
        self.hist_stats_label = QLabel("0 session(s) shown.")
        self.hist_stats_label.setStyleSheet(
            "color: #6e7681; font-size: 11px; padding: 2px 0;"
        )
        root.addWidget(self.hist_stats_label)

        self._hist_sessions: list[dict] = []

        # Initial load happens the first time the tab is shown — avoids a
        # slow FS scan on every launch. Trigger immediately too so data is
        # ready if the user lands on History first.
        self._hist_refresh()

        return w

    # ══════════════════════════════════════════════════════════════════════
    # HISTORY TAB — logic
    # ══════════════════════════════════════════════════════════════════════

    def _hist_filter_today(self):
        today = date.today()
        qd = QDate(today.year, today.month, today.day)
        self.hist_date_from.setDate(qd)
        self.hist_date_to.setDate(qd)
        self._hist_refresh()

    def _hist_filter_last_n(self, n: int):
        today = date.today()
        start = today - timedelta(days=n - 1)
        self.hist_date_from.setDate(QDate(start.year, start.month, start.day))
        self.hist_date_to.setDate(QDate(today.year, today.month, today.day))
        self._hist_refresh()

    @Slot()
    def _hist_apply_retention(self):
        """Save new retention value, purge immediately, refresh table."""
        days = self.hist_retention_spin.value()

        # Persist to config so it survives until constants.py is next written
        config_store.set("RETENTION_DAYS", days)

        # Re-init the logger with the new window so the purge runs now
        logs_root = config_store.get("LOGS_DIR", _DEFAULT_LOGS_DIR)
        self._logger = SessionLogger(
            logs_root,
            retention_days=days,
            shifts=self._shifts,
        )

        # Update the info label
        self.hist_retention_info.setText(
            "Archive: <b>{}</b>   |   Purge: older than <b>{} days</b> "
            "(runs on app start and after each save).".format(logs_root, days)
        )

        # Widen the date-from picker so it matches the new window
        default_from = date.today() - timedelta(days=max(0, days - 1))
        self.hist_date_from.setDate(
            QDate(default_from.year, default_from.month, default_from.day)
        )

        self._hist_refresh()

        QMessageBox.information(
            self, "Retention Updated",
            "Retention set to {} days.\n"
            "Sessions older than that have been deleted.".format(days)
        )

    @Slot()
    def _hist_refresh(self):
        qf = self.hist_date_from.date()
        qt = self.hist_date_to.date()
        d_from = date(qf.year(), qf.month(), qf.day())
        d_to = date(qt.year(), qt.month(), qt.day())
        if d_from > d_to:
            d_from, d_to = d_to, d_from

        shift = self.hist_shift_combo.currentText()

        self._hist_sessions = self._logger.list_sessions(
            start=d_from, end=d_to, shift=shift,
        )
        self._hist_populate_table(self._hist_sessions)

    def _hist_populate_table(self, rows: list[dict]):
        self.hist_table.setRowCount(len(rows))

        total_profiles = 0
        total_pass = 0
        for r, s in enumerate(rows):
            total_profiles += s["n_profiles"]
            total_pass += s["n_pass"]

            dur_str   = self._fmt_duration(s["duration_s"])
            pass_str  = f"{s['pass_rate_pct']:.1f}" if s["n_profiles"] else "—"
            avg_str   = f"{s['avg_thickness_mm']:.3f}" if s["n_profiles"] else "—"
            len_str   = f"{s['final_length_mm']:.1f}" if s["final_length_mm"] else "—"

            values = [
                s["date_str"],
                s["time_str"],
                s["shift"],
                dur_str,
                str(s["n_profiles"]) if s["n_profiles"] else "—",
                pass_str,
                avg_str,
                len_str,
                s["name"],
            ]
            for c, val in enumerate(values):
                item = QTableWidgetItem(val)
                if c in (3, 4, 5, 6, 7):
                    item.setTextAlignment(
                        Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
                    )
                if c == 0 and not s["has_summary"]:
                    item.setForeground(Qt.GlobalColor.gray)
                self.hist_table.setItem(r, c, item)

        agg_pass = (total_pass / total_profiles * 100.0) if total_profiles else 0.0
        self.hist_stats_label.setText(
            f"{len(rows)} session(s)  |  {total_profiles} profile(s)  |  "
            f"aggregate pass rate: {agg_pass:.1f}%"
        )

        self.hist_detail_title.setText("Select a session above to view its summary.")
        self.hist_detail_text.clear()
        self.hist_btn_open_folder.setEnabled(False)
        self.hist_btn_open_summary.setEnabled(False)

    def _hist_selected(self) -> dict | None:
        r = self.hist_table.currentRow()
        if r < 0 or r >= len(self._hist_sessions):
            return None
        return self._hist_sessions[r]

    @Slot()
    def _hist_on_selection_changed(self):
        s = self._hist_selected()
        if not s:
            self.hist_btn_open_folder.setEnabled(False)
            self.hist_btn_open_summary.setEnabled(False)
            return

        self.hist_btn_open_folder.setEnabled(True)
        summary_path = s["folder"] / "summary.csv"
        self.hist_btn_open_summary.setEnabled(summary_path.exists())

        self.hist_detail_title.setText(
            "{}  {}   |   Shift {}   |   {}".format(
                s["date_str"], s["time_str"], s["shift"], s["name"]
            )
        )

        summary = self._logger.read_full_summary(s["folder"])
        if not summary:
            self.hist_detail_text.setPlainText(
                "No summary.csv found — session may have been cleared before saving."
            )
            return

        keylen = max(len(k) for k in summary.keys())
        lines = ["{} {}".format(k.ljust(keylen), v) for k, v in summary.items()]
        self.hist_detail_text.setPlainText("\n".join(lines))

    @Slot()
    def _hist_open_folder(self):
        s = self._hist_selected()
        if s:
            self._open_path(s["folder"])

    @Slot()
    def _hist_open_summary(self):
        s = self._hist_selected()
        if not s:
            return
        path = s["folder"] / "summary.csv"
        if not path.exists():
            QMessageBox.information(self, "History", "No summary.csv in this session.")
            return
        self._open_path(path)

    # ══════════════════════════════════════════════════════════════════════
    # DATA ACCUMULATION (called by EngineerPage)
    # ══════════════════════════════════════════════════════════════════════

    @Slot(float, float, bool, list, list, list, list, list, list, float)
    def on_metrics_updated(self, thickness, length, quality_pass,
                            xt, zt, xb, zb, zt_display, sections, sheet_tilt_deg):
        if self._session_start_dt is None:
            self._session_start_dt = datetime.now()

        idx = len(self._profiles)
        mm_per_profile = config_store.get("MM_PER_PROFILE", 1.0)
        rec = {
            "profile_idx": idx,
            "timestamp_iso": datetime.now().isoformat(timespec="milliseconds"),
            "y_mm": idx * mm_per_profile,
            "thickness": thickness,
            "quality_pass": bool(quality_pass),
            "tilt_deg": sheet_tilt_deg,
            "length_mm": length,
            "xt": xt,
            "zt": zt,
            "xb": xb,
            "zb": zb,
            "zt_display": zt_display,
            "sections": sections,
        }
        self._profiles.append(rec)
        self._summary_dirty = True

    def _on_summary_tick(self):
        if not self._summary_dirty:
            return
        self._summary_dirty = False
        self._refresh_summary()

    @Slot(float, float)
    def on_env_updated(self, temp_c, humidity_pct):
        self._env_samples.append(
            (datetime.now().isoformat(timespec="seconds"), temp_c, humidity_pct)
        )
        self.env_status_label.setText(
            "{} sample(s) — latest: {:.1f} C  /  {:.1f} %RH".format(
                len(self._env_samples), temp_c, humidity_pct
            )
        )

    def _refresh_summary(self):
        n = len(self._profiles)
        n_pass = sum(1 for p in self._profiles if p["quality_pass"])
        n_fail = n - n_pass

        if n == 0:
            self.summary_label.setText("No inspection data captured yet.")
        else:
            last_thick = self._profiles[-1]["thickness"]
            last_len = self._profiles[-1].get("length_mm", 0.0)
            base = (
                "{} profile(s)  |  {} PASS / {} FAIL  |  "
                "latest: {:.3f} mm".format(n, n_pass, n_fail, last_thick)
            )
            if last_len and last_len > 0:
                base += "  |  length: {:.1f} mm".format(last_len)
            self.summary_label.setText(base)

        if self._session_start_dt:
            start_txt = self._session_start_dt.strftime("%H:%M:%S")
            if self._session_end_dt:
                end_txt = self._session_end_dt.strftime("%H:%M:%S")
                dur = (self._session_end_dt - self._session_start_dt).total_seconds()
                self.session_time_label.setText(
                    "{} -> {}  ({:.0f} s)".format(start_txt, end_txt, dur)
                )
            else:
                self.session_time_label.setText("{} -> ongoing".format(start_txt))

    # ══════════════════════════════════════════════════════════════════════
    # SESSION LIFECYCLE (called by EngineerPage)
    # ══════════════════════════════════════════════════════════════════════

    @Slot()
    def reset(self):
        """Called on inspection START — begin a fresh session."""
        self._profiles.clear()
        self._env_samples.clear()
        self._session_start_dt = datetime.now()
        self._session_end_dt = None
        self._summary_dirty = False
        self._refresh_summary()
        self.env_status_label.setText("No environment samples this session.")

    def on_session_stopped(self):
        """Called on inspection STOP — mark end, auto-save if enabled."""
        self._session_end_dt = datetime.now()
        self._refresh_summary()

        if self.chk_autosave.isChecked() and self._profiles:
            try:
                dest = self._logger.save_standard(self._build_session_data())
                self._last_saved_dir = dest
                self.summary_label.setText(
                    self.summary_label.text()
                    + "   [auto-saved: {}]".format(dest.name)
                )
                # Refresh history so the new session appears immediately
                self._hist_refresh()
            except Exception as exc:
                QMessageBox.warning(self, "Auto-save failed", str(exc))

    # ══════════════════════════════════════════════════════════════════════
    # EXPORT HANDLERS
    # ══════════════════════════════════════════════════════════════════════

    def _build_session_data(self) -> dict:
        end = self._session_end_dt or datetime.now()
        duration = 0.0
        if self._session_start_dt:
            duration = (end - self._session_start_dt).total_seconds()
        return {
            "profiles": self._profiles,
            "environment": self._env_samples,
            "config_snapshot": config_store.get_all(),
            "session_start_iso": (
                self._session_start_dt.isoformat(timespec="seconds")
                if self._session_start_dt else ""
            ),
            "session_end_iso": end.isoformat(timespec="seconds"),
            "duration_s": duration,
            "edge_exclusion_percent": config_store.get("EDGE_EXCLUSION_PERCENT", 10),
        }

    def _export_standard(self):
        if not self._profiles:
            QMessageBox.information(self, "Standard Export",
                                     "No profile data to export yet.")
            return
        try:
            dest = self._logger.save_standard(self._build_session_data())
        except Exception as exc:
            QMessageBox.critical(self, "Standard Export failed", str(exc))
            return
        self._last_saved_dir = dest
        self._hist_refresh()
        QMessageBox.information(
            self, "Standard Export",
            "Session bundle written to:\n\n{}\n\n"
            "Contents: summary.csv, profiles.csv, sections.csv, "
            "profiles/*.csv, config_snapshot.json{}".format(
                dest, ", environment.csv" if self._env_samples else ""
            )
        )

    def _export_advanced(self):
        if not self._profiles:
            QMessageBox.information(self, "Advanced Export",
                                     "No profile data to export yet.")
            return
        dlg = AdvancedExportDialog(self)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        selection = dlg.selection()
        if not any([selection["constants"], selection["profile_fields"],
                    selection["summary_fields"],
                    selection["include_raw_arrays"], selection["include_sections"],
                    selection["include_environment"], selection["include_config_json"]]):
            QMessageBox.information(self, "Advanced Export",
                                     "Nothing was selected — export cancelled.")
            return
        try:
            dest = self._logger.save_advanced(self._build_session_data(), selection)
        except Exception as exc:
            QMessageBox.critical(self, "Advanced Export failed", str(exc))
            return
        self._last_saved_dir = dest
        self._hist_refresh()
        QMessageBox.information(self, "Advanced Export",
                                 "Custom bundle written to:\n\n{}".format(dest))

    def _export_profiles_quick(self):
        if not self._profiles:
            QMessageBox.information(self, "Profile Log", "No data yet.")
            return
        default_name = "profile_log_{}.csv".format(
            datetime.now().strftime("%Y%m%d_%H%M%S")
        )
        default_path = os.path.join(str(self._logger.logs_root), default_name)
        path, _ = QFileDialog.getSaveFileName(
            self, "Save Profile Log", default_path, "CSV Files (*.csv)"
        )
        if not path:
            return
        with open(path, "w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh)
            w.writerow([
                "profile_idx", "timestamp_iso", "y_mm", "thickness_mm",
                "quality_pass", "tilt_deg", "true_length_mm", "num_sections_valid",
            ])
            for p in self._profiles:
                w.writerow([
                    p["profile_idx"], p["timestamp_iso"], p["y_mm"],
                    p["thickness"], int(p["quality_pass"]),
                    p["tilt_deg"], p.get("length_mm", 0.0),
                    len(p.get("sections", [])),
                ])
        QMessageBox.information(self, "Profile Log",
                                 "Wrote {} rows to:\n{}".format(len(self._profiles), path))

    def _export_defects(self):
        rows = self._defect_page.defect_rows() if self._defect_page else []
        if not rows:
            QMessageBox.information(self, "Defect Log", "No defects recorded yet.")
            return
        default_name = "defect_log_{}.csv".format(
            datetime.now().strftime("%Y%m%d_%H%M%S")
        )
        default_path = os.path.join(str(self._logger.logs_root), default_name)
        path, _ = QFileDialog.getSaveFileName(
            self, "Save Defect Log", default_path, "CSV Files (*.csv)"
        )
        if not path:
            return
        with open(path, "w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(
                fh,
                fieldnames=["profile_idx", "length_mm", "thickness_mm",
                            "deviation_mm", "reason"],
            )
            w.writeheader()
            w.writerows(rows)
        QMessageBox.information(self, "Defect Log",
                                 "Wrote {} rows to:\n{}".format(len(rows), path))

    def _open_logs_folder(self):
        path = (
            str(self._last_saved_dir)
            if self._last_saved_dir
            else str(self._logger.logs_root)
        )
        if not os.path.exists(path):
            try:
                os.makedirs(path, exist_ok=True)
            except Exception as exc:
                QMessageBox.warning(self, "Open folder", str(exc))
                return
        self._open_path(Path(path))

    def _clear_confirm(self):
        if not self._profiles:
            self.reset()
            return
        reply = QMessageBox.question(
            self, "Clear Session Data",
            "Discard all {} captured profile(s) from this session?".format(
                len(self._profiles)
            )
        )
        if reply == QMessageBox.StandardButton.Yes:
            self.reset()

    # ══════════════════════════════════════════════════════════════════════
    # HELPERS
    # ══════════════════════════════════════════════════════════════════════

    @staticmethod
    def _open_path(path: Path):
        try:
            if os.name == "nt":
                os.startfile(str(path))  # type: ignore[attr-defined]
            elif os.uname().sysname == "Darwin":
                subprocess.Popen(["open", str(path)])
            else:
                subprocess.Popen(["xdg-open", str(path)])
        except Exception as exc:
            QMessageBox.warning(None, "Open path",
                                 "Could not open {}:\n{}".format(path, exc))

    @staticmethod
    def _fmt_duration(seconds: float) -> str:
        if not seconds or seconds <= 0:
            return "—"
        s = int(seconds)
        h, rem = divmod(s, 3600)
        m, s = divmod(rem, 60)
        if h:
            return "{}h {:02d}m {:02d}s".format(h, m, s)
        if m:
            return "{}m {:02d}s".format(m, s)
        return "{}s".format(s)