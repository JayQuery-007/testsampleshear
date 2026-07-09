"""
services/sheet_store.py — Per-sheet record accumulation, counter, and CSV logging.

SheetStore is the single source of truth for the sheet counter and all
completed-sheet metrics.  It lives in services/ — no GUI logic here.

Lifecycle
---------
  1.  main_window instantiates SheetStore once and holds a reference.
  2.  LiveHardwareWorker.scan_complete(avg_thickness, length, num_profiles)
      is connected to SheetStore.on_scan_complete().
  3.  SheetStore builds a record, increments the counter, writes a CSV row
      to  logs/sheets/sheets_<YYYYMMDD>.csv  (one file per calendar day,
      auto-created), and emits  sheet_added(sheet_no, record).
  4.  GUI consumers (DashboardPage, MetricsPanel, TopBar) connect to
      sheet_added and sheet_cleared to stay up to date.
  5.  on_clear() resets the in-memory list but does NOT delete the CSV
      (factory audit trail stays intact).  The counter does NOT reset —
      it is session-persistent and resets only on app restart.

Record schema
-------------
  {
    "sheet_no":      int,        # 1-based, session-persistent
    "timestamp_iso": str,        # ISO-8601 local time
    "avg_thickness": float,      # mm
    "length_mm":     float,      # mm
    "num_profiles":  int,
    "pass":          bool,       # thickness within tolerance
    "tilt_deg":      float,      # populated by on_metrics_last if wired
  }
"""

import csv
import os
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QObject, Signal, Slot

from config.runtime_config import config_store


class SheetStore(QObject):
    """
    Accumulates completed-sheet records and broadcasts them to GUI consumers.

    Signals
    -------
    sheet_added(int, dict)
        Emitted after each scan_complete.  First arg is the 1-based sheet
        number; second is the full record dict.
    sheet_cleared()
        Emitted when on_clear() is called.  GUIs should empty their tables.
    sheet_count_changed(int)
        Convenience signal with the new total count (for TopBar / badges).
    """

    sheet_added        = Signal(int, dict)
    sheet_cleared      = Signal()
    sheet_count_changed = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)

        self._sheets: list[dict] = []   # all records this session (never cleared from disk)
        self._counter: int = 0          # increments only, never resets mid-session

        # Cache last tilt so on_scan_complete can include it
        self._last_tilt_deg: float = 0.0

        # Resolve log root once
        self._logs_root = Path(config_store.get("LOGS_DIR", r"C:\Users\dhake\Desktop\steelsheet\logs"))
        self._sheets_dir = self._logs_root / "sheets"
        try:
            self._sheets_dir.mkdir(parents=True, exist_ok=True)
        except Exception as exc:
            print(f"[SheetStore] Could not create sheets dir: {exc}")

    # ── Public API ────────────────────────────────────────────────────────

    @property
    def sheets(self) -> list[dict]:
        """Read-only snapshot of all records this session."""
        return list(self._sheets)

    @property
    def count(self) -> int:
        return self._counter

    @Slot(float, float, int)
    def on_scan_complete(self, avg_thickness: float, length: float, num_profiles: int):
        """
        Connected to LiveHardwareWorker.scan_complete.
        Builds a record, persists it, updates the counter, and broadcasts.
        """
        self._counter += 1
        target     = float(config_store.get("TARGET_THICKNESS_MM") or 0.0)
        tolerance  = float(config_store.get("THICKNESS_TOLERANCE_MM") or 0.05)
        passed     = (target == 0.0) or (abs(avg_thickness - target) <= tolerance)

        record: dict = {
            "sheet_no":      self._counter,
            "timestamp_iso": datetime.now().isoformat(timespec="seconds"),
            "avg_thickness": round(avg_thickness, 4),
            "length_mm":     round(length, 2),
            "num_profiles":  num_profiles,
            "pass":          passed,
            "tilt_deg":      round(self._last_tilt_deg, 3),
        }

        self._sheets.append(record)
        self._append_csv(record)

        self.sheet_added.emit(self._counter, record)
        self.sheet_count_changed.emit(self._counter)

    @Slot(float, float, bool, list, list, list, list, list, list, float)
    def on_metrics_updated(self, thickness, length, quality_pass,
                           xt, zt, xb, zb, zt_display, sections, sheet_tilt_deg):
        """
        Optionally wire to metrics_updated to capture live tilt before
        scan_complete fires.  Caches the latest tilt only.
        """
        self._last_tilt_deg = sheet_tilt_deg

    def on_clear(self):
        """
        Clear the in-memory list.  CSV on disk is kept for audit.
        Does NOT reset the counter — call on_reset_counter() for that.
        """
        self._sheets.clear()
        self.sheet_cleared.emit()
        self.sheet_count_changed.emit(self._counter)

    def on_reset_counter(self):
        """
        Hard reset — clears both the list and the counter.
        Only called on explicit operator action (not on Stop).
        """
        self._sheets.clear()
        self._counter = 0
        self.sheet_cleared.emit()
        self.sheet_count_changed.emit(0)

    # ── CSV persistence ───────────────────────────────────────────────────

    def _append_csv(self, record: dict):
        """Append one row to today's sheets CSV.  Creates file+header if needed."""
        today_str = datetime.now().strftime("%Y%m%d")
        csv_path  = self._sheets_dir / f"sheets_{today_str}.csv"

        _FIELDS = [
            "sheet_no", "timestamp_iso", "avg_thickness",
            "length_mm", "num_profiles", "pass", "tilt_deg",
        ]

        write_header = not csv_path.exists()
        try:
            with open(csv_path, "a", newline="", encoding="utf-8") as fh:
                w = csv.DictWriter(fh, fieldnames=_FIELDS, extrasaction="ignore")
                if write_header:
                    w.writeheader()
                w.writerow(record)
        except Exception as exc:
            print(f"[SheetStore] CSV write failed: {exc}")