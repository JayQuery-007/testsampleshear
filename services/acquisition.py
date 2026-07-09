"""
services/acquisition.py — Hardware acquisition orchestration (QThread worker).

Refactored from metrology_worker.py:
  - All configuration comes from config/constants.py (no more hardcoded values)
  - Sensor imports from hardware.sensor (not SensorClass)
  - Metrology imports from metrology.engine, metrology.length
  - Cleaner error handling and status messages
"""

import sys
import os
import ctypes as ct
import time

from PySide6.QtCore import QThread, Signal

# ── Path setup: allow imports from project root ──────────────────────────────
_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
for _p in (_HERE, _ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

# ── Central configuration ────────────────────────────────────────────────────
from config.runtime_config import config_store

# Constant name -> LiveHardwareWorker attribute, kept in sync live via ConfigStore
# (so Processing-tab edits affect an in-progress acquisition without a restart).
_CONFIG_ATTR_MAP = {
    "SCANNER_FRAME_TIMEOUT_S": "_frame_timeout_s",
    "MAX_CONSECUTIVE_FAILURES": "_max_consecutive_failures",
    "LOOP_SLEEP_MS": "_loop_sleep_ms",
    "IDLE_TIMEOUT_S": "_idle_timeout_s",
    "MM_PER_PROFILE": "_mm_per_profile",
    "EDGE_EXCLUSION_PERCENT": "_edge_exclusion_percent",
}

# ── Hardware & Metrology ─────────────────────────────────────────────────────
import pyllt as llt
from hardware.sensor import LLTSensor
from metrology.engine import MetrologyEngine
from metrology.length import SheetTiltLengthTracker


class LiveHardwareWorker(QThread):
    """
    Acquires profiles from both sensors, calculates thickness & length.

    Signals
    -------
    metrics_updated(thickness, length, quality_pass, xt, zt, xb, zb, zt_display, sections, sheet_tilt_deg)
    scan_complete(avg_thickness, length, num_profiles)
    connection_status(str)
    raw_profiles_updated(xt, zt, xb, zb)
    """

    raw_profiles_updated = Signal(list, list, list, list)
    metrics_updated = Signal(float, float, bool, list, list, list, list, list, list, float)
    scan_complete = Signal(float, float, int)
    connection_status = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.keep_running = False

        # Metrology engines
        self.math_engine = MetrologyEngine()
        self.length_tracker = None

        # Config values, kept live via ConfigStore for the duration of this worker
        for const_name, attr_name in _CONFIG_ATTR_MAP.items():
            setattr(self, attr_name, config_store.get(const_name))
        config_store.changed.connect(self._on_config_changed)

        # Sensors
        self.top_sensor = LLTSensor()
        self.bot_sensor = LLTSensor()

        # Parameter file paths from config (read once — sensors connect on Start)
        self.sensor_top_ip = config_store.get("SENSOR_TOP_IP")
        self.sensor_bot_ip = config_store.get("SENSOR_BOT_IP")
        self.param_top_path = os.path.join(_ROOT, config_store.get("SENSOR_PARAM_TOP"))
        self.param_bot_path = os.path.join(_ROOT, config_store.get("SENSOR_PARAM_BOT"))

    def _on_config_changed(self, name, value):
        attr_name = _CONFIG_ATTR_MAP.get(name)
        if attr_name is not None:
            setattr(self, attr_name, value)

    def connect_sensors(self) -> bool:
        """Connect to both sensors and start streaming."""
        try:
            self.connection_status.emit("CONNECTING TO SENSORS…")

            for sensor, ip, param_path, label in [
                (self.top_sensor, self.sensor_top_ip, self.param_top_path, "TOP"),
                (self.bot_sensor, self.sensor_bot_ip, self.param_bot_path, "BOT"),
            ]:
                self.connection_status.emit(f"CONNECTING {label}: {ip}")

                # Connect
                import socket
                decimal_ip = int.from_bytes(socket.inet_aton(ip), byteorder="big")
                llt.set_device_interface(sensor.hLLT, decimal_ip, 0)
                ret = llt.connect(sensor.hLLT)
                if ret < 1:
                    raise ConnectionError(f"llt.connect failed for {label} at {ip}")

                # Load parameter file
                param_loaded = False
                if os.path.exists(param_path):
                    filename_b = param_path.encode("utf-8")
                    ret = llt.import_llt_config(sensor.hLLT, ct.c_char_p(filename_b), 1)
                    if ret < 1:
                        self.connection_status.emit(
                            f"WARNING: {label} .sc1 load returned {ret}"
                        )
                    else:
                        llt.disconnect(sensor.hLLT)
                        llt.connect(sensor.hLLT)
                        param_loaded = True
                        self.connection_status.emit(f"{label}: param file loaded OK")
                else:
                    self.connection_status.emit(
                        f"WARNING: {label} param file not found at {param_path}"
                    )

                # Setup profile structure
                res_array = (ct.c_uint * 4)()
                llt.get_resolutions(sensor.hLLT, res_array, 4)
                sensor.resolution = res_array[0]

                sensor.set_profile_structure()

                if not param_loaded:
                    sensor.set_default_settings()

                sensor.setup_callbacks()

            # Start streaming (with brief sync delay)
            self.connection_status.emit("SYNCHRONIZING SENSOR PHASES…")
            self.top_sensor.start_transfer()
            self.msleep(5)
            self.bot_sensor.start_transfer()

            self.connection_status.emit("SENSORS ONLINE")
            return True

        except Exception as exc:
            self.connection_status.emit(f"ERROR: {exc}")
            return False

    def run(self):
        """Main acquisition loop."""
        self.keep_running = True

        if not self.connect_sensors():
            return

        consecutive_failures = 0
        profile_count = 0
        t_last_material = None

        # Initialize tracker
        self.length_tracker = SheetTiltLengthTracker()

        # Track thickness values for averaging
        thickness_values = []
        length_mm_final = 0.0

        while self.keep_running:
            try:
                top_ok = self.top_sensor.event.wait(timeout=self._frame_timeout_s)
                bot_ok = self.bot_sensor.event.wait(timeout=self._frame_timeout_s)

                if not top_ok or not bot_ok:
                    raise TimeoutError(f"Frame timeout ({self._frame_timeout_s}s)")

                xt, zt, _ = next(self.top_sensor.data_gen())
                xb, zb, _ = next(self.bot_sensor.data_gen())

                # ── Check for idle timeout (sheet complete) ─────────────
                if len(xt) == 0 or len(xb) == 0:
                    if t_last_material and (time.time() - t_last_material) > self._idle_timeout_s:
                        self.connection_status.emit("✓ SCAN COMPLETE: Calculating average…")

                        avg_thickness_mm = self._calculate_average_thickness(thickness_values)

                        self.scan_complete.emit(
                            avg_thickness_mm, length_mm_final, len(thickness_values)
                        )

                        # Reset for next scan
                        self.connection_status.emit("Resetting for next sheet…")
                        self.length_tracker = SheetTiltLengthTracker()
                        profile_count = 0
                        t_last_material = None
                        thickness_values = []
                        length_mm_final = 0.0
                    continue

                # ── Material present ────────────────────────────────────
                t_last_material = time.time()
                consecutive_failures = 0
                profile_count += 1

                xt_l = xt.tolist()
                zt_l = zt.tolist()
                xb_l = xb.tolist()
                zb_l = zb.tolist()

                self.raw_profiles_updated.emit(xt_l, zt_l, xb_l, zb_l)

                # ── Thickness calculation ───────────────────────────────
                result = self.math_engine.process_point_clouds(xt_l, zt_l, xb_l, zb_l)

                status = result.get("status", "ERROR")
                if status in ("OK", "WARN"):
                    thickness = result["thickness"]
                    quality_pass = result["quality"] == "PASS"

                    thickness_values.append(thickness)

                    # ── Length calculation ──────────────────────────────
                    self.length_tracker.update(xt_l, profile_count)
                    length_result = self.length_tracker.finalize(
                        mm_per_profile=self._mm_per_profile
                    )

                    length_mm = 0.0
                    sheet_tilt_deg = 0.0
                    if length_result.status == "OK":
                        length_mm = length_result.true_length_mm
                        length_mm_final = length_mm
                        sheet_tilt_deg = length_result.theta_deg

                    # Emit metrics update
                    self.metrics_updated.emit(
                        thickness,
                        length_mm,
                        quality_pass,
                        result["xt"],
                        result["zt"],
                        result["xb"],
                        result["zb"],
                        result["zt_display"],
                        result["sections"],
                        sheet_tilt_deg,
                    )

            except Exception as exc:
                consecutive_failures += 1
                if consecutive_failures >= self._max_consecutive_failures:
                    self.connection_status.emit(
                        f"ERROR: {consecutive_failures} failures — {exc}"
                    )
                    self.keep_running = False
                    break

            self.msleep(self._loop_sleep_ms)

        # ── Safe shutdown ────────────────────────────────────────────────
        for sensor in (self.top_sensor, self.bot_sensor):
            try:
                sensor.stop_transfer()
                sensor.disconnect()
                sensor.delete_device()
            except Exception as exc:
                print(f"[acquisition] shutdown error: {exc}")

    def _calculate_average_thickness(self, thickness_values: list, edge_percent: float = None) -> float:
        """
        Average thickness excluding leading/trailing edge profiles.

        Parameters
        ----------
        thickness_values : list of float
        edge_percent : float, optional — defaults to config's EDGE_EXCLUSION_PERCENT
        """
        if edge_percent is None:
            edge_percent = self._edge_exclusion_percent

        if not thickness_values:
            return 0.0

        n = len(thickness_values)
        edge_count = max(1, int(n * edge_percent / 100))

        # Extract middle section
        middle_values = thickness_values[edge_count : n - edge_count]

        if not middle_values:
            middle_values = thickness_values

        avg_thickness = sum(middle_values) / len(middle_values)

        self.connection_status.emit(
            f"Thickness: {avg_thickness:.3f}mm (avg of {len(middle_values)} profiles, "
            f"excluded {edge_count} from each edge)"
        )

        return avg_thickness
