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

────────────────────────────────────────────────────────────────────────────
HIGH-SPEED FIX (Aug 2026): buffer-pool + ready-queue decoupling.

The old design shared ONE profile_buffer and ONE event between the SDK
callback thread and the consumer (data_gen) thread. At high belt speed the
callback overwrote the buffer WHILE convert_part_profile_2_values was still
reading it (torn profiles), and because event.set() is not a counter, any
profile that arrived while the consumer was busy was silently lost — this is
the "lag"/slip seen at speed.

New design:
  • A pool of N pre-allocated raw buffers (queue_depth, default 2048).
  • The callback pops a FREE buffer, memmoves into it, pushes it to a READY
    queue, and returns. It never touches a buffer the consumer is reading.
  • data_gen() pops from the READY queue, converts, extracts, RETURNS the
    buffer to the free pool, then yields. Buffer is returned *before* yield
    so it is recycled promptly (a finally-after-yield would only run at GC).
  • Drops are now EXPLICIT and COUNTED (self._overrun_count) instead of
    silent corruption. profile_count gaps (SDK-side drops, before our
    callback) are counted separately (self._sdk_gap_count).

The queue is sized to hold a whole sheet's worth of profiles, so if the
downstream metrology stage briefly falls behind during a fast pass, the
backlog drains in the empty-belt gap between sheets — no spatial data lost.

