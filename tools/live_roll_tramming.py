"""
live_roll_tramming.py
=====================
ROLL tramming — rotation about the Y-axis (sheet travel direction).

PHYSICS
-------
A flat calibration block is placed under the sensor.
The laser line falls across the block (along the X-axis of the sensor frame).

If the sensor is ROLLED, one end of the laser line is closer to the block
than the other end. A line fit through the ROI'd profile will have a NON-ZERO
SLOPE.

When the sensor is perfectly trammed in roll, the laser line is parallel to
the block's flat surface, so the line fit through the profile has SLOPE == 0.

METRIC
------
We use the slope coefficient of a polyfit(x, z, 1) over the centre ±25 mm
of the profile (same ROI as MetrologyEngine). Reported as the angle
arctan(slope) in degrees. The sign tells the operator which way to rotate.

PHASES
------
1. SWEEP   — operator rotates roll, script tracks |angle| minimum (closest to 0°)
2. DIAL-IN — operator rotates back until live |angle| matches the minimum
"""

import sys
import os
import socket
import ctypes as ct
import time
from collections import deque
import numpy as np

_HERE = os.path.dirname(os.path.abspath(__file__))
_PARENT = os.path.abspath(os.path.join(_HERE, ".."))
for _p in (_HERE, _PARENT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import pyllt as llt
from hardware.sensor import LLTSensor
from config import constants

# ── Hardware configuration (from config/constants.py) ─────────────────────
TOP_IP    = constants.SENSOR_TOP_IP
BOT_IP    = constants.SENSOR_BOT_IP
PARAM_TOP = os.path.join(_PARENT, constants.SENSOR_PARAM_TOP)
PARAM_BOT = os.path.join(_PARENT, constants.SENSOR_PARAM_BOT)
FRAME_TIMEOUT_S = 2.0

# ── Tuning ─────────────────────────────────────────────────────────────────
ROI_HALF_MM            = 25.0    # use centre ±25 mm of the laser line
TURNAROUND_THRESH_DEG  = 0.020   # 0.02° increase in |angle| triggers "stop"
NOISE_FILTER_FRAMES    = 5
PERFECT_LOCK_DEG       = 0.005   # ≤0.005° from target → perfect
ALMOST_THERE_DEG       = 0.020   # ≤0.020° from target → close


def connect_sensor(sensor, ip, param_path, label):
    """Same connect logic as live_pitch_tramming.py."""
    print(f"\n[SYSTEM] Connecting to {label} at {ip}...")
    decimal_ip = int.from_bytes(socket.inet_aton(ip), byteorder="big")
    llt.set_device_interface(sensor.hLLT, decimal_ip, 0)

    ret = llt.connect(sensor.hLLT)
    if ret < 1:
        raise ConnectionError(f"Failed to connect (ret={ret})")

    if os.path.exists(param_path):
        filename_b = param_path.encode("utf-8")
        ret = llt.import_llt_config(sensor.hLLT, ct.c_char_p(filename_b), 1)
        if ret >= 1:
            llt.disconnect(sensor.hLLT)
            llt.connect(sensor.hLLT)

    res_array = (ct.c_uint * 4)()
    llt.get_resolutions(sensor.hLLT, res_array, 4)
    sensor.resolution = int(res_array[0])

    sensor.set_profile_structure()
    # The .sc1 puts the sensor in encoder-trigger mode (frames only while the belt
    # moves). Tramming is done with the belt stopped, so stream free-run instead.
    llt.set_feature(sensor.hLLT, llt.FEATURE_FUNCTION_TRIGGER, llt.TRIG_INTERNAL)
    sensor.setup_callbacks()
    sensor.start_transfer()
    print(f"[SYSTEM] {label} online.\n")


def compute_roll_angle_deg(x_raw, z_raw):
    """
    Returns the signed roll angle in degrees, or None if the profile is bad.
    
    Method: ROI-filter to centre ±25 mm, then polyfit a line z = m*x + b
    over those points. Angle = arctan(slope) in degrees.
    """
    x = np.asarray(x_raw, dtype=float)
    z = np.asarray(z_raw, dtype=float)

    mask = (x > -ROI_HALF_MM) & (x < ROI_HALF_MM)
    x_roi = x[mask]
    z_roi = z[mask]

    if len(x_roi) < 10:
        return None

    slope, _intercept = np.polyfit(x_roi, z_roi, 1)
    return float(np.degrees(np.arctan(slope)))


def run_roll_calibration(sensor):
    """
    Phase 1: Sweep — find the roll angle closest to zero.
    Phase 2: Dial-In — operator rotates back until live angle matches.
    """
    print("=" * 60)
    print("  ROLL TRAMMING — Rotation about Y-axis (travel direction)")
    print("=" * 60)
    print("  Place your flat calibration block under the sensor so")
    print("  the laser line falls fully across it (centre region).")
    print()
    print("  PHASE 1: SWEEP")
    print("  Slowly rotate the sensor in ROLL.")
    print("  We are looking for the FLATTEST profile (angle nearest 0°).")
    print("=" * 60)
    time.sleep(2)

    abs_min_angle      = float('inf')   # smallest |angle| ever seen
    best_signed_angle  = 0.0            # the signed angle when |angle| was smallest
    angle_history      = deque(maxlen=NOISE_FILTER_FRAMES)

    # ── PHASE 1: SWEEP ────────────────────────────────────────────────────
    while True:
        try:
            x_raw, z_raw, _pc, _ec = next(sensor.data_gen(FRAME_TIMEOUT_S))
        except TimeoutError:
            print("\r  [waiting for sensor frames...]", end="")
            continue

        angle = compute_roll_angle_deg(x_raw, z_raw)
        if angle is None:
            continue

        angle_history.append(angle)
        if len(angle_history) < NOISE_FILTER_FRAMES:
            continue

        smoothed = float(np.mean(angle_history))
        abs_smoothed = abs(smoothed)

        if abs_smoothed < abs_min_angle:
            abs_min_angle = abs_smoothed
            best_signed_angle = smoothed
            trend = "⬇️ FLATTENING (Keep going)"
        else:
            trend = "⬆️ TILTING AWAY"

        # Indicate direction the operator should rotate
        direction_hint = "←" if smoothed > 0 else "→"

        sys.stdout.write(
            f"\r  Live: {smoothed:+.3f}°  |"
            f"  Best |angle|: {abs_min_angle:.3f}°  |"
            f"  Rotate {direction_hint}  |  {trend}      "
        )
        sys.stdout.flush()

        if abs_smoothed > (abs_min_angle + TURNAROUND_THRESH_DEG):
            print("\n\n" + "=" * 60)
            print("  🛑 STOP ROTATING!")
            print(f"  You passed the flat point.")
            print(f"  Smallest |angle| seen:  {abs_min_angle:.3f}°")
            print(f"  Signed angle at that point: {best_signed_angle:+.3f}°")
            print("=" * 60)
            break

        time.sleep(0.01)

    # ── PHASE 2: DIAL-IN ──────────────────────────────────────────────────
    print("\n  PHASE 2: DIAL-IN")
    print(f"  Target |angle|: {abs_min_angle:.3f}°")
    print("  Rotate BACKWARDS until live |angle| reaches that value.")
    print("  (Press Ctrl+C when bolts are locked)\n")

    angle_history.clear()  # ← Fix: don't carry stale frames from Phase 1

    try:
        while True:
            try:
                x_raw, z_raw, _pc, _ec = next(sensor.data_gen(FRAME_TIMEOUT_S))
            except TimeoutError:
                continue

            angle = compute_roll_angle_deg(x_raw, z_raw)
            if angle is None:
                continue

            angle_history.append(angle)
            if len(angle_history) < NOISE_FILTER_FRAMES:
                continue

            smoothed = float(np.mean(angle_history))
            abs_smoothed = abs(smoothed)
            diff = abs_smoothed - abs_min_angle

            if abs_smoothed <= abs_min_angle + PERFECT_LOCK_DEG:
                status = "✅ PERFECT LOCK! TIGHTEN BOLTS"
            elif abs_smoothed <= abs_min_angle + ALMOST_THERE_DEG:
                status = "⚠️ ALMOST THERE..."
            else:
                status = "❌ ROTATE BACK MORE"

            direction_hint = "←" if smoothed > 0 else "→"

            sys.stdout.write(
                f"\r  Target: {abs_min_angle:.3f}°  |"
                f"  Live: {smoothed:+.3f}° ({direction_hint})  |"
                f"  Off by: +{diff:.3f}°  |  {status}    "
            )
            sys.stdout.flush()
            time.sleep(0.05)

    except KeyboardInterrupt:
        print("\n\n[SYSTEM] Roll calibration accepted.")


def main():
    print("=== ROLL TRAMMING TOOL ===")
    print("1: Calibrate TOP Sensor")
    print("2: Calibrate BOTTOM Sensor")
    choice = input("Select sensor (1/2): ").strip()

    sensor = LLTSensor()
    try:
        if choice == "1":
            connect_sensor(sensor, TOP_IP, PARAM_TOP, "TOP")
        elif choice == "2":
            connect_sensor(sensor, BOT_IP, PARAM_BOT, "BOTTOM")
        else:
            print("Invalid choice.")
            return

        run_roll_calibration(sensor)

    except Exception as e:
        print(f"\n[ERROR] {e}")
    finally:
        print("\n[SYSTEM] Shutting down sensor...")
        try:
            sensor.stop_transfer()
            sensor.disconnect()
            sensor.delete_device()
        except Exception as exc:
            print(f"[SYSTEM] shutdown warning: {exc}")


if __name__ == "__main__":
    main()