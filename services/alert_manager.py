"""
services/alert_manager.py  —  Central alert/alarm management for the metrology system.

Architecture
------------
AlertManager is a QObject (not a thread). It receives signals from existing
workers and emits alert_raised / alert_cleared signals that the GUI subscribes
to. No polling, no extra threads.

Alert sources wired up in main_window.py:
  1. EnvironmentWorker.env_updated      -> check_env(sensor_id, temp, humidity)
  2. EnvironmentWorker.env_error        -> check_env_error(sensor_id, msg)
  3. LiveHardwareWorker.metrics_updated -> check_metrics(thickness, length, ...)
  4. LiveHardwareWorker.connection_status -> check_hw_status(msg)

All thresholds live in constants.py under ALERT_* keys.  Engineers can adjust
them via ConfigStore (runtime_config) without restarting; AlertManager listens
to config_store.changed.

Alert severity levels
---------------------
  CRITICAL  : immediate production-stop risk (red)
  WARNING   : attention needed, production may continue (amber)
  INFO      : informational, no action required (blue)

Each alert has a unique string key.  Once raised it stays active until the
condition clears — no repeated re-raise spam.  Cleared alerts emit alert_cleared
so the GUI can remove them.
"""

from __future__ import annotations

import time
from enum import Enum
from dataclasses import dataclass, field
from typing import Dict, Optional

from PySide6.QtCore import QObject, Signal, Slot

from config.runtime_config import config_store


# ── Severity ─────────────────────────────────────────────────────────────────

class Severity(str, Enum):
    CRITICAL = "CRITICAL"
    WARNING  = "WARNING"
    INFO     = "INFO"


# ── Alert record ──────────────────────────────────────────────────────────────

@dataclass
class Alert:
    key:       str          # unique identifier, e.g. "ENV_1_TEMP_HIGH"
    severity:  Severity
    title:     str
    message:   str
    source:    str          # e.g. "ENV_1", "THICKNESS", "HARDWARE"
    timestamp: float = field(default_factory=time.time)
    active:    bool  = True


# ── Alert definitions (keys) ──────────────────────────────────────────────────
# These are the canonical key strings.  Keep them here so other modules can
# import and check membership without magic strings.

class AlertKey:
    # Environment
    ENV_TEMP_HIGH   = "{sid}_TEMP_HIGH"    # .format(sid=sensor_id)
    ENV_TEMP_LOW    = "{sid}_TEMP_LOW"
    ENV_HUM_HIGH    = "{sid}_HUM_HIGH"
    ENV_HUM_LOW     = "{sid}_HUM_LOW"
    ENV_SENSOR_ERR  = "{sid}_SENSOR_ERROR"

    # Thickness
    THICKNESS_HIGH  = "THICKNESS_HIGH"
    THICKNESS_LOW   = "THICKNESS_LOW"
    THICKNESS_WARN  = "THICKNESS_WARN"     # within warn band but outside nominal

    # Length
    LENGTH_HIGH     = "LENGTH_HIGH"
    LENGTH_LOW      = "LENGTH_LOW"

    # Hardware
    HW_DISCONNECTED = "HW_DISCONNECTED"
    HW_SENSOR_FAIL  = "HW_SENSOR_FAIL"

    # Chiller (future — raised externally via raise_alert())
    CHILLER_TEMP    = "CHILLER_TEMP_HIGH"
    CHILLER_FLOW    = "CHILLER_FLOW_LOW"


# ── Defaults for alert thresholds ────────────────────────────────────────────
# These are merged into ConfigStore on startup so the engineer page can expose
# sliders/fields for them without hardcoding anything here.

ALERT_THRESHOLD_DEFAULTS: Dict[str, float] = {
    # Environment
    "ALERT_TEMP_HIGH_CRITICAL": 40.0,   # °C
    "ALERT_TEMP_HIGH_WARNING":  35.0,
    "ALERT_TEMP_LOW_WARNING":   10.0,
    "ALERT_TEMP_LOW_CRITICAL":   5.0,
    "ALERT_HUM_HIGH_CRITICAL":  85.0,   # %RH
    "ALERT_HUM_HIGH_WARNING":   75.0,
    "ALERT_HUM_LOW_WARNING":    20.0,
    "ALERT_HUM_LOW_CRITICAL":   10.0,

    # Thickness (absolute deviation from target in mm)
    "ALERT_THICKNESS_WARN_MM":  0.050,  # outside ± warn band
    "ALERT_THICKNESS_CRIT_MM":  0.100,  # outside ± critical band

    # Length (absolute deviation from nominal in mm; 0 = disabled if target unknown)
    "ALERT_LENGTH_WARN_MM":     2.0,
    "ALERT_LENGTH_CRIT_MM":     5.0,
    "ALERT_LENGTH_TARGET_MM":   0.0,    # 0 means no length alert

    # Chiller (for future integration)
    "ALERT_CHILLER_TEMP_CRIT":  20.0,   # °C coolant temp
    "ALERT_CHILLER_FLOW_WARN":   5.0,   # L/min
}