NOTE: a queue absorbs BURSTS and prevents tearing/loss; it does not create
throughput. If the SUSTAINED profile rate exceeds what the consumer chain
can process on average across sheet+gap, backlog() will climb run over run.
In that case keep the acquisition thread light (convert + hand off only) and
run MetrologyEngine on a separate stage, and/or vectorise the pure-Python
loops in preprocessing_data.py (_cog, _rolling_median).
"""

import time
import threading
import queue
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
    def __init__(self, queue_depth: int = 2048):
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

        # ── buffer pool + ready queue (replaces single buffer + event) ──────
        self._queue_depth = int(queue_depth)
        self._buf_bytes   = 0            # set in set_profile_structure()
        self._free_pool   = None         # queue.Queue of free ctypes buffers
        self._ready_q     = None         # queue.Queue of filled buffers
        self._pool_ready  = False

        # Diagnostics
        self._overrun_count  = 0         # profiles WE dropped (pool empty)
        self._sdk_gap_count  = 0         # profiles the SDK dropped (pc gap>1)
        self._max_backlog    = 0         # high-water mark of ready-queue depth
        self._prof_last_pc   = None

        # Kept for backward-compat only; the new path does not wait on it.
        self.event = threading.Event()

        # Callback
        self.get_profile_cb = llt.buffer_cb_func(self.profile_callback)

        # Null pointers
        self.null_ptr_short = ct.POINTER(ct.c_ushort)()
        self.null_ptr_int   = ct.POINTER(ct.c_uint)()

        # Device handle
        self.hLLT = llt.create_llt_device(llt.TInterfaceType.INTF_TYPE_ETHERNET)

        self.isConnected = False
        self.filename = None

    # ─────────────────────────────────────────────────────────────────────────
    def profile_callback(self, data, size, user_data):
        """
        SDK callback thread. MUST stay fast and non-blocking.

        Pops a free buffer, copies the raw profile into it, pushes it to the
        ready queue. If no free buffer is available the consumer chain is not
        keeping up — we drop THIS profile and count it, rather than blocking
        the SDK thread or overwriting a buffer being read.
        """
        if user_data != 1:
            return
        if not self._pool_ready:
            return
        try:
            buf = self._free_pool.get_nowait()
        except queue.Empty:
            self._overrun_count += 1     # consumer too slow — explicit drop
            return
        ct.memmove(buf, data, size)
        try:
            self._ready_q.put_nowait(buf)
        except queue.Full:
            # Unreachable when maxsize == pool size (we hold one buffer), but
            # guard anyway so a buffer is never leaked out of the pool.
            self._free_pool.put(buf)
            self._overrun_count += 1
            return
        self.event.set()                 # legacy "data available" flag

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

        self.x = np.empty(self.resolution, dtype=float)
        self.z = np.empty(self.resolution, dtype=float)
        self.x_p = self.x.ctypes.data_as(ct.POINTER(ct.c_double))
        self.z_p = self.z.ctypes.data_as(ct.POINTER(ct.c_double))
        self.intensities = (ct.c_ushort * self.resolution)()

        # ── allocate the buffer pool now that resolution is known ───────────
        self._buf_bytes = self.resolution * self.data_width
        self._build_pool()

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

    def _build_pool(self):
        """(Re)allocate the free pool and ready queue for the current resolution."""
        self._pool_ready = False
        self._free_pool = queue.Queue()
        self._ready_q   = queue.Queue(maxsize=self._queue_depth)
        for _ in range(self._queue_depth):
            self._free_pool.put((ct.c_ubyte * self._buf_bytes)())
        self._overrun_count = 0
        self._sdk_gap_count = 0
        self._max_backlog   = 0
        self._prof_last_pc  = None
        self._pool_ready = True

    def flush(self):
        """
        Drop any queued-but-unconsumed profiles and reset diagnostics.

        Call between sheets/runs (e.g. from your sheet_reset path) if you want
        each sheet to start with an empty backlog. Safe to call any time.
        """
        if not self._pool_ready:
            return
        while True:
            try:
                buf = self._ready_q.get_nowait()
            except queue.Empty:
                break
            self._free_pool.put(buf)
        self._overrun_count = 0
        self._sdk_gap_count = 0
        self._max_backlog   = 0
        self._prof_last_pc  = None
        self.event.clear()

    def backlog(self) -> int:
        """Current ready-queue depth. Watch this: if it climbs run-over-run
        and doesn't drain in the inter-sheet gap, the consumer chain is the
        sustained bottleneck (not this class)."""
        return self._ready_q.qsize() if self._pool_ready else 0

    def stats(self, reset: bool = False) -> dict:
        """
        Diagnostic snapshot. Read this after a fast pass vs a slow pass.

          overrun_count : profiles WE dropped because the pool was empty
                          (consumer chain too slow to drain in time)
          sdk_gap_count : profiles the SENSOR/SDK dropped before our callback
                          (network / Ethernet / packet-size / SDK buffer)
          backlog       : ready-queue depth right now
          max_backlog   : high-water mark since last reset

        Clean interpretation:
          overrun_count > 0            → your pipeline can't keep up; make the
                                         consumer lighter or the queue deeper.
          sdk_gap_count > 0            → loss is upstream of Python entirely;
                                         check set_packet_size / GigE / cabling.
          both ~0 but data still lags  → FIFO backlog latency; drain faster.
        """
        s = {
            "overrun_count": self._overrun_count,
            "sdk_gap_count": self._sdk_gap_count,
            "backlog":       self.backlog(),
            "max_backlog":   self._max_backlog,
            "queue_depth":   self._queue_depth,
        }
        if reset:
            self._overrun_count = 0
            self._sdk_gap_count = 0
            self._max_backlog   = 0
            self._prof_last_pc  = None
        return s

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

    def data_gen(self, timeout: float = None):
        """
        Yields (x, z, profile_count, encoder_count) — 4-tuple.

        Pops one filled buffer from the ready queue, converts it, extracts the
        timestamp/encoder, returns the buffer to the free pool, then yields.
        Raises TimeoutError if no frame arrives within *timeout* seconds
        (pass the frame_timeout_s from the acquisition loop).

        Drop-in compatible with the previous generator: callers still do
            x, z, pc, ec = next(sensor.data_gen(frame_timeout_s))
        """
        if not self._pool_ready:
            raise RuntimeError("Buffer pool not built — call set_profile_structure() first")

        try:
            buf = self._ready_q.get(timeout=timeout)
        except queue.Empty:
            raise TimeoutError(f"Frame timeout ({timeout}s)")

        # track high-water mark (qsize AFTER we popped, +1 for the one we hold)
        depth = self._ready_q.qsize() + 1
        if depth > self._max_backlog:
            self._max_backlog = depth

        try:
            fret = llt.convert_part_profile_2_values(
                self.hLLT, buf,
                ct.byref(self.partial_profile_struct), self.scanner_type, 0, 1,
                self.null_ptr_short, self.null_ptr_short,
                self.null_ptr_short, self.x_p, self.z_p,
                self.null_ptr_int, self.null_ptr_int,
            )
            if fret & llt.CONVERT_X == 0 or fret & llt.CONVERT_Z == 0:
                raise ValueError("Error converting data: " + str(fret))

            # Timestamp is the last 16 bytes of THIS buffer.
            for i in range(16):
                self.timestamp[i] = buf[self._buf_bytes - 16 + i]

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

            pc = int(self.profile_count.value)
            ec = int(self.encoder_count.value)

            # Boolean masks return fresh copies, so they stay valid after the
            # buffer is recycled and self.x/self.z are overwritten next call.
            x = self.x[self.z != 0]
            z = self.z[self.z != 0]
        except Exception:
            self._free_pool.put(buf)     # never leak a buffer on error
            raise

        # Buffer fully consumed — recycle it before yielding.
        self._free_pool.put(buf)

        # SDK-side drop detection (profiles lost before our callback).
        if self._prof_last_pc is not None:
            gap = pc - self._prof_last_pc
            if gap > 1:
                self._sdk_gap_count += (gap - 1)
        self._prof_last_pc = pc

        if self._ready_q.empty():
            self.event.clear()

        yield (x, z, pc, ec)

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