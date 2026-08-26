"""
config/constants.py — Single source of truth for all system parameters.

Update this file when:
  - Encoder is upgraded (PPR, mm_per_count)
  - Sensors are moved to new facility (IP addresses)
  - Product specification changes (thickness target, tolerance)
  - Calibration is performed (offset values)
"""

# =============================================================================
# HARDWARE: Sensor & Encoder Configuration
# =============================================================================

# Sensor Network (Ethernet)
SENSOR_TOP_IP = '169.254.58.101'
SENSOR_BOT_IP = "169.254.58.102"

# Parameter Files (relative to project root)
SENSOR_PARAM_TOP = 'config\\parameters\\roi_top.sc1'
SENSOR_PARAM_BOT = 'config\\parameters\\roi_bottom.sc1'

# Scanner Communication
SCANNER_FRAME_TIMEOUT_S = 2.0
MAX_CONSECUTIVE_FAILURES = 20
LOOP_SLEEP_MS = 0

# Encoder Configuration
ENCODER_PPR = 2500 # Change to 2500 after upgrade
ENCODER_QUADRATURE_FACTOR = 8 # 4x decoding
ENCODER_COUNTS_PER_REV = 20000

# Encoder Calibration
# Method: Pass known-length reference sheet, measure encoder counts
# Formula: mm_per_count = known_length_mm / encoder_counts_measured
MM_PER_COUNT = 0.49802
MM_PER_PROFILE = 1.0 # Single source -- was duplicated across files

# Idle Timeout (seconds before triggering scan completion)
IDLE_TIMEOUT_S = 3.0

# =============================================================================
# METROLOGY: Physical Constants
# =============================================================================

PROFILE_GAP_OFFSET_MM = 249.0 # Physical distance between sensor faces
CALIBRATION_OFFSET_MM = 0.0 # Fine-tuning offset for top sensor

# Product Specification
TARGET_THICKNESS_MM = 2.81
THICKNESS_TOLERANCE_MM = 0.050    # +/-50 um

# Region of Interest (ROI)
ROI_HALF_WIDTH_MM = 24.7
NUM_SECTIONS = 15
SECTION_LABEL_FREQ = 3            # Show label every Nth section

# =============================================================================
# SIGNAL PREPROCESSING (applied inside MetrologyEngine before section geometry)
# =============================================================================
# Two-layer noise reduction. See metrology/preprocessing_data.py.
#
#   Layer 1 — signal algorithm     :  "none" | "cog" | "fir"
#       cog  = Centre of Gravity  — weighted local average (spike-aware)
#       fir  = FIR Gaussian       — bell-curve convolution (smooths jitter)
#
#   Layer 2 — statistical smoother :  "none" | "ma" | "ra" | "rmed"
#       ma   = Moving Average     — CENTRED window, equal-weight mean
#       ra   = Rolling Average    — CAUSAL window (backward-only) mean
#       rmed = Rolling Median     — median of centred window (spike-resistant)
#
# Recommended for typical steel-sheet profiles on scanCONTROL 3002-50:
#   Layer 1 = "fir",  window = 7
#   Layer 2 = "rmed", window = 5
# Gives ~19 % noise reduction with ~2.6 µm max edge drift.
#
# All four keys are live-editable in the engineer GUI's Processing page.

PREPROCESS_L1_ALGO    = 'cog'
PREPROCESS_L1_WINDOW  = 5
PREPROCESS_L2_ALGO    = 'ma'
PREPROCESS_L2_WINDOW  = 5

# =============================================================================
# LENGTH MEASUREMENT
# =============================================================================

LENGTH_TRACK_X1 = -15.0
LENGTH_TRACK_X2 = 15.0
LENGTH_TRACK_X_REF = 0.0
LENGTH_TRACK_TOLERANCE_MM = 1.5

# =============================================================================
# AVERAGING & STATISTICS
# =============================================================================
# Removed EDGE_EXCLUSION_PERCENT (Aug 2026): the reported/logged average
# thickness is now always the plain mean of the operator-selected range on
# the operator view's Length-vs-Thickness plot (defaults to the full sheet
# when the operator hasn't dragged the range selector). See
# gui/widgets/length_scatter.py and services/sheet_store.py.

# =============================================================================
# ENVIRONMENT SENSOR (XY-MD02 RS-485)
# =============================================================================

ENV_SENSOR_PORT = "COM11"
ENV_SENSOR_BAUDRATE = 9599
ENV_SENSOR_SLAVE_ADDR = 1
ENV_SENSOR_FUNC_CODE = 4
ENV_SENSOR_TEMP_REG = 1
ENV_SENSOR_HUM_REG = 2
ENV_SENSOR_SCALE = 100.0

