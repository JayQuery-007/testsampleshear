import ctypes as ct
import socket
import threading
import time
import sys
import pyllt as llt

# =============================================================================
# Configuration
# =============================================================================
SENSOR_IP = "169.254.58.101"
# Swap this to test different files
PARAM_FILE = "config\\parameters\\10_july_test.sc1" 

# =============================================================================
# Setup & Connection
# =============================================================================
print(f"Connecting to {SENSOR_IP}...")
hLLT = llt.create_llt_device(llt.TInterfaceType.INTF_TYPE_ETHERNET)
decimal_ip = int.from_bytes(socket.inet_aton(SENSOR_IP), byteorder='big')

if llt.set_device_interface(hLLT, decimal_ip, 0) < 1:
    print("Error: Could not set device interface.")
    sys.exit(1)

if llt.connect(hLLT) < 1:
    print("Error: Could not connect to sensor.")
    sys.exit(1)

# =============================================================================
# Load Parameter File
# =============================================================================
print(f"Loading parameter file: {PARAM_FILE}")
filename_b = PARAM_FILE.encode('utf-8')
if llt.import_llt_config(hLLT, ct.c_char_p(filename_b), 1) < 1:
    print("Warning: Failed to load .sc1 file. Check the path.")
else:
    # Windows requires reconnecting after .sc1 import
    llt.disconnect(hLLT)
    llt.connect(hLLT)
    print("Parameters loaded successfully.")

# =============================================================================
# Memory Allocation & Profile Structure
# =============================================================================
res_array = (ct.c_uint * 4)()
llt.get_resolutions(hLLT, res_array, 4)
resolution = int(res_array[0])

data_width = 8
profile_buffer = (ct.c_ubyte * (resolution * data_width))()
partial_profile_struct = llt.TPartialProfile(0, 0, resolution, data_width)

llt.set_resolution(hLLT, resolution)
llt.set_profile_config(hLLT, llt.TProfileConfig.PARTIAL_PROFILE)
llt.set_partial_profile(hLLT, ct.byref(partial_profile_struct))

# =============================================================================
# Callback Setup
# =============================================================================
event = threading.Event()

def profile_callback(data, size, user_data):
    if user_data == 1:
        ct.memmove(profile_buffer, data, size)
        event.set()

get_profile_cb = llt.buffer_cb_func(profile_callback)
llt.register_callback(hLLT, llt.TCallbackType.C_DECL, get_profile_cb, 1)

# Variables to hold decoded timestamp info
timestamp = (ct.c_ubyte * 16)()
encoder_count = ct.c_uint(0)
cmm_trigger = ct.c_int(0)
cmm_active = ct.c_int(0)
cmm_count = ct.c_uint(0)

# =============================================================================
# Start Streaming
# =============================================================================
print("Starting transfer... Rotating the encoder should trigger prints.")
print("Press Ctrl+C to stop.\n")
print("-" * 40)

llt.transfer_profiles(hLLT, llt.TTransferProfileType.NORMAL_TRANSFER, 1)

try:
    while True:
        # Wait up to 2 seconds for the encoder to trigger a frame
        if event.wait(timeout=2.0):
            # The timestamp is the last 16 bytes of the buffer
            base = resolution * data_width - 16
            for i in range(16):
                timestamp[i] = profile_buffer[base + i]

            # Decode ONLY the encoder variables
            llt.timestamp_2_cmm_trigger_and_in_count(
                timestamp,
                ct.byref(encoder_count),
                ct.byref(cmm_trigger),
                ct.byref(cmm_active),
                ct.byref(cmm_count),
            )

            # Print the active encoder value
            print(f"Encoder Tick: {encoder_count.value}")
            event.clear()
        else:
            print("Waiting for encoder movement (no frames captured)...")

except KeyboardInterrupt:
    print("\nTest stopped by user.")
finally:
    # Clean shutdown
    llt.transfer_profiles(hLLT, llt.TTransferProfileType.NORMAL_TRANSFER, 0)
    llt.disconnect(hLLT)
    llt.del_device(hLLT)
    print("Sensor disconnected safely.")