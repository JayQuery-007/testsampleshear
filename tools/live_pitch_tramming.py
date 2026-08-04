import sys
import os
import socket
import ctypes as ct
import time
from collections import deque
import numpy as np

# ── Ensure pyllt and SensorClass resolve correctly ──
_HERE = os.path.dirname(os.path.abspath(__file__))
_PARENT = os.path.abspath(os.path.join(_HERE, ".."))
for _p in (_HERE, _PARENT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import pyllt as llt
from SensorClass import LLTSensor

# ── Hardware configuration ──
TOP_IP = "169.254.58.101"
BOT_IP = "169.254.58.102"
PARAM_TOP = os.path.join(_HERE, "toptest1.sc1")
PARAM_BOT = os.path.join(_HERE, "bottom.sc1")

TURNAROUND_THRESHOLD_MM = 0.050  # 50 microns increase triggers the "stop"
NOISE_FILTER_FRAMES = 5          # Number of frames to average to prevent false stops

def connect_sensor(sensor, ip, param_path, label):
    """Connects to the chosen sensor and flashes its configuration."""
    print(f"\n[SYSTEM] Connecting to {label} sensor at {ip}...")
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
    sensor.resolution = res_array[0]
    
    sensor.set_profile_structure()
    sensor.setup_callbacks()
    sensor.start_transfer()
    print(f"[SYSTEM] {label} sensor online and streaming.\n")
    return True

def run_calibration_loop(sensor):
    """
    State Machine for Calibration:
    Phase 1: Searching (User rotates sensor, script tracks the lowest Z).
    Phase 2: Turnaround detected (Script stops tracking minimum).
    Phase 3: Dial-In (User rotates back to match the discovered minimum).
    """
    print("="*50)
    print("  PHASE 1: THE SWEEP")
    print("  Place your flat calibration block under the sensor.")
    print("  Slowly rotate the sensor. We are looking for the")
    print("  shortest distance (lowest Z).")
    print("="*50)
    time.sleep(2)

    absolute_min_z = float('inf')
    z_history = deque(maxlen=NOISE_FILTER_FRAMES)
    
    # --- PHASE 1: FINDING THE BOTTOM ---
    while True:
        sensor.event.wait(timeout=2.0)
        x_raw, z_raw, _ = next(sensor.data_gen())
        
        if len(z_raw) == 0:
            continue
            
        # Use median to ignore edges/noise, find the core distance to the block
        current_z = np.median(z_raw)
        z_history.append(current_z)
        
        # Wait until we have enough frames to filter out vibrations
        if len(z_history) < NOISE_FILTER_FRAMES:
            continue
            
        smoothed_z = np.mean(z_history)

        # Update absolute minimum
        if smoothed_z < absolute_min_z:
            absolute_min_z = smoothed_z
            trend = "⬇️ DECREASING (Keep going)"
        else:
            trend = "⬆️ INCREASING"

        # Display live readout (overwrites the same line in terminal)
        sys.stdout.write(f"\r  Live Z: {smoothed_z:.3f} mm  |  Lowest Seen: {absolute_min_z:.3f} mm  |  {trend}       ")
        sys.stdout.flush()

        # Check if we passed the turnaround point
        if smoothed_z > (absolute_min_z + TURNAROUND_THRESHOLD_MM):
            print("\n\n" + "="*50)
            print("  🛑 STOP ROTATING!")
            print(f"  You have passed the perfect perpendicular point.")
            print(f"  The absolute lowest distance was: {absolute_min_z:.3f} mm")
            print("="*50)
            break
            
        time.sleep(0.01)

    # --- PHASE 2: DIALING IT IN ---
    print("\n  PHASE 2: DIAL-IN")
    print(f"  Target Z is: {absolute_min_z:.3f} mm")
    print("  Slowly rotate the sensor BACKWARDS until the Live Z matches the Target Z.")
    print("  (Press Ctrl+C when you have locked the bolts)\n")
    
    try:
        while True:
            sensor.event.wait(timeout=2.0)
            _, z_raw, _ = next(sensor.data_gen())
            
            if len(z_raw) == 0:
                continue
                
            current_z = np.median(z_raw)
            z_history.append(current_z)
            smoothed_z = np.mean(z_history)
            
            diff = smoothed_z - absolute_min_z
            
            if diff <= 0.005:
                status = "✅ PERFECT LOCK! TIGHTEN BOLTS"
            elif diff <= 0.020:
                status = "⚠️ ALMOST THERE..."
            else:
                status = "❌ ROTATE BACK MORE"
                
            sys.stdout.write(f"\r  Target: {absolute_min_z:.3f} | Live: {smoothed_z:.3f} | Diff: +{diff:.3f} mm | {status}      ")
            sys.stdout.flush()
            time.sleep(0.05)
            
    except KeyboardInterrupt:
        print("\n\n[SYSTEM] Calibration accepted by operator.")

def main():
    print("=== MECHANICAL PITCH/X-ROTATION TRAMMING TOOL ===")
    print("1: Calibrate TOP Sensor")
    print("2: Calibrate BOTTOM Sensor")
    choice = input("Select sensor to calibrate (1/2): ").strip()

    sensor = LLTSensor()
    
    try:
        if choice == '1':
            connect_sensor(sensor, TOP_IP, PARAM_TOP, "TOP")
        elif choice == '2':
            connect_sensor(sensor, BOT_IP, PARAM_BOT, "BOTTOM")
        else:
            print("Invalid choice. Exiting.")
            return

        run_calibration_loop(sensor)

    except Exception as e:
        print(f"\n[ERROR] {e}")
    finally:
        print("\n[SYSTEM] Shutting down sensor...")
        try:
            sensor.stop_transfer()
            sensor.disconnect()
            sensor.detele_dll_memory()
        except:
            pass

if __name__ == "__main__":
    main()