class AlertManager(QObject):
    """
    Central alert bus.  Receives data from workers, evaluates thresholds,
    and emits signals consumed by AlertPanel and the topbar.

    Signals
    -------
    alert_raised(Alert)   : a new alert became active
    alert_cleared(str)    : alert with this key was cleared
    alert_count_changed(int, int, int) : (critical_count, warning_count, info_count)
    """

    alert_raised        = Signal(object)         # Alert instance
    alert_cleared       = Signal(str)            # alert key
    alert_count_changed = Signal(int, int, int)  # crit, warn, info

    def __init__(self, parent=None):
        super().__init__(parent)

        self._active: Dict[str, Alert] = {}      # key -> Alert

        # Seed ConfigStore with defaults so thresholds are accessible/editable
        for name, val in ALERT_THRESHOLD_DEFAULTS.items():
            if config_store.get(name) is None:
                config_store.set(name, val)

        config_store.changed.connect(self._on_config_changed)

    # ── Threshold helpers ─────────────────────────────────────────────────────

    def _t(self, name: str) -> float:
        v = config_store.get(name)
        return float(v) if v is not None else ALERT_THRESHOLD_DEFAULTS.get(name, 0.0)

    def _on_config_changed(self, name: str, value):
        """Re-evaluate conditions that depend on the changed threshold."""
        # Future: store last-seen values and re-evaluate immediately.
        # For now thresholds apply on next incoming reading.
        pass

    # ── Internal raise / clear ────────────────────────────────────────────────

    def _raise(self, key: str, severity: Severity, title: str,
               message: str, source: str):
        if key in self._active:
            return   # already active — no duplicate emit
        alert = Alert(key=key, severity=severity, title=title,
                      message=message, source=source)
        self._active[key] = alert
        self.alert_raised.emit(alert)
        self._emit_counts()

    def _clear(self, key: str):
        if key not in self._active:
            return
        del self._active[key]
        self.alert_cleared.emit(key)
        self._emit_counts()

    def _emit_counts(self):
        crit = sum(1 for a in self._active.values() if a.severity == Severity.CRITICAL)
        warn = sum(1 for a in self._active.values() if a.severity == Severity.WARNING)
        info = sum(1 for a in self._active.values() if a.severity == Severity.INFO)
        self.alert_count_changed.emit(crit, warn, info)

    # ── Public: force-raise / acknowledge (for future chiller, etc.) ──────────

    def raise_alert(self, key: str, severity: Severity,
                    title: str, message: str, source: str = "EXTERNAL"):
        """Raise an alert programmatically (e.g. from a chiller interface)."""
        self._raise(key, severity, title, message, source)

    def clear_alert(self, key: str):
        """Clear a specific alert by key."""
        self._clear(key)

    def acknowledge_all(self):
        """Silence all active alerts (clears them without source condition
        changing — they will re-raise on the next incoming reading if still
        out of range)."""
        for key in list(self._active.keys()):
            self.alert_cleared.emit(key)
        self._active.clear()
        self._emit_counts()

    @property
    def active_alerts(self) -> list[Alert]:
        return list(self._active.values())

    # ── Slot: environment reading ─────────────────────────────────────────────

    @Slot(str, float, float)
    def check_env(self, sensor_id: str, temp: float, humidity: float):
        self._eval_env_temp(sensor_id, temp)
        self._eval_env_hum(sensor_id, humidity)
        # Clear sensor-error alert if we got a clean reading
        self._clear(f"{sensor_id}_SENSOR_ERROR")

    @Slot(str, str)
    def check_env_error(self, sensor_id: str, msg: str):
        key = f"{sensor_id}_SENSOR_ERROR"
        self._raise(
            key, Severity.WARNING,
            f"Sensor {sensor_id} Offline",
            f"{sensor_id} stopped responding: {msg}",
            source=sensor_id,
        )

    def _eval_env_temp(self, sid: str, temp: float):
        hi_crit = self._t("ALERT_TEMP_HIGH_CRITICAL")
        hi_warn = self._t("ALERT_TEMP_HIGH_WARNING")
        lo_crit = self._t("ALERT_TEMP_LOW_CRITICAL")
        lo_warn = self._t("ALERT_TEMP_LOW_WARNING")

        hi_crit_key = f"{sid}_TEMP_HIGH_CRIT"
        hi_warn_key = f"{sid}_TEMP_HIGH_WARN"
        lo_crit_key = f"{sid}_TEMP_LOW_CRIT"
        lo_warn_key = f"{sid}_TEMP_LOW_WARN"

        if temp >= hi_crit:
            self._raise(hi_crit_key, Severity.CRITICAL,
                        f"High Temperature — {sid}",
                        f"{sid} temperature {temp:.1f} °C exceeds critical limit {hi_crit:.0f} °C.",
                        sid)
        else:
            self._clear(hi_crit_key)

        if hi_warn <= temp < hi_crit:
            self._raise(hi_warn_key, Severity.WARNING,
                        f"Elevated Temperature — {sid}",
                        f"{sid} temperature {temp:.1f} °C exceeds warning limit {hi_warn:.0f} °C.",
                        sid)
        else:
            self._clear(hi_warn_key)

        if temp <= lo_crit:
            self._raise(lo_crit_key, Severity.CRITICAL,
                        f"Low Temperature — {sid}",
                        f"{sid} temperature {temp:.1f} °C is below critical limit {lo_crit:.0f} °C.",
                        sid)
        else:
            self._clear(lo_crit_key)

        if lo_crit < temp <= lo_warn:
            self._raise(lo_warn_key, Severity.WARNING,
                        f"Low Temperature — {sid}",
                        f"{sid} temperature {temp:.1f} °C is below warning limit {lo_warn:.0f} °C.",
                        sid)
        else:
            self._clear(lo_warn_key)

    def _eval_env_hum(self, sid: str, hum: float):
        hi_crit = self._t("ALERT_HUM_HIGH_CRITICAL")
        hi_warn = self._t("ALERT_HUM_HIGH_WARNING")
        lo_crit = self._t("ALERT_HUM_LOW_CRITICAL")
        lo_warn = self._t("ALERT_HUM_LOW_WARNING")

        hi_crit_key = f"{sid}_HUM_HIGH_CRIT"
        hi_warn_key = f"{sid}_HUM_HIGH_WARN"
        lo_crit_key = f"{sid}_HUM_LOW_CRIT"
        lo_warn_key = f"{sid}_HUM_LOW_WARN"

        if hum >= hi_crit:
            self._raise(hi_crit_key, Severity.CRITICAL,
                        f"High Humidity — {sid}",
                        f"{sid} humidity {hum:.1f} %RH exceeds critical limit {hi_crit:.0f} %RH. Risk of condensation on optics.",
                        sid)
        else:
            self._clear(hi_crit_key)

        if hi_warn <= hum < hi_crit:
            self._raise(hi_warn_key, Severity.WARNING,
                        f"Elevated Humidity — {sid}",
                        f"{sid} humidity {hum:.1f} %RH exceeds warning limit {hi_warn:.0f} %RH.",
                        sid)
        else:
            self._clear(hi_warn_key)

        if hum <= lo_crit:
            self._raise(lo_crit_key, Severity.CRITICAL,
                        f"Low Humidity — {sid}",
                        f"{sid} humidity {hum:.1f} %RH is below critical limit {lo_crit:.0f} %RH. Static discharge risk.",
                        sid)
        else:
            self._clear(lo_crit_key)

        if lo_crit < hum <= lo_warn:
            self._raise(lo_warn_key, Severity.WARNING,
                        f"Low Humidity — {sid}",
                        f"{sid} humidity {hum:.1f} %RH is below warning limit {lo_warn:.0f} %RH.",
                        sid)
        else:
            self._clear(lo_warn_key)

    # ── Slot: metrology metrics ───────────────────────────────────────────────

    @Slot(float, float, bool, list, list, list, list, list, list, float)
    def check_metrics(self, thickness: float, length: float, quality_pass: bool,
                      xt, zt, xb, zb, zt_display, sections, sheet_tilt_deg: float):
        self._eval_thickness(thickness)
        self._eval_length(length)
        self._eval_tilt(sheet_tilt_deg)

    def _eval_thickness(self, thickness: float):
        target = float(config_store.get("TARGET_THICKNESS_MM") or 2.81)
        dev = abs(thickness - target)

        warn_band = self._t("ALERT_THICKNESS_WARN_MM")
        crit_band = self._t("ALERT_THICKNESS_CRIT_MM")

        direction = "ABOVE" if thickness > target else "BELOW"

        if dev >= crit_band:
            self._raise("THICKNESS_CRITICAL", Severity.CRITICAL,
                        f"Thickness Out of Limit ({direction})",
                        f"Measured {thickness:.4f} mm — deviation {dev*1000:.0f} µm from target {target:.3f} mm "
                        f"(critical band ±{crit_band*1000:.0f} µm).",
                        source="METROLOGY")
        else:
            self._clear("THICKNESS_CRITICAL")

        if warn_band <= dev < crit_band:
            self._raise("THICKNESS_WARNING", Severity.WARNING,
                        f"Thickness Near Limit ({direction})",
                        f"Measured {thickness:.4f} mm — deviation {dev*1000:.0f} µm from target {target:.3f} mm "
                        f"(warn band ±{warn_band*1000:.0f} µm).",
                        source="METROLOGY")
        else:
            self._clear("THICKNESS_WARNING")

    def _eval_length(self, length: float):
        target = self._t("ALERT_LENGTH_TARGET_MM")
        if target <= 0.0:
            return   # length alerting disabled until nominal is configured

        dev = abs(length - target)
        warn = self._t("ALERT_LENGTH_WARN_MM")
        crit = self._t("ALERT_LENGTH_CRIT_MM")
        direction = "LONG" if length > target else "SHORT"

        if dev >= crit:
            self._raise("LENGTH_CRITICAL", Severity.CRITICAL,
                        f"Sheet Length Out of Limit ({direction})",
                        f"Measured {length:.1f} mm — deviation {dev:.1f} mm from nominal {target:.1f} mm "
                        f"(critical band ±{crit:.1f} mm).",
                        source="LENGTH")
        else:
            self._clear("LENGTH_CRITICAL")

        if warn <= dev < crit:
            self._raise("LENGTH_WARNING", Severity.WARNING,
                        f"Sheet Length Near Limit ({direction})",
                        f"Measured {length:.1f} mm — deviation {dev:.1f} mm from nominal {target:.1f} mm "
                        f"(warn band ±{warn:.1f} mm).",
                        source="LENGTH")
        else:
            self._clear("LENGTH_WARNING")

    def _eval_tilt(self, tilt_deg: float):
        """Warn if sheet enters at a steep skew angle (measurement artefacts)."""
        TILT_WARN = 5.0   # deg
        TILT_CRIT = 10.0
        abs_tilt = abs(tilt_deg)

        if abs_tilt >= TILT_CRIT:
            self._raise("TILT_CRITICAL", Severity.CRITICAL,
                        "Excessive Sheet Tilt",
                        f"Sheet entry angle {tilt_deg:.1f}° exceeds {TILT_CRIT:.0f}°. "
                        "Thickness readings may be unreliable. Check conveyor alignment.",
                        source="METROLOGY")
        else:
            self._clear("TILT_CRITICAL")

        if TILT_WARN <= abs_tilt < TILT_CRIT:
            self._raise("TILT_WARNING", Severity.WARNING,
                        "Sheet Tilt Detected",
                        f"Sheet entry angle {tilt_deg:.1f}° exceeds {TILT_WARN:.0f}°. "
                        "Monitor alignment.",
                        source="METROLOGY")
        else:
            self._clear("TILT_WARNING")

    # ── Slot: hardware connection ─────────────────────────────────────────────

    @Slot(str)
    def check_hw_status(self, msg: str):
        if "ONLINE" in msg.upper():
            self._clear("HW_DISCONNECTED")
        elif "ERROR" in msg.upper() or "FAIL" in msg.upper() or "TIMEOUT" in msg.upper():
            self._raise("HW_DISCONNECTED", Severity.CRITICAL,
                        "Sensor Connection Lost",
                        f"Hardware reported: {msg}. Check sensor power and Ethernet.",
                        source="HARDWARE")