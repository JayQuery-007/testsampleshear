"""
services/session_logger.py — Structured session bundle writer + retention + history.

Given a `session_data` dict assembled by ReportsPage, writes a self-contained
session folder to `<LOGS_DIR>/session_<YYYYMMDD_HHMMSS>/`:

    summary.csv              # session-wide stats (pass/fail, avg thickness, tilt, duration)
    profiles.csv             # one row per profile (scalars only — grep-friendly)
    sections.csv             # per-profile per-section geometry (from engine.process_point_clouds)
    profiles/                # raw x/z point clouds, one CSV per profile
      profile_00001.csv
      ...
    config_snapshot.json     # every constant in config_store at time of export
    environment.csv          # temp/humidity samples over the session (if any)

save_advanced() honours a selection dict returned by AdvancedExportDialog to
produce a slimmer, cherry-picked bundle in a `session_custom_...` folder.

RETENTION
    On construction and after every save, sessions older than RETENTION_DAYS
    (default 90) are purged CCTV-style. Folder names are the source of truth
    for their age — no need to open them.

HISTORY BROWSING
    list_sessions(start_date, end_date, shift) returns lightweight metadata
    dicts (parsed from the folder name + summary.csv) for the history page
    to render as a "bank statement" style table.
"""

import csv
import json
import re
import shutil
from datetime import datetime, date, time, timedelta
from pathlib import Path


# ── Session folder name parsing ───────────────────────────────────────────────
# Matches session_20260107_143022 or session_custom_20260107_143022 (with
# optional trailing "_N" collision suffix appended by create_session_dir).
_SESSION_RE = re.compile(
    r"^(?P<prefix>session(?:_custom)?)_(?P<ts>\d{8}_\d{6})(?:_\d+)?$"
)


def parse_session_folder(name: str) -> datetime | None:
    """Return the datetime encoded in a session folder name, or None."""
    m = _SESSION_RE.match(name)
    if not m:
        return None
    try:
        return datetime.strptime(m.group("ts"), "%Y%m%d_%H%M%S")
    except ValueError:
        return None


def shift_for_time(t: time, shifts: list[tuple[str, time, time]]) -> str:
    """
    Return the shift label for a given time-of-day given a list of
    (label, start, end) tuples. Handles overnight wrap (start > end).
    Falls back to '—' if no shift matches.
    """
    for label, start, end in shifts:
        if start <= end:
            if start <= t < end:
                return label
        else:  # overnight wrap, e.g. 22:00 → 06:00
            if t >= start or t < end:
                return label
    return "—"


