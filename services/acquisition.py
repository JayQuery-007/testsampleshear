"""
services/acquisition.py — Hardware acquisition orchestration (QThread worker).

This is a straight port of the previously-working metrology_worker.py.
Key point: does NOT use sensor.connect_to_ip() or sensor.load_param_file()
(both trigger the buggy get_sensor_details() which crashes). Instead it does
raw llt calls inline and always sets sensor.resolution from the ctypes array
(which yields plain Python ints), matching the flow that shipped and worked.

Only additions vs old code:
  - config_store for IPs / param paths / timing constants
  - 4-tuple unpack from data_gen() (x, z, profile_count, encoder_count)
  - Encoder-based length tracking added alongside existing profile-count method
  - SlipWriter streams per-frame counters for offline slippage analysis.
"""

import sys
import os
import socket
import ctypes as ct
import time
import traceback
import csv
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QThread, Signal

# ── Path setup ───────────────────────────────────────────────────────────────
_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
for _p in (_HERE, _ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

# ── Central configuration ────────────────────────────────────────────────────
from config.runtime_config import config_store

_CONFIG_ATTR_MAP = {
    "SCANNER_FRAME_TIMEOUT_S":   "_frame_timeout_s",
    "MAX_CONSECUTIVE_FAILURES":  "_max_consecutive_failures",
    "LOOP_SLEEP_MS":             "_loop_sleep_ms",
    "IDLE_TIMEOUT_S":            "_idle_timeout_s",
    "MM_PER_PROFILE":            "_mm_per_profile",
    "MM_PER_COUNT":              "_mm_per_count",  # Corrected to match your constants.py
    "EDGE_EXCLUSION_PERCENT":    "_edge_exclusion_percent",
}

# ── Hardware & Metrology ─────────────────────────────────────────────────────
import pyllt as llt
from hardware.sensor import LLTSensor
from metrology.engine import MetrologyEngine
from metrology.length import SheetTiltLengthTracker


# ─────────────────────────────────────────────────────────────────────────────
# Slip CSV writer
# ─────────────────────────────────────────────────────────────────────────────
class SlipWriter:
    """
    Streams per-frame profile/encoder counters to a CSV file inside LOGS_DIR.
    """
    HEADER = [
        "sheet_idx", "frame_idx",
        "profile_count", "encoder_count",
        "delta_profile", "delta_encoder",
        "timestamp_iso",
    ]

    def __init__(self, logs_dir: Path):
        self.logs_dir = Path(logs_dir)
        self.logs_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        self.path = self.logs_dir / f"slip_{stamp}.csv"
        self._fh = None
        self._writer = None

    def _ensure_open(self):
        if self._fh is None:
            self._fh = open(self.path, "w", newline="", encoding="utf-8")
            self._writer = csv.writer(self._fh)
            self._writer.writerow(self.HEADER)

    def write(self, sheet_idx: int, frame_idx: int,
              profile_count: int, encoder_count: int,
              delta_profile: int, delta_encoder: int):
        try:
            self._ensure_open()
            self._writer.writerow([
                sheet_idx, frame_idx,
                profile_count, encoder_count,
                delta_profile, delta_encoder,
                datetime.now().isoformat(timespec="milliseconds"),
            ])
            self._fh.flush()
        except Exception as exc:
            print(f"[SlipWriter] write failed: {exc}")

    def close(self):
        if self._fh is not None:
            try:
                self._fh.close()
            except Exception:
                pass
            self._fh = None
            self._writer = None


# ─────────────────────────────────────────────────────────────────────────────
# LiveHardwareWorker
# ─────────────────────────────────────────────────────────────────────────────
class LiveHardwareWorker(QThread):
    """Acquires profiles from both sensors, calculates thickness & length."""

    raw_profiles_updated = Signal(list, list, list, list)
    metrics_updated      = Signal(float, float, bool, list, list, list, list, list, list, float)
    scan_complete        = Signal(float, float, int)  # Reverted to 3 arguments
    connection_status    = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.keep_running = False
        self.math_engine = MetrologyEngine()
        self.length_tracker = None

        # Config live-updated via ConfigStore
        for const_name, attr_name in _CONFIG_ATTR_MAP.items():
            setattr(self, attr_name, config_store.get(const_name))
        config_store.changed.connect(self._on_config_changed)

        # Sensors
        self.top_sensor = LLTSensor()
        self.bot_sensor = LLTSensor()

        # IPs and .sc1 paths from config (read once at Start)
        self.TOP_IP = config_store.get("SENSOR_TOP_IP")
        self.BOT_IP = config_store.get("SENSOR_BOT_IP")
        self.param_top_path = os.path.join(_ROOT, config_store.get("SENSOR_PARAM_TOP"))
        self.param_bot_path = os.path.join(_ROOT, config_store.get("SENSOR_PARAM_BOT"))

        # Setup slip logs directory
        def _all_const_names():
            try:
                if hasattr(config_store, "keys"): return set(config_store.keys())
                if hasattr(config_store, "_values"): return set(config_store._values.keys())
                if hasattr(config_store, "_data"): return set(config_store._data.keys())
            except Exception: pass
            return set()

        logs_dir = config_store.get("LOGS_DIR") if "LOGS_DIR" in _all_const_names() else None
        if not logs_dir:
            logs_dir = os.path.join(_ROOT, "logs")
        if not os.path.isabs(logs_dir):
            logs_dir = os.path.join(_ROOT, logs_dir)
        self._slip_writer = None
        self._slip_logs_dir = Path(logs_dir)

    def _on_config_changed(self, name, value):
        attr_name = _CONFIG_ATTR_MAP.get(name)
        if attr_name is not None:
            setattr(self, attr_name, value)

    # ── Connection (verbatim flow from old metrology_worker.py) ───────────────

    def connect_sensors(self) -> bool:
        try:
            self.connection_status.emit("CONNECTING TO SENSORS…")

            for sensor, ip, param_path, label in [
                (self.top_sensor, self.TOP_IP, self.param_top_path, "TOP"),
                (self.bot_sensor, self.BOT_IP, self.param_bot_path, "BOT"),
            ]:
                self.connection_status.emit(f"CONNECTING {label}: {ip}")

                # Raw llt.connect (skips buggy get_sensor_details / user-mode set)
                decimal_ip = int.from_bytes(socket.inet_aton(ip), byteorder="big")
                llt.set_device_interface(sensor.hLLT, decimal_ip, 0)
                ret = llt.connect(sensor.hLLT)
                if ret < 1:
                    raise ConnectionError(f"llt.connect failed for {label} at {ip}")

                # Optional .sc1 load
                param_loaded = False
                if os.path.exists(param_path):
                    filename_b = param_path.encode("utf-8")
                    ret = llt.import_llt_config(sensor.hLLT, ct.c_char_p(filename_b), 1)
                    if ret < 1:
                        self.connection_status.emit(
                            f"WARNING: {label} .sc1 load returned {ret}"
                        )
                    else:
                        # Windows requires reconnect after loading .sc1
                        llt.disconnect(sensor.hLLT)
                        llt.connect(sensor.hLLT)
                        param_loaded = True
                        self.connection_status.emit(f"{label}: param file loaded OK")
                else:
                    self.connection_status.emit(
                        f"WARNING: {label} param file not found at {param_path}"
                    )

                # ── CRITICAL: always set resolution from ctypes array ──────
                res_array = (ct.c_uint * 4)()
                llt.get_resolutions(sensor.hLLT, res_array, 4)
                sensor.resolution = int(res_array[0])
                self.connection_status.emit(
                    f"{label}: resolution = {sensor.resolution}"
                )

                sensor.set_profile_structure()

                if not param_loaded:
                    sensor.set_default_settings()

                # ── DIAGNOSTIC: read back trigger mode from sensor ────────
                trig_val = ct.c_uint(0)
                llt.get_feature(sensor.hLLT, llt.FEATURE_FUNCTION_TRIGGER, ct.byref(trig_val))
                trig_hex = f"0x{trig_val.value:08x}"
                mode_bits = (trig_val.value >> 16) & 0x7
                mode_names = {0: "EDGE", 1: "PULSE", 2: "GATE", 3: "ENCODER"}
                mode_name = mode_names.get(mode_bits, f"UNKNOWN({mode_bits})")
                ext_active = "EXT_ACTIVE" if (trig_val.value & (1 << 25)) else "internal"
                print(
                    f"[acquisition] {label} trigger register = {trig_hex}  "
                    f"→ mode={mode_name}, {ext_active}"
                )
                self.connection_status.emit(
                    f"{label}: trigger={trig_hex} ({mode_name})"
                )

                # ── FORCE encoder trigger if not already set ──────────────
                is_encoder_active = (mode_bits == 3) and (trig_val.value & (1 << 25))
                if not is_encoder_active and param_loaded:
                    print(f"[acquisition] {label}: FORCING encoder trigger mode")
                    encoder_trig = (3 << 16) | (0 << 21) | (1 << 25)
                    ret = llt.set_feature(
                        sensor.hLLT, llt.FEATURE_FUNCTION_TRIGGER, encoder_trig
                    )
                    if ret < 1:
                        self.connection_status.emit(
                            f"WARNING: {label} failed to set encoder trigger: {ret}"
                        )
                    else:
                        llt.get_feature(sensor.hLLT, llt.FEATURE_FUNCTION_TRIGGER, ct.byref(trig_val))
                        print(f"[acquisition] {label} trigger after force = 0x{trig_val.value:08x}")
                        self.connection_status.emit(
                            f"{label}: encoder trigger forced (0x{trig_val.value:08x})"
                        )

                sensor.setup_callbacks()

            self.connection_status.emit("SYNCHRONIZING SENSOR PHASES…")
            self.top_sensor.start_transfer()
            self.msleep(5)
            self.bot_sensor.start_transfer()

            self.connection_status.emit("SENSORS ONLINE")
            return True

        except Exception as exc:
            traceback.print_exc()
            self.connection_status.emit(f"ERROR: {exc}")
            return False

    # ── Main acquisition loop ─────────────────────────────────────────────────

    def run(self):
        self.keep_running = True

        if not self.connect_sensors():
            return

        # Initialize slip writer
        self._slip_writer = SlipWriter(self._slip_logs_dir)
        self.connection_status.emit(f"Slip log: {self._slip_writer.path.name}")

        consecutive_failures = 0
        profile_count = 0
        t_last_material = None

        self.length_tracker = SheetTiltLengthTracker(
            x1=config_store.get("LENGTH_TRACK_X1"),
            x2=config_store.get("LENGTH_TRACK_X2"),
            x_ref=config_store.get("LENGTH_TRACK_X_REF"),
            tolerance_mm=config_store.get("LENGTH_TRACK_TOLERANCE_MM"),
        )

        thickness_values = []
        profile_length_final = 0.0
        encoder_length_final = 0.0
        empty_frame_count = 0
        skip_reasons = {}

        _start_encoder = None
        _start_profile = None
        _sheet_idx = 0
        _sheet_frame_ix = 0

        try:
            while self.keep_running:
                try:
                    top_ok = self.top_sensor.event.wait(timeout=self._frame_timeout_s)
                    bot_ok = self.bot_sensor.event.wait(timeout=self._frame_timeout_s)
                    if not top_ok or not bot_ok:
                        raise TimeoutError(f"Frame timeout ({self._frame_timeout_s}s)")

                    xt, zt, top_profile_count, top_encoder_count = next(self.top_sensor.data_gen())
                    xb, zb, _bot_profile_count, _bot_encoder_count = next(self.bot_sensor.data_gen())

                    # ── Empty frame → idle-timeout → scan complete ───────────────
                    if len(xt) == 0 or len(xb) == 0:
                        empty_frame_count += 1
                        if t_last_material and (time.time() - t_last_material) > self._idle_timeout_s:
                            self.connection_status.emit(
                                "SCAN COMPLETE: calculating average thickness..."
                            )
                            avg_thickness = self._calculate_average_thickness(thickness_values)
                            
                            self.scan_complete.emit(
                                avg_thickness, 
                                profile_length_final, 
                                len(thickness_values)
                            )

                            # Reset for next sheet
                            self.length_tracker = SheetTiltLengthTracker(
                                x1=config_store.get("LENGTH_TRACK_X1"),
                                x2=config_store.get("LENGTH_TRACK_X2"),
                                x_ref=config_store.get("LENGTH_TRACK_X_REF"),
                                tolerance_mm=config_store.get("LENGTH_TRACK_TOLERANCE_MM"),
                            )
                            profile_count = 0
                            t_last_material = None
                            thickness_values = []
                            profile_length_final = 0.0
                            encoder_length_final = 0.0
                            _start_encoder = None
                            _start_profile = None
                            _sheet_idx += 1
                            _sheet_frame_ix = 0
                            skip_reasons = {}
                        continue

                    # ── Material present ─────────────────────────────────────────
                    t_last_material = time.time()
                    consecutive_failures = 0
                    profile_count += 1

                    if _start_encoder is None:
                        _start_encoder = top_encoder_count
                        _start_profile = top_profile_count

                    delta_encoder = top_encoder_count - _start_encoder
                    delta_profile = top_profile_count - _start_profile

                    # Safely use your correct _mm_per_count config variable
                    if hasattr(self, "_mm_per_count") and self._mm_per_count is not None and self._mm_per_count > 0:
                        encoder_length_mm = delta_encoder * self._mm_per_count
                        encoder_length_final = encoder_length_mm
                    else:
                        encoder_length_mm = 0.0

                    if self._slip_writer is not None:
                        self._slip_writer.write(
                            sheet_idx=_sheet_idx,
                            frame_idx=_sheet_frame_ix,
                            profile_count=top_profile_count,
                            encoder_count=top_encoder_count,
                            delta_profile=delta_profile,
                            delta_encoder=delta_encoder,
                        )
                    _sheet_frame_ix += 1

                    xt_l = xt.tolist()
                    zt_l = zt.tolist()
                    xb_l = xb.tolist()
                    zb_l = zb.tolist()

                    self.raw_profiles_updated.emit(xt_l, zt_l, xb_l, zb_l)

                    result = self.math_engine.process_point_clouds(xt_l, zt_l, xb_l, zb_l)
                    status = result.get("status", "ERROR")

                    if status == "OK":
                        thickness = result["thickness"]
                        quality_pass = result["quality"] == "PASS"
                        thickness_values.append(thickness)

                        # Profile-based Length
                        self.length_tracker.update(xt_l, profile_count)
                        length_result = self.length_tracker.finalize(
                            mm_per_profile=self._mm_per_profile
                        )

                        profile_length_mm = 0.0
                        sheet_tilt_deg = 0.0
                        if length_result.status == "OK":
                            profile_length_mm = length_result.true_length_mm
                            profile_length_final = profile_length_mm
                            sheet_tilt_deg = length_result.theta_deg
                        
                        display_length_mm = profile_length_mm

                        self.metrics_updated.emit(
                            thickness,
                            display_length_mm,
                            quality_pass,
                            result["xt"],
                            result["zt"],
                            result["xb"],
                            result["zb"],
                            result["zt_display"],
                            result["sections"],
                            sheet_tilt_deg,
                        )
                    else:
                        reason = result.get("reason", status)
                        skip_reasons[reason] = skip_reasons.get(reason, 0) + 1
                        total_skips = sum(skip_reasons.values())
                        if total_skips % 10 == 0:
                            self.connection_status.emit(
                                f"Skipping frames: {reason} (×{skip_reasons[reason]})"
                            )

                except StopIteration:
                    pass
                except Exception as exc:
                    traceback.print_exc()
                    consecutive_failures += 1
                    self.connection_status.emit(
                        f"LOOP ERROR ({consecutive_failures}/{self._max_consecutive_failures}): "
                        f"{type(exc).__name__}: {exc}"
                    )
                    if consecutive_failures >= self._max_consecutive_failures:
                        self.connection_status.emit(
                            f"ABORTED after {consecutive_failures} failures"
                        )
                        self.keep_running = False
                        break

                self.msleep(self._loop_sleep_ms)

        finally:
            if self._slip_writer is not None:
                self._slip_writer.close()
                self._slip_writer = None

            for sensor in (self.top_sensor, self.bot_sensor):
                try:
                    sensor.stop_transfer()
                    sensor.disconnect()
                    sensor.delete_device()
                except Exception as exc:
                    print(f"[acquisition] shutdown error: {exc}")

    def _calculate_average_thickness(
        self, thickness_values, edge_percent: float = None
    ) -> float:
        if edge_percent is None:
            edge_percent = self._edge_exclusion_percent
        if not thickness_values:
            return 0.0
        n          = len(thickness_values)
        edge_count = max(1, int(n * edge_percent / 100))
        middle     = thickness_values[edge_count : n - edge_count] or thickness_values
        avg = sum(middle) / len(middle)
        self.connection_status.emit(
            f"Thickness: {avg:.3f}mm (avg of {len(middle)} profiles, "
            f"excluded {edge_count} from each edge)"
        )
        return avg

    def stop(self):
        """Signal the run loop to exit cleanly."""
        self.keep_running = False