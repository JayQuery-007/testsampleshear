"""
hardware/sensor.py — LLTSensor wrapper for Micro-Epsilon scanCONTROL 3002-50.

Refactored from SensorClass.py to integrate cleanly with the module hierarchy.
Provides thread-safe profile acquisition with callback-driven event handoff.
"""

import time
import threading
import ctypes as ct
import numpy as np
import socket
import struct
import os
import sys

# ── pyllt SDK import ─────────────────────────────────────────────────────────
# Try direct import first; fall back to project-relative pyllt/ directory
try:
    import pyllt as llt
except ImportError:
    _HERE = os.path.dirname(os.path.abspath(__file__))
    _PYLLT_DIR = os.path.join(os.path.dirname(_HERE), "pyllt")
    if os.path.exists(_PYLLT_DIR):
        sys.path.insert(0, _PYLLT_DIR)
    import pyllt as llt


class LLTSensor:
    """
    Interface to a single Micro-Epsilon scanCONTROL 3002-50 laser line sensor
    over Ethernet.

    Usage:
        sensor = LLTSensor()
        sensor.connect_to_ip("169.254.58.101")
        sensor.load_param_file("config/parameters/sensor_top.sc1")
        sensor.set_profile_structure()
        sensor.set_default_settings()   # only if no .sc1 loaded
        sensor.setup_callbacks()
        sensor.start_transfer()
        # ...
        x, z, count = next(sensor.data_gen())
        # ...
        sensor.stop_transfer()
        sensor.disconnect()
        sensor.delete_device()
    """

    def __init__(self):
        # ── Transmission parameters ──────────────────────────────────────
        self.start_data = 0
        self.data_width = 8
        self.scanner_type = ct.c_int(0)

        # ── Profile buffer & metadata ────────────────────────────────────
        self.timestamp = (ct.c_ubyte * 16)()
        self.available_resolutions = (ct.c_uint * 4)()
        self.available_interfaces = (ct.c_uint * 6)()
        self.lost_profiles = ct.c_int()
        self.resolution = ct.c_int()
        self.shutter_opened = ct.c_double(0.0)
        self.shutter_closed = ct.c_double(0.0)
        self.profile_count = ct.c_uint(0)

        # ── Callback setup ───────────────────────────────────────────────
        self.get_profile_cb = llt.buffer_cb_func(self.profile_callback)
        self.event = threading.Event()

        # ── Null pointers for unused SDK outputs ─────────────────────────
        self.null_ptr_short = ct.POINTER(ct.c_ushort)()
        self.null_ptr_int = ct.POINTER(ct.c_uint)()

        # ── Create device handle (Ethernet) ──────────────────────────────
        self.hLLT = llt.create_llt_device(llt.TInterfaceType.INTF_TYPE_ETHERNET)

        # Connection state
        self.isConnected = False
        self.filename = None

    def profile_callback(self, data, size, user_data):
        """Invoked by vendor DLL when new profile arrives."""
        if user_data == 1:
            ct.memmove(self.profile_buffer, data, size)
            self.event.set()

    def search_scanners(self):
        """Scan the network for available sensors. Returns list of IP addresses."""
        ret = llt.get_device_interfaces_fast(
            self.hLLT, self.available_interfaces, len(self.available_interfaces)
        )
        addr = []
        if ret < 1:
            raise ValueError("Error getting interfaces: " + str(ret))

        for interface in self.available_interfaces:
            if interface != 0:
                packed_ip = struct.pack('!I', interface)
                human_readable_ip = socket.inet_ntoa(packed_ip)
                print("Found LLT sensor at:", human_readable_ip)
                addr.append(str(human_readable_ip))
        return addr

    def connect_first(self):
        """Auto-connect to the first available sensor found on the network."""
        ret = llt.get_device_interfaces_fast(
            self.hLLT, self.available_interfaces, len(self.available_interfaces)
        )
        if ret < 1:
            raise ValueError("Error getting interfaces: " + str(ret))

        ret = llt.set_device_interface(self.hLLT, self.available_interfaces[0], 0)
        if ret < 1:
            raise ValueError("Error setting device interface: " + str(ret))

        ret = llt.connect(self.hLLT)
        if ret < 1:
            raise ConnectionError("Error connect: " + str(ret))

        ret = llt.get_resolutions(self.hLLT, self.available_resolutions, len(self.available_resolutions))
        if ret < 1:
            raise ValueError("Error getting resolutions: " + str(ret))

        self.resolution = self.available_resolutions[0]
        ret = llt.set_resolution(self.hLLT, self.resolution)
        if ret < 1:
            raise ValueError("Error setting resolution: " + str(ret))

    def connect_to_ip(self, ip):
        """Connect to sensor at specific IP address."""
        decimal_ip = int.from_bytes(socket.inet_aton(ip), byteorder='big')

        ret = llt.set_device_interface(self.hLLT, decimal_ip, 0)
        if ret < 1:
            print("Try again after re-connecting the LLT with PC. NO CONNECTION TO SENSOR")
            raise ValueError("Error setting device interface: " + str(ret))

        ret = llt.connect(self.hLLT)
        if ret < 1:
            self.isConnected = False
            raise ConnectionError("Error connect: " + str(ret))
        else:
            self.isConnected = True
            print(f"Connected to {ip}")

        self.get_sensor_details()

        # Set user mode
        ret = llt.read_write_user_mode(self.hLLT, 1, 1)
        if ret < 1:
            raise ValueError("Error setting user mode: " + str(ret))

        # Read current user mode
        user_mode = ct.c_uint()
        user_mode_count = ct.c_uint()
        ret = llt.get_actual_user_mode(self.hLLT, user_mode, user_mode_count)
        if ret < 1:
            raise ValueError("Error reading user mode: " + str(ret))
        print(f"Current user mode: {user_mode.value}")

    def load_param_file(self, filename=None):
        """Load sensor configuration from .sc1 parameter file."""
        if filename is not None:
            self.filename = filename

        if self.filename is None:
            raise ValueError("No parameter filename set")

        print(f"Loading param file: {self.filename}")
        filename_b = self.filename.encode('utf-8')
        filename_p = ct.c_char_p(filename_b)
        ret = llt.import_llt_config(self.hLLT, filename_p, 1)
        if int(ret) < 1:
            raise ValueError("Error loading settings. Check filepath exists.")

        print(f"Config loaded for sensor: {self.filename}")

        # Windows requires reconnect after loading .sc1
        llt.disconnect(self.hLLT)
        llt.connect(self.hLLT)

        # Get resolution from the .sc1 file
        self.current_res = ct.c_uint()
        ret = llt.get_resolution(self.hLLT, self.current_res)
        self.resolution = self.current_res.value

    def set_profile_structure(self):
        """Allocate profile buffer and coordinate arrays."""
        self.profile_buffer = (ct.c_ubyte * (self.resolution * self.data_width))()
        self.x = np.empty(self.resolution, dtype=float)
        self.z = np.empty(self.resolution, dtype=float)
        self.x_p = self.x.ctypes.data_as(ct.POINTER(ct.c_double))
        self.z_p = self.z.ctypes.data_as(ct.POINTER(ct.c_double))
        self.intensities = (ct.c_ushort * self.resolution)()

        # Partial profile struct
        self.partial_profile_struct = llt.TPartialProfile(
            0, self.start_data, self.resolution, self.data_width
        )

        # Get scanner type
        ret = llt.get_llt_type(self.hLLT, ct.byref(self.scanner_type))
        if ret < 1:
            raise ValueError("Error getting scanner type: " + str(ret))

        # Set resolution
        ret = llt.set_resolution(self.hLLT, self.resolution)
        if ret < 1:
            raise ValueError("Error setting resolution: " + str(ret))

        # Set partial profile as profile config
        ret = llt.set_profile_config(self.hLLT, llt.TProfileConfig.PARTIAL_PROFILE)
        if ret < 1:
            raise ValueError("Error setting profile config: " + str(ret))

    def set_default_settings(self):
        """Apply default trigger/exposure/idle settings (used when no .sc1 loaded)."""
        ret = llt.set_feature(self.hLLT, llt.FEATURE_FUNCTION_TRIGGER, llt.TRIG_INTERNAL)
        if ret < 1:
            raise ValueError("Error setting trigger: " + str(ret))

        ret = llt.set_feature(self.hLLT, llt.FEATURE_FUNCTION_EXPOSURE_TIME, 100)
        if ret < 1:
            raise ValueError("Error setting exposure time: " + str(ret))

        ret = llt.set_feature(self.hLLT, llt.FEATURE_FUNCTION_IDLE_TIME, 3900)
        if ret < 1:
            raise ValueError("Error setting idle time: " + str(ret))

    def setup_callbacks(self):
        """Register profile callback with the SDK."""
        ret = llt.set_partial_profile(self.hLLT, ct.byref(self.partial_profile_struct))
        if ret < 1:
            raise ValueError("Error setting partial profile: " + str(ret))

        ret = llt.register_callback(
            self.hLLT, llt.TCallbackType.C_DECL, self.get_profile_cb, 1
        )
        if ret < 1:
            raise ValueError("Error setting callback: " + str(ret))

    def start_transfer(self):
        """Begin streaming profiles from the sensor."""
        ret = llt.transfer_profiles(
            self.hLLT, llt.TTransferProfileType.NORMAL_TRANSFER, 1
        )
        if ret < 1:
            raise ValueError("Error starting transfer profiles: " + str(ret))
        time.sleep(0.1)  # Warm-up

    def data_gen(self):
        """
        Generator: yields (x_array, z_array, profile_count) tuples.

        Blocks until a profile arrives via callback.
        """
        self.event.wait()

        fret = llt.convert_part_profile_2_values(
            self.hLLT, self.profile_buffer,
            ct.byref(self.partial_profile_struct), self.scanner_type, 0, 1,
            self.null_ptr_short, self.null_ptr_short,
            self.null_ptr_short, self.x_p, self.z_p,
            self.null_ptr_int, self.null_ptr_int
        )
        if fret & llt.CONVERT_X == 0 or fret & llt.CONVERT_Z == 0:
            raise ValueError("Error converting data: " + str(fret))

        # Extract timestamp (last 16 bytes of profile buffer)
        for i in range(16):
            self.timestamp[i] = self.profile_buffer[
                self.resolution * self.data_width - 16 + i
            ]

        llt.timestamp_2_time_and_count(
            self.timestamp, ct.byref(self.shutter_opened),
            ct.byref(self.shutter_closed), ct.byref(self.profile_count)
        )
        self.event.clear()

        # Yield only valid (non-zero z) points
        yield self.x[self.z != 0], self.z[self.z != 0], self.profile_count.value

    def stop_transfer(self):
        """Stop streaming profiles."""
        ret = llt.transfer_profiles(
            self.hLLT, llt.TTransferProfileType.NORMAL_TRANSFER, 0
        )
        if ret < 1:
            raise ValueError("Error stopping transfer profiles: " + str(ret))

    def disconnect(self):
        """Disconnect from sensor."""
        ret = llt.disconnect(self.hLLT)
        if ret < 1:
            raise ConnectionAbortedError("Error while disconnect: " + str(ret))

    def delete_device(self):
        """Release device handle and free DLL memory."""
        ret = llt.del_device(self.hLLT)
        if ret < 1:
            raise ConnectionAbortedError("Error while delete: " + str(ret))

    def set_packet_size(self, packet_size):
        """Set network packet size (only for compatible NICs)."""
        llt.set_packet_size(self.hLLT, packet_size)

    def get_sensor_details(self):
        """Query and print sensor model & serial number."""
        dev_name = ct.c_char_p(b"DeviceName")
        size = ct.c_uint(1024)
        ven_name = ct.c_char_p(b"VenName")
        llt.get_device_name(self.hLLT, dev_name, size, ven_name, size)
        print(f"Sensor Model: {dev_name.value.decode('utf-8')}")

        ser_no = llt.FEATURE_FUNCTION_SERIAL_NUMBER
        serial_number = ct.c_ulong(0)
        llt.get_feature(self.hLLT, ser_no, serial_number)
        print(f"SN: {serial_number.value}")
        return serial_number.value

    def laser_on(self):
        """Enable the laser."""
        llt.set_feature(self.hLLT, llt.FEATURE_FUNCTION_LASER, 1)

    def laser_off(self):
        """Disable the laser."""
        llt.set_feature(self.hLLT, llt.FEATURE_FUNCTION_LASER, 0)
