"""
hardware/sensor.py — LLTSensor wrapper for Micro-Epsilon scanCONTROL 3002-50.

Direct port of vendor's SensorClass.py. Deviations from vendor code:
  1. self.resolution starts as plain int 0 (was ct.c_int() which is a c_long
     on Windows and breaks arithmetic if never overwritten)
  2. delete_device() renamed from vendor's typo detele_dll_memory()
  3. data_gen() yields 4-tuple (x, z, profile_count, encoder_count) — reads
     encoder from same timestamp block via timestamp_2_cmm_trigger_and_in_count
  4. get_sensor_details() uses writable buffers (fixes access-violation crash);
     NOT called anywhere in the app path — only used if someone calls
     connect_to_ip() manually. acquisition.py bypasses this entirely.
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
try:
    import pyllt as llt
except ImportError:
    _HERE = os.path.dirname(os.path.abspath(__file__))
    _PYLLT_DIR = os.path.join(os.path.dirname(_HERE), "pyllt")
    if os.path.exists(_PYLLT_DIR):
        sys.path.insert(0, _PYLLT_DIR)
    import pyllt as llt


class LLTSensor:
    def __init__(self):
        # Parametrize transmission
        self.start_data = 0
        self.data_width = 8
        self.scanner_type = ct.c_int(0)

        # Init profile buffer and timestamp info
        self.timestamp = (ct.c_ubyte * 16)()
        self.available_resolutions = (ct.c_uint * 4)()
        self.available_interfaces  = (ct.c_uint * 6)()
        self.lost_profiles  = ct.c_int()
        self.resolution     = 0                # plain int (was ct.c_int())
        self.shutter_opened = ct.c_double(0.0)
        self.shutter_closed = ct.c_double(0.0)
        self.profile_count  = ct.c_uint(0)

        # Encoder counter (decoded from same timestamp block)
        self.encoder_count = ct.c_uint(0)
        self.cmm_trigger   = ct.c_int(0)
        self.cmm_active    = ct.c_int(0)
        self.cmm_count     = ct.c_uint(0)

        # Callback
        self.get_profile_cb = llt.buffer_cb_func(self.profile_callback)
        self.event = threading.Event()

        # Null pointers
        self.null_ptr_short = ct.POINTER(ct.c_ushort)()
        self.null_ptr_int   = ct.POINTER(ct.c_uint)()

        # Device handle
        self.hLLT = llt.create_llt_device(llt.TInterfaceType.INTF_TYPE_ETHERNET)

        self.isConnected = False
        self.filename = None

    def profile_callback(self, data, size, user_data):
        if user_data == 1:
            ct.memmove(self.profile_buffer, data, size)
            self.event.set()

    # ─────────────────────────────────────────────────────────────────────────

    def connect_first(self):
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
        ret = llt.get_resolutions(
            self.hLLT, self.available_resolutions, len(self.available_resolutions)
        )
        if ret < 1:
            raise ValueError("Error getting resolutions: " + str(ret))
        self.resolution = int(self.available_resolutions[0])
        ret = llt.set_resolution(self.hLLT, self.resolution)
        if ret < 1:
            raise ValueError("Error setting resolution: " + str(ret))

    def set_profile_structure(self):
        # Guarantee plain int (defensive; acquisition.py always sets it as int)
        if hasattr(self.resolution, "value"):
            self.resolution = int(self.resolution.value)
        else:
            self.resolution = int(self.resolution)

        self.profile_buffer = (ct.c_ubyte * (self.resolution * self.data_width))()
        self.x = np.empty(self.resolution, dtype=float)
        self.z = np.empty(self.resolution, dtype=float)
        self.x_p = self.x.ctypes.data_as(ct.POINTER(ct.c_double))
        self.z_p = self.z.ctypes.data_as(ct.POINTER(ct.c_double))
        self.intensities = (ct.c_ushort * self.resolution)()

        self.partial_profile_struct = llt.TPartialProfile(
            0, self.start_data, self.resolution, self.data_width
        )

        ret = llt.get_llt_type(self.hLLT, ct.byref(self.scanner_type))
        if ret < 1:
            raise ValueError("Error scanner type: " + str(ret))

        ret = llt.set_resolution(self.hLLT, self.resolution)
        if ret < 1:
            raise ValueError("Error setting resolution: " + str(ret))

        ret = llt.set_profile_config(self.hLLT, llt.TProfileConfig.PARTIAL_PROFILE)
        if ret < 1:
            raise ValueError("Error setting profile config: " + str(ret))

    def set_default_settings(self):
        ret = llt.set_feature(self.hLLT, llt.FEATURE_FUNCTION_TRIGGER, llt.TRIG_INTERNAL)
        if ret < 1:
            raise ValueError("Error setting trigger: " + str(ret))
        ret = llt.set_feature(self.hLLT, llt.FEATURE_FUNCTION_EXPOSURE_TIME, 100)
        if ret < 1:
            raise ValueError("Error setting exposure time: " + str(ret))
        ret = llt.set_feature(self.hLLT, llt.FEATURE_FUNCTION_IDLE_TIME, 3900)
        if ret < 1:
            raise ValueError("Error idle time: " + str(ret))

    def setup_callbacks(self):
        ret = llt.set_partial_profile(self.hLLT, ct.byref(self.partial_profile_struct))
        if ret < 1:
            raise ValueError("Error setting partial profile: " + str(ret))
        ret = llt.register_callback(
            self.hLLT, llt.TCallbackType.C_DECL, self.get_profile_cb, 1
        )
        if ret < 1:
            raise ValueError("Error setting callback: " + str(ret))

    def start_transfer(self):
        ret = llt.transfer_profiles(
            self.hLLT, llt.TTransferProfileType.NORMAL_TRANSFER, 1
        )
        if ret < 1:
            raise ValueError("Error starting transfer profiles: " + str(ret))
        time.sleep(0.1)

    def stop_transfer(self):
        ret = llt.transfer_profiles(
            self.hLLT, llt.TTransferProfileType.NORMAL_TRANSFER, 0
        )
        if ret < 1:
            raise ValueError("Error stopping transfer profiles: " + str(ret))

    # ─────────────────────────────────────────────────────────────────────────

    def data_gen(self, *args):
        """Yields (x, z, profile_count, encoder_count) — 4-tuple."""
        self.event.wait()
        fret = llt.convert_part_profile_2_values(
            self.hLLT, self.profile_buffer,
            ct.byref(self.partial_profile_struct), self.scanner_type, 0, 1,
            self.null_ptr_short, self.null_ptr_short,
            self.null_ptr_short, self.x_p, self.z_p,
            self.null_ptr_int, self.null_ptr_int,
        )
        if fret & llt.CONVERT_X == 0 or fret & llt.CONVERT_Z == 0:
            raise ValueError("Error converting data: " + str(fret))

        for i in range(16):
            self.timestamp[i] = self.profile_buffer[
                self.resolution * self.data_width - 16 + i
            ]

        llt.timestamp_2_time_and_count(
            self.timestamp,
            ct.byref(self.shutter_opened),
            ct.byref(self.shutter_closed),
            ct.byref(self.profile_count),
        )

        # Decode encoder counter from same timestamp block
        llt.timestamp_2_cmm_trigger_and_in_count(
            self.timestamp,
            ct.byref(self.encoder_count),
            ct.byref(self.cmm_trigger),
            ct.byref(self.cmm_active),
            ct.byref(self.cmm_count),
        )

        self.event.clear()

        yield (
            self.x[self.z != 0],
            self.z[self.z != 0],
            int(self.profile_count.value),
            int(self.encoder_count.value),
        )

    # ─────────────────────────────────────────────────────────────────────────

    def disconnect(self):
        ret = llt.disconnect(self.hLLT)
        if ret < 1:
            raise ConnectionAbortedError("Error while disconnect: " + str(ret))

    def delete_device(self):
        """Release device handle (was 'detele_dll_memory' in vendor code)."""
        ret = llt.del_device(self.hLLT)
        if ret < 1:
            raise ConnectionAbortedError("Error while delete: " + str(ret))

    # ─────────────────────────────────────────────────────────────────────────

    def search_scanners(self):
        ret = llt.get_device_interfaces_fast(
            self.hLLT, self.available_interfaces, len(self.available_interfaces)
        )
        if ret < 1:
            raise ValueError("Error getting interfaces: " + str(ret))
        addr = []
        for interface in self.available_interfaces:
            if interface != 0:
                packed_ip = struct.pack('!I', interface)
                ip = socket.inet_ntoa(packed_ip)
                print("Found LLT sensor at:", ip)
                addr.append(ip)
        return addr

    def connect_to_ip(self, ip):
        """Manual connect (not used by acquisition.py — kept for standalone use)."""
        decimal_ip = int.from_bytes(socket.inet_aton(ip), byteorder='big')
        ret = llt.set_device_interface(self.hLLT, decimal_ip, 0)
        if ret < 1:
            raise ValueError("Error setting device interface: " + str(ret))
        ret = llt.connect(self.hLLT)
        if ret < 1:
            self.isConnected = False
            raise ConnectionError("Error connect: " + str(ret))
        self.isConnected = True
        print(f"Connected to {ip}")

    def load_param_file(self, filename=None):
        """Manual .sc1 load (not used by acquisition.py — kept for standalone use)."""
        if filename is not None:
            self.filename = filename
        if self.filename is None:
            raise ValueError("No parameter filename set")
        filename_b = self.filename.encode('utf-8')
        ret = llt.import_llt_config(self.hLLT, ct.c_char_p(filename_b), 1)
        if int(ret) < 1:
            raise ValueError("Error loading settings")
        llt.disconnect(self.hLLT)
        llt.connect(self.hLLT)
        current_res = ct.c_uint()
        llt.get_resolution(self.hLLT, ct.byref(current_res))
        self.resolution = int(current_res.value)

    def set_packet_size(self, packet_size):
        llt.set_packet_size(self.hLLT, packet_size)

    def get_sensor_details(self):
        """Diagnostic only — writable buffers to avoid access-violation crash."""
        dev_name = ct.create_string_buffer(1024)
        ven_name = ct.create_string_buffer(1024)
        llt.get_device_name(self.hLLT, dev_name, 1024, ven_name, 1024)
        print(f"Sensor Model: {dev_name.value.decode('utf-8')}")
        ser_no = llt.FEATURE_FUNCTION_SERIAL_NUMBER
        serial_number = ct.c_uint(0)
        llt.get_feature(self.hLLT, ser_no, ct.byref(serial_number))
        print(f"SN: {serial_number.value}")
        return serial_number.value

    def laser_on(self):
        llt.set_feature(self.hLLT, llt.FEATURE_FUNCTION_LASER, 1)

    def laser_off(self):
        llt.set_feature(self.hLLT, llt.FEATURE_FUNCTION_LASER, 0)