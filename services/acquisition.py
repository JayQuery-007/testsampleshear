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
  - SlipWriter streams per-frame counters for offline slippage analysis
  - counters_updated(profile_count, encoder_count, delta_profile, delta_encoder,
      profile_length_mm, encoder_length_mm) emitted on every material frame
    for the Engineer Acquisition live counter card.

Fixes applied (July 2026):
  1. _sheet_idx NameError → renamed to _sheet_no (the var that actually exists)
  2. Frame timeout now does `continue` not `raise` — encoder-trigger mode means
     belt stopped = normal, not an error. Timeout resets consecutive_failures.
  3. BOT trigger force bitmask was wrong (0x02030000). Now copies TOP's exact
     register value so both sensors are always in sync.
"""

import sys
import os
import math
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
    "MM_PER_COUNT":              "_mm_per_count",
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
    """Streams per-frame profile/encoder counters to a CSV file inside LOGS_DIR."""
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

    # Live per-profile metrics (wired to operator page and engineer dashboard)
    metrics_updated = Signal(float, float, bool, list, list, list, list, list, list, float)

    # Scan-complete summary (wired to SheetStore)
    scan_complete = Signal(float, float, int)  # avg_thickness, length_mm, num_profiles

    connection_status = Signal(str)

    # ── Per-frame live counter signal ─────────────────────────────────────────
    # Args: profile_start, profile_now, encoder_start, encoder_now,
    #       naive_length_mm, true_length_mm, tilt_deg
    counters_updated = Signal(int, int, int, int, float, float, float)

    # ── Extended scan-complete signal ─────────────────────────────────────────
    # Args: sheet_no, profile_start, profile_end, encoder_start, encoder_end,
    #       naive_length_mm, true_length_mm, tilt_deg, avg_thickness, passed
    scan_complete_extended = Signal(int, int, int, int, int, float, float, float, float, bool)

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

    # ── Connection ────────────────────────────────────────────────────────────

    def connect_sensors(self) -> bool:
        try:
            self.connection_status.emit("CONNECTING TO SENSORS…")

            # We need TOP's trigger register value to mirror onto BOT if BOT's
            # .sc1 fails to load the encoder mode. Captured after TOP is set up.
            _top_trig_value: int = 0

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

                # ── Read back trigger mode ────────────────────────────────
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

                is_encoder_active = (mode_bits == 3) and bool(trig_val.value & (1 << 25))

                if label == "TOP":
                    # Remember TOP's exact trigger register for BOT to mirror
                    _top_trig_value = trig_val.value

                # ── Force encoder trigger if not active ───────────────────
                # FIX: use TOP's exact register value instead of a hand-built
                # bitmask. The hand-built value (0x02030000) had wrong bit
                # positions and produced EDGE mode, not ENCODER mode.
                if not is_encoder_active:
                    if _top_trig_value != 0:
                        # Mirror TOP's working register onto this sensor
                        force_val = _top_trig_value
                        source = "TOP mirror"
                    else:
                        # Fallback: TOP's known-good value from .sc1 observation
                        force_val = 0x03230030
                        source = "hardcoded fallback"
                    print(
                        f"[acquisition] {label}: forcing encoder trigger "
                        f"to 0x{force_val:08x} ({source})"
                    )
                    ret = llt.set_feature(
                        sensor.hLLT, llt.FEATURE_FUNCTION_TRIGGER, force_val
                    )
                    if ret < 1:
                        self.connection_status.emit(
                            f"WARNING: {label} failed to set encoder trigger: {ret}"
                        )
                    else:
                        llt.get_feature(
                            sensor.hLLT, llt.FEATURE_FUNCTION_TRIGGER, ct.byref(trig_val)
                        )
                        print(
                            f"[acquisition] {label} trigger after force = "
                            f"0x{trig_val.value:08x}"
                        )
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
        naive_length_final = 0.0
        tilt_deg_final = 0.0
        empty_frame_count = 0
        skip_reasons = {}

        _start_encoder = None
        _start_profile = None
        _end_encoder: int = 0
        _end_profile:  int = 0
        _sheet_no: int = 0          # incremented when scan_complete fires
        _sheet_frame_ix = 0

        try:
            while self.keep_running:
                try:
                    # ── FIX: encoder-trigger mode means the sensor only fires
                    # when the belt moves. A timeout here just means the belt
                    # is stopped — that is NORMAL, not an error. We wait on the
                    # event directly (data_gen also waits internally, but using
                    # event.wait here with a continue-on-timeout avoids counting
                    # stationary-belt time as consecutive failures).
                    top_ok = self.top_sensor.event.wait(timeout=self._frame_timeout_s)
                    bot_ok = self.bot_sensor.event.wait(timeout=self._frame_timeout_s)
                    if not top_ok or not bot_ok:
                        # Belt is stopped — just keep waiting, don't count as failure
                        continue

                    # data_gen() will find the event already set and return immediately.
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
                            target    = float(config_store.get("TARGET_THICKNESS_MM") or 0.0)
                            tolerance = float(config_store.get("THICKNESS_TOLERANCE_MM") or 0.05)
                            passed    = (target == 0.0) or (abs(avg_thickness - target) <= tolerance)
                            _sheet_no += 1

                            # Original 3-arg signal (SheetStore, operator page)
                            self.scan_complete.emit(
                                avg_thickness,
                                profile_length_final,
                                len(thickness_values),
                            )

                            # Extended signal (Engineer Acquisition history table)
                            self.scan_complete_extended.emit(
                                _sheet_no,
                                _start_profile if _start_profile is not None else 0,
                                _end_profile,
                                _start_encoder if _start_encoder is not None else 0,
                                _end_encoder,
                                naive_length_final,
                                profile_length_final,
                                tilt_deg_final,
                                avg_thickness,
                                passed,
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
                            naive_length_final = 0.0
                            tilt_deg_final = 0.0
                            _start_encoder = None
                            _start_profile = None
                            _end_encoder = 0
                            _end_profile = 0
                            _sheet_frame_ix = 0
                            skip_reasons = {}
                        continue

                    # ── Material present ─────────────────────────────────────────
                    t_last_material = time.time()
                    consecutive_failures = 0
                    profile_count += 1

                    # Normalise counter types to plain Python int (guards ctypes leakage)
                    top_profile_count = int(top_profile_count)
                    top_encoder_count = int(top_encoder_count)

                    if _start_encoder is None:
                        _start_encoder = top_encoder_count
                        _start_profile = top_profile_count

                    delta_encoder = top_encoder_count - _start_encoder
                    delta_profile = top_profile_count - _start_profile

                    # Track trailing-edge values (updated every material frame)
                    _end_encoder = top_encoder_count
                    _end_profile = top_profile_count

                    # Naive profile-based length (no tilt correction)
                    naive_length_mm = delta_profile * self._mm_per_profile
                    naive_length_final = naive_length_mm

                    # FIX: was _sheet_idx (undefined) → correct name is _sheet_no
                    if self._slip_writer is not None:
                        self._slip_writer.write(
                            sheet_idx=_sheet_no,
                            frame_idx=_sheet_frame_ix,
                            profile_count=top_profile_count,
                            encoder_count=top_encoder_count,
                            delta_profile=delta_profile,
                            delta_encoder=delta_encoder,
                        )
                    _sheet_frame_ix += 1

                    # (was computing xt_l/zt_l/xb_l/zb_l twice each here —
                    # doubled the numpy→list conversion cost every profile
                    # for no reason; now computed once.)
                    xt_l = xt.tolist()
                    zt_l = zt.tolist()
                    xb_l = xb.tolist()
                    zb_l = zb.tolist()

                    if profile_count <= 3:  # only print first few frames, avoid flooding
                        print(f"[XT DEBUG] min={min(xt_l):.3f} max={max(xt_l):.3f} n={len(xt_l)} "
                            f"sample={xt_l[:5]}")

                    self.raw_profiles_updated.emit(xt_l, zt_l, xb_l, zb_l)

                    result = self.math_engine.process_point_clouds(xt_l, zt_l, xb_l, zb_l)
                    status = result.get("status", "ERROR")

                    # ── Length tracker sees EVERY material frame, not just OK ones.
                    # BUG FIX: was inside 'if status == OK' using software
                    # profile_count — gate-rejected frames were invisible to the
                    # tracker, so 100 hardware profiles counted as ~10 → length
                    # read as ~10mm. Now uses top_profile_count (hardware timestamp
                    # counter) which is unaffected by gate rejections entirely.
                    self.length_tracker.update(xt_l, top_profile_count)
                    length_result = self.length_tracker.finalize(
                        mm_per_profile=self._mm_per_profile
                    )

                    profile_length_mm = 0.0
                    sheet_tilt_deg = 0.0
                    if length_result.status == "OK":
                        profile_length_mm = length_result.true_length_mm
                        profile_length_final = profile_length_mm
                        sheet_tilt_deg = length_result.theta_deg
                        tilt_deg_final = sheet_tilt_deg

                    if status == "OK":
                        thickness = result["thickness"]
                        quality_pass = result["quality"] == "PASS"
                        thickness_values.append(thickness)

                        # Compute tilt angle directly from the correction ratio so
                        # the GUI always shows a real value, even when the x1/x2
                        # edge-column tracker hasn't fired yet.
                        # cos(θ) = true_length / naive_length  →  θ = arccos(ratio)
                        if naive_length_mm > 0 and profile_length_mm > 0:
                            ratio = min(profile_length_mm / naive_length_mm, 1.0)
                            display_tilt_deg = math.degrees(math.acos(ratio))
                        else:
                            display_tilt_deg = tilt_deg_final

                        self.metrics_updated.emit(
                            thickness,
                            profile_length_mm,
                            quality_pass,
                            result["xt"],
                            result["zt"],
                            result["xb"],
                            result["zb"],
                            result["zt_display"],
                            result["sections"],
                            display_tilt_deg,
                        )

                        self.counters_updated.emit(
                            _start_profile,
                            top_profile_count,
                            _start_encoder,
                            top_encoder_count,
                            naive_length_mm,
                            profile_length_mm,
                            display_tilt_deg,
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

    def _calculate_average_thickness(self, thickness_values) -> float:
        """
        Plain mean of every valid profile in the sheet.

        Edge-exclusion was removed (Aug 2026): the reported/logged average
        is now the same "plain full-sheet mean" the operator view's
        Length-vs-Thickness plot shows by default. If the operator narrows
        the range selector on that plot, that selection's average is what
        gets committed as the sheet's official value instead (see
        services/sheet_store.py: revise_last_sheet_average) — this method
        only computes the automatic, whole-sheet fallback used the instant
        a scan completes, before any manual range selection.
        """
        if not thickness_values:
            return 0.0
        avg = sum(thickness_values) / len(thickness_values)
        self.connection_status.emit(
            f"Thickness: {avg:.3f}mm (avg of {len(thickness_values)} profiles)"
        )
        return avg

    def stop(self):
        """Signal the run loop to exit cleanly."""
        self.keep_running = False