class SessionLogger:
    """Writes a structured session folder from accumulated profile data."""

    def __init__(self, logs_root: str, retention_days: int | None = None,
                 shifts: list[tuple[str, time, time]] | None = None):
        self.logs_root = Path(logs_root)
        self.retention_days = retention_days
        self.shifts = shifts or []
        try:
            self.logs_root.mkdir(parents=True, exist_ok=True)
        except Exception as exc:
            # Don't blow up on construction — surface at write time instead.
            print(f"[SessionLogger] Warning: could not create {self.logs_root}: {exc}")

        # Sweep on startup so stale folders don't accumulate if the app is
        # only ever launched and never saves anything.
        if self.retention_days:
            try:
                self.purge_older_than(self.retention_days)
            except Exception as exc:
                print(f"[SessionLogger] Purge on init failed: {exc}")

    # ── Session dir naming ──────────────────────────────────────────────
    def create_session_dir(self, prefix: str = "session") -> Path:
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        path = self.logs_root / f"{prefix}_{stamp}"
        # If the same-second dir already exists, append a counter
        n = 1
        base = path
        while path.exists():
            path = base.with_name(base.name + f"_{n}")
            n += 1
        path.mkdir(parents=True, exist_ok=True)
        return path

    # ── Standard export (everything) ────────────────────────────────────
    def save_standard(self, session_data: dict, dest: Path = None) -> Path:
        if dest is None:
            dest = self.create_session_dir("session")

        self._write_summary(session_data, dest / "summary.csv")
        self._write_profiles(session_data, dest / "profiles.csv")
        self._write_sections(session_data, dest / "sections.csv")
        self._write_raw_profiles(session_data, dest / "profiles")
        self._write_config_snapshot(session_data, dest / "config_snapshot.json")
        self._write_environment(session_data, dest / "environment.csv")

        # Opportunistic retention sweep after every save.
        if self.retention_days:
            try:
                self.purge_older_than(self.retention_days)
            except Exception as exc:
                print(f"[SessionLogger] Purge after save failed: {exc}")

        return dest

    # ── Advanced export (user-picked fields) ────────────────────────────
    def save_advanced(self, session_data: dict, selection: dict, dest: Path = None) -> Path:
        if dest is None:
            dest = self.create_session_dir("session_custom")

        # Constants
        const_keys = selection.get("constants", [])
        if const_keys:
            snap = session_data.get("config_snapshot", {})
            path = dest / "constants.csv"
            with open(path, "w", newline="", encoding="utf-8") as fh:
                w = csv.writer(fh)
                w.writerow(["name", "value"])
                for k in const_keys:
                    w.writerow([k, self._safe_value(snap.get(k))])

        # Per-profile fields
        profile_fields = selection.get("profile_fields", [])
        if profile_fields:
            path = dest / "profiles.csv"
            with open(path, "w", newline="", encoding="utf-8") as fh:
                w = csv.writer(fh)
                w.writerow(profile_fields)
                for rec in session_data["profiles"]:
                    w.writerow([self._safe_value(self._resolve_profile_field(rec, f))
                                for f in profile_fields])

        # Summary fields
        summary_fields = selection.get("summary_fields", [])
        if summary_fields:
            summary = self._compute_summary(session_data)
            path = dest / "summary.csv"
            with open(path, "w", newline="", encoding="utf-8") as fh:
                w = csv.writer(fh)
                w.writerow(["field", "value"])
                for f in summary_fields:
                    w.writerow([f, self._safe_value(summary.get(f))])

        # Bulky extras
        if selection.get("include_raw_arrays"):
            self._write_raw_profiles(session_data, dest / "profiles")
        if selection.get("include_sections"):
            self._write_sections(session_data, dest / "sections.csv")
        if selection.get("include_environment"):
            self._write_environment(session_data, dest / "environment.csv")
        if selection.get("include_config_json"):
            self._write_config_snapshot(session_data, dest / "config_snapshot.json")

        if self.retention_days:
            try:
                self.purge_older_than(self.retention_days)
            except Exception as exc:
                print(f"[SessionLogger] Purge after save failed: {exc}")

        return dest

    # ────────────────────────────────────────────────────────────────────
    # Retention (CCTV-style rotation)
    # ────────────────────────────────────────────────────────────────────

    def purge_older_than(self, days: int) -> list[Path]:
        """
        Delete every session_* folder whose encoded timestamp is older than
        `days` days ago. Returns the list of deleted paths.

        Only touches folders that match _SESSION_RE — anything else in
        logs_root (manual exports, notes, .csv siblings) is left alone.
        """
        if not self.logs_root.exists():
            return []

        cutoff = datetime.now() - timedelta(days=days)
        deleted: list[Path] = []

        for entry in self.logs_root.iterdir():
            if not entry.is_dir():
                continue
            ts = parse_session_folder(entry.name)
            if ts is None:
                continue
            if ts < cutoff:
                try:
                    shutil.rmtree(entry)
                    deleted.append(entry)
                except Exception as exc:
                    print(f"[SessionLogger] Could not delete {entry}: {exc}")

        if deleted:
            print(f"[SessionLogger] Retention: removed {len(deleted)} session(s) "
                  f"older than {days} days")
        return deleted

    # ────────────────────────────────────────────────────────────────────
    # History listing (for the bank-statement page)
    # ────────────────────────────────────────────────────────────────────

    def list_sessions(self,
                      start: date | None = None,
                      end: date | None = None,
                      shift: str | None = None) -> list[dict]:
        """
        Scan LOGS_DIR and return metadata for sessions matching the filters.

        Returned dicts (sorted newest-first):
            {
                "folder": Path,
                "name": str,
                "datetime": datetime,
                "date_str": "YYYY-MM-DD",
                "time_str": "HH:MM:SS",
                "shift": str,
                "duration_s": float,
                "n_profiles": int,
                "n_pass": int,
                "n_fail": int,
                "pass_rate_pct": float,
                "avg_thickness_mm": float,
                "final_length_mm": float,
                "has_summary": bool,
            }

        Sessions with no summary.csv (crashed / cleared mid-run) still show up
        with the numeric fields set to 0.0 and has_summary=False.
        """
        if not self.logs_root.exists():
            return []

        results: list[dict] = []
        for entry in self.logs_root.iterdir():
            if not entry.is_dir():
                continue
            ts = parse_session_folder(entry.name)
            if ts is None:
                continue

            # Date range filter
            if start and ts.date() < start:
                continue
            if end and ts.date() > end:
                continue

            # Shift filter
            session_shift = shift_for_time(ts.time(), self.shifts) if self.shifts else "—"
            if shift and shift != "All" and shift != session_shift:
                continue

            summary = self._read_summary_csv(entry / "summary.csv")

            results.append({
                "folder": entry,
                "name": entry.name,
                "datetime": ts,
                "date_str": ts.strftime("%Y-%m-%d"),
                "time_str": ts.strftime("%H:%M:%S"),
                "shift": session_shift,
                "duration_s": float(summary.get("duration_s", 0.0) or 0.0),
                "n_profiles": int(float(summary.get("n_profiles", 0) or 0)),
                "n_pass": int(float(summary.get("n_pass", 0) or 0)),
                "n_fail": int(float(summary.get("n_fail", 0) or 0)),
                "pass_rate_pct": float(summary.get("pass_rate_pct", 0.0) or 0.0),
                "avg_thickness_mm": float(
                    summary.get("avg_thickness_mm_selected",
                                summary.get("avg_thickness_mm_edge_excluded",  # older sessions, pre-Aug-2026
                                summary.get("avg_thickness_mm_all", 0.0))) or 0.0
                ),
                "final_length_mm": float(summary.get("final_true_length_mm", 0.0) or 0.0),
                "has_summary": bool(summary),
            })

        results.sort(key=lambda r: r["datetime"], reverse=True)
        return results

    @staticmethod
    def _read_summary_csv(path: Path) -> dict:
        """summary.csv is a 2-column field/value CSV — flatten to a dict."""
        if not path.exists():
            return {}
        out: dict = {}
        try:
            with open(path, "r", encoding="utf-8", newline="") as fh:
                r = csv.reader(fh)
                header = next(r, None)
                for row in r:
                    if len(row) >= 2:
                        out[row[0]] = row[1]
        except Exception as exc:
            print(f"[SessionLogger] Could not read {path}: {exc}")
        return out

    def read_full_summary(self, folder: Path) -> dict:
        """Public helper for the history page's detail panel."""
        return self._read_summary_csv(folder / "summary.csv")

    # ────────────────────────────────────────────────────────────────────
    # Writers
    # ────────────────────────────────────────────────────────────────────

    def _write_summary(self, session_data, path: Path):
        summary = self._compute_summary(session_data)
        with open(path, "w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh)
            w.writerow(["field", "value"])
            for k, v in summary.items():
                w.writerow([k, self._safe_value(v)])

    def _write_profiles(self, session_data, path: Path):
        # profile_count and encoder_count are populated straight from the
        # sensor timestamp bytes when the profile record carries them; empty
        # otherwise (safe for older session_data payloads and for anyone who
        # hasn't wired the counters through the metrics_updated slot yet).
        fields = [
            "profile_idx", "timestamp_iso", "y_mm", "thickness_mm",
            "quality_pass", "tilt_deg", "true_length_mm",
            "num_sections_valid", "num_xt_points", "num_xb_points",
            "profile_count", "encoder_count",
        ]
        with open(path, "w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh)
            w.writerow(fields)
            for rec in session_data["profiles"]:
                w.writerow([
                    rec["profile_idx"],
                    rec.get("timestamp_iso", ""),
                    rec.get("y_mm", 0.0),
                    rec.get("thickness", 0.0),
                    rec.get("quality_pass", False),
                    rec.get("tilt_deg", 0.0),
                    rec.get("length_mm", 0.0),
                    len(rec.get("sections", [])),
                    len(rec.get("xt", [])),
                    len(rec.get("xb", [])),
                    rec.get("profile_count", ""),
                    rec.get("encoder_count", ""),
                ])

    def _write_sections(self, session_data, path: Path):
        with open(path, "w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh)
            w.writerow([
                "profile_idx", "section_idx", "x_min", "x_max", "x_mid",
                "z_top", "z_bot", "vertical_gap", "theta_deg", "thickness",
                "perp_end_x", "perp_end_z",
            ])
            for rec in session_data["profiles"]:
                for s in rec.get("sections", []):
                    w.writerow([
                        rec["profile_idx"],
                        s.get("section_idx"),
                        s.get("x_min"), s.get("x_max"), s.get("x_mid"),
                        s.get("z_top"), s.get("z_bot"),
                        s.get("vertical_gap"), s.get("theta_deg"),
                        s.get("thickness"),
                        s.get("perp_end_x"), s.get("perp_end_z"),
                    ])

    def _write_raw_profiles(self, session_data, dest_dir: Path):
        """One CSV per profile with TOP + BOT point clouds (long-form)."""
        dest_dir.mkdir(parents=True, exist_ok=True)
        for rec in session_data["profiles"]:
            path = dest_dir / f"profile_{rec['profile_idx']:05d}.csv"
            xt = rec.get("xt", []) or []
            zt = rec.get("zt", []) or []
            ztd = rec.get("zt_display", []) or []
            xb = rec.get("xb", []) or []
            zb = rec.get("zb", []) or []
            with open(path, "w", newline="", encoding="utf-8") as fh:
                w = csv.writer(fh)
                w.writerow(["sensor", "point_idx", "x_mm", "z_mm", "z_display_mm"])
                for i in range(min(len(xt), len(zt))):
                    z_disp = ztd[i] if i < len(ztd) else ""
                    w.writerow(["TOP", i, xt[i], zt[i], z_disp])
                for i in range(min(len(xb), len(zb))):
                    w.writerow(["BOT", i, xb[i], zb[i], ""])

    def _write_config_snapshot(self, session_data, path: Path):
        snap = session_data.get("config_snapshot", {}) or {}
        safe = {k: self._safe_value(v) for k, v in snap.items()}
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(safe, fh, indent=2, sort_keys=True, default=str)

    def _write_environment(self, session_data, path: Path):
        env = session_data.get("environment", []) or []
        if not env:
            return
        with open(path, "w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh)
            w.writerow(["timestamp_iso", "temp_c", "humidity_pct"])
            for t, temp, hum in env:
                w.writerow([t, temp, hum])

    # ────────────────────────────────────────────────────────────────────
    # Session summary computation — mirrors the operator dashboard fields
    # ────────────────────────────────────────────────────────────────────

    def _compute_summary(self, session_data) -> dict:
        profiles = session_data.get("profiles", []) or []
        n = len(profiles)

        base = {
            "session_start_iso": session_data.get("session_start_iso", ""),
            "session_end_iso": session_data.get("session_end_iso", ""),
            "duration_s": session_data.get("duration_s", 0.0),
            "n_profiles": n,
        }
        if n == 0:
            return base

        thicknesses = [p.get("thickness", 0.0) for p in profiles]
        pass_count = sum(1 for p in profiles if p.get("quality_pass"))

        avg_all = sum(thicknesses) / n
        var = sum((t - avg_all) ** 2 for t in thicknesses) / n
        std = var ** 0.5

        tilts = [p.get("tilt_deg", 0.0) for p in profiles if p.get("tilt_deg", 0.0) != 0.0]
        mean_tilt = (sum(tilts) / len(tilts)) if tilts else 0.0

        # Final true length = most recent non-zero length reading
        last_length = 0.0
        for p in reversed(profiles):
            if p.get("length_mm", 0.0) > 0:
                last_length = p["length_mm"]
                break

        y_first = profiles[0].get("y_mm", 0.0)
        y_last = profiles[-1].get("y_mm", 0.0)

        # Operator-selected range (Aug 2026, replaces edge-exclusion):
        # mirrors gui/pages/operator_page.py's _on_region_changed — the
        # official/reported average is whatever range the operator dragged
        # the Length-vs-Thickness plot's selector to, in sheet-length (y_mm)
        # terms. Falls back to the full sheet (avg_all, full y_first-y_last
        # span) when no selection was recorded — e.g. older sessions or an
        # export taken before any manual range adjustment.
        selected_range = session_data.get("selected_range_mm")
        if selected_range:
            x_min, x_max = selected_range
            selected = [
                p.get("thickness", 0.0) for p in profiles
                if x_min <= p.get("y_mm", 0.0) <= x_max
            ]
            avg_selected = (sum(selected) / len(selected)) if selected else avg_all
            range_start_mm, range_end_mm = float(x_min), float(x_max)
        else:
            avg_selected = avg_all
            range_start_mm, range_end_mm = float(y_first), float(y_last)

        base.update({
            "n_pass": pass_count,
            "n_fail": n - pass_count,
            "pass_rate_pct": (pass_count / n * 100.0),
            "final_true_length_mm": last_length,
            "naive_length_span_mm": y_last - y_first,
            "avg_thickness_mm_all": avg_all,
            "avg_thickness_mm_selected": avg_selected,
            "avg_thickness_range_length_start_mm": range_start_mm,
            "avg_thickness_range_length_end_mm": range_end_mm,
            "thickness_std_mm": std,
            "thickness_min_mm": min(thicknesses),
            "thickness_max_mm": max(thicknesses),
            "mean_tilt_deg": mean_tilt,
        })
        return base

    # ────────────────────────────────────────────────────────────────────
    # Helpers
    # ────────────────────────────────────────────────────────────────────

    def _resolve_profile_field(self, rec: dict, field: str):
        """Handle computed per-profile fields the record doesn't hold directly."""
        if field == "num_sections_valid":
            return len(rec.get("sections", []))
        if field == "num_xt_points":
            return len(rec.get("xt", []))
        if field == "num_xb_points":
            return len(rec.get("xb", []))
        if field == "thickness_mm":
            return rec.get("thickness")
        if field == "true_length_mm":
            return rec.get("length_mm")
        return rec.get(field)

    @staticmethod
    def _safe_value(v):
        """Coerce to a CSV/JSON-friendly scalar. Lists/dicts get JSON-encoded."""
        if v is None:
            return ""
        if isinstance(v, bool):
            return int(v)  # 0/1 is friendlier for downstream analysis
        if isinstance(v, (list, tuple, dict)):
            return json.dumps(v, default=str)
        return v