# =============================================================================
# THERMOCOUPLE SENSORS (STM32 Modbus RTU via USB-RS485)
# =============================================================================
# All thermocouples are connected to ONE STM32 board on a single COM port.
# The STM32 firmware exposes each MAX31855 as a pair of holding registers:
#
#   Register (i*2 + 0) = Temperature × 100  (signed 16-bit, e.g. 2550 = 25.50 °C)
#   Register (i*2 + 1) = Status code        (0 = OK, non-zero = fault)
#
# TC_SENSORS format: (sensor_id, display_label, stm32_pin, register_index)
#
#   sensor_id      : str  — unique ID used in signals and GUI cards
#   display_label  : str  — human-readable name shown on the card
#   stm32_pin      : str  — physical pin name on STM32 board (for reference)
#   register_index : int  — 0-based index into the register block
#                           (0 = first TC, 1 = second TC, etc.)
#
# To add more thermocouples: add entries here and increase TC_MODBUS_COUNT.
# No other code changes are needed.

TC_SENSORS = [
    ("TC_1", "Thermocouple 1", "PB0", 0),   # Registers 0, 1
    ("TC_2", "Thermocouple 2", "PB1", 1),   # Registers 2, 3
]

TC_MODBUS_PORT     = "COM10"    # COM port of the STM32 RS-485 adapter
TC_MODBUS_SLAVE_ID = 1          # Modbus slave address of the STM32
TC_MODBUS_BAUDRATE = 9600       # Must match STM32 firmware baud rate
TC_MODBUS_COUNT    = 2          # Total number of thermocouples connected

# =============================================================================
# STORAGE & RETENTION
# =============================================================================

LOGS_DIR = r"C:\Users\dhake\Desktop\steelsheet\logs"

# CCTV-style rolling retention window. Session folders (session_YYYYMMDD_*)
# older than this many days are deleted automatically on app start and after
# every save. Change via the History tab in Reports -- no restart needed.
RETENTION_DAYS = 30

# Factory shift definitions used by the History tab filter and folder labelling.
# Format: (label, "HH:MM" start, "HH:MM" end). Overnight wrap is supported
# (shift C crosses midnight: 22:00 -> 06:00).
SHIFT_DEFINITIONS = [
    ("A", "06:00", "14:00"),
    ("B", "14:00", "22:00"),
    ("C", "22:00", "06:00"),
]

# =============================================================================
# GUI & AUTHENTICATION
# =============================================================================

# Authentication (use environment variables in production)
ENGINEER_USERNAME = "engineer"
ENGINEER_PASSWORD = "admin123"

# Window
WINDOW_TITLE = "Steel Sheet Dimension Measurement System"
WINDOW_MIN_WIDTH = 1280
WINDOW_MIN_HEIGHT = 800

# Display Update
CLOCK_UPDATE_MS = 1002

# Cross-Section Overlay
OVERLAY_NUM_SECTIONS = 15
OVERLAY_LABEL_FREQ = 3

# Style file
STYLE_QSS_PATH = "gui/style.qss"

# Page metadata for engineer navigation
ENGINEER_PAGES = {
    0: ("Dashboard",       "Thickness profile, process capability, and alarm overview."),
    1: ("Acquisition",     "Sensor connectivity and live capture controls."),
    2: ("Calibration",     "Master thickness, baseline capture, and calibration results."),
    3: ("Processing",      "Signal preprocessing, filter configuration, and thickness computation parameters."),
    4: ("Defect Analysis", "Defect table, defect map, and thickness heatmap."),
    5: ("Reports",         "Inspection exports, quality reports, and session history."),
    6: ("Configuration",   "Sensor IPs, encoder settings, and storage control.")
}

# ═══════════════════════════════════════════════════════════════════════════════
# ALERT THRESHOLDS  (all editable at runtime via ConfigStore)
# ═══════════════════════════════════════════════════════════════════════════════

# Environment temperature (degrees C)
ALERT_TEMP_HIGH_CRITICAL = 40.0
ALERT_TEMP_HIGH_WARNING  = 35.0
ALERT_TEMP_LOW_WARNING   = 10.0
ALERT_TEMP_LOW_CRITICAL  =  5.0

# Environment humidity (percent RH)
ALERT_HUM_HIGH_CRITICAL  = 85.0
ALERT_HUM_HIGH_WARNING   = 75.0
ALERT_HUM_LOW_WARNING    = 20.0
ALERT_HUM_LOW_CRITICAL   = 10.0

# Thickness deviation from target (mm)
ALERT_THICKNESS_WARN_MM  = 0.050   # same as existing THICKNESS_TOLERANCE_MM
ALERT_THICKNESS_CRIT_MM  = 0.100   # 2x warn band

# Sheet length deviation from nominal (mm);  set target to 0 to disable
ALERT_LENGTH_TARGET_MM   = 0.0     # configure per-product
ALERT_LENGTH_WARN_MM     = 2.0
ALERT_LENGTH_CRIT_MM     = 5.0

# Chiller — placeholders for future integration
ALERT_CHILLER_TEMP_CRIT  = 20.0   # degrees C coolant
ALERT_CHILLER_FLOW_WARN  =  5.0   # L/min